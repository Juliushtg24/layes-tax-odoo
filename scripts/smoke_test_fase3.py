# Fase 3 smoke test (aset tetap, Laporan Modal, Arus Kas, Rasio, LR per Cost Center). Everything is rolled back.
#   docker compose run -T --rm odoo odoo shell -d <db> --no-http < scripts/smoke_test_fase3.py
# Transaksi di tahun 2024 (sebelum data contoh seed_demo.py) supaya angka laporan tidak tergantung data lain.
from collections import defaultdict
from datetime import date

from odoo import Command
from odoo.tests import Form

env = env(su=True)
company = env.company
today = date.today()
acc = lambda code: env['account.account'].search([('code', '=', code)])
journal = lambda code: env['account.journal'].search([('code', '=', code), ('company_id', '=', company.id)])
Asset = env['l10n_id_layes.asset']


def by_account(moves):
    out = defaultdict(float)
    for line in moves.line_ids:
        out[line.account_id.code] += line.balance
    return {code: round(bal, 2) for code, bal in out.items() if round(bal, 2)}


def check(name, got, expected):
    assert got == expected, '%s\n  got      %s\n  expected %s' % (name, got, expected)
    print('OK', name)


def entry(day, lines, jrnl='MISC'):
    move = env['account.move'].create({'move_type': 'entry', 'journal_id': journal(jrnl).id, 'date': day,
                                       'line_ids': [Command.create({'account_id': acc(code).id, 'name': code,
                                                                    'debit': max(a, 0), 'credit': max(-a, 0)})
                                                    for code, a in lines]})
    move.action_post()
    return move


# Transaksi 2024: setoran modal, beli kendaraan + inventaris (lunas), penjualan jasa (separuh dibayar), akrual listrik
entry(date(2024, 1, 2), [('10515-00', 500_000_000), ('30010-00', -500_000_000)], 'MDR1')
vendor = env['res.partner'].create({'name': 'PT Dealer Uji'})
bill = env['account.move'].create({
    'move_type': 'in_invoice', 'partner_id': vendor.id, 'invoice_date': date(2024, 1, 5),
    'invoice_line_ids': [Command.create({'name': n, 'account_id': acc(c).id, 'price_unit': p, 'tax_ids': False})
                         for n, c, p in (('Mobil Box', '15300-00', 150_000_000), ('PC & AC', '15400-00', 11_000_000))]})
bill.action_post()
env['account.payment.register'].with_context(active_model='account.move', active_ids=bill.ids).create(
    {'journal_id': journal('MDR1').id, 'payment_date': date(2024, 1, 10)})._create_payments()
customer = env['res.partner'].create({'name': 'PT Klien Uji'})
inv = env['account.move'].create({
    'move_type': 'out_invoice', 'partner_id': customer.id, 'invoice_date': date(2024, 3, 10),
    'invoice_line_ids': [Command.create({'name': 'Jasa', 'price_unit': 20_000_000, 'tax_ids': False})]})
inv.action_post()
env['account.payment.register'].with_context(active_model='account.move', active_ids=inv.ids).create(
    {'journal_id': journal('MDR1').id, 'payment_date': date(2024, 4, 1), 'amount': 10_000_000})._create_payments()
entry(date(2024, 6, 30), [('61010-00', 1_000_000), ('22502-00', -1_000_000)])

# 0. Tombol "Buat Aset" di tagihan: satu aset Draft per baris akun aset tetap, sekali saja
assert bill.l10n_id_can_create_asset
from_bill = Asset.browse(bill.action_l10n_id_create_assets()['domain'][0][2])
check('buat aset dari tagihan', sorted((a.name, a.value, a.account_depreciation_id.code, a.account_expense_id.code,
                                        a.depreciation_start_date, a.state, a.invoice_id == bill) for a in from_bill),
      [('Mobil Box', 150_000_000, '16300-00', '64040-00', date(2024, 2, 1), 'draft', True),
       ('PC & AC', 11_000_000, '16400-00', '64050-00', date(2024, 2, 1), 'draft', True)])
bill.invalidate_recordset(['l10n_id_can_create_asset'])
assert not bill.l10n_id_can_create_asset, 'tombol Buat Aset harus hilang setelah dipakai'
from_bill.unlink()

# 1. Aset dari form (FA Register baris 1): akun akumulasi & biaya terisi otomatis, mulai susut bulan berikutnya
plan = env['account.analytic.plan'].search([], limit=1)
lpp = env['account.analytic.account'].create({'name': 'LPP Cikarang (test)', 'plan_id': plan.id})
form = Form(Asset)
form.name = '1 Unit Mobil Box'
form.acquisition_date = date(2024, 1, 5)
form.value = 150_000_000
form.fiscal_group = 'kelompok_2'
check('kelompok harta mengisi masa manfaat', form.useful_life, 8)
form.useful_life = 5
form.account_asset_id = acc('15300-00')
form.analytic_distribution = {str(lpp.id): 100}
mobil = form.save()
check('default akun & tanggal mulai dari form',
      (mobil.account_depreciation_id.code, mobil.account_expense_id.code, mobil.depreciation_start_date),
      ('16300-00', '64040-00', date(2024, 2, 1)))
mobil.action_confirm()
check('jadwal garis lurus: 60 bulan x 2.500.000', (len(mobil.line_ids), set(mobil.line_ids.mapped('amount'))),
      (60, {2_500_000}))
posted = mobil.line_ids.filtered('move_id')
assert all(l.date <= today for l in posted) and all(l.date > today for l in mobil.line_ids - posted)
check('akumulasi = penyusutan terposting s.d. hari ini', mobil.accumulated, 2_500_000 * len(posted))
first = posted[0].move_id
check('jurnal penyusutan = FA Jurnal Excel', (first.date, by_account(first)),
      (date(2024, 2, 29), {'64040-00': 2_500_000, '16300-00': -2_500_000}))
check('penyusutan membawa cost center', first.line_ids.filtered(lambda l: l.debit).analytic_distribution,
      {str(lpp.id): 100})
asset_vals = {'acquisition_date': date(2024, 1, 6), 'depreciation_start_date': date(2024, 2, 1), 'useful_life': 5,
              'account_asset_id': acc('15400-00').id, 'account_depreciation_id': acc('16400-00').id,
              'account_expense_id': acc('64050-00').id}
pc = Asset.create({**asset_vals, 'name': '1 Unit PC', 'value': 6_000_000})
pc.action_confirm()

# 2. Saldo Menurun: 2 x 25% dari nilai buku awal tahun, sisa di bulan terakhir
sched = Asset.new({**asset_vals, 'name': 'X', 'value': 6_000_000, 'useful_life': 4, 'method': 'degressive',
                   'depreciation_start_date': date(2025, 1, 1)})._schedule()
per_year = defaultdict(float)
for d, a in sched:
    per_year[d.year] += a
check('saldo menurun per tahun', dict(per_year), {2025: 3_000_000, 2026: 1_500_000, 2027: 750_000, 2028: 750_000})
check('saldo menurun bulan terakhir', sched[-1], (date(2028, 12, 31), 406_250))

# 3. Migrasi dari Excel: akumulasi awal 11 bulan (2024) -> jadwal mulai Januari 2025
ac = Asset.create({**asset_vals, 'name': '1 Unit AC (migrasi)', 'value': 5_000_000,
                   'opening_accumulated': 11 * 83_333.33})
ac.action_confirm()
check('migrasi: baris pertama & sisa', (ac.line_ids[0].date, len(ac.line_ids), round(sum(ac.line_ids.mapped('amount')), 2)),
      (date(2025, 1, 31), 49, round(5_000_000 - 11 * 83_333.33, 2)))

# 4. Pelepasan hari ini: Dr Akumulasi, Dr Rugi Pelepasan (nilai buku), Cr Aset; sisa jadwal dibatalkan
ac.disposal_date = today
ac.action_dispose()
accumulated = round(ac.opening_accumulated + sum(ac.line_ids.mapped('amount')), 2)
check('jurnal pelepasan', by_account(ac.disposal_move_id),
      {'16400-00': accumulated, '75025-00': round(5_000_000 - accumulated, 2), '15400-00': -5_000_000})
check('aset dilepas', (ac.state, ac.book_value, all(ac.line_ids.mapped('move_id'))), ('disposed', 0, True))
before = env['account.move'].search_count([])
Asset._cron_post_depreciation()
check('cron tidak memposting ulang', env['account.move'].search_count([]), before)

# 5. Laporan per 31-12-2024
Wizard = env['l10n_id_layes.financial.report.wizard']
report = lambda kind: {l['name']: l['values'] for l in
                       Wizard.create({'report_type': kind, 'date_to': date(2024, 12, 31)})._compute_report_lines()}
bs, pl = report('neraca'), report('laba_rugi')
depreciation_2024 = 11 * (2_500_000 + 100_000)  # Excel FA Register kolom "Penyusutan Periode ini"
check('LR 2024: laba = jasa - listrik - penyusutan', round(pl['LABA BERSIH']['total'], 2),
      20_000_000 - 1_000_000 - depreciation_2024)
for f in bs['TOTAL ASET']:
    assert round(bs['TOTAL ASET'][f], 2) == round(bs['TOTAL KEWAJIBAN DAN MODAL'][f], 2), f

modal = report('modal')
check('modal: saldo akhir tiap kolom = total modal neraca',
      {f: round(v, 2) for f, v in modal['Saldo Akhir Periode'].items() if f != 'prior'},
      {f: round(v, 2) for f, v in bs['Total Modal'].items() if f != 'prior'})
check('modal: setoran 2024', round(modal['4.1 Modal Saham']['total']), 500_000_000)

cash = report('arus_kas')
check('arus kas 2024 operasi/investasi/pendanaan',
      tuple(round(cash['Kas Bersih dari ' + k]['total']) for k in
            ('Kegiatan Operasi', 'Kegiatan Investasi', 'Kegiatan Pendanaan')),
      (10_000_000, -161_000_000, 500_000_000))
cash_bs = {f: round(bs['1.1 Kas'][f] + bs['1.2 Bank'][f], 2) for f in bs['1.2 Bank']}
check('arus kas: saldo akhir tiap kolom = kas + bank di neraca',
      {f: round(v, 2) for f, v in cash['SALDO KAS AKHIR PERIODE'].items()}, cash_bs)

ratio = report('rasio')
check('rasio 2024', tuple(round(ratio[n]['total'], 2) for n in (
    'Current Ratio (x)', 'Perputaran Piutang (x)', 'Periode Penagihan Piutang (hari)', 'Net Profit Margin (%)')),
      (359.0, 2.0, 183.0,  # 2024 = 366 hari
       round(100 * (20_000_000 - 1_000_000 - depreciation_2024) / 20_000_000, 2)))

for kind in ('modal', 'arus_kas', 'rasio'):
    w = Wizard.create({'report_type': kind, 'date_to': date(2024, 12, 31)})
    env['ir.actions.report']._render_qweb_html('l10n_id_layes.action_report_financial', w.ids)
    w.action_export_xlsx()
    w.action_view_screen()
print('OK PDF / Excel / layar Modal, Arus Kas, Rasio')

# 6. LR per Cost Center (B1): biaya penyusutan Mobil Box 2024 di LPP Cikarang
action = env.ref('l10n_id_layes.action_pivot_pl_cost_center')
groups = env['account.analytic.line']._read_group(
    eval(action.domain) + [('date', '<=', date(2024, 12, 31))], ['account_id', 'general_account_id'], ['amount:sum'])
check('LR per cost center', [(a.name, g.code, round(s)) for a, g, s in groups],
      [('LPP Cikarang (test)', '64040-00', -27_500_000)])

# 7. Dashboard B4/B5/B7/B11 dengan domain & pengelompokan default aksinya
topi = env['product.product'].create({'name': 'Topi TEST', 'is_storable': True, 'standard_price': 45_000,
                                      'categ_id': env.ref('product.product_category_goods').id})
wh = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
opening_loc = env['stock.location'].search([('name', '=', 'Saldo Awal Persediaan'), ('company_id', '=', company.id)])
picking = env['stock.picking'].create({
    'picking_type_id': wh.in_type_id.id, 'location_id': opening_loc.id, 'location_dest_id': wh.lot_stock_id.id,
    'move_ids': [Command.create({'product_id': topi.id, 'product_uom_qty': 10, 'quantity': 10, 'picked': True,
                                 'location_id': opening_loc.id, 'location_dest_id': wh.lot_stock_id.id})]})
picking.action_confirm()
picking.button_validate()


def dashboard(xmlid, groupby, aggregates, extra=()):
    action = env.ref('l10n_id_layes.' + xmlid)
    return [tuple(getattr(v, 'display_name', v) if i < len(groupby) else round(v) for i, v in enumerate(row))
            for row in env[action.res_model]._read_group(eval(action.domain) + list(extra), groupby, aggregates)]


check('B4 nilai persediaan per gudang',
      dashboard('action_dashboard_stock_value', ['warehouse_id', 'product_id'], ['quantity:sum', 'value:sum'],
                [('product_id', '=', topi.id)]), [(wh.display_name, 'Topi TEST', 10, 450_000)])
check('B2 mutasi stok', dashboard('action_dashboard_stock_moves', ['product_id'], ['product_qty:sum'],
                                  [('product_id', '=', topi.id)]), [('Topi TEST', 10)])
check('B5 pembelian per vendor', dashboard('action_dashboard_purchase', ['partner_id'], ['balance:sum'],
                                           [('move_id', '=', bill.id)]), [('PT Dealer Uji', 161_000_000)])
check('B7 penjualan per customer', dashboard('action_dashboard_sales', ['partner_id'], ['price_subtotal:sum'],
                                             [('move_id', '=', inv.id)]), [('PT Klien Uji', 20_000_000)])
check('B11 kas & bank 2024', dashboard('action_dashboard_cash_bank', ['account_id'], ['debit:sum', 'credit:sum'],
                                       [('date', '<=', date(2024, 12, 31))]),
      [(acc('10515-00').display_name, 510_000_000, 161_000_000)])

env.cr.rollback()
print('SMOKE_TEST_FASE3_DONE')
