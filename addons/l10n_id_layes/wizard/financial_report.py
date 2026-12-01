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


class FinancialReportWizard(models.TransientModel):
    _name = 'l10n_id_layes.financial.report.wizard'
    _description = 'Wizard Laporan Keuangan (Neraca / Laba Rugi)'

    report_type = fields.Selection(
        selection=[('neraca', 'Neraca'), ('laba_rugi', 'Laba Rugi')],
        string='Jenis Laporan', required=True, default='neraca',
    )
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
        for m in range(1, d.month + 1):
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

    def _compute_report_lines(self):
        """Daftar baris: {'name', 'style' (header/category/detail/total), 'account', 'values': {field: amount}}."""
        self.ensure_one()
        cols = self._get_columns()
        is_bs = self.report_type == 'neraca'
        data = {f: self._balances(None if is_bs else start, end) for f, _l, start, end in cols}
        groups = ('asset', 'liability', 'equity') if is_bs else ('income', 'expense')
        accounts = self.env['account.account'].browse({a.id for d in data.values() for a in d})
        used = accounts.filtered(lambda a: a.internal_group in groups)
        missing = used.filtered(lambda a: not a.l10n_id_report_category_id)
        if missing:
            raise UserError(
                'Akun berikut punya saldo tapi belum punya Kategori Laporan, '
                'sehingga tidak bisa masuk laporan:\n%s\n\nIsi kolom Kategori Laporan di Bagan Akun.'
                % '\n'.join(missing.mapped('display_name')))

        def vals(fn):
            return {f: fn(f) for f, *_ in cols}

        categories = self.env['l10n_id_layes.report.category'].search([])
        lines, totals = [], {}
        for key, spec in LAYOUT[self.report_type]:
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
                cat_vals = vals(lambda f: sign * sum(data[f].get(a, 0.0) for a in cat_accounts))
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
        return lines

    # ------------------------------------------------------------------
    # Aksi
    # ------------------------------------------------------------------
    def _title(self):
        return 'Neraca' if self.report_type == 'neraca' else 'Laba Rugi'

    def action_view_screen(self):
        self.ensure_one()
        Line = self.env['l10n_id_layes.financial.report.line']
        Line.search([('wizard_id', '=', self.id)]).unlink()
        Line.create([
            {'wizard_id': self.id, 'sequence': seq, 'name': line['name'], 'style': line['style'],
             'account_id': line.get('account', self.env['account.account']).id, **line['values']}
            for seq, line in enumerate(self._compute_report_lines(), 1)
        ])
        return {
            'type': 'ir.actions.act_window',
            'name': '%s per %s' % (self._title(), self.date_to.strftime('%d/%m/%Y')),
            'res_model': 'l10n_id_layes.financial.report.line',
            'view_mode': 'list',
            'domain': [('wizard_id', '=', self.id)],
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

        sheet.write(0, 0, self.env.company.name, bold)
        sheet.write(1, 0, self._title().upper(), bold)
        sheet.write(2, 0, 'Per %s' % self.date_to.strftime('%d/%m/%Y'), bold)
        sheet.set_column(0, 0, 50)
        sheet.set_column(1, len(cols), 16)
        for c, (_f, label, *_d) in enumerate(cols, 1):
            sheet.write(4, c, label, bold)

        indent = {'header': '', 'category': '  ', 'detail': '      ', 'total': ''}
        for row, line in enumerate(self._compute_report_lines(), 5):
            strong = line['style'] in ('header', 'total')
            sheet.write(row, 0, indent[line['style']] + line['name'], bold if strong else None)
            for c, (f, *_r) in enumerate(cols, 1):
                if f in line['values']:
                    sheet.write(row, c, line['values'][f], money_bold if strong else money)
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
        [('header', 'Judul'), ('category', 'Kategori'), ('detail', 'Akun'), ('total', 'Total')])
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
