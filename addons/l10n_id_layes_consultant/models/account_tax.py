# -*- coding: utf-8 -*-
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

TAX_OBJECT_CODE = re.compile(r'^\d{2}-\d{3}-\d{2}$')


class AccountTax(models.Model):
    _inherit = 'account.tax'

    l10n_id_tax_object_code = fields.Char(
        string='Kode Objek Pajak (Coretax)', size=9,
        help='KOP bukti potong Coretax, mis. 24-104-xx untuk PPh 23 jasa. Ambil dari dropdown objek pajak Coretax.')

    @api.constrains('l10n_id_tax_object_code')
    def _check_l10n_id_tax_object_code(self):
        for tax in self:
            if tax.l10n_id_tax_object_code and not TAX_OBJECT_CODE.match(tax.l10n_id_tax_object_code):
                raise ValidationError('Kode objek pajak harus berformat NN-NNN-NN, mis. 24-104-14.')
