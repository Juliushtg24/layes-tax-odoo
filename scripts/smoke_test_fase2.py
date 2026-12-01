# Fase 2 smoke test (persediaan & assembly). Needs sale_management + purchase installed and validate_chart.py run.
#   docker compose run -T --rm odoo odoo shell -d <db> --no-http < scripts/smoke_test_fase2.py
# Everything is rolled back at the end.
from collections import defaultdict
from datetime import date

from odoo import Command

env = env(su=True)
company = env.company
acc = lambda code: env['account.account'].search([('code', '=', code)])
goods = env.ref('product.product_category_goods')
WH1 = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)


def by_account(moves):
    out = defaultdict(float)
    for line in moves.line_ids:
        out[line.account_id.code] += line.balance
    return {code: round(bal) for code, bal in out.items() if round(bal)}


def check(name, got, expected):
    assert got == expected, '%s\n  got      %s\n  expected %s' % (name, got, expected)
    print('OK', name)


def product(name, cost=0.0):
    return env['product.product'].create({'name': name, 'is_storable': True, 'categ_id': goods.id,
                                          'standard_price': cost})


def validate(picking):
    for move in picking.move_ids:
        move.quantity = move.product_uom_qty
    picking.move_ids.picked = True
    res = picking.button_validate()
    assert res is True or not isinstance(res, dict), res
    assert picking.state == 'done', picking.state


def set_qty(prod, qty, location=None):
    quant = env['stock.quant'].with_context(inventory_mode=True).create({
        'product_id': prod.id, 'location_id': (location or WH1.lot_stock_id).id, 'inventory_quantity': qty})
    quant.action_apply_inventory()


journal_lines = lambda prod: env['account.move.line'].search([('product_id', '=', prod.id), ('parent_state', '=', 'posted')])

vendor = env['res.partner'].create({'name': 'PT Pemasok Barang'})
customer = env['res.partner'].create({'name': 'PT Pelanggan Barang'})
plan = env['account.analytic.plan'].create({'name': 'Cost Center (test)'})
lpp = env['account.analytic.account'].create({'name': 'LPP Cikarang', 'plan_id': plan.id})
baju = product('Baju TEST')

# 0. Saldo awal persediaan (SA_Persediaan Excel): Receipt dari lokasi "Saldo Awal Persediaan", 20 x 45.000
topi = product('Topi TEST', 45_000)
opening_loc = env['stock.location'].search([('name', '=', 'Saldo Awal Persediaan'), ('company_id', '=', company.id)])
opening = env['stock.picking'].create({
    'picking_type_id': WH1.in_type_id.id, 'location_id': opening_loc.id, 'location_dest_id': WH1.lot_stock_id.id,
    'move_ids': [Command.create({'product_id': topi.id, 'product_uom_qty': 20,
                                 'location_id': opening_loc.id, 'location_dest_id': WH1.lot_stock_id.id})]})
opening.action_confirm()
validate(opening)
check('saldo awal persediaan -> Dr Inventory / Cr ekuitas', by_account(journal_lines(topi).move_id),
      {'12500-00': 900_000, '35100-00': -900_000})

# 1. Pembelian (Excel: Dr Inventory, Dr PPN; Cr Hutang): 500 x 60.000 + PPN 11%
po = env['purchase.order'].create({'partner_id': vendor.id, 'order_line': [
    Command.create({'product_id': baju.id, 'product_qty': 500, 'price_unit': 60_000})]})
po.button_confirm()
validate(po.picking_ids)
po.action_create_invoice()
bill = po.invoice_ids
bill.invoice_date = date(2026, 5, 2)
bill.action_post()
check('pembelian barang = aturan Excel', by_account(bill), {
    '12500-00': 30_000_000, '13604-00': 3_300_000, '20000-00': -33_300_000})
assert round(baju.standard_price) == 60_000, baju.standard_price

# 2. Penjualan dengan cost center (Excel: Dr Piutang, Dr HPP; Cr Penjualan, PPN, Inventory): 100 x 100.000
so = env['sale.order'].create({'partner_id': customer.id, 'order_line': [
    Command.create({'product_id': baju.id, 'product_uom_qty': 100, 'price_unit': 100_000,
                    'analytic_distribution': {str(lpp.id): 100}})]})
so.action_confirm()
validate(so.picking_ids)
inv = so._create_invoices()
inv.invoice_date = date(2026, 5, 5)
inv.action_post()
check('penjualan barang + HPP = aturan Excel', by_account(inv), {
    '11000-00': 11_100_000, '40010-00': -10_000_000, '22103-00': -1_100_000,
    '50100-00': 6_000_000, '12500-00': -6_000_000})
cogs = inv.line_ids.filtered(lambda l: l.account_id.code == '50100-00')
check('HPP membawa cost center', cogs.analytic_distribution, {str(lpp.id): 100})

# 3. Adjustment / stock opname: hitung fisik 395 (hilang 5) -> Dr Inventory Adjustment
before = journal_lines(baju)
set_qty(baju, 395)
check('adjustment = aturan Excel', by_account(journal_lines(baju).move_id - before.move_id),
      {'50200-00': 300_000, '12500-00': -300_000})

# 4. Sample / Extra: scrap 2 ke lokasi Sample -> Dr Sample
sample_loc = env['stock.location'].search([('name', '=', 'Sample'), ('company_id', '=', company.id)])
before = journal_lines(baju)
# Odoo 20: scrap = stock.move with is_scrap (Inventory > Scrap), destination = lokasi Sample
scrap = env['stock.move'].create({'product_id': baju.id, 'product_uom_qty': 2, 'quantity': 2, 'is_scrap': True,
                                  'location_id': WH1.lot_stock_id.id, 'location_dest_id': sample_loc.id})
scrap.action_scrap()  # tombol "Confirm" di form Scrap
assert scrap.state == 'done', scrap.state
check('sample = aturan Excel', by_account(journal_lines(baju).move_id - before.move_id),
      {'62020-00': 120_000, '12500-00': -120_000})

# 5. Transfer AG antar cost center (gudang): tidak ada jurnal, stok pindah
WH2 = env['stock.warehouse'].create({'name': 'KRW Karawang (test)', 'code': 'KRWT'})
before = journal_lines(baju)
transfer = env['stock.picking'].create({
    'picking_type_id': WH1.int_type_id.id, 'location_id': WH1.lot_stock_id.id,
    'location_dest_id': WH2.lot_stock_id.id,
    'move_ids': [Command.create({'product_id': baju.id, 'product_uom_qty': 50,
                                 'location_id': WH1.lot_stock_id.id, 'location_dest_id': WH2.lot_stock_id.id})]})
transfer.action_confirm()
validate(transfer)
assert journal_lines(baju) == before, 'transfer antar gudang tidak boleh membuat jurnal'
check('stok per gudang setelah transfer',
      (baju.with_context(warehouse_id=WH1.id).qty_available, baju.with_context(warehouse_id=WH2.id).qty_available),
      (343.0, 50.0))

# 6. Assembly: BoM 1 Motherboard (800.000) + 1 Processor (600.000), overhead 100.000/unit, produksi 2
mb, cpu, pc = product('Motherboard TEST', 800_000), product('Processor TEST', 600_000), product('Desktop TEST')
set_qty(mb, 10)
set_qty(cpu, 10)
env['mrp.bom'].create({'product_tmpl_id': pc.product_tmpl_id.id, 'product_qty': 1, 'bom_line_ids': [
    Command.create({'product_id': mb.id, 'product_qty': 1}),
    Command.create({'product_id': cpu.id, 'product_qty': 1})]})
before = env['account.move.line'].search([])
mo = env['mrp.production'].create({'product_id': pc.id, 'product_qty': 2, 'extra_cost': 100_000})
mo.action_confirm()  # Odoo 20 reserves/fills quantities on confirm
mo.button_mark_done()
assert mo.state == 'done', mo.state
check('assembly = aturan Excel (net per akun)',
      by_account((env['account.move.line'].search([]) - before).move_id),
      {'12500-00': 200_000, '50500-00': -200_000})
check('harga pokok barang rakitan', round(pc.standard_price), 1_500_000)

# 7. Saldo akun Inventory di buku besar = nilai persediaan
test_products = topi | baju | mb | cpu | pc
gl = sum(env['account.move.line'].search([('account_id', '=', acc('12500-00').id), ('parent_state', '=', 'posted'),
                                          ('product_id', 'in', test_products.ids)]).mapped('balance'))
stock_value = sum(p.total_value for p in test_products)
check('saldo 12500-00 = nilai persediaan', round(gl), round(stock_value))

bs = env['l10n_id_layes.financial.report.wizard'].create({'report_type': 'neraca', 'date_to': date.today()})
lines = {l['name']: l['values'] for l in bs._compute_report_lines()}
assert round(lines['TOTAL ASET']['total']) == round(lines['TOTAL KEWAJIBAN DAN MODAL']['total'])
print('OK neraca seimbang')

env.cr.rollback()
print('SMOKE_TEST_FASE2_DONE')
