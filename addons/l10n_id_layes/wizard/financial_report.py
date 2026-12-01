# -*- coding: utf-8 -*-
import io
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import fields, models
from odoo.exceptions import UserError

try:
    import xlsxwriter
except ImportError:
    xlsxwriter = None

BULAN = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des']
AMOUNT_FIELDS = [f'm{m:02d}' for m in range(1, 13)] + ['total', 'prior']

# Tanda tampilan per kelompok: +1 = saldo normal debit, -1 = saldo normal kredit.
# Lain-lain ditampilkan sebagai pendapatan (biaya lain-lain menjadi negatif), seperti di Excel.
SIGN = {
    'aktiva_lancar': 1, 'aktiva_tidak_lancar': 1,
    'kewajiban_lancar': -1, 'kewajiban_tidak_lancar': -1, 'modal': -1,
    'pendapatan': -1, 'hpp': 1, 'biaya_operasional': 1, 'lain_lain': -1, 'pajak': 1,
}
# (kelompok, judul) lalu baris total hitungan: key -> (judul, [(kelompok/total, koefisien)])
LAYOUT = {
    'neraca': [
        ('aktiva_lancar', 'Aktiva Lancar'),
        ('aktiva_tidak_lancar', 'Aktiva Tidak Lancar'),
        ('total_aset', ('TOTAL ASET', [('aktiva_lancar', 1), ('aktiva_tidak_lancar', 1)])),
        ('kewajiban_lancar', 'Kewajiban Lancar'),
        ('kewajiban_tidak_lancar', 'Kewajiban Tidak Lancar'),
        ('modal', 'Modal'),
        ('total_pasiva', ('TOTAL KEWAJIBAN DAN MODAL',
                          [('kewajiban_lancar', 1), ('kewajiban_tidak_lancar', 1), ('modal', 1)])),
    ],
    'laba_rugi': [
        ('pendapatan', 'Pendapatan'),
        ('hpp', 'Harga Pokok Penjualan'),
        ('laba_kotor', ('LABA KOTOR', [('pendapatan', 1), ('hpp', -1)])),
        ('biaya_operasional', 'Biaya Operasional'),
        ('laba_operasi', ('LABA OPERASI', [('laba_kotor', 1), ('biaya_operasional', -1)])),
        ('lain_lain', 'Pendapatan (Biaya) Lain-Lain'),
        ('laba_sebelum_pajak', ('LABA SEBELUM PAJAK', [('laba_operasi', 1), ('lain_lain', 1)])),
        ('pajak', 'Pajak Penghasilan'),
        ('laba_bersih', ('LABA BERSIH', [('laba_sebelum_pajak', 1), ('pajak', -1)])),
    ],
}
REPORT_TYPES = [('neraca', 'Neraca'), ('laba_rugi', 'Laba Rugi'), ('modal', 'Perubahan Modal'),
                ('arus_kas', 'Arus Kas'), ('rasio', 'Rasio Keuangan'),
                ('pph_final', 'PPh Final UMKM'), ('fiskal', 'Koreksi Fiskal & PPh Badan')]
YEARLY_REPORTS = {'fiskal'}  # kolom hanya total tahun ini & tahun lalu
# Pajak tahunan. shortcut: tarif per Desember 2026 (UU HPP, PP 55/2022), konfirmasi ke konsultan pajak.
PPH_FINAL_RATE = 0.005  # PP 55/2022, dari omzet bulanan
PPH_BADAN_RATE = 0.22  # Pasal 17 ayat (1) huruf b
PPH_31E_OMZET, PPH_31E_LIMIT = 4_800_000_000, 50_000_000_000  # fasilitas Pasal 31E: diskon 50% tarif
TAX_CREDIT_ACCOUNTS = [('13601-00', 'Kredit Pajak PPh 22'), ('13602-00', 'Kredit Pajak PPh 23'),
                       ('13603-00', 'Kredit Pajak PPh 25')]
PL_GROUPS = ('income', 'expense')
# Arus kas (metode tidak langsung): kategori kas, dan kategori kewajiban lancar yang termasuk pendanaan
CASH_CATEGORIES = {'cat_1_1_kas', 'cat_1_2_bank'}
FINANCING_CATEGORIES = {'cat_3_3_hutang_bank', 'cat_3_3_hutang_deviden',
                        'cat_3_5_hutang_jangka_panjang_yg_jatuh_tempo'}
RECEIVABLE_CATEGORIES = {'cat_1_3_piutang_usaha_pihak_ketiga', 'cat_1_3_piutang_usaha_inter_co',
                         'cat_1_3_piutang_lain_lain_pihak_ketiga', 'cat_1_3_piutang_lain_lain_inter_co'}


def _div(a, b):
    return a / b if b else 0.0


def _category_keys(categories):
    """{kategori: xmlid tanpa modul}, mis. 'cat_1_1_kas'."""
    ext = categories.get_external_id()
    return {c: ext[c.id].split('.')[-1] for c in categories}


class FinancialReportWizard(models.TransientModel):
    _name = 'l10n_id_layes.financial.report.wizard'
    _description = 'Wizard Laporan Keuangan'

    report_type = fields.Selection(selection=REPORT_TYPES, string='Jenis Laporan', required=True, default='neraca')
    date_to = fields.Date(
        string='Per Tanggal', required=True,
        default=lambda self: fields.Date.context_today(self),
        help='Kolom bulanan Januari s.d. bulan ini, ditambah total tahun berjalan dan tahun lalu.',
    )
    target_move = fields.Selection(
        selection=[('posted', 'Hanya Terposting'), ('all', 'Semua Entri')],
        string='Status Entri', required=True, default='posted',
    )

    # ------------------------------------------------------------------
    # Perhitungan
    # ------------------------------------------------------------------
    def _get_columns(self):
        """[(field, label, date_from, date_to)]. shortcut: assumes a calendar fiscal year, like the Excel."""
        d = self.date_to
        cols = []
        for m in range(1, 0 if self.report_type in YEARLY_REPORTS else d.month + 1):
            start = date(d.year, m, 1)
            cols.append((f'm{m:02d}', BULAN[m - 1], start, min(d, start + relativedelta(months=1, days=-1))))
        cols.append(('total', f'Total {d.year}', date(d.year, 1, 1), d))
        cols.append(('prior', str(d.year - 1), date(d.year - 1, 1, 1), date(d.year - 1, 12, 31)))
        return cols

    def _balances(self, date_from, date_to):
        """{account: debit - credit} untuk entri dalam rentang tanggal (date_from None = sejak awal)."""
        domain = [
            ('company_id', '=', self.env.company.id),
            ('date', '<=', date_to),
            ('parent_state', '=', 'posted') if self.target_move == 'posted'
            else ('parent_state', 'in', ('draft', 'posted')),
        ]
        if date_from:
            domain.append(('date', '>=', date_from))
        groups = self.env['account.move.line']._read_group(domain, ['account_id'], ['balance:sum'])
        return {account: balance for account, balance in groups if balance}

    def _check_categories(self, accounts):
        missing = accounts.filtered(lambda a: not a.l10n_id_report_category_id)
        if missing:
            raise UserError(
                'Akun berikut punya saldo tapi belum punya Kategori Laporan, '
                'sehingga tidak bisa masuk laporan:\n%s\n\nIsi kolom Kategori Laporan di Bagan Akun.'
                % '\n'.join(missing.mapped('display_name')))

    def _compute_report_lines(self):
        """Baris: {'name', 'style' (header/category/detail/total/ratio), 'account', 'values': {field: amount}}."""
        self.ensure_one()
        if self.report_type in LAYOUT:
            return self._compute_layout(self.report_type)[0]
        return getattr(self, '_lines_' + self.report_type)()

    def _compute_layout(self, report_type):
        """Neraca / Laba Rugi -> (baris, totals). totals: per kelompok, per baris total, dan per kategori."""
        cols = self._get_columns()
        is_bs = report_type == 'neraca'
        data = {f: self._balances(None if is_bs else start, end) for f, _l, start, end in cols}
        groups = ('asset', 'liability', 'equity') if is_bs else PL_GROUPS
        accounts = self.env['account.account'].browse({a.id for d in data.values() for a in d})
        used = accounts.filtered(lambda a: a.internal_group in groups)
        self._check_categories(used)

        def vals(fn):
            return {f: fn(f) for f, *_ in cols}

        categories = self.env['l10n_id_layes.report.category'].search([])
        lines, totals = [], {}
        for key, spec in LAYOUT[report_type]:
            if isinstance(spec, tuple):  # baris total hitungan
                title, parts = spec
                totals[key] = vals(lambda f: sum(coef * totals[k][f] for k, coef in parts))
                lines.append({'name': title, 'style': 'total', 'values': totals[key]})
                continue
            sign = SIGN[key]
            lines.append({'name': spec.upper(), 'style': 'header', 'values': {}})
            section_total = vals(lambda f: 0.0)
            for cat in categories.filtered(lambda c: c.section == key):
                cat_accounts = used.filtered(lambda a: a.l10n_id_report_category_id == cat).sorted('code')
                cat_vals = totals[cat] = vals(lambda f: sign * sum(data[f].get(a, 0.0) for a in cat_accounts))
                lines.append({'name': cat.display_name, 'style': 'category', 'values': cat_vals})
                for acc in cat_accounts:
                    lines.append({'name': f'{acc.code} {acc.name}', 'style': 'detail', 'account': acc,
                                  'values': vals(lambda f: sign * data[f].get(acc, 0.0))})
                for f in section_total:
                    section_total[f] += cat_vals[f]
            if key == 'modal':
                # Odoo tidak menutup akun laba rugi: laba dihitung dari saldo akun pendapatan & biaya.
                pl_accounts = accounts.filtered(lambda a: a.internal_group in ('income', 'expense'))
                cumulative = vals(lambda f: -sum(data[f].get(a, 0.0) for a in pl_accounts))
                this_year = {}
                for f, _l, _s, end in cols:
                    ytd = self._balances(date(end.year, 1, 1), end)
                    this_year[f] = -sum(v for a, v in ytd.items() if a.internal_group in ('income', 'expense'))
                for name, values in (
                    ('Laba (Rugi) Tahun-tahun Sebelumnya', {f: cumulative[f] - this_year[f] for f in this_year}),
                    ('Laba (Rugi) Tahun Berjalan', this_year),
                ):
                    lines.append({'name': name, 'style': 'category', 'values': values})
                    for f in section_total:
                        section_total[f] += values[f]
            totals[key] = section_total
            lines.append({'name': f'Total {spec}', 'style': 'total', 'values': section_total})
        return lines, totals

    def _mutations(self):
        """Per kolom: (mutasi kategori neraca [kredit - debit], laba rugi kolom, saldo per akun sebelum kolom)."""
        cols = self._get_columns()
        result = {}
        for f, _l, start, end in cols:
            mutation = self._balances(start, end)
            self._check_categories(self.env['account.account'].browse(
                [a.id for a in mutation if a.internal_group in ('asset', 'liability', 'equity')]))
            by_cat = {}
            for account, balance in mutation.items():
                if account.internal_group not in PL_GROUPS:
                    cat = account.l10n_id_report_category_id
                    by_cat[cat] = by_cat.get(cat, 0.0) - balance
            profit = -sum(b for a, b in mutation.items() if a.internal_group in PL_GROUPS)
            result[f] = (by_cat, profit, self._balances(None, start - relativedelta(days=1)))
        return result

    def _lines_modal(self):
        """Sheet "Laporan Modal": saldo awal, mutasi tiap kategori modal, laba periode, saldo akhir."""
        data = self._mutations()
        opening = {f: -sum(b for a, b in data[f][2].items() if a.internal_group in ('equity',) + PL_GROUPS)
                   for f in data}
        rows = [(cat.display_name, {f: data[f][0].get(cat, 0.0) for f in data})
                for cat in self.env['l10n_id_layes.report.category'].search([('section', '=', 'modal')])]
        rows.append(('Laba (Rugi) Periode Berjalan', {f: data[f][1] for f in data}))
        lines = [{'name': 'Saldo Awal Periode', 'style': 'total', 'values': opening},
                 {'name': 'PENAMBAHAN (PENGURANGAN)', 'style': 'header', 'values': {}}]
        closing = dict(opening)
        for name, values in rows:
            lines.append({'name': name, 'style': 'category', 'values': values})
            for f in closing:
                closing[f] += values[f]
        lines.append({'name': 'Saldo Akhir Periode', 'style': 'total', 'values': closing})
        return lines

    def _lines_arus_kas(self):
        """Sheet "Laporan Arus Kas", metode tidak langsung: kenaikan aset non-kas mengurangi kas, kenaikan
        kewajiban/modal menambah kas. Saldo akhir = saldo kategori Kas + Bank."""
        data = self._mutations()
        categories = self.env['l10n_id_layes.report.category'].search(
            [('section', 'in', ('aktiva_lancar', 'aktiva_tidak_lancar', 'kewajiban_lancar',
                                'kewajiban_tidak_lancar', 'modal'))])
        keys = _category_keys(categories)

        def activity(cat):
            if keys[cat] in CASH_CATEGORIES:
                return 'kas'
            if keys[cat] == 'cat_2_3_akumulasi_penyusutan' or (
                    cat.section in ('aktiva_lancar', 'kewajiban_lancar') and keys[cat] not in FINANCING_CATEGORIES):
                return 'operasi'
            return 'investasi' if cat.section == 'aktiva_tidak_lancar' else 'pendanaan'

        lines, net = [], {f: 0.0 for f in data}
        for key, title in (('operasi', 'Kegiatan Operasi'), ('investasi', 'Kegiatan Investasi'),
                           ('pendanaan', 'Kegiatan Pendanaan')):
            lines.append({'name': 'ARUS KAS DARI ' + title.upper(), 'style': 'header', 'values': {}})
            rows = [('Laba (Rugi) Bersih', {f: data[f][1] for f in data})] if key == 'operasi' else []
            rows += [(cat.display_name, {f: data[f][0].get(cat, 0.0) for f in data})
                     for cat in categories if activity(cat) == key]
            subtotal = {f: sum(values[f] for _n, values in rows) for f in data}
            lines += [{'name': name, 'style': 'category', 'values': values} for name, values in rows
                      if name == 'Laba (Rugi) Bersih' or any(round(v) for v in values.values())]
            lines.append({'name': 'Kas Bersih dari ' + title, 'style': 'total', 'values': subtotal})
            for f in net:
                net[f] += subtotal[f]
        cash = categories.filtered(lambda c: activity(c) == 'kas')
        opening = {f: sum(b for a, b in data[f][2].items() if a.l10n_id_report_category_id in cash) for f in data}
        return lines + [
            {'name': 'KENAIKAN (PENURUNAN) KAS', 'style': 'total', 'values': net},
            {'name': 'Saldo Kas Awal Periode', 'style': 'category', 'values': opening},
            {'name': 'SALDO KAS AKHIR PERIODE', 'style': 'total', 'values': {f: opening[f] + net[f] for f in data}},
        ]

    def _lines_rasio(self):
        """Sheet "Ratio": total Neraca (akhir kolom) dan Laba Rugi (selama kolom)."""
        cols = self._get_columns()
        bs = self._compute_layout('neraca')[1]
        pl = self._compute_layout('laba_rugi')[1]
        keys = _category_keys(self.env['l10n_id_layes.report.category'].search([]))

        def cat_sum(names, f):
            return sum(v[f] for c, v in bs.items() if not isinstance(c, str) and keys[c] in names)

        days = {f: (end - start).days + 1 for f, _l, start, end in cols}
        cash = lambda f: cat_sum(CASH_CATEGORIES, f)
        receivable = lambda f: cat_sum(RECEIVABLE_CATEGORIES, f)
        inventory = lambda f: cat_sum({'cat_1_4_persediaan'}, f)
        current_debt = lambda f: bs['kewajiban_lancar'][f]
        debt = lambda f: bs['kewajiban_lancar'][f] + bs['kewajiban_tidak_lancar'][f]
        revenue = lambda f: pl['pendapatan'][f]
        rows = [
            ('RASIO LIKUIDITAS', None),
            ('Current Ratio (x)', lambda f: _div(bs['aktiva_lancar'][f], current_debt(f))),
            ('Cash Ratio (x)', lambda f: _div(cash(f), current_debt(f))),
            ('Quick Ratio (x)', lambda f: _div(
                cash(f) + receivable(f) + cat_sum({'cat_1_3_investasi_sementara'}, f), current_debt(f))),
            ('Modal Kerja / Total Aset (x)',
             lambda f: _div(bs['aktiva_lancar'][f] - current_debt(f), bs['total_aset'][f])),
            ('RASIO LEVERAGE', None),
            ('Debt to Equity Ratio (x)', lambda f: _div(debt(f), bs['modal'][f])),
            ('Debt to Total Assets (x)', lambda f: _div(debt(f), bs['total_aset'][f])),
            ('RASIO AKTIVITAS', None),
            ('Perputaran Total Aset (x)', lambda f: _div(revenue(f), bs['total_aset'][f])),
            ('Perputaran Piutang (x)', lambda f: _div(revenue(f), receivable(f))),
            ('Periode Penagihan Piutang (hari)', lambda f: _div(receivable(f) * days[f], revenue(f))),
            ('Perputaran Persediaan (x)', lambda f: _div(pl['hpp'][f], inventory(f))),
            ('Umur Persediaan (hari)', lambda f: _div(inventory(f) * days[f], pl['hpp'][f])),
            ('RASIO PROFITABILITAS', None),
            ('Gross Profit Margin (%)', lambda f: 100 * _div(pl['laba_kotor'][f], revenue(f))),
            ('Operating Income Ratio (%)', lambda f: 100 * _div(pl['laba_operasi'][f], revenue(f))),
            ('Operating Ratio (%)', lambda f: 100 * _div(pl['hpp'][f] + pl['biaya_operasional'][f], revenue(f))),
            ('Net Profit Margin (%)', lambda f: 100 * _div(pl['laba_bersih'][f], revenue(f))),
        ]
        return [{'name': name, 'style': 'header', 'values': {}} if fn is None else
                {'name': name, 'style': 'ratio', 'values': {f: fn(f) for f, *_ in cols}}
                for name, fn in rows]

    def _lines_pph_final(self):
        """Sheet "Hutang PPh Final": omzet (5.1 + 5.2) per bulan x 0,5%, setor paling lambat tgl 15 bulan berikutnya."""
        pl = self._compute_layout('laba_rugi')[1]
        zero = {f: 0.0 for f in pl['pendapatan']}
        keys = _category_keys(self.env['l10n_id_layes.report.category'].search([('section', '=', 'pendapatan')]))
        rows = [(cat.display_name, pl.get(cat, zero)) for cat, key in keys.items()
                if key in ('cat_5_1_penjualan_barang', 'cat_5_2_pendapatan_jasa')]
        omzet = {f: sum(values[f] for _n, values in rows) for f in zero}
        return [{'name': name, 'style': 'category', 'values': values} for name, values in rows] + [
            {'name': 'TOTAL OMZET', 'style': 'total', 'values': omzet},
            {'name': 'PPh Final %s%%' % (PPH_FINAL_RATE * 100), 'style': 'total',
             'values': {f: round(v * PPH_FINAL_RATE) for f, v in omzet.items()}},
        ]

    def _lines_fiskal(self):
        """Sheet P254 / SPT 1771 Lampiran I: laba komersial + koreksi fiskal = penghasilan neto fiskal -> PPh Badan,
        dikurangi kredit pajak PPh 22/23/25 = PPh Pasal 29."""
        cols = self._get_columns()
        pl = self._compute_layout('laba_rugi')[1]
        Correction = self.env['l10n_id_layes.fiscal.correction']
        corrections = {f: Correction.search([('company_id', '=', self.env.company.id), ('year', '=', end.year)])
                       for f, _l, _s, end in cols}
        lines = [{'name': 'LABA SEBELUM PAJAK (KOMERSIAL)', 'style': 'total', 'values': pl['laba_sebelum_pajak']}]
        net = dict(pl['laba_sebelum_pajak'])
        for kind, title, sign in (('positif', 'Koreksi Positif', 1), ('negatif', 'Koreksi Negatif', -1)):
            lines.append({'name': title.upper(), 'style': 'header', 'values': {}})
            for name in sorted({c.name for recs in corrections.values() for c in recs if c.kind == kind}):
                lines.append({'name': name, 'style': 'detail', 'values': {f: sum(
                    c.amount for c in corrections[f] if c.kind == kind and c.name == name) for f in net}})
            subtotal = {f: sum(c.amount for c in corrections[f] if c.kind == kind) for f in net}
            lines.append({'name': 'Total ' + title, 'style': 'total', 'values': subtotal})
            for f in net:
                net[f] += sign * subtotal[f]
        pkp = {f: max(v, 0.0) // 1000 * 1000 for f, v in net.items()}  # shortcut: tanpa kompensasi kerugian

        def pph(f):
            omzet = pl['pendapatan'][f]
            facility = 0.0 if omzet > PPH_31E_LIMIT else pkp[f] * min(1.0, _div(PPH_31E_OMZET, omzet))
            return round(facility * PPH_BADAN_RATE / 2 + (pkp[f] - facility) * PPH_BADAN_RATE)

        tax = {f: pph(f) for f in net}
        credit_rows, credit = [], {f: 0.0 for f in net}
        Account = self.env['account.account'].with_company(self.env.company)
        for code, name in TAX_CREDIT_ACCOUNTS:
            account = Account.search([('code', '=', code)], limit=1)
            values = {}
            for f, _l, start, end in cols:  # debit = PPh yang dipotong pihak lain / disetor sendiri selama tahun
                domain = [('company_id', '=', self.env.company.id), ('account_id', '=', account.id),
                          ('date', '>=', start), ('date', '<=', end), ('parent_state', '=', 'posted')]
                values[f] = self.env['account.move.line']._read_group(domain, [], ['debit:sum'])[0][0] or 0.0
                credit[f] += values[f]
            credit_rows.append({'name': name, 'style': 'category', 'values': values})
        return lines + [
            {'name': 'PENGHASILAN NETO FISKAL', 'style': 'total', 'values': net},
            {'name': 'Penghasilan Kena Pajak (dibulatkan ribuan)', 'style': 'category', 'values': pkp},
            {'name': 'PPh Terutang (Pasal 17 / 31E)', 'style': 'total', 'values': tax},
            *credit_rows,
            {'name': 'Total Kredit Pajak', 'style': 'total', 'values': credit},
            {'name': 'PPh PASAL 29 KURANG (LEBIH) BAYAR', 'style': 'total',
             'values': {f: tax[f] - credit[f] for f in net}},
        ]

    def action_compute_fiscal_corrections(self):
        self.ensure_one()
        self.env['l10n_id_layes.fiscal.correction']._generate(self.date_to.year, self.env.company)
        action = self.env['ir.actions.act_window']._for_xml_id('l10n_id_layes.action_fiscal_correction')
        action['domain'] = [('year', '=', self.date_to.year)]
        return action

    # ------------------------------------------------------------------
    # Aksi
    # ------------------------------------------------------------------
    def _title(self):
        return dict(REPORT_TYPES)[self.report_type]

    def action_view_screen(self):
        self.ensure_one()
        Line = self.env['l10n_id_layes.financial.report.line']
        Line.search([('wizard_id', '=', self.id)]).unlink()
        Line.create([
            {'wizard_id': self.id, 'sequence': seq, 'name': line['name'], 'style': line['style'],
             'account_id': line.get('account', self.env['account.account']).id, **line['values'],
             **({'currency_id': False} if line['style'] == 'ratio' else {})}
            for seq, line in enumerate(self._compute_report_lines(), 1)
        ])
        return {
            'type': 'ir.actions.act_window',
            'name': '%s per %s' % (self._title(), self.date_to.strftime('%d/%m/%Y')),
            'res_model': 'l10n_id_layes.financial.report.line',
            'view_mode': 'list',
            'domain': [('wizard_id', '=', self.id)],
            'context': {'l10n_id_yearly': self.report_type in YEARLY_REPORTS},
        }

    def action_print_pdf(self):
        self.ensure_one()
        return self.env.ref('l10n_id_layes.action_report_financial').report_action(self)

    def action_export_xlsx(self):
        self.ensure_one()
        cols = self._get_columns()
        buffer = io.BytesIO()
        workbook = xlsxwriter.Workbook(buffer, {'in_memory': True})
        sheet = workbook.add_worksheet(self._title())
        bold = workbook.add_format({'bold': True})
        money = workbook.add_format({'num_format': '#,##0;(#,##0)'})
        money_bold = workbook.add_format({'num_format': '#,##0;(#,##0)', 'bold': True})
        ratio = workbook.add_format({'num_format': '#,##0.00'})

        sheet.write(0, 0, self.env.company.name, bold)
        sheet.write(1, 0, self._title().upper(), bold)
        sheet.write(2, 0, 'Per %s' % self.date_to.strftime('%d/%m/%Y'), bold)
        sheet.set_column(0, 0, 50)
        sheet.set_column(1, len(cols), 16)
        for c, (_f, label, *_d) in enumerate(cols, 1):
            sheet.write(4, c, label, bold)

        indent = {'header': '', 'category': '  ', 'detail': '      ', 'total': '', 'ratio': '  '}
        for row, line in enumerate(self._compute_report_lines(), 5):
            strong = line['style'] in ('header', 'total')
            sheet.write(row, 0, indent[line['style']] + line['name'], bold if strong else None)
            for c, (f, *_r) in enumerate(cols, 1):
                if f in line['values']:
                    fmt = ratio if line['style'] == 'ratio' else money_bold if strong else money
                    sheet.write(row, c, line['values'][f], fmt)
        workbook.close()

        attachment = self.env['ir.attachment'].create({
            'name': '%s_%s.xlsx' % (self._title().lower().replace(' ', '_'), self.date_to),
            'raw': buffer.getvalue(),
            'res_model': self._name,
            'res_id': self.id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }


class FinancialReportLine(models.TransientModel):
    _name = 'l10n_id_layes.financial.report.line'
    _description = 'Baris Laporan Keuangan'
    _order = 'sequence'

    wizard_id = fields.Many2one(
        comodel_name='l10n_id_layes.financial.report.wizard',
        required=True, index=True, ondelete='cascade',
    )
    sequence = fields.Integer()
    name = fields.Char(string='Keterangan')
    style = fields.Selection(
        [('header', 'Judul'), ('category', 'Kategori'), ('detail', 'Akun'), ('total', 'Total'),
         ('ratio', 'Rasio')])
    account_id = fields.Many2one(comodel_name='account.account', string='Akun')
    currency_id = fields.Many2one(
        comodel_name='res.currency',
        default=lambda self: self.env.company.currency_id,
    )
    m01 = fields.Monetary(string='Jan')
    m02 = fields.Monetary(string='Feb')
    m03 = fields.Monetary(string='Mar')
    m04 = fields.Monetary(string='Apr')
    m05 = fields.Monetary(string='Mei')
    m06 = fields.Monetary(string='Jun')
    m07 = fields.Monetary(string='Jul')
    m08 = fields.Monetary(string='Agu')
    m09 = fields.Monetary(string='Sep')
    m10 = fields.Monetary(string='Okt')
    m11 = fields.Monetary(string='Nov')
    m12 = fields.Monetary(string='Des')
    total = fields.Monetary(string='Total Tahun Ini')
    prior = fields.Monetary(string='Tahun Lalu')

    def action_open_account_lines(self):
        """Drill-down ke jurnal item akun ini (periode kolom Total Tahun Ini)."""
        self.ensure_one()
        wizard = self.wizard_id
        domain = [('account_id', '=', self.account_id.id), ('date', '<=', wizard.date_to)]
        if wizard.report_type == 'laba_rugi':
            domain.append(('date', '>=', date(wizard.date_to.year, 1, 1)))
        if wizard.target_move == 'posted':
            domain.append(('parent_state', '=', 'posted'))
        return {
            'type': 'ir.actions.act_window',
            'name': 'Jurnal Item - %s' % self.account_id.display_name,
            'res_model': 'account.move.line',
            'view_mode': 'list,form',
            'domain': domain,
        }
