# -*- coding: utf-8 -*-
from odoo import api, fields, models


class AccountTax(models.Model):
    _inherit = 'account.tax'

    l10n_id_tax_type = fields.Selection(
        selection=[
            ('ppn_out', 'PPN Keluaran'),
            ('ppn_in', 'PPN Masukan'),
            ('pph21', 'PPh 21'),
            ('pph22', 'PPh 22'),
            ('pph23', 'PPh 23'),
            ('pph26', 'PPh 26'),
            ('pph4_2', 'PPh Pasal 4 ayat (2)'),
        ],
        string='Jenis Pajak Indonesia',
        help='Klasifikasi pajak Indonesia untuk pelaporan dan e-Faktur.',
    )
    l10n_id_is_withholding = fields.Boolean(
        string='Pajak Potong/Pungut (Withholding)',
        compute='_compute_l10n_id_is_withholding',
        store=True,
    )

    @api.depends('l10n_id_tax_type')
    def _compute_l10n_id_is_withholding(self):
        withholding_types = {'pph21', 'pph22', 'pph23', 'pph26', 'pph4_2'}
        for tax in self:
            tax.l10n_id_is_withholding = tax.l10n_id_tax_type in withholding_types
