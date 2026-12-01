# Data contoh: master dari Excel (cost center, vendor, customer, barang, BoM) + transaksi Jan–Nov 2026.
# Setiap transaksi dijalankan dengan jam "dibekukan" (freezegun) ke tanggalnya, sehingga stok, jurnal,
# penyusutan, dan pembayaran bertanggal historis. Sekali jalan, lalu di-commit; dilewati jika sudah ada.
#   docker compose run -T --rm odoo odoo shell -d layes_fase1 --no-http < scripts/seed_demo.py
import random
from datetime import date, datetime, time, timedelta

from dateutil.relativedelta import relativedelta
from freezegun import freeze_time

from odoo import Command

env = env(su=True)
company = env.company
rng = random.Random(2026)  # angka acak tetap: hasil seeding selalu sama


def acc(code):
    account = env['account.account'].search([('code', '=', code)], limit=1)
    assert account, code
    return account


def journal(code):
    return env['account.journal'].search([('code', '=', code), ('company_id', '=', company.id)])


def entry(jcode, ref, lines):
    """lines: [(kode akun, jumlah (+debit/-kredit), {field tambahan})]"""
    move = env['account.move'].create({
        'move_type': 'entry', 'journal_id': journal(jcode).id, 'date': date.today(), 'ref': ref,
        'line_ids': [Command.create({'account_id': acc(code).id, 'name': ref, 'debit': max(amount, 0),
                                     'credit': max(-amount, 0), **(extra[0] if extra else {})})
                     for code, amount, *extra in lines if round(amount, 2)]})
    move.action_post()
    return move


def validate(picking):
    for move in picking.move_ids:
        move.quantity = move.product_uom_qty
    picking.move_ids.picked = True
    picking.button_validate()
    assert picking.state == 'done', picking.state


def balance(code):
    return sum(env['account.move.line'].search([('account_id', '=', acc(code).id),
                                                ('parent_state', '=', 'posted')]).mapped('balance'))


def seed():
    # ------------------------------------------------------------------ master (sheet Lokasi/Vendor/Customer/Product)
    plan = env['account.analytic.plan'].search([], limit=1)  # rencana bawaan = kolom pivot B1
    plan.name = 'Cost Center'
    cc_lpp = env['account.analytic.account'].create({'name': 'LPP Cikarang', 'code': 'G01JKT', 'plan_id': plan.id})
    cc_krw = env['account.analytic.account'].create({'name': 'KRW Karawang', 'code': 'G02JKT', 'plan_id': plan.id})
    wh_lpp = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
    wh_krw = env['stock.warehouse'].create({'name': 'KRW Karawang', 'code': 'KRW'})
    cost_center = {wh_lpp: cc_lpp, wh_krw: cc_krw}
    dist = lambda cc: {str(cc.id): 100}

    Partner = env['res.partner']
    vendors = {name: Partner.create({'name': name, 'ref': 'VJKT%d' % (1001 + i), 'city': 'Jakarta',
                                     'supplier_rank': 1, 'is_company': True})
               for i, name in enumerate(['PT SONY Indonesia', 'PT Toshiba', 'PT Samsung', 'PT Carefour', 'PT Polygon',
                                         'PT Hardware', 'PT NIKE', 'PT Adidas', 'PT Metrodata',
                                         'PT General Indonesia', 'PT Gramedua'])}
    customers = [Partner.create({'name': name, 'ref': 'CJKT%d' % (10001 + i), 'city': 'Jakarta',
                                 'customer_rank': 1, 'is_company': True})
                 for i, name in enumerate(['Andara', 'Mitra Bersama', 'Sejahtera', 'Maju Mapan', 'Selaras',
                                           'Sinar Harapan', 'Dunia Baru'])]
    goods, services = env.ref('product.product_category_goods'), env.ref('product.product_category_services')
    P = {}
    for code, name, cost, price in [
        ('F0001', 'Baju', 60_000, 110_000), ('F0002', 'Sepatu', 75_000, 160_000), ('F0003', 'Topi', 45_000, 85_000),
        ('E10001', 'Mouse', 50_000, 95_000), ('R1001', 'Motherboard', 800_000, 0),
        ('R1002', 'Procesor Intel', 600_000, 0), ('R1003', 'Power Suply', 250_000, 0), ('R1004', 'HDD', 400_000, 0),
        ('R1005', 'Casing', 200_000, 0), ('R1006', 'Memory', 150_000, 0),
        ('A1001', 'Desktop Komputer', 0, 3_900_000), ('A10002', 'Komputer Game', 0, 4_500_000),
        ('S10001', 'Jasa Perbaikan', 0, 2_500_000),
    ]:
        service = code.startswith('S')
        P[name] = env['product.product'].create({
            'name': name, 'default_code': code, 'type': 'service' if service else 'consu', 'is_storable': not service,
            'categ_id': (services if service else goods).id, 'standard_price': cost, 'list_price': price})
    raw = ['Motherboard', 'Procesor Intel', 'Power Suply', 'HDD', 'Casing', 'Memory']
    for product, memory in (('Desktop Komputer', 2), ('Komputer Game', 4)):  # sheet BillOfMaterial
        env['mrp.bom'].create({'product_tmpl_id': P[product].product_tmpl_id.id, 'product_qty': 1, 'bom_line_ids': [
            Command.create({'product_id': P[r].id, 'product_qty': memory if r == 'Memory' else 1}) for r in raw]})
    fashion = ['Baju', 'Sepatu', 'Topi', 'Mouse']

    # ------------------------------------------------------------------ jenis transaksi
    def capital():
        entry('MDR1', 'Setoran Modal Bp XXXXX', [('10515-00', 1_000_000_000), ('30010-00', -1_000_000_000)])

    def opening():
        entry('MISC', 'Saldo Awal Piutang', [('11000-00', 12_500_000, {'partner_id': customers[1].id}),
                                              ('35000-00', -12_500_000)])
        entry('MISC', 'Saldo Awal Hutang', [('35000-00', 8_000_000),
                                             ('20000-00', -8_000_000, {'partner_id': vendors['PT NIKE'].id})])
        loc = env['stock.location'].search([('name', '=', 'Saldo Awal Persediaan'), ('company_id', '=', company.id)])
        picking = env['stock.picking'].create({
            'picking_type_id': wh_lpp.in_type_id.id, 'location_id': loc.id, 'location_dest_id': wh_lpp.lot_stock_id.id,
            'origin': 'SA_Persediaan', 'move_ids': [Command.create({
                'product_id': P[n].id, 'product_uom_qty': q, 'location_id': loc.id,
                'location_dest_id': wh_lpp.lot_stock_id.id}) for n, q in (('Baju', 300), ('Sepatu', 200),
                                                                        ('Topi', 300), ('Mouse', 100))]})
        picking.action_confirm()
        validate(picking)

    def settle_opening():
        for partner, ptype, pay_type, account in ((customers[1], 'customer', 'inbound', '11000-00'),
                                                  (vendors['PT NIKE'], 'supplier', 'outbound', '20000-00')):
            amount = abs(balance_partner(partner, account))
            payment = env['account.payment'].create({
                'payment_type': pay_type, 'partner_type': ptype, 'partner_id': partner.id, 'amount': amount,
                'journal_id': journal('MDR1').id, 'date': date.today(), 'memo': 'Pelunasan saldo awal'})
            payment.action_post()
            env['account.move.line'].search([('partner_id', '=', partner.id), ('account_id', '=', acc(account).id),
                                              ('reconciled', '=', False), ('parent_state', '=', 'posted')]).reconcile()

    def balance_partner(partner, code):
        return sum(env['account.move.line'].search([('partner_id', '=', partner.id), ('account_id', '=', acc(code).id),
                                                    ('parent_state', '=', 'posted')]).mapped('balance'))

    def purchase(vendor, lines, wh=wh_lpp):
        po = env['purchase.order'].create({'partner_id': vendors[vendor].id, 'picking_type_id': wh.in_type_id.id,
                                           'order_line': [Command.create({'product_id': P[n].id, 'product_qty': q,
                                                                          'price_unit': price})
                                                          for n, q, price in lines]})
        po.button_confirm()
        validate(po.picking_ids)
        po.action_create_invoice()
        po.invoice_ids.write({'invoice_date': date.today(), 'ref': 'INV-%s' % po.name})
        po.invoice_ids.action_post()

    def bill(vendor, lines, ref):
        """Tagihan tanpa PO: lines [(keterangan, kode akun, harga, pajak xmlid, cost center)]"""
        tax = env['account.chart.template'].ref
        move = env['account.move'].create({
            'move_type': 'in_invoice', 'partner_id': vendors[vendor].id, 'invoice_date': date.today(), 'ref': ref,
            'invoice_line_ids': [Command.create({
                'name': name, 'account_id': acc(code).id, 'price_unit': price,
                'tax_ids': [Command.set([tax(t).id for t in taxes])],
                **({'analytic_distribution': dist(cc)} if cc else {})}) for name, code, price, taxes, cc in lines]})
        move.action_post()
        return move

    def buy_assets():
        bills = [bill('PT General Indonesia', [('Mobil Box', '15300-00', 150_000_000, ['id_layes_tax_ppn_in'], cc_lpp)],
                      'GI-0105'),
                 bill('PT Hardware', [('PC Kantor', '15400-00', 6_000_000, ['id_layes_tax_ppn_in'], None),
                                      ('AC Ruang Kantor', '15400-00', 5_000_000, ['id_layes_tax_ppn_in'], None)],
                      'HW-0106')]
        Asset = env['l10n_id_layes.asset']
        for move in bills:  # tombol "Buat Aset" (FA Register: 5 tahun garis lurus)
            assets = Asset.browse(move.action_l10n_id_create_assets()['domain'][0][2])
            for asset in assets:
                asset.write({'useful_life': 5, 'fiscal_group': 'kelompok_2' if 'Mobil' in asset.name else 'kelompok_1'})
            assets.action_confirm()

    def sale(customer, lines, wh):
        cc = cost_center[wh]
        order_lines = []
        for name, qty, discount in lines:
            available = P[name].with_context(warehouse_id=wh.id).qty_available
            qty = min(qty, int(available))
            if qty > 0:
                order_lines.append(Command.create({'product_id': P[name].id, 'product_uom_qty': qty,
                                                   'discount': discount, 'analytic_distribution': dist(cc)}))
        if not order_lines:
            return
        so = env['sale.order'].create({'partner_id': customer.id, 'warehouse_id': wh.id, 'order_line': order_lines})
        so.action_confirm()
        validate(so.picking_ids)
        invoice = so._create_invoices()
        invoice.invoice_date = date.today()
        invoice.action_post()

    def service_sale(customer):  # Penjualan Jasa, PPh 23 dipotong pelanggan
        tax = env['account.chart.template'].ref
        move = env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': customer.id, 'invoice_date': date.today(),
            'invoice_line_ids': [Command.create({
                'product_id': P['Jasa Perbaikan'].id, 'quantity': rng.randint(1, 3), 'analytic_distribution': dist(cc_lpp),
                'tax_ids': [Command.set((tax('id_layes_tax_ppn_out') | tax('id_layes_tax_pph23_sale')).ids)]})]})
        move.action_post()

    def pay(move_type, min_age, chance):
        """Register Payment untuk faktur yang berumur >= min_age hari (sebagian pelanggan telat bayar)."""
        moves = env['account.move'].search([('move_type', '=', move_type), ('state', '=', 'posted'),
                                            ('payment_state', 'in', ('not_paid', 'partial')),
                                            ('invoice_date', '<=', date.today() - timedelta(days=min_age))],
                                           order='invoice_date, id')
        for move in moves:
            if rng.random() < chance:
                small = move.amount_residual < 5_000_000 and rng.random() < 0.3
                env['account.payment.register'].with_context(active_model='account.move', active_ids=move.ids).create(
                    {'journal_id': journal('KAS' if small else 'MDR1').id})._create_payments()

    def transfer(lines):  # Transfer AG: LPP Cikarang -> KRW Karawang
        moves = [(P[n], min(q, int(P[n].with_context(warehouse_id=wh_lpp.id).qty_available))) for n, q in lines]
        picking = env['stock.picking'].create({
            'picking_type_id': wh_lpp.int_type_id.id, 'location_id': wh_lpp.lot_stock_id.id,
            'location_dest_id': wh_krw.lot_stock_id.id,
            'move_ids': [Command.create({'product_id': p.id, 'product_uom_qty': q, 'location_id': wh_lpp.lot_stock_id.id,
                                         'location_dest_id': wh_krw.lot_stock_id.id}) for p, q in moves if q > 0]})
        picking.action_confirm()
        validate(picking)

    def assembly(product, qty, extra_cost):
        mo = env['mrp.production'].create({'product_id': P[product].id, 'product_qty': qty, 'extra_cost': extra_cost})
        mo.action_confirm()
        mo.button_mark_done()
        assert mo.state == 'done', mo.state

    def sample(product, qty):
        loc = env['stock.location'].search([('name', '=', 'Sample'), ('company_id', '=', company.id)])
        move = env['stock.move'].create({'product_id': P[product].id, 'product_uom_qty': qty, 'quantity': qty,
                                         'is_scrap': True, 'location_id': wh_lpp.lot_stock_id.id,
                                         'location_dest_id': loc.id})
        move.action_scrap()

    def stock_opname(product, missing):
        quant = env['stock.quant'].with_context(inventory_mode=True).create({
            'product_id': P[product].id, 'location_id': wh_lpp.lot_stock_id.id,
            'inventory_quantity': P[product].with_context(warehouse_id=wh_lpp.id).qty_available - missing})
        quant.action_apply_inventory()

    def monthly_expenses():
        month = date.today().strftime('%m/%Y')
        entry('MDR1', 'Gaji %s' % month, [
            ('60010-00', 18_000_000, {'analytic_distribution': dist(cc_lpp)}),
            ('60010-00', 12_000_000, {'analytic_distribution': dist(cc_krw)}),
            ('22000-00', -900_000), ('10515-00', -29_100_000)])
        electricity = rng.randint(30, 45) * 100_000
        entry('MDR1', 'Sewa & utilitas %s' % month, [
            ('61050-00', 8_000_000, {'analytic_distribution': dist(cc_lpp)}),
            ('61010-00', electricity, {'analytic_distribution': dist(cc_lpp)}),
            ('61020-00', 1_200_000, {'analytic_distribution': dist(cc_krw)}),
            ('69040-00', 50_000), ('10515-00', -(9_250_000 + electricity))])
        entry('KAS', 'Bensin & parkir %s' % month, [('63010-00', 1_800_000, {'analytic_distribution': dist(cc_lpp)}),
                                                     ('10100-00', -1_800_000)])
        entry('KAS', 'Keperluan kantor %s' % month, [('61000-00', 750_000, {'analytic_distribution': dist(cc_krw)}),
                                                      ('10100-00', -750_000)])
        entry('MDR1', 'Jasa giro %s' % month, [('10515-00', 160_000), ('70020-00', 40_000), ('70010-00', -200_000)])

    def top_up_cash():
        entry('KAS', 'Pengisian kas kecil', [('10100-00', 5_000_000), ('10515-00', -5_000_000)])

    def pay_withholding():  # setor PPh 21 & PPh 23 bulan lalu
        for code, name in (('22000-00', 'PPh 21'), ('22101-00', 'PPh 23')):
            amount = -balance(code)
            if round(amount):
                entry('MDR1', 'Setor %s' % name, [(code, amount), ('10515-00', -amount)])

    ppn_carry = [0.0]

    def settle_ppn():  # sheet Hutang PPN: kompensasi masukan, sisanya disetor / lebih bayar dibawa
        end = date.today().replace(day=1) - timedelta(days=1)
        lines = env['account.move.line'].search([('tax_line_id.l10n_id_tax_type', 'in', ('ppn_out', 'ppn_in')),
                                                 ('date', '>=', end.replace(day=1)), ('date', '<=', end),
                                                 ('parent_state', '=', 'posted')])
        output = -sum(l.balance for l in lines if l.tax_line_id.l10n_id_tax_type == 'ppn_out')
        credit = sum(l.balance for l in lines if l.tax_line_id.l10n_id_tax_type == 'ppn_in') + ppn_carry[0]
        used = min(output, credit)
        ppn_carry[0] = credit - used
        if round(output):
            entry('MDR1' if output > used else 'MISC', 'Kompensasi & setor PPN %s' % end.strftime('%m/%Y'),
                  [('22103-00', output), ('13604-00', -used), ('10515-00', -(output - used))])

    # ------------------------------------------------------------------ jadwal Jan–Nov 2026
    # Saldo awal (SA_Piutang/SA_Hutang/SA_Persediaan) per 31-12-2025 agar menjadi saldo awal laporan 2026
    events = [(date(2025, 12, 31), opening), (date(2026, 1, 2), capital), (date(2026, 1, 5), buy_assets), (date(2026, 2, 10), settle_opening),
              (date(2026, 2, 3), lambda: purchase('PT Metrodata', [(r, 120 if r == 'Memory' else 30, P[r].standard_price)
                                                                   for r in raw])),
              (date(2026, 3, 20), lambda: assembly('Desktop Komputer', 10, 100_000)),
              (date(2026, 4, 18), lambda: sample('Sepatu', 3)),
              (date(2026, 6, 10), lambda: assembly('Komputer Game', 5, 150_000)),
              (date(2026, 7, 14), lambda: assembly('Desktop Komputer', 10, 100_000)),
              (date(2026, 9, 14), lambda: assembly('Komputer Game', 5, 150_000)),
              (date(2026, 6, 28), lambda: stock_opname('Topi', 5))]
    for month in range(1, 12):
        day = lambda d: date(2026, month, d)
        events += [(day(2), top_up_cash), (day(25), monthly_expenses), (day(10), lambda: pay('in_invoice', 25, 1.0)),
                   (day(12), lambda: pay('out_invoice', 30, 0.8)), (day(28), lambda: pay('out_invoice', 45, 0.9)),
                   (day(1) + relativedelta(months=1, days=-1),
                    lambda: env['l10n_id_layes.asset']._cron_post_depreciation())]
        if month > 1:
            events += [(day(5), pay_withholding), (day(15), settle_ppn)]
        # pembelian barang dagang & Transfer AG ke Karawang tiap bulan
        events += [(day(3), lambda: purchase('PT NIKE', [('Sepatu', 300, 75_000)])),
                   (day(4), lambda: purchase('PT Adidas', [('Baju', 400, 60_000), ('Topi', 300, 45_000)])),
                   (day(4), lambda: purchase('PT Samsung', [('Mouse', 120, 50_000)])),
                   (day(5), lambda: transfer([('Baju', 70), ('Sepatu', 60), ('Topi', 60), ('Mouse', 15)]))]
        if month in (2, 5, 8, 11):
            events.append((day(8), lambda: bill('PT Hardware', [('Servis AC & komputer', '63030-00', 4_000_000,
                                                                   ['id_layes_tax_ppn_in', 'id_layes_tax_pph23'],
                                                                   cc_lpp)], 'HW-SRV')))
        if month in (3, 6, 9, 11):
            events.append((day(22), lambda c=rng.choice(customers): service_sale(c)))
        for wh, count, qty in ((wh_lpp, 6, (30, 100)), (wh_krw, 3, (15, 40))):
            for _i in range(count):
                items = rng.sample(fashion, rng.randint(1, 3))
                if month >= 4 and wh == wh_lpp and rng.random() < 0.5:
                    items.append('Desktop Komputer')
                if month >= 7 and wh == wh_lpp and rng.random() < 0.4:
                    items.append('Komputer Game')
                lines = [(n, rng.randint(*qty) if n in fashion else rng.randint(1, 2),
                          5 if rng.random() < 0.3 else 0) for n in items]
                events.append((day(rng.randint(6, 26)),
                               lambda c=rng.choice(customers), l=lines, w=wh: sale(c, l, w)))

    for when, action in sorted(events, key=lambda e: e[0]):  # sorted() stabil: urutan dalam satu hari tetap
        with freeze_time(datetime.combine(when, time(9, 0))):
            action()
    return wh_lpp, wh_krw


if env['res.partner'].search_count([('ref', '=', 'CJKT10001')]):
    print('SEED_SKIP: data contoh sudah ada')
else:
    seed()
    env.flush_all()
    # Pemeriksaan: neraca seimbang, semua laporan jalan, saldo Inventory = nilai persediaan
    Wizard = env['l10n_id_layes.financial.report.wizard']
    for kind in ('neraca', 'laba_rugi', 'modal', 'arus_kas', 'rasio'):
        lines = {l['name']: l['values'] for l in
                 Wizard.create({'report_type': kind, 'date_to': date(2026, 11, 30)})._compute_report_lines()}
        if kind == 'neraca':
            assert round(lines['TOTAL ASET']['total']) == round(lines['TOTAL KEWAJIBAN DAN MODAL']['total'])
            print('NERACA total aset', round(lines['TOTAL ASET']['total']))
        if kind == 'laba_rugi':
            print('LABA BERSIH Jan-Nov', round(lines['LABA BERSIH']['total']))
    stock_value = sum(env['product.product'].search([('is_storable', '=', True)]).mapped('total_value'))
    print('INVENTORY GL', round(balance('12500-00')), 'NILAI STOK', round(stock_value))
    assert round(balance('12500-00')) == round(stock_value)
    for model in ('res.partner', 'product.product', 'sale.order', 'purchase.order', 'account.move', 'account.payment',
                  'stock.picking', 'mrp.production', 'l10n_id_layes.asset'):
        print('COUNT', model, env[model].search_count([]))
    env.cr.commit()
    print('SEED_DONE')
