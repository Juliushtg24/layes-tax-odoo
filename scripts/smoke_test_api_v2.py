# Smoke test fitur konsultan v2 lewat HTTP (login session seperti frontend): status & checklist lapor SPT, catatan,
# tutup buku, umur piutang/hutang, aset & penyusutan fiskal, PPh 21 per karyawan (1721-A1), daftar dokumen.
# Data uji (lapor SPT, catatan, lock date) dikembalikan seperti semula di akhir, juga bila tes gagal di tengah.
# Butuh data demo scripts/seed_clients.py + scripts/seed_consultant_v2.py.
#   docker compose exec -T odoo python3 - layes_fase1 admin admin < scripts/smoke_test_api_v2.py
import base64
import io
import sys
from datetime import date, timedelta

import openpyxl
import requests

DB, LOGIN, PASSWORD = (sys.argv[1:] + ['layes_fase1', 'admin', 'admin'][len(sys.argv) - 1:])[:3]
BASE = 'http://localhost:8069'
API = BASE + '/layes/api/v1'
s = requests.Session()
cleanup = []


def check(name, cond, detail=''):
    assert cond, f'{name}: {detail}'
    print('OK', name)


def get(path, status=200, **params):
    r = s.get(API + path, params=params)
    assert r.status_code == status, f'GET {path} -> {r.status_code}: {r.text[:500]}'
    return r.json() if 'json' in r.headers.get('Content-Type', '') else r


def send(method, path, body=None, status=200):
    r = s.request(method, API + path, json=body if body is not None else {})
    assert r.status_code == status, f'{method} {path} -> {r.status_code}: {r.text[:500]}'
    return r.json() if 'json' in r.headers.get('Content-Type', '') else r


def near(a, b, tol=1.0):
    return abs(a - b) < tol


auth = s.post(BASE + '/web/session/authenticate',
              json={'jsonrpc': '2.0', 'method': 'call', 'params': {'db': DB, 'login': LOGIN, 'password': PASSWORD}})
check('login', auth.ok and 'result' in auth.json(), auth.text[:300])
me = get('/me')
check('me: hak edit & manage', me['rights']['edit'] and me['rights']['manage'], me['rights'])
clients = {c['name']: c['id'] for c in me['clients']}
TODAY = date.fromisoformat(get('/clients')['today'])  # hari ini menurut zona waktu user Odoo, bukan container
SINAR, BANGUN, KOPI, WM = (clients[n] for n in (
    'PT Sinar Niaga Abadi', 'PT Bangun Karya Teknik', 'CV Kopi Nusantara', 'WM Company'))

try:
    # ------------------------------------------------------------ status lapor di dashboard
    dash = {c['id']: c for c in get('/clients', period='2026-10')['clients']}
    sinar = {o['code']: o for o in dash[SINAR]['obligations']}
    check('dashboard: PPh 21 Okt Sinar sudah dilapor', sinar['pph21']['report_status'] == 'dilapor'
          and sinar['pph21']['filing']['bpe_number'], sinar['pph21'])
    check('dashboard: PPh 23 Okt Sinar terlambat lapor', sinar['pph23']['report_status'] == 'terlambat', sinar['pph23'])
    current = get('/clients')  # masa berjalan default = bulan lalu
    check('dashboard: masa terakhir belum dilapor', all(
        o['report_status'] in ('belum', 'segera', 'terlambat') for c in current['clients'] for o in c['obligations']))

    # ------------------------------------------------------------ checklist lapor SPT
    checklist = get(f'/clients/{KOPI}/filings', year=2026)
    check('checklist: 12 masa', len(checklist['months']) == 12)
    check('checklist: non-PKP tanpa PPN', all(o['code'] != 'ppn' for m in checklist['months'] for o in m['obligations']))
    send('POST', f'/clients/{KOPI}/filings', {'period': '2026-11', 'obligation': 'ppn', 'report_date': '2026-12-01'},
         status=422)

    pdf = b'%PDF-1.4\n% bukti lapor uji\n%%EOF'
    created = send('POST', f'/clients/{BANGUN}/filings', {
        'period': '2026-10', 'obligation': 'ppn', 'report_date': TODAY.isoformat(), 'bpe_number': 'UJI-BPE-1',
        'attachment': {'name': 'bpe-uji.pdf', 'mimetype': 'application/pdf', 'data': base64.b64encode(pdf).decode()}})
    cleanup.append(('DELETE', f'/clients/{BANGUN}/filings/{created["id"]}'))
    check('lapor: tandai dengan bukti', created['attachment'] and created['bpe_number'] == 'UJI-BPE-1', created)
    send('POST', f'/clients/{BANGUN}/filings', {'period': '2026-10', 'obligation': 'ppn',
                                                 'report_date': TODAY.isoformat()}, status=422)
    send('POST', f'/clients/{BANGUN}/filings', {'period': '2026-10', 'obligation': 'pph21'}, status=400)
    send('POST', f'/clients/{BANGUN}/filings', {'period': '2026-09', 'obligation': 'pph21', 'report_date': '2026-10-18',
                                                 'attachment': {'name': 'x.exe', 'mimetype': 'application/x-msdownload',
                                                                'data': 'AAAA'}}, status=400)
    file = get(f'/clients/{BANGUN}/filings/{created["id"]}/attachment')
    check('lapor: unduh bukti', file.content == pdf, file.headers)
    patched = send('PATCH', f'/clients/{BANGUN}/filings/{created["id"]}', {'ntpn': 'ABCD1234', 'attachment': None})
    check('lapor: ubah & hapus bukti', patched['ntpn'] == 'ABCD1234' and patched['attachment'] is None, patched)
    send('PATCH', f'/clients/{BANGUN}/filings/{created["id"]}', {'period': '2026-09'}, status=400)
    october = next(m for m in get(f'/clients/{BANGUN}/filings', year=2026)['months'] if m['month'] == '2026-10')
    ppn = next(o for o in october['obligations'] if o['code'] == 'ppn')
    check('checklist: status lapor ikut berubah', ppn['report_status'] == 'dilapor' and ppn['status'] == 'terlambat',
          ppn)
    send('DELETE', f'/clients/{BANGUN}/filings/{created["id"]}')
    cleanup.pop()
    get(f'/clients/{BANGUN}/filings/{created["id"]}/attachment', status=404)

    # ------------------------------------------------------------ catatan
    note = send('POST', f'/clients/{SINAR}/notes', {'body': '  Catatan uji API  '})
    cleanup.append(('DELETE', f'/clients/{SINAR}/notes/{note["id"]}'))
    check('catatan: tambah', note['body'] == 'Catatan uji API' and note['can_edit'] and not note['pinned'], note)
    send('POST', f'/clients/{SINAR}/notes', {'body': ' '}, status=400)
    pinned = send('PATCH', f'/clients/{SINAR}/notes/{note["id"]}', {'pinned': True, 'body': 'Diubah'})
    notes = get(f'/clients/{SINAR}/notes')['notes']
    check('catatan: semat di atas', pinned['pinned'] and notes[0]['pinned'], notes[:2])
    send('PATCH', f'/clients/{KOPI}/notes/{note["id"]}', {'pinned': False}, status=404)  # klien lain
    send('DELETE', f'/clients/{SINAR}/notes/{note["id"]}')
    cleanup.pop()

    # ------------------------------------------------------------ tutup buku
    kopi = get(f'/clients/{KOPI}')
    original = {'fiscalyear_lock_date': kopi['lock_date'] or None, 'tax_lock_date': kopi['tax_lock_date'] or None}
    cleanup.append(('PATCH', f'/clients/{KOPI}/lock-dates', original))
    locked = send('PATCH', f'/clients/{KOPI}/lock-dates', {'fiscalyear_lock_date': '2026-06-30',
                                                            'tax_lock_date': '2026-09-30'})
    check('tutup buku: kunci', locked == {'lock_date': '2026-06-30', 'tax_lock_date': '2026-09-30'}, locked)
    send('PATCH', f'/clients/{KOPI}/lock-dates', {'tax_lock_date': TODAY.isoformat()}, status=422)
    send('PATCH', f'/clients/{KOPI}/lock-dates', {'hard_lock_date': '2026-01-31'}, status=400)
    restored = send('PATCH', f'/clients/{KOPI}/lock-dates', original)
    cleanup.pop()
    check('tutup buku: buka lagi', restored['lock_date'] == kopi['lock_date'], restored)
    bangun = get(f'/clients/{BANGUN}')
    send('PATCH', f'/clients/{BANGUN}/lock-dates', {'fiscalyear_lock_date': (TODAY - timedelta(days=1)).isoformat()},
         status=422 if bangun['draft_entries'] else 200)
    check('tutup buku: ditolak bila ada draft', bool(bangun['draft_entries']), bangun['draft_entries'])

    # ------------------------------------------------------------ umur piutang & hutang
    for name, cid in clients.items():
        summary = get(f'/clients/{cid}')
        rec = get(f'/clients/{cid}/aging', kind='receivable')
        pay = get(f'/clients/{cid}/aging', kind='payable')
        check(f'aging = posisi hari ini: {name}', near(rec['total'], summary['position']['receivable'])
              and near(pay['total'], summary['position']['payable']),
              (rec['total'], pay['total'], summary['position']))
        for group in rec['partners']:
            assert near(group['total'], sum(group['buckets'].values())), group
            assert near(group['total'], sum(l['residual'] for l in group['lines'])), group
    past = '2026-06-30'
    tb = get(f'/clients/{SINAR}/trial-balance', date_from='2026-01-01', date_to=past)
    tb_receivable = sum(r['closing'] for r in tb['rows'] if r['account'] and r['account']['account_type'] == 'asset_receivable')
    aged = get(f'/clients/{SINAR}/aging', kind='receivable', date=past)
    check('aging per tanggal lalu = neraca saldo', near(aged['total'], tb_receivable), (aged['total'], tb_receivable))
    get(f'/clients/{SINAR}/aging', kind='lain', status=400)
    xlsx = get(f'/clients/{SINAR}/aging/export', kind='payable')
    check('aging: ekspor xlsx', xlsx.content[:2] == b'PK')

    # ------------------------------------------------------------ aset & penyusutan
    for cid in (BANGUN, SINAR, WM):
        assets = get(f'/clients/{cid}/assets', year=2026)
        for a in assets['assets']:
            c = a['commercial']
            assert near(c['opening_book'] - c['depreciation'], c['closing_book']) or a['state'] == 'disposed', a
            if a['fiscal']:
                f = a['fiscal']
                assert near(f['difference'], c['depreciation'] - f['depreciation']), a
        check(f'aset: {len(assets["assets"])} aset klien {cid}', assets['assets'], assets)
    sinar_assets = get(f'/clients/{SINAR}/assets', year=2026)
    check('aset: tanpa kelompok fiskal ditandai', sinar_assets['without_fiscal_group'] == 1, sinar_assets)
    building = next(a for a in sinar_assets['assets'] if a['fiscal'] and a['fiscal']['group'] == 'bangunan_permanen')
    check('aset: bangunan 20 th fiskal garis lurus', near(building['fiscal']['depreciation'], 1_250_000_000 / 20, 2),
          building['fiscal'])
    gen = send('POST', f'/clients/{BANGUN}/fiscal-corrections/generate', {'year': 2026})
    auto_dep = sum((1 if c['kind'] == 'positif' else -1) * c['amount'] for c in gen['corrections']
                   if c['auto'] and c['asset'])
    bangun_assets = get(f'/clients/{BANGUN}/assets', year=2026)
    check('aset: selisih = koreksi fiskal otomatis', near(auto_dep, bangun_assets['totals']['fiscal']['difference']),
          (auto_dep, bangun_assets['totals']['fiscal']))
    book = openpyxl.load_workbook(io.BytesIO(get(f'/clients/{SINAR}/assets/export', year=2026).content))
    check('aset: ekspor lampiran penyusutan', book.active['A1'].value == 'Daftar Penyusutan Fiskal')

    # ------------------------------------------------------------ PPh 21 per karyawan
    payroll = get(f'/clients/{WM}/payroll', year=2026)
    check('PPh 21: 5 karyawan', len(payroll['employees']) == 5, [e['employee']['name'] for e in payroll['employees']])
    rekap = get(f'/clients/{WM}/tax/pph21', year=2026)
    for m in rekap['months']:
        month = int(m['month'][5:])
        per_emp = sum(e['months'].get(str(month), {}).get('pph21', 0) for e in payroll['employees'])
        assert near(per_emp, m.get('pph21') or 0), (m, per_emp)
    check('PPh 21: per karyawan = rekap bulanan', True)
    for e in payroll['employees']:
        a1 = e['a1']
        assert near(a1['neto'], a1['bruto'] - a1['biaya_jabatan'] - a1['pension']), a1
        assert a1['pkp'] % 1000 == 0 and a1['biaya_jabatan'] <= 500_000 * e['months_count'] + 0.01, a1
        print('   ', e['employee']['name'], e['ptkp_status'], 'bruto', round(a1['bruto']), 'PPh setahun',
              a1['pph21_annual'], 'dipotong', round(a1['pph21_withheld']))
    check('PPh 21: NIK tampil untuk HR', all(e['employee']['nik'] for e in payroll['employees']))
    check('PPh 21: klien tanpa slip kosong', get(f'/clients/{KOPI}/payroll', year=2026)['employees'] == [])
    book = openpyxl.load_workbook(io.BytesIO(get(f'/clients/{WM}/payroll/export', year=2026).content))
    check('PPh 21: ekspor 1721-A1', book.active.max_row == 4 + 5 + 1, book.active.max_row)

    # ------------------------------------------------------------ dokumen
    drafts = get(f'/clients/{BANGUN}/documents', state='draft')
    check('dokumen: draft = jumlah di kartu klien', drafts['total'] == bangun['draft_entries'] == drafts['counts']['draft'],
          (drafts['total'], bangun['draft_entries']))
    invoices = get(f'/clients/{SINAR}/documents', state='posted', type='out_invoice', limit=5)
    check('dokumen: filter jenis & limit', len(invoices['documents']) == 5 and all(
        d['move_type'] == 'out_invoice' and d['payment_state'] for d in invoices['documents']), invoices['documents'][:1])
    first = invoices['documents'][0]
    found = get(f'/clients/{SINAR}/documents', q=first['name'])
    check('dokumen: cari nomor', any(d['id'] == first['id'] for d in found['documents']), found)
    page2 = get(f'/clients/{SINAR}/documents', limit=5, offset=5)
    check('dokumen: halaman', page2['offset'] == 5 and page2['total'] > 10)
    get(f'/clients/{SINAR}/documents', type='bukan', status=400)
    get(f'/clients/{SINAR}/documents', state='batal', status=400)

    # ------------------------------------------------------------ data induk (prd-input-frontend fase 0)
    opts = get(f'/clients/{SINAR}/form-options')
    check('form-options: pajak klien & kode transaksi', opts['taxes'] and {t['use'] for t in opts['taxes']} == {
        'sale', 'purchase'} and any(k['value'] == '04' for k in opts['kode_transaksi']), opts['taxes'][:2])
    partners = get(f'/clients/{SINAR}/partners')
    check('mitra: daftar + hak', partners['total'] > 0 and 'can_create' in partners, partners['total'])
    mitra = partners['partners'][0]
    found = get(f'/clients/{SINAR}/partners', q=mitra['name'][:6])
    check('mitra: cari nama', any(p['id'] == mitra['id'] for p in found['partners']))
    cleanup.append(('PATCH', f'/clients/{SINAR}/partners/{mitra["id"]}', {'city': mitra['city']}))
    edited = send('PATCH', f'/clients/{SINAR}/partners/{mitra["id"]}', {'city': 'Kota Smoke Test'})
    check('mitra: ubah kota', edited['city'] == 'Kota Smoke Test')
    send('PATCH', f'/clients/{SINAR}/partners/{mitra["id"]}', {'vat': '1234'}, status=400)
    products = get(f'/clients/{WM}/products')
    shared = next(p for p in products['products'] if p['shared'])
    check('produk: bersama hanya dibaca', not shared['editable'])
    send('PATCH', f'/clients/{WM}/products/{shared["id"]}', {'list_price': 1}, status=422)
    posted = get(f'/clients/{SINAR}/documents', state='posted', limit=1)['documents'][0]
    send('DELETE', f'/clients/{SINAR}/documents/{posted["id"]}', status=422)
    check('dokumen: terposting tidak bisa dihapus', True)

    # ------------------------------------------------------------ dokumen dari frontend (fase 1; hanya baca)
    service = next(p for p in get(f'/clients/{SINAR}/products')['products'] if not p['is_storable'])
    prev = send('POST', f'/clients/{SINAR}/moves/preview', {
        'move_type': 'out_invoice', 'lines': [{'product_id': service['id'], 'quantity': 2}]})
    check('pratinjau: default produk dari Odoo', prev['lines'][0]['account'] and prev['lines'][0]['price_unit'] > 0
          and near(prev['totals']['untaxed'], 2 * prev['lines'][0]['price_unit']), prev)
    detail = send('GET', f'/clients/{SINAR}/moves/{posted["id"]}')
    check('dokumen: detail terposting tidak bisa diubah', detail['state'] == 'posted' and not detail['editable'], detail)
    send('PATCH', f'/clients/{SINAR}/moves/{posted["id"]}', {'ref': 'x'}, status=422)

    # ------------------------------------------------------------ proses bulanan (fase 2; hanya baca)
    drafts = get(f'/clients/{SINAR}/assets/drafts')
    check('aset: daftar draft + hak', 'can_create' in drafts and isinstance(drafts['assets'], list))
    asset_id = get(f'/clients/{SINAR}/assets', year=2026)['assets'][0]['id']
    asset = get(f'/clients/{SINAR}/assets/{asset_id}')
    check('aset: detail + jadwal', asset['lines'] and not asset['editable'], asset['state'])
    runs = get(f'/clients/{WM}/payroll/runs', year=2026)
    check('gaji: batch 2026 WM', len(runs['runs']) >= 11 and all(r['state'] == 'posted' for r in runs['runs']), len(runs['runs']))
    run = get(f'/clients/{WM}/payroll/runs/{runs["runs"][0]["id"]}')
    check('gaji: slip & komponen', run['slips'] and run['components'] and near(sum(s['net'] for s in run['slips']), run['net']))
    check('gaji: karyawan', len(get(f'/clients/{WM}/employees')['employees']) == 5)

    # ------------------------------------------------------------ impor Excel (fase 3; periksa saja, tidak menyimpan)
    tpl = get(f'/clients/{SINAR}/imports/template', kind='jurnal')
    check('impor: templat xlsx', openpyxl.load_workbook(io.BytesIO(tpl.content)).sheetnames == ['Data', 'Contoh', 'Referensi', 'Petunjuk'])
    csv_text = '\n'.join(['No Dokumen;Tanggal;Jurnal;Akun;Debit;Kredit', 'S-1;2026-11-30;MISC;61050-00;1000;',
                          'S-1;2026-11-30;;10100-00;;1000'])
    dry = send('POST', f'/clients/{SINAR}/imports', {'kind': 'jurnal', 'file': {
        'name': 'smoke.csv', 'data': base64.b64encode(csv_text.encode()).decode()}})
    check('impor: periksa tanpa menyimpan', dry['total'] == 1 and dry['failed'] == 0 and not dry['created'], dry)
finally:
    for method, path, *body in reversed(cleanup):
        s.request(method, API + path, json=body[0] if body else {})
print('Semua OK v2')
