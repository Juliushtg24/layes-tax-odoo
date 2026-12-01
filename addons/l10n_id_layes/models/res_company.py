# -*- coding: utf-8 -*-
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    l10n_id_pkp = fields.Boolean(
        string='Perusahaan PKP',
        default=True,
        help='Centang jika perusahaan berstatus Pengusaha Kena Pajak (PKP) '
             'dan wajib memungut PPN / menerbitkan e-Faktur.',
    )
    l10n_id_pkp_number = fields.Char(
        string='Nomor Pengukuhan PKP',
        help='Nomor Surat Pengukuhan Pengusaha Kena Pajak.',
    )
    l10n_id_kpp = fields.Char(
        string='KPP',
        help='Kantor Pelayanan Pajak tempat perusahaan terdaftar.',
    )


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    l10n_id_pkp = fields.Boolean(
        related='company_id.l10n_id_pkp',
        readonly=False,
        string='Perusahaan PKP',
    )
    l10n_id_pkp_number = fields.Char(
        related='company_id.l10n_id_pkp_number',
        readonly=False,
        string='Nomor Pengukuhan PKP',
    )
    l10n_id_kpp = fields.Char(
        related='company_id.l10n_id_kpp',
        readonly=False,
        string='KPP',
    )
