# -*- coding: utf-8 -*-
"""Profil klien (docs/prd-klien.md §6): bentuk usaha, layanan yang diambil, penanggung jawab, kontak PIC."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

LEGAL_FORMS = [('pt', 'PT'), ('cv', 'CV'), ('firma', 'Firma'), ('ud', 'UD'), ('koperasi', 'Koperasi'),
               ('yayasan', 'Yayasan'), ('perorangan', 'Perorangan'), ('lainnya', 'Lainnya')]
BUSINESS_TYPES = [('dagang', 'Dagang'), ('jasa', 'Jasa'), ('manufaktur', 'Manufaktur'),
                  ('konstruksi', 'Konstruksi'), ('lainnya', 'Lainnya')]
# Layanan bawaan klien yang dibuat di luar wizard (backend Odoo, test): semua kecuali payroll (K6).
DEFAULT_SERVICES = ('bookkeeping', 'tax', 'annual')


class ClientService(models.Model):
    """Layanan Layes yang diambil klien. Daftar tetap (data XML); kode dipakai frontend untuk menu & dashboard."""
    _name = 'l10n_id_layes.service'
    _description = 'Layanan Klien'
    _order = 'sequence, id'

    code = fields.Char(required=True)
    name = fields.Char(string='Layanan', required=True)
    sequence = fields.Integer(default=10)
    # payroll: komponen gaji masih global (akun WM Company), jadi tidak ditawarkan untuk klien baru (K6)
    selectable = fields.Boolean(string='Bisa Dipilih di Aplikasi', default=True)

    _code_uniq = models.Constraint('unique(code)', 'Kode layanan sudah ada.')


class ResCompany(models.Model):
    _inherit = 'res.company'

    def _default_services(self):
        return self.env['l10n_id_layes.service'].sudo().search([('code', 'in', DEFAULT_SERVICES)])

    l10n_id_pkp_date = fields.Date(string='Tanggal Pengukuhan PKP')
    l10n_id_layes_legal_form = fields.Selection(LEGAL_FORMS, string='Bentuk Usaha')
    l10n_id_layes_business_type = fields.Selection(BUSINESS_TYPES, string='Bidang Usaha')
    # AR = Account Representative di KPP klien
    l10n_id_layes_kpp_phone = fields.Char(string='Help Desk KPP')
    l10n_id_layes_ar_name = fields.Char(string='Nama AR')
    l10n_id_layes_ar_phone = fields.Char(string='Nomor AR')
    l10n_id_layes_ar_email = fields.Char(string='Email AR')
    l10n_id_layes_director_name = fields.Char(string='Nama Direktur', groups='account.group_account_user')
    l10n_id_layes_director_nik = fields.Char(string='NIK Direktur', groups='account.group_account_user')
    l10n_id_layes_books_mode = fields.Selection(
        [('app', 'Dijurnal di aplikasi'), ('import', 'Impor data klien')], string='Cara Pembukuan', required=True,
        default='app')
    l10n_id_layes_klu = fields.Char(string='KLU', size=5, help='Kode Klasifikasi Lapangan Usaha (5 angka).')
    l10n_id_layes_service_ids = fields.Many2many(
        'l10n_id_layes.service', 'l10n_id_layes_company_service_rel', 'company_id', 'service_id',
        string='Layanan Layes', default=_default_services)
    l10n_id_layes_manager_id = fields.Many2one('res.users', string='Penanggung Jawab',
                                               domain=[('share', '=', False)])

    @api.constrains('l10n_id_layes_klu')
    def _check_klu(self):
        for company in self:
            klu = company.l10n_id_layes_klu
            if klu and not (klu.isdigit() and len(klu) == 5):
                raise ValidationError('KLU harus 5 angka.')

    def _l10n_id_layes_services(self):
        return self.l10n_id_layes_service_ids.mapped('code')


class ResPartner(models.Model):
    _inherit = 'res.partner'

    l10n_id_layes_pic_primary = fields.Boolean(
        string='PIC Utama Klien',
        help='Kontak utama klien Layes: tujuan draf pengingat WhatsApp/email.')
    l10n_id_layes_vault_access = fields.Boolean(
        string='Boleh Membuka Akun & Login', groups='account.group_account_manager',
        help='Direktur / PIC terpercaya: lewat login portal bisa melihat akun dan password perusahaannya sendiri.')
