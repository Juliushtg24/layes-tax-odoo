# -*- coding: utf-8 -*-
from odoo import api, fields, models

SECTIONS = [
    ('aktiva_lancar', 'Aktiva Lancar'),
    ('aktiva_tidak_lancar', 'Aktiva Tidak Lancar'),
    ('kewajiban_lancar', 'Kewajiban Lancar'),
    ('kewajiban_tidak_lancar', 'Kewajiban Tidak Lancar'),
    ('modal', 'Modal'),
    ('pendapatan', 'Pendapatan'),
    ('hpp', 'Harga Pokok Penjualan'),
    ('biaya_operasional', 'Biaya Operasional'),
    ('lain_lain', 'Pendapatan (Biaya) Lain-Lain'),
    ('pajak', 'Pajak Penghasilan'),
]


class ReportCategory(models.Model):
    """Kategori 2 di Excel: baris Neraca / Laba Rugi tempat saldo akun dijumlahkan."""
    _name = 'l10n_id_layes.report.category'
    _description = 'Kategori Laporan Keuangan'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    code = fields.Char(string='Nomor', required=True, help='Mis. 1.2')
    name = fields.Char(string='Nama', required=True)
    section = fields.Selection(SECTIONS, string='Kelompok', required=True)
    account_ids = fields.One2many('account.account', 'l10n_id_report_category_id', string='Akun')

    @api.depends('code', 'name')
    def _compute_display_name(self):
        for cat in self:
            cat.display_name = f'{cat.code} {cat.name}'


class AccountAccount(models.Model):
    _inherit = 'account.account'

    l10n_id_report_category_id = fields.Many2one(
        'l10n_id_layes.report.category', string='Kategori Laporan', index=True,
        help='Baris Neraca / Laba Rugi tempat saldo akun ini dijumlahkan.',
    )
