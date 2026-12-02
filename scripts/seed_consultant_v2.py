# Data demo untuk fitur konsultan v2: checklist lapor SPT, catatan tim, aset tetap, PPh 21 per karyawan.
# Melengkapi scripts/seed_clients.py. Setiap bagian dilewati bila datanya sudah ada, lalu di-commit.
#   docker compose run -T --rm odoo odoo shell -d layes_fase1 --no-http < scripts/seed_consultant_v2.py
#
# * WM Company: 5 karyawan + batch gaji terposting Jan s.d. masa terakhir yang sudah berakhir (THR di Maret),
#   PPh 21-nya disetor tgl 10 bulan berikutnya kecuali masa terakhir (belum jatuh tempo).
#   Komponen gaji Layes memakai akun company ini, jadi penggajian hanya untuk WM Company.
# * PT Bangun Karya Teknik & PT Sinar Niaga Abadi: aset tetap dengan kelompok harta fiskal (jurnal perolehan +
#   penyusutan bulanan sampai hari ini).
# * 3 klien demo: SPT Masa Jan s.d. Okt ditandai dilapor, kecuali masa yang memang belum disetor di seed_clients.
# * Catatan tim untuk setiap klien.
import random
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import Command

env = env(su=True)
TODAY = date.today()
YEAR = 2026
LAST_MASA = TODAY.replace(day=1) - relativedelta(months=1)  # masa terakhir yang sudah berakhir
rng = random.Random(2026)


def company(name):
    rec = env['res.company'].search([('name', '=', name)], limit=1)
    assert rec, name
    return rec


def cenv(comp):
    return env(context=dict(env.context, allowed_company_ids=[comp.id]))


def acc(e, code):
    rec = e['account.account'].search([('code', '=', code)], limit=1)
    assert rec, code
    return rec


def journal(e, comp, jtype):
    return e['account.journal'].search([('company_id', '=', comp.id), ('type', '=', jtype)], limit=1)


def entry(e, comp, when, ref, lines, jtype='general'):
    move = e['account.move'].create({
        'move_type': 'entry', 'journal_id': journal(e, comp, jtype).id, 'date': when, 'ref': ref,
        'line_ids': [Command.create({'account_id': acc(e, code).id, 'name': ref,
                                     'debit': max(amount, 0), 'credit': max(-amount, 0)}) for code, amount in lines]})
    move.action_post()
    return move


# ---------------------------------------------------------------- penggajian WM Company
wm = company('WM Company')
e = cenv(wm)
Run = e['l10n_id_layes.payslip.run']
if not Run.search_count([('company_id', '=', wm.id), ('date', '>=', date(YEAR, 1, 1))]):
    e['l10n_id_layes.payroll.component'].with_company(wm)._create_defaults()
    comp = lambda code: e['l10n_id_layes.payroll.component'].search([('code', '=', code)], limit=1)  # noqa: E731
    people = [  # nama, gaji, PTKP, NIK, BPJS
        ('Rina Hartati', 12_500_000, 'K/1', '3175024506880003'),
        ('Dodi Saputra', 8_750_000, 'K/2', '3275011203900004'),
        ('Maya Lestari', 7_200_000, 'TK/0', '3174046708950002'),
        ('Agus Pranoto', 6_400_000, 'K/3', '3276020101870005'),
        ('Sari Wulandari', 5_600_000, 'TK/1', '3171035511960001'),
    ]
    employees = e['hr.employee'].create([{
        'name': name, 'company_id': wm.id, 'wage': wage, 'l10n_id_ptkp': ptkp, 'identification_id': nik,
        'l10n_id_bpjs': True} for name, wage, ptkp, nik in people])
    month = date(YEAR, 1, 1)
    while month <= LAST_MASA:
        run = Run.create({'company_id': wm.id, 'date': month, 'journal_id': journal(e, wm, 'general').id})
        run.action_generate()
        for slip in run.slip_ids:
            if month.month == 1:  # tunjangan berulang mulai Januari, disalin otomatis ke bulan berikutnya
                slip.line_ids = [Command.create({'component_id': comp('T_TRANSPORT').id, 'amount': 600_000}),
                                 Command.create({'component_id': comp('T_MAKAN').id, 'amount': 550_000})]
            if month.month == 3:  # THR Idul Fitri 2026
                slip.line_ids = [Command.create({'component_id': comp('THR').id, 'amount': slip.employee_id.wage})]
            if month.month in (6, 9) and slip.employee_id.wage > 8_000_000:
                slip.line_ids = [Command.create({'component_id': comp('LEMBUR').id,
                                                 'amount': round(slip.employee_id.wage * 0.08, -3)})]
        run.action_post()
        if month < LAST_MASA:  # setor PPh 21 tgl 10 bulan berikutnya
            pay = month + relativedelta(months=1, day=10)
            entry(e, wm, pay, 'Setor PPh 21 masa %02d/%d' % (month.month, YEAR),
                  [('22000-00', run.total_pph21), (journal(e, wm, 'bank').default_account_id.code,
                                                    -run.total_pph21)], 'bank')
        month += relativedelta(months=1)
    print('WM Company: %d karyawan, %d batch gaji' % (len(employees), Run.search_count([('company_id', '=', wm.id)])))

# ---------------------------------------------------------------- aset tetap
ASSETS = {
    'PT Bangun Karya Teknik': [
        # nama, akun aset, tanggal perolehan, harga, masa manfaat komersial, metode, kelompok fiskal
        ('Excavator mini Kubota U30', '15000-00', date(2025, 3, 14), 465_000_000, 5, 'linear', 'kelompok_2'),
        ('Mobil pikap Grand Max', '15300-00', date(2026, 2, 6), 238_000_000, 4, 'degressive', 'kelompok_2'),
        ('Laptop & alat ukur survei', '15400-00', date(2026, 5, 20), 64_500_000, 4, 'linear', 'kelompok_1'),
    ],
    'PT Sinar Niaga Abadi': [
        ('Gudang Pluit (bangunan)', '15200-00', date(2024, 7, 1), 1_250_000_000, 20, 'linear', 'bangunan_permanen'),
        ('Forklift Toyota 3 ton', '15000-00', date(2025, 9, 9), 312_000_000, 8, 'linear', 'kelompok_2'),
        ('Rak & AC kantor', '15400-00', date(2026, 1, 15), 48_000_000, 4, 'linear', None),  # kelompok belum diisi
    ],
}
for name, specs in ASSETS.items():
    comp_ = company(name)
    e = cenv(comp_)
    Asset = e['l10n_id_layes.asset']
    if Asset.search_count([('company_id', '=', comp_.id)]):
        continue
    bank = journal(e, comp_, 'bank').default_account_id.code
    for label, account_code, acquired, value, life, method, group in specs:
        if acquired.year == YEAR:  # tahun ini dibayar dari bank; tahun-tahun lalu dicatat sebagai setoran modal
            entry(e, comp_, acquired, 'Pembelian %s' % label, [(account_code, value), (bank, -value)], 'bank')
        else:
            entry(e, comp_, acquired, 'Perolehan %s (setoran modal)' % label,
                  [(account_code, value), ('30000-00', -value)])
        account = acc(e, account_code)
        asset = Asset.create({
            'name': label, 'company_id': comp_.id, 'acquisition_date': acquired,
            'depreciation_start_date': acquired + relativedelta(months=1, day=1), 'value': value,
            'useful_life': life, 'method': method, 'fiscal_group': group or False, 'account_asset_id': account.id,
            'journal_id': journal(e, comp_, 'general').id, **Asset._default_accounts(account)})
        asset.action_confirm()  # susulkan penyusutan sampai hari ini
    print('%s: %d aset' % (name, Asset.search_count([('company_id', '=', comp_.id)])))

# ---------------------------------------------------------------- lapor SPT & catatan
NOT_FILED = {('PT Sinar Niaga Abadi', 'pph23', 10), ('PT Bangun Karya Teknik', 'ppn', 10)}
NOTES = {
    'PT Sinar Niaga Abadi': [
        ('PPh 23 masa Oktober belum disetor: klien menunggu bukti potong dari 2 vendor jasa. '
         'Follow up Bu Lina (finance) tiap Senin.', True),
        ('Rencana pembelian forklift kedua di Q1 2027, minta penawaran leasing untuk perbandingan pajak.', False),
    ],
    'PT Bangun Karya Teknik': [
        ('PPN masa Oktober tertunda karena termin proyek Cikarang belum cair. Klien setuju setor paling lambat '
         'minggu kedua Desember + sanksi bunga.', True),
        ('2 tagihan subkon masih draft: tunggu faktur pajak masukan yang benar sebelum diposting.', False),
    ],
    'CV Kopi Nusantara': [
        ('Non-PKP, omzet 2026 diperkirakan di bawah Rp 4,8 M. Pantau tiap bulan; bila mendekati batas, siapkan '
         'pengukuhan PKP.', True),
    ],
    'WM Company': [
        ('Data 2022-2024 hasil migrasi Excel. Penggajian 2026 sudah lewat modul payroll Layes.', False),
    ],
}
admin = env.ref('base.user_admin')
for name, notes in NOTES.items():
    comp_ = company(name)
    e = cenv(comp_)(user=admin.id, su=True)  # penulis catatan / pelapor = Administrator, bukan OdooBot
    Filing = e['l10n_id_layes.tax.filing']
    if name != 'WM Company' and not Filing.search_count([('company_id', '=', comp_.id)]):
        codes = ['pph21', 'pph23', 'pph4_2'] + (['ppn'] if comp_.l10n_id_pkp else [])
        vals = []
        for m in range(1, min(10, LAST_MASA.month) + 1):
            period = date(YEAR, m, 1)
            for code in codes:
                if (name, code, m) in NOT_FILED:
                    continue
                day = rng.randint(14, 19) if code != 'ppn' else rng.randint(20, 27)
                reported = period + relativedelta(months=1, day=day)
                vals.append({
                    'company_id': comp_.id, 'period': period, 'obligation': code, 'report_date': reported,
                    'bpe_number': 'BPE-%s%02d-%06d' % (code.upper().replace('_', ''), m, rng.randint(1, 999_999)),
                    'ntpn': ''.join(rng.choice('0123456789ABCDEF') for _ in range(16)),
                    'payment_date': period + relativedelta(months=1, day=10),
                })
        Filing.create(vals)
        print('%s: %d SPT ditandai dilapor' % (name, len(vals)))
    Note = e['l10n_id_layes.client.note']
    if not Note.search_count([('company_id', '=', comp_.id)]):
        Note.create([{'company_id': comp_.id, 'body': body, 'pinned': pinned} for body, pinned in notes])

env.cr.commit()
print('SEED_CONSULTANT_V2_DONE')
