# Smoke test API konsultan (l10n_id_layes_consultant) lewat HTTP, dengan login session seperti frontend.
# Menulis koreksi fiskal manual uji lalu menghapusnya lagi.
#   docker compose exec -T odoo python3 - layes_fase1 admin admin < scripts/smoke_test_api.py
import sys

import requests

DB, LOGIN, PASSWORD = (sys.argv[1:] + ['layes_fase1', 'admin', 'admin'][len(sys.argv) - 1:])[:3]
BASE = 'http://localhost:8069'
API = BASE + '/layes/api/v1'
s = requests.Session()


def check(name, cond, detail=''):
    assert cond, f'{name}: {detail}'
    print('OK', name)


def get(path, status=200, **params):
    r = s.get(API + path, params=params)
    assert r.status_code == status, f'GET {path} -> {r.status_code}: {r.text[:500]}'
    return r.json() if 'json' in r.headers.get('Content-Type', '') else r


def send(method, path, body=None, status=200, json=True):
    kw = {'json': body if body is not None else {}} if json else {'data': body or {}}
    r = s.request(method, API + path, **kw)
    assert r.status_code == status, f'{method} {path} -> {r.status_code}: {r.text[:500]}'
    return r.json() if 'json' in r.headers.get('Content-Type', '') else r


# Tanpa login -> bukan 200
r = s.get(API + '/me')
check('tanpa login ditolak', r.status_code in (401, 403), r.status_code)

auth = s.post(BASE + '/web/session/authenticate',
              json={'jsonrpc': '2.0', 'method': 'call', 'params': {'db': DB, 'login': LOGIN, 'password': PASSWORD}})
check('login', auth.ok and 'result' in auth.json(), auth.text[:300])

me = get('/me')
check('me: klien', me['clients'], me)
cid = me['clients'][0]['id']

dash = get('/clients', period='2026-10')
row = dash['clients'][0]
check('dashboard: kewajiban', {o['code'] for o in row['obligations']} >= {'ppn', 'pph21', 'pph23'}, row)
for o in row['obligations']:
    print('   ', o['label'], o['status'], round(o['amount']), 'sisa', round(o['outstanding']), o['pay_deadline'])
get('/clients', status=400, period='2026/x')
for client in me['clients']:  # setiap klien: neraca seimbang dengan bagan akun & datanya sendiri
    lines = get(f'/clients/{client["id"]}/reports/neraca', date_to='2026-11-30')['lines']
    t = {l['name']: l['values']['total'] for l in lines if l['style'] == 'total'}
    check(f'neraca seimbang: {client["name"]}', abs(t['TOTAL ASET'] - t['TOTAL KEWAJIBAN DAN MODAL']) < 1, t)

summary = get(f'/clients/{cid}', year=2026)
check('ringkasan: 12 bulan', len(summary['monthly']) == 12)
print('    posisi', {k: round(v) for k, v in summary['position'].items()})
get('/clients/999999', status=404)

ppn = get(f'/clients/{cid}/tax/ppn', year=2026)
check('rekap PPN: 12 bulan', len(ppn['months']) == 12)
for m in ppn['months'][:3]:
    print('   ', m['label'], round(m['output']), round(m['input']), 'bayar', round(m['payable']), m['status'])
for a, b in zip(ppn['months'], ppn['months'][1:]):
    assert abs(a['carry_out'] - b['carry_in']) < 0.01, (a, b)
check('rekap PPN: lebih bayar dibawa', True)

pph21 = get(f'/clients/{cid}/tax/pph21', year=2026)
check('rekap PPh 21', len(pph21['months']) == 12, pph21)
credits = get(f'/clients/{cid}/tax/credits', year=2026)
check('kredit pajak', abs(sum(credits['totals'].values()) - sum(l['amount'] for l in credits['lines'])) < 0.01)

for rtype in ('neraca', 'laba_rugi', 'modal', 'arus_kas', 'rasio', 'pph_final', 'fiskal'):
    rep = get(f'/clients/{cid}/reports/{rtype}', date_to='2026-11-30')
    check(f'laporan {rtype}', rep['lines'] and rep['columns'], rep)
neraca = get(f'/clients/{cid}/reports/neraca', date_to='2026-11-30')
totals = {l['name']: l['values']['total'] for l in neraca['lines'] if l['style'] == 'total'}
check('neraca seimbang', abs(totals['TOTAL ASET'] - totals['TOTAL KEWAJIBAN DAN MODAL']) < 1, totals)
get(f'/clients/{cid}/reports/tidak_ada', status=404)

xlsx = get(f'/clients/{cid}/reports/laba_rugi/export', format='xlsx', date_to='2026-11-30')
check('ekspor xlsx', xlsx.content[:2] == b'PK', xlsx.headers)
pdf = get(f'/clients/{cid}/reports/neraca/export', format='pdf', date_to='2026-11-30')
check('ekspor pdf', pdf.content[:4] == b'%PDF', pdf.headers)

tb = get(f'/clients/{cid}/trial-balance', date_from='2026-03-01', date_to='2026-11-30')
check('neraca saldo seimbang', abs(tb['totals']['closing']) < 1 and abs(tb['totals']['opening']) < 1, tb['totals'])

accounts = get(f'/clients/{cid}/accounts', internal_group='income,expense')['accounts']
check('daftar akun', get(f'/clients/{cid}/accounts')['accounts'])
bank_row = next(r for r in tb['rows'] if r['account'] and r['account']['account_type'] == 'asset_cash')
bank, closing = bank_row['account'], bank_row['closing']
ledger = get(f'/clients/{cid}/ledger', account_id=bank['id'], date_from='2026-01-01', date_to='2026-11-30')
check('buku besar = neraca saldo', abs(ledger['totals']['closing'] - closing) < 0.01, (ledger['totals'], closing))

before = get(f'/clients/{cid}/fiscal-corrections', year=2026)
created = send('POST', f'/clients/{cid}/fiscal-corrections',
               {'year': 2026, 'account_id': accounts[-1]['id'], 'kind': 'positif', 'amount': 1234, 'name': 'UJI API'})
try:
    check('koreksi: tambah', created['amount'] == 1234 and not created['auto'], created)
    send('POST', f'/clients/{cid}/fiscal-corrections', {'year': 2026}, status=415, json=False)
    send('POST', f'/clients/{cid}/fiscal-corrections', {'foo': 1}, status=400)
    r = s.post(API + f'/clients/{cid}/fiscal-corrections/generate')  # seperti form lintas situs: tanpa body JSON
    check('tulis tanpa JSON ditolak (CSRF)', r.status_code == 415, r.status_code)
    patched = send('PATCH', f'/clients/{cid}/fiscal-corrections/{created["id"]}', {'amount': 5000})
    check('koreksi: ubah', patched['amount'] == 5000, patched)
    gen = send('POST', f'/clients/{cid}/fiscal-corrections/generate', {'year': 2026})
    check('koreksi: hitung otomatis menyimpan manual', any(c['id'] == created['id'] for c in gen['corrections']))
    auto = [c for c in gen['corrections'] if c['auto']]
    if auto:
        send('DELETE', f'/clients/{cid}/fiscal-corrections/{auto[0]["id"]}', status=422)
    send('DELETE', f'/clients/{cid}/fiscal-corrections/{created["id"]}')
    after = get(f'/clients/{cid}/fiscal-corrections', year=2026)
    check('koreksi: hapus', all(c['id'] != created['id'] for c in after['corrections']))
finally:  # koreksi uji tidak boleh tertinggal di data klien, juga bila tes gagal di tengah
    s.request('DELETE', API + f'/clients/{cid}/fiscal-corrections/{created["id"]}', json={})
print('Semua OK')
