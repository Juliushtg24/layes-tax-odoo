# -*- coding: utf-8 -*-
"""Akun & login klien (Coretax, DJP Online, email, ...) dan dokumen perusahaan (akta, NIB, ...).

Password disimpan terenkripsi (Fernet) dengan kunci dari environment LAYES_VAULT_KEY, jadi salinan database saja tidak
cukup untuk membacanya. Kunci hilang = password tidak bisa dibuka lagi; cadangkan terpisah dari database.
"""
import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken

from odoo import fields, models
from odoo.exceptions import UserError

LOGIN_KINDS = [('coretax', 'Coretax'), ('djp', 'DJP Online'), ('email', 'Email perusahaan'), ('other', 'Lainnya')]
DOCUMENT_KINDS = [('akta', 'Akta pendirian'), ('akta_ubah', 'Akta perubahan'), ('sk', 'SK Kemenkumham'), ('nib', 'NIB'),
                  ('npwp', 'NPWP'), ('sppkp', 'SPPKP'), ('ktp', 'KTP direktur'), ('other', 'Lainnya')]


def vault_ready():
    return bool(os.environ.get('LAYES_VAULT_KEY'))


def _fernet():
    key = os.environ.get('LAYES_VAULT_KEY')
    if not key:
        raise UserError('Password belum bisa disimpan: LAYES_VAULT_KEY belum diisi di server.')
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))


class ClientLogin(models.Model):
    """Tanpa ACL untuk siapa pun: hanya dibaca/ditulis lewat controllers/api_vault.py, yang memeriksa akses dan mencatat
    setiap pembukaan password."""
    _name = 'l10n_id_layes.client.login'
    _description = 'Akun & Login Klien'
    _order = 'sequence, id'

    company_id = fields.Many2one('res.company', string='Klien', required=True, index=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    kind = fields.Selection(LOGIN_KINDS, string='Jenis', required=True)
    name = fields.Char(string='Nama Akun', required=True)
    login = fields.Char(string='Login ID')
    url = fields.Char(string='Alamat')
    note = fields.Char(string='Catatan')
    secret = fields.Char(string='Password Terenkripsi')

    def _set_password(self, password):
        self.secret = _fernet().encrypt(password.encode()).decode() if password else False

    def _get_password(self):
        if not self.secret:
            return ''
        try:
            return _fernet().decrypt(self.secret.encode()).decode()
        except InvalidToken:
            raise UserError('Password tidak bisa dibuka: LAYES_VAULT_KEY di server bukan kunci saat password ini disimpan.')


class ClientLoginLog(models.Model):
    _name = 'l10n_id_layes.client.login.log'
    _description = 'Riwayat Password Dibuka'
    _order = 'id desc'
    _rec_name = 'login_name'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    login_id = fields.Many2one('l10n_id_layes.client.login', index=True, ondelete='set null')
    login_name = fields.Char(required=True)
    user_id = fields.Many2one('res.users', string='Dibuka Oleh', required=True, ondelete='restrict')


class ClientDocument(models.Model):
    _name = 'l10n_id_layes.client.document'
    _description = 'Dokumen Perusahaan Klien'
    _order = 'kind, id desc'

    company_id = fields.Many2one('res.company', string='Klien', required=True, index=True, ondelete='cascade')
    kind = fields.Selection(DOCUMENT_KINDS, string='Jenis', required=True)
    name = fields.Char(string='Nama Berkas', required=True)
    # res_model/res_id menunjuk ke record ini, jadi Odoo ikut menghapus lampiran saat record dihapus.
    attachment_id = fields.Many2one('ir.attachment', string='Berkas', ondelete='cascade')
