# -*- coding: utf-8 -*-
# Koreksi fiskal seperti kolom "Fiscal" Trial Balance & sheet P254 Excel: laba komersial -> penghasilan neto fiskal.
from datetime import date

from odoo import api, fields, models

from .asset import FISCAL_LIFE

# Akun yang seluruh saldonya dikeluarkan dari laba fiskal (koreksi otomatis).
# shortcut: daftar umum UU PPh, konfirmasi ke konsultan pajak; tambahkan koreksi lain secara manual.
NON_FISCAL_ACCOUNTS = {
    '70010-00',  # bunga deposito/jasa giro: sudah kena PPh final Pasal 4(2) -> koreksi negatif
    '70020-00',  # PPh final atas jasa giro (Pasal 9(1)h) -> koreksi positif
    '69020-00',  # sumbangan (Pasal 9(1)g)
    '75040-00',  # sanksi pajak (Pasal 9(1)k)
}


class FiscalCorrection(models.Model):
    _name = 'l10n_id_layes.fiscal.correction'
    _description = 'Koreksi Fiskal'
    _order = 'year desc, kind, account_id, id'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    year = fields.Integer(string='Tahun Pajak', required=True,
                          default=lambda self: fields.Date.context_today(self).year)
    account_id = fields.Many2one('account.account', string='Akun', required=True,
                                 domain="[('internal_group', 'in', ('income', 'expense'))]")
    kind = fields.Selection([('positif', 'Positif (menambah laba fiskal)'),
                             ('negatif', 'Negatif (mengurangi laba fiskal)')],
                            string='Jenis', required=True, default='positif')
    amount = fields.Monetary(string='Jumlah', required=True)
    name = fields.Char(string='Keterangan', required=True)
    asset_id = fields.Many2one('l10n_id_layes.asset', string='Aset', readonly=True)
    auto = fields.Boolean(string='Otomatis', readonly=True,
                          help='Dibuat ulang setiap kali "Hitung Koreksi Otomatis" dijalankan.')

    @api.model
    def _generate(self, year, company):
        """Ganti koreksi otomatis tahun ini: selisih penyusutan komersial vs fiskal per aset, dan akun non-fiskal."""
        self.search([('company_id', '=', company.id), ('year', '=', year), ('auto', '=', True)]).unlink()
        start, end = date(year, 1, 1), date(year, 12, 31)
        vals = []

        def add(account, diff, name, asset=False):  # diff > 0: biaya komersial lebih besar -> koreksi positif
            if not company.currency_id.is_zero(diff):
                vals.append({'company_id': company.id, 'year': year, 'account_id': account.id, 'name': name,
                             'kind': 'positif' if diff > 0 else 'negatif', 'amount': abs(diff),
                             'asset_id': asset and asset.id, 'auto': True})

        assets = self.env['l10n_id_layes.asset'].search(
            [('company_id', '=', company.id), ('fiscal_group', '!=', False), ('state', '!=', 'draft')])
        for asset in assets:
            last = asset.disposal_date if asset.state == 'disposed' else end
            # Pasal 11: mulai bulan perolehan, tanpa nilai residu, masa manfaat kelompok harta, bangunan garis lurus
            fiscal = asset.new({
                'company_id': asset.company_id.id, 'value': asset.value, 'salvage_value': 0.0,
                'depreciation_start_date': asset.acquisition_date, 'useful_life': FISCAL_LIFE[asset.fiscal_group],
                'method': 'linear' if asset.fiscal_group.startswith('bangunan') else asset.method,
            })._schedule()
            posted = asset.line_ids.filtered(lambda l: l.move_id.state == 'posted')
            commercial_year = sum(posted.filtered(lambda l: start <= l.date <= end).mapped('amount'))
            fiscal_year = sum(a for d, a in fiscal if start <= d <= last)
            add(asset.account_expense_id, commercial_year - fiscal_year,
                'Selisih penyusutan %s (fiskal %s)' % (asset.name, FISCAL_LIFE[asset.fiscal_group]), asset)
            if asset.state == 'disposed' and start <= asset.disposal_date <= end:
                # rugi pelepasan komersial - rugi fiskal = akumulasi fiskal - akumulasi komersial
                add(asset.account_disposal_id,
                    sum(a for d, a in fiscal if d <= last) - asset.opening_accumulated - sum(posted.mapped('amount')),
                    'Selisih nilai buku pelepasan %s' % asset.name, asset)

        accounts = self.env['account.account'].with_company(company).search([('code', 'in', list(NON_FISCAL_ACCOUNTS))])
        for account, balance in self.env['account.move.line']._read_group(
                [('company_id', '=', company.id), ('account_id', 'in', accounts.ids), ('parent_state', '=', 'posted'),
                 ('date', '>=', start), ('date', '<=', end)], ['account_id'], ['balance:sum']):
            add(account, balance, '%s bukan objek / bukan pengurang PPh Badan' % account.name)
        return self.create(vals)
