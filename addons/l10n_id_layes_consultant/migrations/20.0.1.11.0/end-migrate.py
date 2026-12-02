# -*- coding: utf-8 -*-
"""end- (bukan post-): modul payroll tidak menjadi dependensi, jadi baru termuat setelah modul ini.
Layanan klien yang sudah ada (docs/prd-klien.md): default Many2many tidak diisi Odoo untuk baris lama.
Semua klien mendapat layanan bawaan; klien yang punya batch gaji (WM Company) juga mendapat Payroll."""
from odoo import SUPERUSER_ID, api

from odoo.addons.l10n_id_layes_consultant.models.client_profile import DEFAULT_SERVICES


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Service = env['l10n_id_layes.service']
    default = Service.search([('code', 'in', DEFAULT_SERVICES)])
    payroll = Service.search([('code', '=', 'payroll')])
    Run = env['l10n_id_layes.payslip.run'] if 'l10n_id_layes.payslip.run' in env else None
    for company in env['res.company'].with_context(active_test=False).search([]):
        services = company.l10n_id_layes_service_ids or default
        if Run is not None and Run.search_count([('company_id', '=', company.id)], limit=1):
            services |= payroll
        company.l10n_id_layes_service_ids = services
