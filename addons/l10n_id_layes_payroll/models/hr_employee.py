# -*- coding: utf-8 -*-
from odoo import api, fields, models

from .payroll import PTKP_STATUS


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    l10n_id_ptkp = fields.Selection(
        PTKP_STATUS, string='Status PTKP', default='TK/0', groups='hr.group_hr_user',
        help='Status pada awal tahun pajak; menentukan kategori TER. Pegawai wanita kawin umumnya TK/0.')
    l10n_id_bpjs = fields.Boolean(string='Peserta BPJS', default=True, groups='hr.group_hr_user')
    l10n_id_cost_center_id = fields.Many2one('account.analytic.account', string='Cost Center',
                                             groups='hr.group_hr_user', help='Analitik biaya gaji di jurnal gaji.')

    @api.onchange('marital', 'children')
    def _onchange_l10n_id_ptkp(self):
        self.l10n_id_ptkp = '%s/%s' % ('K' if self.marital == 'married' else 'TK', min(self.children or 0, 3))


class ResCompany(models.Model):
    _inherit = 'res.company'

    l10n_id_jkk_rate = fields.Float(string='Tarif JKK (%)', digits=(5, 2), default=0.24,
                                    help='0,24% - 1,74% sesuai tingkat risiko lingkungan kerja.')
    l10n_id_jp_wage_cap = fields.Monetary(string='Batas Upah Jaminan Pensiun', default=10_547_400,
                                          currency_field='currency_id',
                                          help='Ditetapkan BPJS Ketenagakerjaan setiap Maret (2025: Rp10.547.400).')


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    l10n_id_jkk_rate = fields.Float(related='company_id.l10n_id_jkk_rate', readonly=False)
    l10n_id_jp_wage_cap = fields.Monetary(related='company_id.l10n_id_jp_wage_cap', readonly=False)
