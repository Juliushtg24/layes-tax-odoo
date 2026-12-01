# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError
import re


class ResPartner(models.Model):
    _inherit = 'res.partner'

    l10n_id_npwp = fields.Char(
        string='NPWP',
        help='Nomor Pokok Wajib Pajak (15 atau 16 digit).',
    )
    l10n_id_nik = fields.Char(
        string='NIK',
        help='Nomor Induk Kependudukan (untuk wajib pajak orang pribadi).',
    )
    l10n_id_pkp = fields.Boolean(
        string='PKP',
        help='Pengusaha Kena Pajak. Centang jika rekanan terdaftar sebagai PKP.',
    )

    @api.constrains('l10n_id_npwp')
    def _check_l10n_id_npwp(self):
        for partner in self:
            if not partner.l10n_id_npwp:
                continue
            digits = re.sub(r'\D', '', partner.l10n_id_npwp)
            if len(digits) not in (15, 16):
                raise ValidationError(
                    'NPWP harus terdiri dari 15 atau 16 digit angka.'
                )

    @api.constrains('l10n_id_nik')
    def _check_l10n_id_nik(self):
        for partner in self:
            if not partner.l10n_id_nik:
                continue
            digits = re.sub(r'\D', '', partner.l10n_id_nik)
            if len(digits) != 16:
                raise ValidationError('NIK harus terdiri dari 16 digit angka.')
