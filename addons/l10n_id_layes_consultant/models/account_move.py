# -*- coding: utf-8 -*-
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class AccountMove(models.Model):
    _inherit = 'account.move'

    l10n_id_layes_nsfp = fields.Char(
        string='Nomor Faktur Pajak Coretax', size=17, copy=False, index='btree_not_null',
        help='Nomor faktur pajak keluaran (17 angka) setelah faktur diunggah dan disetujui di Coretax.')

    @api.constrains('l10n_id_layes_nsfp')
    def _check_l10n_id_layes_nsfp(self):
        for move in self:
            if move.l10n_id_layes_nsfp and not re.fullmatch(r'\d{17}', move.l10n_id_layes_nsfp):
                raise ValidationError('Nomor faktur pajak Coretax harus 17 angka.')


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    l10n_id_layes_bupot_number = fields.Char(
        string='Nomor Bukti Potong Coretax', size=30, copy=False,
        help='Nomor bukti potong dari Coretax untuk baris pajak PPh ini (BPPU).')
