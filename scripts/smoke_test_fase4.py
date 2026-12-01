# Fase 4 smoke test: penggajian (PPh 21 TER + Pasal 17, BPJS, jurnal gaji), koreksi fiskal, PPh Badan, PPh Final.
# Tahun 2022/2023 agar tidak bercampur dengan scripts/seed_demo.py. Semua di-rollback di akhir.
#   docker compose run -T --rm odoo odoo shell -d <db> --no-http < scripts/smoke_test_fase4.py
from collections import defaultdict
from datetime import date

from odoo import Command

env = env(su=True)
company = env.company
ref = env['account.chart.template'].ref
Component = env['l10n_id_layes.payroll.component']
comp = lambda code: Component.search([('code', '=', code)])
Run = env['l10n_id_layes.payslip.run']
Slip = env['l10n_id_layes.payslip']


def check(name, got, expected):
    assert got == expected, '%s\n  got      %s\n  expected %s' % (name, got, expected)
    print('OK', name)


def by_account(move):
    out = defaultdict(float)
    for line in move.line_ids:
        out[line.account_id.code] += line.balance
    return {code: round(bal) for code, bal in out.items() if round(bal)}


company.l10n_id_jkk_rate = 0.24
company.l10n_id_jp_wage_cap = 10_547_400
check('komponen awal dari sheet p2', sorted(Component.search([]).mapped('code')),
      sorted(['GAJI', 'LEMBUR', 'BONUS', 'THR', 'T_TRANSPORT', 'T_MAKAN', 'T_PENGOBATAN', 'T_PAJAK',
              'POT_PINJAMAN', 'POT_KASBON']))
check('tabel TER A/B/C (PP 58/2023)', [env['l10n_id_layes.pph21.ter'].search_count([('category', '=', c)])
                                        for c in 'ABC'], [44, 40, 41])

lpp = env['account.analytic.account'].search([], limit=1)
ani = env['hr.employee'].create({'name': 'Ani Uji', 'wage': 10_000_000, 'l10n_id_ptkp': 'TK/0',
                                 'l10n_id_bpjs': False, 'l10n_id_cost_center_id': lpp.id})
budi = env['hr.employee'].create({'name': 'Budi Uji', 'wage': 8_000_000, 'l10n_id_ptkp': 'K/1',
                                  'l10n_id_cost_center_id': lpp.id})


def slip_vals(run, employee, lines):
    return {'run_id': run.id, 'employee_id': employee.id,
            'line_ids': [Command.create({'component_id': comp(c).id, 'amount': a}) for c, a in lines]}


# 1. Januari 2023: Ani TK/0 tanpa BPJS; Budi K/1 dengan BPJS + tunjangan makan + kasbon
jan = Run.create({'date': date(2023, 1, 15)})
check('periode = akhir bulan', jan.date, date(2023, 1, 31))
s_ani = Slip.create(slip_vals(jan, ani, [('GAJI', 10_000_000)]))
s_budi = Slip.create(slip_vals(jan, budi, [('GAJI', 8_000_000), ('T_MAKAN', 500_000), ('POT_KASBON', 100_000)]))
jan.action_compute()
# Ani: bruto 10.000.000 -> TER A lapisan 9.650.001-10.050.000 = 2% -> 200.000
check('Ani TER A 2%', (s_ani.taxable_gross, s_ani.ter_rate, s_ani.pph21, s_ani.net),
      (10_000_000, 2.0, 200_000, 9_800_000))
# Budi: upah BPJS 8.000.000. Perusahaan: Kes 4% 320.000, JHT 3,7% 296.000, JP 2% 160.000, JKM 0,3% 24.000,
# JKK 0,24% 19.200 = 819.200. Pegawai: Kes 1% 80.000 + JHT 2% 160.000 + JP 1% 80.000 = 320.000.
# Bruto PPh 21 = 8.500.000 + Kes 320.000 + JKK 19.200 + JKM 24.000 = 8.863.200 -> TER B 1% = 88.632.
# Bersih = 8.500.000 - 88.632 - 320.000 - kasbon 100.000 = 7.991.368
check('Budi BPJS & TER B 1%',
      (s_budi.bpjs_employer, s_budi.bpjs_employee, s_budi.taxable_gross, s_budi.ter_rate, s_budi.pph21,
       s_budi.deduction, s_budi.net),
      (819_200, 320_000, 8_863_200, 1.0, 88_632, 100_000, 7_991_368))
jan.action_post()
check('jurnal gaji = sheet p2 (+BPJS)', by_account(jan.move_id), {
    '60010-00': 18_000_000,   # Dr Salary
    '60040-00': 500_000,      # Dr Food&transport
    '60070-00': 819_200,      # Dr BPJS Perusahaan
    '11200-00': -100_000,     # Cr Piutang Karyawan (kasbon)
    '22503-00': -1_139_200,   # Cr Hutang BPJS (819.200 + 320.000)
    '22000-00': -288_632,     # Cr Hutang PPh 21
    '22501-00': -17_791_368,  # Cr Accrued Gaji (gaji bersih)
})
assert all(l.analytic_distribution == {str(lpp.id): 100} for l in jan.move_id.line_ids
           if l.account_id.code.startswith('600')), 'cost center tidak ikut ke biaya gaji'
print('OK cost center di biaya gaji')
env.ref('l10n_id_layes_payroll.action_report_payslip')._render_qweb_html(
    'l10n_id_layes_payroll.action_report_payslip', (s_ani | s_budi).ids)
print('OK cetak slip gaji')
jan.action_draft()
assert not jan.move_id and jan.state == 'draft'
jan.action_post()
print('OK kembali ke draft & posting ulang')

# 2. Februari: Buat Slip menyalin Gaji dari Wage dan komponen berulang dari slip terakhir (kasbon tidak)
feb = Run.create({'date': date(2023, 2, 28)})
feb.action_generate()
check('Buat Slip Budi', {l.component_id.code: l.amount for l in feb.slip_ids.filtered(
    lambda s: s.employee_id == budi).line_ids}, {'GAJI': 8_000_000, 'T_MAKAN': 500_000})
feb.slip_ids.filtered(lambda s: s.employee_id not in ani).unlink()

# 3. Maret-Desember Ani; Desember = masa pajak terakhir (Pasal 17 setahun)
for month in range(2, 13):
    run = feb if month == 2 else Run.create({'date': date(2023, month, 1)})
    if month > 2:
        Slip.create(slip_vals(run, ani, [('GAJI', 10_000_000)]))
    run.action_post()
dec = Slip.search([('employee_id', '=', ani.id), ('date', '=', date(2023, 12, 31))])
# Setahun: bruto 120.000.000 - biaya jabatan 6.000.000 - PTKP TK/0 54.000.000 = PKP 60.000.000 x 5% = 3.000.000.
# Jan-Nov sudah dipotong 11 x 200.000 = 2.200.000 -> Desember 800.000
check('Ani Desember (Pasal 17)', (dec.final, dec.pph21), (True, 800_000))
check('Rekap PPh 21 Ani 2023', sum(Slip.search([('employee_id', '=', ani.id)]).mapped('pph21')), 3_000_000)

# 4. Koreksi fiskal & PPh Badan tahun 2022
customer = env['res.partner'].create({'name': 'PT Pelanggan Fiskal'})
inv = env['account.move'].create({
    'move_type': 'out_invoice', 'partner_id': customer.id, 'invoice_date': date(2022, 6, 30),
    'invoice_line_ids': [Command.create({
        'name': 'Penjualan', 'quantity': 1, 'price_unit': 200_000_000, 'account_id': ref('id_layes_40010_00').id,
        'tax_ids': [Command.set(ref('id_layes_tax_pph23_sale').ids)]})],
})
inv.action_post()  # Dr 13602 PPh 23 dipotong pelanggan 4.000.000 (kredit pajak)
bank = ref('id_layes_10515_00')
other = env['account.move'].create({
    'move_type': 'entry', 'date': date(2022, 9, 30), 'ref': 'Sumbangan & jasa giro',
    'journal_id': env['account.journal'].search([('type', '=', 'general'), ('company_id', '=', company.id)], limit=1).id,
    'line_ids': [
        Command.create({'account_id': ref('id_layes_69020_00').id, 'name': 'Sumbangan', 'debit': 1_000_000}),
        Command.create({'account_id': ref('id_layes_70010_00').id, 'name': 'Jasa giro', 'credit': 400_000}),
        Command.create({'account_id': ref('id_layes_70020_00').id, 'name': 'Pajak jasa giro', 'debit': 80_000}),
        Command.create({'account_id': bank.id, 'name': 'Bank', 'credit': 680_000}),
    ],
})
other.action_post()
Asset = env['l10n_id_layes.asset']
asset_account = env['account.account'].search([('code', '=', '15300-00')])
car = Asset.create({
    'name': 'Mobil Uji Fiskal', 'acquisition_date': date(2022, 3, 15), 'depreciation_start_date': date(2022, 4, 1),
    'value': 120_000_000, 'useful_life': 5, 'method': 'linear', 'fiscal_group': 'kelompok_2',
    'account_asset_id': asset_account.id, **Asset._default_accounts(asset_account),
})
car.action_confirm()
Wizard = env['l10n_id_layes.financial.report.wizard']
fiscal = Wizard.create({'report_type': 'fiskal', 'date_to': date(2022, 12, 31)})
fiscal.action_compute_fiscal_corrections()
corrections = env['l10n_id_layes.fiscal.correction'].search([('year', '=', 2022)])
# Penyusutan komersial Apr-Des 9 x 2.000.000 = 18.000.000; fiskal Kelompok 2 (8 th) mulai bulan perolehan
# Mar-Des 10 x 1.250.000 = 12.500.000 -> koreksi positif 5.500.000
check('koreksi otomatis', sorted((c.account_id.code, c.kind, round(c.amount)) for c in corrections), [
    ('64040-00', 'positif', 5_500_000), ('69020-00', 'positif', 1_000_000),
    ('70010-00', 'negatif', 400_000), ('70020-00', 'positif', 80_000)])
fiscal.action_compute_fiscal_corrections()
check('hitung ulang tidak menggandakan', env['l10n_id_layes.fiscal.correction'].search_count([('year', '=', 2022)]), 4)
lines = {l['name']: l['values'] for l in fiscal._compute_report_lines()}
# Laba komersial 200.000.000 - 18.000.000 - 1.000.000 + 400.000 - 80.000 = 181.320.000
# Neto fiskal + 6.580.000 - 400.000 = 187.500.000; omzet <= 4,8 M -> Pasal 31E: 187.500.000 x 11% = 20.625.000
check('PPh Badan & PPh 29', tuple(round(lines[n]['total']) for n in (
    'LABA SEBELUM PAJAK (KOMERSIAL)', 'PENGHASILAN NETO FISKAL', 'PPh Terutang (Pasal 17 / 31E)',
    'Kredit Pajak PPh 23', 'PPh PASAL 29 KURANG (LEBIH) BAYAR')),
    (181_320_000, 187_500_000, 20_625_000, 4_000_000, 16_625_000))
check('kolom laporan tahunan', [c[0] for c in fiscal._get_columns()], ['total', 'prior'])
env['ir.actions.report']._render_qweb_html('l10n_id_layes.action_report_financial', fiscal.ids)
fiscal.action_export_xlsx()
fiscal.action_view_screen()
print('OK PDF / Excel / layar koreksi fiskal')

final = Wizard.create({'report_type': 'pph_final', 'date_to': date(2022, 12, 31)})
lines = {l['name']: l['values'] for l in final._compute_report_lines()}
check('PPh Final 0,5% (Juni & total)', (round(lines['TOTAL OMZET']['m06']), round(lines['PPh Final 0.5%']['m06']),
                                         round(lines['PPh Final 0.5%']['total'])), (200_000_000, 1_000_000, 1_000_000))
credit = env['account.move.line'].search(eval(env.ref('l10n_id_layes.action_tax_credit').domain)
                                         + [('move_id', '=', inv.id)])
check('daftar kredit pajak', (credit.account_id.code, credit.debit), ('13602-00', 4_000_000))

env.cr.rollback()
print('SMOKE_TEST_FASE4_DONE')
