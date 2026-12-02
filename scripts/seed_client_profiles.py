# Profil klien demo untuk menu Kelola klien (docs/prd-klien.md): bentuk & bidang usaha, alamat, kontak PIC, nomor
# pengukuhan PKP, tanggal mulai pembukuan & dipantau sejak, penanggung jawab, rekening bank di jurnal MDR1.
# SEMUA DATA FIKTIF: email berdomain .test, telepon 0812-0000-xxxx, nomor rekening 123000000xxxx.
# Lewat API seperti frontend (validasi sama). Boleh diulang: profil & kontak ditimpa, rekening hanya dipasang sekali.
# Butuh scripts/seed_clients.py + seed_consultant_v2.py. Backup sebelumnya: .backup/layes_fase1-pre-client-profiles.dump
#   docker compose exec -T odoo python3 - layes_fase1 admin admin < scripts/seed_client_profiles.py
#
# Tanggal mulai pembukuan = entri terposting pertama klien (saldo awal / perolehan aset seed). "Dipantau sejak" Jan 2026
# hanya untuk 3 klien yang SPT Masa Jan–Okt-nya ditandai dilapor oleh seed_consultant_v2; WM Company dibiarkan kosong
# supaya status lapornya di dashboard tidak berubah (dan contoh "Perlu dilengkapi" tetap terlihat).
import sys

import requests

DB, LOGIN, PASSWORD = (sys.argv[1:] + ['layes_fase1', 'admin', 'admin'][len(sys.argv) - 1:])[:3]
BASE = 'http://localhost:8069'
API = BASE + '/layes/api/v1'
s = requests.Session()

PROFILES = {
    'WM Company': {
        'profile': {
            'legal_form': 'lainnya', 'business_type': 'manufaktur', 'kpp': 'KPP Pratama Bekasi Barat',
            'pkp_number': 'PEM-00118/WPJ.22/KP.0403/2024', 'pkp_date': '2024-02-05',
            'street': 'Jl. Industri Raya No. 8', 'zip': '17520', 'state': 'Jawa Barat',
            'phone': '021-8900-0001', 'email': 'kantor@wm-company.test', 'books_start': '2025-12-31',
        },
        'contacts': [
            {'name': 'Hendra Wijaya', 'function': 'Direktur Keuangan', 'phone': '0812-0000-1101',
             'email': 'hendra@wm-company.test', 'primary': True},
            {'name': 'Sari Lestari', 'function': 'Staf Akuntansi', 'phone': '0812-0000-1102',
             'email': 'sari@wm-company.test'},
        ],
        'bank': {'bank_name': 'Mandiri', 'account_number': '1230000001101'},
    },
    'PT Sinar Niaga Abadi': {
        'profile': {
            'legal_form': 'pt', 'business_type': 'dagang', 'pkp_number': 'PEM-00342/WPJ.04/KP.0703/2023',
            'pkp_date': '2023-05-15', 'street': 'Jl. Pluit Raya No. 12', 'zip': '14450', 'state': 'Jakarta',
            'phone': '021-6600-0002', 'email': 'finance@sinarniaga.test', 'books_start': '2024-07-01',
            'filing_since': '2026-01',
        },
        'contacts': [
            {'name': 'Budi Santoso', 'function': 'Finance Manager', 'phone': '0812-0000-2201',
             'email': 'budi@sinarniaga.test', 'primary': True},
            {'name': 'Rina Kartika', 'function': 'Admin Pajak', 'phone': '0812-0000-2202',
             'email': 'rina@sinarniaga.test'},
        ],
        'bank': {'bank_name': 'Mandiri', 'account_number': '1230000002201'},
    },
    'PT Bangun Karya Teknik': {
        'profile': {
            'legal_form': 'pt', 'business_type': 'konstruksi', 'pkp_number': 'PEM-00207/WPJ.22/KP.0503/2024',
            'pkp_date': '2024-09-02', 'street': 'Jl. Ahmad Yani No. 45', 'zip': '17141', 'state': 'Jawa Barat',
            'phone': '021-8800-0003', 'email': 'admin@bangunkarya.test', 'books_start': '2025-03-14',
            'filing_since': '2026-01',
        },
        'contacts': [
            {'name': 'Agus Prasetyo', 'function': 'Direktur', 'phone': '0812-0000-3301',
             'email': 'agus@bangunkarya.test', 'primary': True},
        ],
        'bank': {'bank_name': 'Mandiri', 'account_number': '1230000003301'},
    },
    'CV Kopi Nusantara': {
        'profile': {
            'legal_form': 'cv', 'business_type': 'dagang', 'street': 'Jl. Margonda Raya No. 210', 'zip': '16424',
            'state': 'Jawa Barat', 'phone': '021-7700-0004', 'email': 'halo@kopinusantara.test',
            'books_start': '2026-01-01', 'filing_since': '2026-01',
        },
        'contacts': [
            {'name': 'Dewi Anggraini', 'function': 'Pemilik', 'phone': '0812-0000-4401',
             'email': 'dewi@kopinusantara.test', 'primary': True},
        ],
        'bank': {'bank_name': 'Mandiri', 'account_number': '1230000004401'},
    },
}


def call(method, path, body=None):
    r = s.request(method, API + path, json=body if body is not None else {}) if method != 'GET' \
        else s.get(API + path)
    assert r.ok, f'{method} {path} -> {r.status_code}: {r.text[:400]}'
    return r.json()


r = s.post(BASE + '/web/session/authenticate',
           json={'jsonrpc': '2.0', 'method': 'call', 'params': {'db': DB, 'login': LOGIN, 'password': PASSWORD}})
assert r.json().get('result', {}).get('uid'), r.text[:300]
me = call('GET', '/me')
opts = call('GET', '/client-form-options')
states = {st['name']: st['id'] for st in opts['states']}
clients = {c['name']: c['id'] for c in call('GET', '/client-profiles?status=all')['clients']}

for name, spec in PROFILES.items():
    cid = clients.get(name)
    if not cid:
        print('LEWAT (klien tidak ada):', name)
        continue
    body = dict(spec['profile'])
    body['state_id'] = states[body.pop('state')]
    body['manager_id'] = me['user']['id']
    body['contacts'] = spec['contacts']
    profile = call('PATCH', f'/clients/{cid}/profile', body)
    # rekening dipasang pada jurnal bank yang dipakai transaksi seed (MDR1, Mandiri), sekali saja
    mdr1 = next(b for b in profile['banks'] if b['code'] == 'MDR1')
    if not mdr1['account_number']:
        profile = call('PATCH', f'/clients/{cid}/bank-accounts/{mdr1["journal_id"]}', spec['bank'])
    print(f'OK {name}: perlu dilengkapi = {profile["issues"] or "-"}')
