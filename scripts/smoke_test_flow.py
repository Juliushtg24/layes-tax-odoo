# Fase 1 smoke test: run in `odoo shell` after validate_chart.py. Everything is rolled back at the end.
#   docker compose run -T --rm odoo odoo shell -d <db> --no-http < scripts/smoke_test_flow.py
from collections import defaultdict
from datetime import date

from odoo import Command

env = env(su=True)
company = env.company
assert company.chart_template == 'id_layes', company.chart_template
tax = env['account.chart.template'].ref
journal = lambda code: env['account.journal'].search([('code', '=', code), ('company_id', '=', company.id)])


def by_account(move):
    out = defaultdict(float)
    for line in move.line_ids:
        out[line.account_id.code] += line.balance
    return {code: round(bal) for code, bal in out.items() if round(bal)}


def check(name, got, expected):
    assert got == expected, '%s\n  got      %s\n  expected %s' % (name, got, expected)
    print('OK', name)


Wizard = env['l10n_id_layes.financial.report.wizard']
report = lambda kind: {l['name']: l['values'] for l in
                       Wizard.create({'report_type': kind, 'date_to': date(2026, 3, 31)})._compute_report_lines()}
# DB boleh berisi data (mis. scripts/seed_demo.py): laba diperiksa sebagai selisih terhadap kondisi awal
base_profit = report('laba_rugi')['LABA BERSIH']
base_bs_profit = report('neraca')['Laba (Rugi) Tahun Berjalan']['total']

# 1. Penjualan (aturan Excel "TableTRXPenjualan"): 2 x 1.000.000, diskon 100.000, PPN 12% non-mewah,
#    PPh 23 dipotong pelanggan. DPP 1.900.000 -> PPN 209.000, PPh 38.000, tagihan 2.071.000.
customer = env['res.partner'].create({'name': 'PT Pelanggan Uji'})
inv = env['account.move'].create({
    'move_type': 'out_invoice', 'partner_id': customer.id, 'invoice_date': date(2026, 3, 10),
    'invoice_line_ids': [Command.create({
        'name': 'Jasa konsultasi', 'quantity': 2, 'price_unit': 1_000_000, 'discount': 5,
        'tax_ids': [Command.set((tax('id_layes_tax_ppn_out') | tax('id_layes_tax_pph23_sale')).ids)],
    })],
})
inv.action_post()
check('jurnal penjualan = aturan Excel', by_account(inv), {
    '11000-00': 2_071_000,   # Dr Piutang Usaha
    '40020-00': 100_000,     # Dr Diskon Penjualan
    '13602-00': 38_000,      # Dr Uang Muka Pajak PPh 23
    '40010-00': -2_000_000,  # Cr Penjualan
    '22103-00': -209_000,    # Cr Hutang PPN Keluaran
})

# 2. Pembelian biaya: 5.000.000 + PPN masukan, dipotong PPh 23.
vendor = env['res.partner'].create({'name': 'PT Pemasok Uji'})
bill = env['account.move'].create({
    'move_type': 'in_invoice', 'partner_id': vendor.id, 'invoice_date': date(2026, 3, 12),
    'invoice_line_ids': [Command.create({
        'name': 'Jasa perbaikan', 'quantity': 1, 'price_unit': 5_000_000,
        'tax_ids': [Command.set((tax('id_layes_tax_ppn_in') | tax('id_layes_tax_pph23')).ids)],
    })],
})
bill.action_post()
check('jurnal pembelian = aturan Excel', by_account(bill), {
    '69000-00': 5_000_000,   # Dr akun biaya (default General Expenses)
    '13604-00': 550_000,     # Dr PPN Masukan
    '20000-00': -5_450_000,  # Cr Hutang Usaha
    '22101-00': -100_000,    # Cr Hutang PPh 23
})

# 3. Pelunasan piutang lewat Register Payment ke Bank Mandiri + cetak voucher/kwitansi.
payment = env['account.payment.register'].with_context(active_model='account.move', active_ids=inv.ids).create({
    'journal_id': journal('MDR1').id, 'payment_date': date(2026, 3, 20),
})._create_payments()
assert inv.payment_state == 'paid', inv.payment_state
pay_move = payment.move_id
check('pelunasan langsung ke Bank Mandiri (seperti Kas Masuk Excel)', by_account(pay_move),
      {'10515-00': 2_071_000, '11000-00': -2_071_000})
Report = env['ir.actions.report']
html = Report._render_qweb_html('l10n_id_layes.action_report_cash_voucher', pay_move.ids)[0].decode()
assert 'CBRV' in html and '2,071,000' in html, 'voucher penerimaan salah'
assert 'Dua juta tujuh puluh satu ribu rupiah' in html, 'terbilang salah'
html = Report._render_qweb_html('l10n_id_layes.action_report_kwitansi', pay_move.ids)[0].decode()
assert 'KWITANSI' in html and 'PT Pelanggan Uji' in html
print('OK voucher CBRV & kwitansi dari Register Payment')

# 4. Kas Keluar (jurnal di jurnal Kas): bayar listrik 500.000.
cash_out = env['account.move'].create({
    'move_type': 'entry', 'journal_id': journal('KAS').id, 'date': date(2026, 3, 25), 'ref': 'Listrik Maret',
    'line_ids': [
        Command.create({'account_id': env['account.account'].search([('code', '=', '61010-00')]).id,
                        'name': 'Listrik', 'debit': 500_000}),
        Command.create({'account_id': journal('KAS').default_account_id.id, 'name': 'Listrik', 'credit': 500_000}),
    ],
})
cash_out.action_post()
html = Report._render_qweb_html('l10n_id_layes.action_report_cash_voucher', cash_out.ids)[0].decode()
assert 'CBPV' in html and 'Lima ratus ribu rupiah' in html
print('OK voucher CBPV kas keluar')

# 5. Laporan. Laba bersih = pendapatan (2.000.000 - 100.000) - biaya (5.000.000 + 500.000).
profit = report('laba_rugi')['LABA BERSIH']
check('laba bersih Maret & total', tuple(round(profit[f] - base_profit[f]) for f in ('m03', 'total')),
      (-3_600_000, -3_600_000))

bs = Wizard.create({'report_type': 'neraca', 'date_to': date(2026, 3, 31)})
bs_lines = {l['name']: l['values'] for l in bs._compute_report_lines()}
for col, _label, _s, _e in bs._get_columns():
    assert round(bs_lines['TOTAL ASET'][col]) == round(bs_lines['TOTAL KEWAJIBAN DAN MODAL'][col]), col
check('neraca: laba tahun berjalan',
      round(bs_lines['Laba (Rugi) Tahun Berjalan']['total'] - base_bs_profit), -3_600_000)
print('OK neraca seimbang di semua kolom')

Report._render_qweb_html('l10n_id_layes.action_report_financial', bs.ids)
bs.action_export_xlsx()
bs.action_view_screen()
print('OK PDF / Excel / layar neraca')

# 6. Rekap PPN (pivot): keluaran -209.000, masukan +550.000.
ppn_action = env.ref('l10n_id_layes.action_pivot_ppn')
groups = env['account.move.line']._read_group(
    eval(ppn_action.domain) + [('move_id', 'in', (inv | bill).ids)], ['tax_line_id'], ['balance:sum'])
check('rekap PPN', sorted(round(b) for _t, b in groups), [-209_000, 550_000])

env.cr.rollback()
print('SMOKE_TEST_DONE')
