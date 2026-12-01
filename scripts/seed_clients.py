# Klien demo untuk frontend konsultan: 3 company baru dengan bagan akun Layes, transaksi Jan s.d. hari ini 2026,
# dan kondisi pajak berbeda (lunas, belum disetor, terlambat, entri draft, non-PKP). Admin diberi akses ke semuanya.
# Sekali jalan per company (dilewati bila nama company sudah ada), lalu di-commit.
#   docker compose run -T --rm odoo odoo shell -d layes_fase1 --no-http < scripts/seed_clients.py
import random
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import Command

env = env(su=True)
TODAY = date.today()
YEAR = 2026

# skip: setoran masa yang sengaja tidak dilakukan -> {(kode, bulan masa)}; settle_day: tanggal setor bulan berikutnya
CLIENTS = [
    {'name': 'PT Sinar Niaga Abadi', 'vat': '0915432876012000', 'pkp': True, 'city': 'Jakarta Utara',
     'kpp': 'KPP Pratama Jakarta Penjaringan', 'kind': 'dagang', 'scale': 1.0, 'employees': 8,
     'skip': {('pph23', 10)}, 'settle_day': 10, 'drafts': 0},
    {'name': 'PT Bangun Karya Teknik', 'vat': '082736455431000', 'pkp': True, 'city': 'Bekasi',
     'kpp': 'KPP Pratama Bekasi Utara', 'kind': 'jasa', 'scale': 1.8, 'employees': 14,
     'skip': {('ppn', 10)}, 'settle_day': 10, 'drafts': 2},
    {'name': 'CV Kopi Nusantara', 'vat': '073625188431000', 'pkp': False, 'city': 'Depok',
     'kpp': 'KPP Pratama Depok Sawangan', 'kind': 'umkm', 'scale': 0.25, 'employees': 4,
     'skip': set(), 'settle_day': 1, 'drafts': 0},
]
PARTNERS = {
    'dagang': (['Toko Makmur Jaya', 'CV Berkah Elektrik', 'PT Ritel Sentosa', 'UD Sumber Rejeki', 'PT Mega Distribusi'],
               ['PT Grosir Elektronik Nusantara', 'PT Logistik Cepat', 'PT Properti Pluit']),
    'jasa': (['PT Graha Properti', 'PT Industri Baja Prima', 'Dinas PUPR (swasta mitra)', 'PT Kawasan Cikarang'],
             ['CV Mandor Sipil', 'PT Sewa Alat Berat', 'PT Gedung Kantor Bekasi']),
    'umkm': (['Kafe Senja', 'Warung Kopi Tetangga', 'PT Catering Kantor', 'Pembeli Umum'],
             ['Petani Kopi Gayo', 'Toko Kemasan', 'Pemilik Ruko Margonda']),
}


def seed(spec, index):
    rng = random.Random(index)
    company = env['res.company'].create({
        'name': spec['name'], 'country_id': env.ref('base.id').id, 'currency_id': env.ref('base.IDR').id,
        'city': spec['city'], 'l10n_id_pkp': spec['pkp'], 'l10n_id_kpp': spec['kpp']})
    try:
        with env.cr.savepoint():
            company.vat = spec['vat']
    except Exception as e:  # validasi NPWP bisa menolak nomor fiktif; lanjut tanpa NPWP
        print('NPWP dilewati:', e)
    env.ref('base.user_admin').company_ids |= company
    env['account.chart.template'].try_loading('id_layes', company, install_demo=False)
    cenv = env(context=dict(env.context, allowed_company_ids=[company.id]))
    tax = cenv['account.chart.template'].ref

    def acc(code):
        account = cenv['account.account'].search([('code', '=', code)], limit=1)
        assert account, code
        return account

    def journal(code):
        return cenv['account.journal'].search([('code', '=', code), ('company_id', '=', company.id)])

    bank = journal('MDR1')
    misc = cenv['account.journal'].search([('type', '=', 'general'), ('company_id', '=', company.id)], limit=1)
    Partner = cenv['res.partner']
    customer_names, vendor_names = PARTNERS[spec['kind']]
    customers = [Partner.create({'name': n, 'company_id': company.id, 'customer_rank': 1, 'is_company': True})
                 for n in customer_names]
    vendors = [Partner.create({'name': n, 'company_id': company.id, 'supplier_rank': 1, 'is_company': True})
               for n in vendor_names]
    scale = spec['scale']
    money = lambda lo, hi: round(rng.uniform(lo, hi) * scale, -3)

    def entry(when, ref, lines, journal_=None):
        move = cenv['account.move'].create({
            'move_type': 'entry', 'journal_id': (journal_ or misc).id, 'date': when, 'ref': ref,
            'line_ids': [Command.create({'account_id': acc(code).id, 'name': ref, 'debit': max(amount, 0),
                                         'credit': max(-amount, 0)}) for code, amount in lines if round(amount)]})
        move.action_post()

    def invoice(move_type, partner, when, lines, post=True):
        """lines: [(keterangan, kode akun, harga, [xmlid pajak])]"""
        move = cenv['account.move'].create({
            'move_type': move_type, 'partner_id': partner.id, 'invoice_date': when, 'date': when,
            'invoice_date_due': when + relativedelta(days=30),
            'invoice_line_ids': [Command.create({
                'name': name, 'account_id': acc(code).id, 'price_unit': price, 'quantity': 1,
                'tax_ids': [Command.set([tax(t).id for t in taxes])]}) for name, code, price, taxes in lines]})
        if post:
            move.action_post()
        return move

    def pay_due(when, move_type, min_age, chance):
        moves = cenv['account.move'].search([
            ('company_id', '=', company.id), ('move_type', '=', move_type), ('state', '=', 'posted'),
            ('payment_state', 'in', ('not_paid', 'partial')), ('invoice_date', '<=', when - relativedelta(days=min_age))])
        for move in moves:
            if rng.random() < chance:
                cenv['account.payment.register'].with_context(active_model='account.move', active_ids=move.ids).create(
                    {'journal_id': bank.id, 'payment_date': when})._create_payments()

    def masa_lines(domain, start, end):
        return cenv['account.move.line'].search([('company_id', '=', company.id), ('parent_state', '=', 'posted'),
                                                 ('date', '>=', start), ('date', '<=', end), *domain])

    ppn_carry = [0.0]

    def settle(month):
        """Setor PPh potong/pungut dan kompensasi + setor PPN untuk masa `month` (sheet Hutang PPN)."""
        start = date(YEAR, month, 1)
        end = start + relativedelta(months=1, days=-1)
        when = end + relativedelta(days=spec['settle_day'])
        if when > TODAY:
            return
        for code, label, account in (('pph21', 'PPh 21', '22000-00'), ('pph23', 'PPh 23', '22101-00'),
                                     ('pph4_2', 'PPh 4(2)', '22105-00')):
            amount = sum(masa_lines([('account_id', '=', acc(account).id)], start, end).mapped('credit'))
            if (code, month) not in spec['skip'] and round(amount):
                entry(when, 'Setor %s masa %02d/%d' % (label, month, YEAR),
                      [(account, amount), ('10515-00', -amount)], bank)
        if not spec['pkp'] or ('ppn', month) in spec['skip']:
            return
        lines = masa_lines([('tax_line_id.l10n_id_tax_type', 'in', ('ppn_out', 'ppn_in'))], start, end)
        output = -sum(l.balance for l in lines if l.tax_line_id.l10n_id_tax_type == 'ppn_out')
        credit = sum(l.balance for l in lines if l.tax_line_id.l10n_id_tax_type == 'ppn_in') + ppn_carry[0]
        used = min(output, credit)
        ppn_carry[0] = credit - used
        if round(output):
            entry(when + relativedelta(days=5), 'Kompensasi & setor PPN masa %02d/%d' % (month, YEAR),
                  [('22103-00', output), ('13604-00', -used), ('10515-00', -(output - used))], bank)

    ppn_out = ['id_layes_tax_ppn_out'] if spec['pkp'] else []
    ppn_in = ['id_layes_tax_ppn_in'] if spec['pkp'] else []  # non-PKP: PPN masukan tidak bisa dikreditkan
    capital = round(800_000_000 * scale, -3)
    entry(date(YEAR, 1, 2), 'Setoran modal', [('10515-00', capital), ('30010-00', -capital)], bank)
    for month in range(1, 13):
        day = lambda d: date(YEAR, month, d)
        if day(1) > TODAY:
            break
        events = []
        kind = spec['kind']
        for _i in range(rng.randint(3, 5)):
            if kind == 'jasa':
                lines = [('Jasa konstruksi termin', '45100-00', money(60_000_000, 140_000_000),
                          ppn_out + ['id_layes_tax_pph23_sale'])]
            else:
                lines = [('Penjualan barang', '40010-00', money(15_000_000, 60_000_000), ppn_out)]
            events.append((day(rng.randint(3, 26)), lambda l=lines, c=rng.choice(customers), d=None:
                           invoice('out_invoice', c, d, l)))
        purchase = ('Subkontraktor sipil', '63030-00', ['id_layes_tax_pph23']) if kind == 'jasa' else \
            ('Pembelian barang dagang', '50100-00', [])
        for _i in range(rng.randint(2, 3)):
            lines = [(purchase[0], purchase[1], money(10_000_000, 45_000_000), ppn_in + purchase[2])]
            events.append((day(rng.randint(2, 20)), lambda l=lines, d=None: invoice('in_invoice', vendors[0], d, l)))
        events.append((day(5), lambda d=None: invoice('in_invoice', vendors[-1], d, [
            ('Sewa kantor/gudang', '61050-00', money(12_000_000, 12_000_000), ['id_layes_tax_pph4_2'])])))
        if kind != 'umkm' and month % 2 == 0:
            events.append((day(14), lambda d=None: invoice('in_invoice', vendors[1], d, [
                ('Jasa angkut / sewa alat', '63030-00', money(6_000_000, 9_000_000), ppn_in + ['id_layes_tax_pph23'])])))
        gross = spec['employees'] * money(5_500_000, 6_000_000) / scale * (1 if kind != 'umkm' else 0.6)
        pph21 = round(gross * 0.03, -3)
        events.append((day(25), lambda g=gross, p=pph21, d=None: entry(
            d, 'Gaji %02d/%d' % (month, YEAR), [('60010-00', g), ('22000-00', -p), ('10515-00', -(g - p))], bank)))
        events += [(day(12), lambda d=None: pay_due(d, 'out_invoice', 30, 0.85)),
                   (day(28), lambda d=None: pay_due(d, 'in_invoice', 20, 1.0))]
        if month > 1:  # setor masa bulan lalu (dilewati bila tanggal setornya belum tiba)
            events.append((day(1), lambda d=None, m=month - 1: settle(m)))
        for when, action in sorted(events, key=lambda e: e[0]):
            if when <= TODAY:
                action(d=when)
    for _i in range(spec['drafts']):  # tagihan belum diposting: pekerjaan tertunda konsultan
        invoice('in_invoice', vendors[1], date(YEAR, 11, 27), [
            ('Tagihan belum diverifikasi', '63030-00', money(5_000_000, 8_000_000), ppn_in)], post=False)
    return company


for i, spec in enumerate(CLIENTS, 1):
    if env['res.company'].search_count([('name', '=', spec['name'])]):
        print('SKIP', spec['name'])
        continue
    company = seed(spec, i)
    env.flush_all()
    Wizard = env['l10n_id_layes.financial.report.wizard'].with_context(allowed_company_ids=[company.id])
    lines = {l['name']: l['values'] for l in
             Wizard.create({'report_type': 'neraca', 'date_to': TODAY})._compute_report_lines()}
    assert round(lines['TOTAL ASET']['total']) == round(lines['TOTAL KEWAJIBAN DAN MODAL']['total'])
    print('OK', company.name, 'id', company.id, 'total aset', round(lines['TOTAL ASET']['total']),
          'jurnal', env['account.move'].search_count([('company_id', '=', company.id)]))
    env.cr.commit()
print('SEED_CLIENTS_DONE')
