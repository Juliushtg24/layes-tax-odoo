# -*- coding: utf-8 -*-
"""Akun & login klien (Coretax, DJP Online, email perusahaan, ...) dan NIK direktur.

Siapa yang boleh:
* Konsultan (grup Accounting/Bookkeeper) yang punya akses ke klien itu: lihat, buka password, ubah.
* Pihak klien: hanya kontak PIC perusahaan itu sendiri yang ditandai "boleh membuka akun", lewat login portal. Lihat saja.

Model login tidak punya ACL untuk konsultan maupun portal, jadi record dibaca dengan sudo SETELAH _access lolos. Password
tidak pernah ikut di daftar; hanya endpoint reveal yang mengirimnya, dan setiap pembukaan dicatat.
"""
from werkzeug.exceptions import BadRequest, Forbidden, NotFound

from odoo import Command, http
from odoo.exceptions import UserError
from odoo.http import request

from ..models.client_vault import LOGIN_KINDS, vault_ready
from .api import CLIENT, _client, _require_json
from .api_clients import _audit, _contact_records, _digits, _manager, _my_company, _text
from .api_work import _check_fields, _require_bookkeeper

LOGIN_FIELDS = {'kind', 'name', 'login', 'url', 'note', 'password'}


def client_side_companies(user):
    """Perusahaan yang akunnya boleh dibuka user ini sebagai direktur/PIC terpercaya (bukan sebagai konsultan)."""
    partner = user.sudo().partner_id
    if not (partner.active and partner.l10n_id_layes_vault_access and partner.parent_id):
        return user.env['res.company'].sudo()
    return user.env['res.company'].sudo().search([('partner_id', '=', partner.parent_id.id)])


def _access(client_id):
    """(company sudo, boleh mengubah). 403/404 untuk selain konsultan klien ini dan PIC terpercayanya."""
    user = request.env.user
    if user.has_group('account.group_account_readonly'):
        env, company = _client(client_id)
        _require_bookkeeper(env)
        return company.sudo(), True
    company = client_side_companies(user).filtered(lambda c: c.id == client_id)
    if not company:
        raise NotFound('Klien tidak ditemukan')
    return company, False


def _staff_access(client_id):
    company, can_edit = _access(client_id)
    if not can_edit:
        raise Forbidden('Hanya konsultan yang bisa mengubah akun.')
    return company


def _login(company, login_id):
    rec = company.env['l10n_id_layes.client.login'].search([('id', '=', login_id), ('company_id', '=', company.id)])
    if not rec:
        raise NotFound('Akun tidak ditemukan')
    return rec


def _login_vals(body, partial=False):
    _check_fields(body, LOGIN_FIELDS)
    vals = {k: _text(body, k) for k in ('name', 'login', 'url', 'note') if k in body}
    if 'kind' in body or not partial:
        if body.get('kind') not in dict(LOGIN_KINDS):
            raise BadRequest('kind tidak dikenal')
        vals['kind'] = body['kind']
    if not vals.get('name') and ('name' in body or not partial):
        raise BadRequest('Nama akun wajib diisi')
    if vals.get('url') and not vals['url'].startswith(('https://', 'http://')):
        raise BadRequest('Alamat harus diawali https://')
    password = body.get('password')
    if password is not None and not isinstance(password, str):
        raise BadRequest('password harus teks')
    return vals, password


def _payload(company, can_edit):
    Log = company.env['l10n_id_layes.client.login.log']
    logins = company.env['l10n_id_layes.client.login'].search([('company_id', '=', company.id)])
    last = {}
    for log in Log.search([('login_id', 'in', logins.ids)]):  # terbaru dulu
        last.setdefault(log.login_id.id, log)
    return {
        'can_edit': can_edit, 'ready': vault_ready(),
        'company': {'id': company.id, 'name': company.name, 'vat': company.vat or None},
        'kinds': [{'value': v, 'label': label} for v, label in LOGIN_KINDS],
        'director': {'name': company.l10n_id_layes_director_name or None,
                     'nik': company.l10n_id_layes_director_nik or None},
        'logins': [{
            'id': r.id, 'kind': r.kind, 'name': r.name, 'login': r.login or None, 'url': r.url or None,
            'note': r.note or None, 'has_password': bool(r.secret),
            'last_opened': {'by': last[r.id].user_id.name, 'at': last[r.id].create_date} if r.id in last else None,
        } for r in logins],
    }


class ConsultantVaultApi(http.Controller):

    @http.route(CLIENT + '/logins', type='json2', auth='user', methods=['GET', 'POST'])
    def logins(self, client_id, **body):
        """GET: NIK direktur + daftar akun tanpa password. POST {kind, name, login?, url?, note?, password?}: tambah."""
        if request.httprequest.method == 'GET':
            return _payload(*_access(client_id))
        _require_json()
        company = _staff_access(client_id)
        vals, password = _login_vals(body)
        rec = company.env['l10n_id_layes.client.login'].create({**vals, 'company_id': company.id})
        if password:
            rec._set_password(password)
        _audit(request.env, company, f'menambah akun {rec.name}')
        return _payload(company, True)

    @http.route(CLIENT + '/logins/<int:login_id>', type='json2', auth='user', methods=['PATCH', 'DELETE'])
    def login(self, client_id, login_id, **body):
        """PATCH: field yang dikirim saja; password tidak dikirim = tetap, "" = hapus. DELETE: hapus akun."""
        _require_json()
        company = _staff_access(client_id)
        rec = _login(company, login_id)
        if request.httprequest.method == 'DELETE':
            _audit(request.env, company, f'menghapus akun {rec.name}')
            rec.unlink()
            return _payload(company, True)
        vals, password = _login_vals(body, partial=True)
        rec.write(vals)
        if password is not None:
            rec._set_password(password)
        _audit(request.env, company, f'mengubah akun {rec.name}')
        return _payload(company, True)

    @http.route(CLIENT + '/logins/<int:login_id>/reveal', type='json2', auth='user', methods=['POST'])
    def reveal(self, client_id, login_id):
        """Password satu akun. Dicatat: siapa, kapan, akun apa."""
        _require_json()
        company, _can_edit = _access(client_id)
        rec = _login(company, login_id)
        password = rec._get_password()
        company.env['l10n_id_layes.client.login.log'].create({
            'company_id': company.id, 'login_id': rec.id, 'login_name': rec.name, 'user_id': request.env.uid})
        return {'password': password}

    @http.route(CLIENT + '/director', type='json2', auth='user', methods=['PATCH'])
    def director(self, client_id, **body):
        _require_json()
        company = _staff_access(client_id)
        _check_fields(body, {'name', 'nik'})
        nik = _digits(_text(body, 'nik') or '')
        if nik and not (len(nik) == 16 and nik.isdigit()):
            raise BadRequest('NIK harus 16 angka')
        company.write({'l10n_id_layes_director_name': _text(body, 'name'), 'l10n_id_layes_director_nik': nik or False})
        return _payload(company, True)

    @http.route(CLIENT + '/contacts/<int:contact_id>/invite', type='json2', auth='user', methods=['POST'])
    def invite(self, client_id, contact_id):
        """Tautan buat password untuk direktur/PIC terpercaya. Membuat login portal (email kontak) bila belum ada."""
        _require_json()
        _manager(request.env)
        company = _my_company(request.env, client_id).sudo()
        contact = _contact_records(company).filtered(lambda p: p.id == contact_id)
        if not contact:
            raise NotFound('Kontak tidak ditemukan di klien ini')
        if not contact.l10n_id_layes_vault_access:
            raise UserError('Centang dulu "Boleh membuka akun & login" untuk kontak ini.')
        if not contact.email:
            raise UserError(f'Isi email {contact.name} dulu: email itu menjadi login-nya.')
        Users = contact.env['res.users'].with_context(active_test=False, no_reset_password=True)
        user = Users.search([('partner_id', '=', contact.id)], limit=1)
        if user and not user.share:
            raise UserError(f'{contact.name} sudah punya login staf internal.')
        if not user:
            login = contact.email.strip().lower()
            if Users.search_count([('login', '=ilike', login)], limit=1):
                raise UserError(f'Email {login} sudah dipakai login lain.')
            user = Users.with_company(company)._create_user_from_template({
                'login': login, 'email': login, 'partner_id': contact.id, 'company_id': company.id,
                'company_ids': [Command.set(company.ids)]})
        portal, public = request.env.ref('base.group_portal'), request.env.ref('base.group_public')
        user.write({'active': True, 'group_ids': [Command.link(portal.id), Command.unlink(public.id)]})
        contact.signup_prepare()
        _audit(request.env, company, f'membuat tautan login untuk {contact.name}')
        return {'url': contact._get_signup_url_for_action(url='/')[contact.id], 'login': user.login}
