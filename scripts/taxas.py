#!/usr/bin/env python3
"""Baixa as taxas e preços públicos do Tesouro Prefixado e grava taxas.json.

Só dados públicos de mercado: nenhum dado pessoal entra aqui.
Fonte 1: JSON do site do Tesouro Direto (taxas do momento).
Fonte 2: CSV histórico do Tesouro Transparente (fechamento diário).
"""
import csv, io, json, os, sys, urllib.request
from datetime import date, datetime, timezone

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'taxas.json')
UA = {'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1',
      'Accept': 'application/json,text/csv,*/*'}
JSON_URL = 'https://www.tesourodireto.com.br/json/br/com/b3/tesourodireto/service/api/treasurybondsinfo.json'
CSV_URL = ('https://www.tesourotransparente.gov.br/ckan/dataset/df56aa42-484a-4a59-8184-7676580c81e3/'
           'resource/796d2059-14e9-44e3-80c9-2d9e30b405c1/download/PrecoTaxaTesouroDireto.csv')
HIST_DAYS = 40


def get(url, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def key_for(name, venc_year):
    n = name.lower()
    if 'selic' in n or 'ipca' in n or 'igp' in n or 'renda' in n or 'educa' in n:
        return None
    if 'prefixado' not in n:
        return None
    return ('jur-' if 'juros' in n else 'pre-') + str(venc_year)


def nice_name(k):
    kind, y = k.split('-')
    return ('Tesouro Prefixado com Juros Semestrais ' if kind == 'jur' else 'Tesouro Prefixado ') + y


def from_json():
    j = json.loads(get(JSON_URL))
    resp = j.get('response', j)
    base = (resp.get('TrsrBondMktData') or {}).get('qtnDtTm', '')[:10] or date.today().isoformat()
    out = {}
    for it in resp.get('TrsrBdTradgList', []):
        b = it.get('TrsrBd', it)
        venc = str(b.get('mtrtyDt', ''))[:10]
        if len(venc) != 10:
            continue
        k = key_for(b.get('nm', ''), venc[:4])
        if not k:
            continue
        out[k] = {'venc': venc, 'base': base,
                  'taxaCompra': b.get('anulInvstmtRate') or None, 'taxaVenda': b.get('anulRedRate') or None,
                  'puCompra': b.get('untrInvstmtVal') or None, 'puVenda': b.get('untrRedVal') or None}
    if not out:
        raise ValueError('JSON sem títulos prefixados')
    return out, {}


def num(s):
    s = (s or '').strip().replace('.', '').replace(',', '.')
    return float(s) if s else None


def dmy(s):
    return datetime.strptime(s.strip(), '%d/%m/%Y').date().isoformat()


def from_csv():
    raw = get(CSV_URL, timeout=180)
    txt = raw.decode('latin-1') if raw[:3] != b'\xef\xbb\xbf' else raw.decode('utf-8-sig')
    rows = csv.reader(io.StringIO(txt), delimiter=';')
    head = [h.strip().lower() for h in next(rows)]
    col = lambda *names: next(i for i, h in enumerate(head) if all(n in h for n in names))
    iT, iV, iB = col('tipo'), col('vencimento'), col('data base')
    iTC, iTV = col('taxa', 'compra'), col('taxa', 'venda')
    iPC, iPV = col('pu', 'compra'), col('pu', 'venda')
    hist, last = {}, {}
    for r in rows:
        if len(r) <= max(iT, iV, iB, iTC, iTV, iPC, iPV):
            continue
        try:
            venc, base = dmy(r[iV]), dmy(r[iB])
        except ValueError:
            continue
        k = key_for(r[iT], venc[:4])
        if not k:
            continue
        rec = {'venc': venc, 'base': base, 'taxaCompra': num(r[iTC]), 'taxaVenda': num(r[iTV]),
               'puCompra': num(r[iPC]), 'puVenda': num(r[iPV])}
        hist.setdefault(k, {})[base] = [base, rec['taxaVenda'], rec['puVenda']]
        if k not in last or base > last[k]['base']:
            last[k] = rec
    if not last:
        raise ValueError('CSV sem títulos prefixados')
    newest = max(v['base'] for v in last.values())
    last = {k: v for k, v in last.items() if v['venc'] > newest and v['base'] == newest}
    return last, {k: sorted(v.values())[-HIST_DAYS:] for k, v in hist.items() if k in last}


def main():
    try:
        old = json.load(open(OUT, encoding='utf-8'))
    except Exception:
        old = {}
    cur, hist, fonte, erros = None, {}, '', []
    try:
        cur, hist = from_csv(); fonte = 'Tesouro Transparente (fechamento diário do Tesouro Direto)'
    except Exception as e:
        erros.append('csv: %s' % e)
    try:
        live, _ = from_json()
        if not cur or max(v['base'] for v in live.values()) >= max(v['base'] for v in cur.values()):
            cur = {**(cur or {}), **live}; fonte = 'Tesouro Direto (taxas do dia)'
    except Exception as e:
        erros.append('json: %s' % e)
    if not cur:
        print('Nenhuma fonte respondeu:', '; '.join(erros), file=sys.stderr)
        sys.exit(0 if old else 1)
    titulos = {}
    for k, v in sorted(cur.items()):
        h = {x[0]: x for x in (old.get('titulos', {}).get(k, {}).get('hist') or [])}
        for x in hist.get(k, []):
            h[x[0]] = x
        if v.get('taxaVenda') and v.get('puVenda'):
            h[v['base']] = [v['base'], v['taxaVenda'], v['puVenda']]
        titulos[k] = {'nome': nice_name(k), **v, 'hist': sorted(h.values())[-HIST_DAYS:]}
    data = {'atualizado': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'),
            'dataBase': max(v['base'] for v in cur.values()), 'fonte': fonte, 'titulos': titulos}
    if {k: v for k, v in old.items() if k != 'atualizado'} == {k: v for k, v in data.items() if k != 'atualizado'}:
        print('Sem mudanças.'); return
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    print('OK', data['dataBase'], fonte, ', '.join(titulos), ('(avisos: ' + '; '.join(erros) + ')') if erros else '')


if __name__ == '__main__':
    main()
