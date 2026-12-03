# -*- coding: utf-8 -*-
"""Menu Kelola klien (docs/prd-klien.md): daftar & profil klien, klien baru (company + bagan akun), staf, rekening
bank, arsip.

Pengecualian sudo (PRD §4). Odoo hanya mengizinkan grup "Access Rights"/Settings untuk membuat company, memuat bagan
akun, mengubah company user lain, dan membuat rekening/kontak. Accounting Administrator tidak punya grup itu. Karena
itu setiap route tulis di sini:

* memeriksa account.group_account_manager lebih dulu (_manager),
* hanya menyentuh company di Allowed Companies pemanggil (kecuali company yang baru dibuatnya),
* hanya menulis field dari whitelist,
* mencatat siapa melakukan apa ke log server (res.company tidak punya chatter).

Jurnal dan akun bank ditulis tanpa sudo (Accounting Administrator punya hak itu).
"""
import base64
import binascii
import logging
import re
from calendar import monthrange

from dateutil.relativedelta import relativedelta
from werkzeug.exceptions import BadRequest, Forbidden, NotFound

from odoo import SUPERUSER_ID, Command, http
from odoo.http import request
from odoo.exceptions import UserError
from odoo.tools.binary import BinaryBytes

from ..models.client_profile import BUSINESS_TYPES, LEGAL_FORMS
from .api import API, CLIENT, _arg, _require_json, _require_staff, _today
from .api_ai import _wa_number
from .api_work import _check_fields, _to_date

_logger = logging.getLogger(__name__)

TEMPLATE_BANK_CODES = ('MDR1', 'MDR2', 'BNI')  # jurnal bank bawaan templat id_layes (COA Excel)
BANK_CATEGORY = 'l10n_id_layes.cat_1_2_bank'
LOGO_MAX = 1024 * 1024
LOGO_MAGIC = (b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff')
PROFILE_FIELDS = {
    'name', 'legal_form', 'business_type', 'klu', 'vat', 'tku_branch', 'pkp', 'pkp_number', 'pkp_date', 'kpp',
    'street', 'street2', 'city', 'state_id', 'zip', 'phone', 'email', 'books_start', 'fiscal_year_end_month',
    'fiscal_year_end_day', 'filing_since', 'services', 'manager_id', 'logo', 'contacts', 'kpp_phone', 'ar_name',
    'ar_phone', 'ar_email', 'books_mode',
}
CONTACT_FIELDS = {'id', 'name', 'function', 'phone', 'email', 'primary', 'vault_access'}
BANK_FIELDS = {'bank_name', 'account_number', 'holder_name'}
BANK_PATCH_FIELDS = BANK_FIELDS | {'active'}


# ----------------------------------------------------------------------
# Akses
# ----------------------------------------------------------------------
def _is_manager(env):
    return env.user.has_group('account.group_account_manager')


def _manager(env):
    if not _is_manager(env):
        raise Forbidden('Membuat dan mengubah data klien hanya untuk Accounting Administrator.')


def _my_companies(env):
    """Allowed Companies pemanggil, termasuk yang diarsipkan (Odoo menyembunyikannya dari user.company_ids)."""
    _require_staff(env)
    return env.user.with_context(active_test=False).company_ids


def _my_company(env, client_id):
    company = _my_companies(env).filtered(lambda c: c.id == client_id)
    if not company:
        raise NotFound('Klien tidak ditemukan')
    return company


def _audit(env, company, action):
    _logger.info('Kelola klien: %s (uid %s) %s klien %s (id %s)', env.user.login, env.uid, action, company.name,
                 company.id)


def _staff_users(env):
    """Staf yang bisa ditugaskan: user internal aktif yang bisa membuka aplikasi konsultan (minimal Readonly)."""
    users = env['res.users'].sudo().search([('share', '=', False), ('id', '!=', SUPERUSER_ID)], order='name')
    return users.filtered(lambda u: u.has_group('account.group_account_readonly'))


# ----------------------------------------------------------------------
# Validasi isian
# ----------------------------------------------------------------------
def _text(body, key, limit=200):
    value = body.get(key)
    if value is not None and not isinstance(value, str):
        raise BadRequest(f'{key} harus teks')
    return ((value or '').strip()[:limit]) or False


def _digits(value):
    return re.sub(r'[\s.\-]', '', value or '')


def _vat(body):
    vat = _digits(body.get('vat'))
    if vat and not re.fullmatch(r'\d{15}|\d{16}', vat):
        raise BadRequest('NPWP harus 15 atau 16 angka')
    return vat or False


def _month_start(value, name):
    """filing_since: YYYY-MM atau tanggal -> tanggal 1 bulan itu."""
    if value in (None, ''):
        return False
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}', value):
        value += '-01'
    return _to_date(value, name).replace(day=1)


def _logo(value):
    if value is None:
        return False
    if not isinstance(value, str):
        raise BadRequest('logo harus base64')
    try:
        raw = base64.b64decode(value.split(',', 1)[-1], validate=True)
    except (binascii.Error, ValueError):
        raise BadRequest('logo bukan base64')
    if len(raw) > LOGO_MAX:
        raise BadRequest('Logo maksimal 1 MB')
    if not raw.startswith(LOGO_MAGIC):
        raise BadRequest('Logo harus PNG atau JPG')
    return BinaryBytes(raw)  # Odoo 20: field Binary menerima BinaryValue, bukan bytes base64


def _services(env, codes, company=None):
    if not isinstance(codes, list):
        raise BadRequest('services harus daftar kode layanan')
    Service = env['l10n_id_layes.service']
    chosen = Service.search([('code', 'in', codes), ('selectable', '=', True)])
    if len(chosen) != len(set(codes)):
        raise BadRequest('Layanan tidak dikenal atau tidak bisa dipilih')
    # layanan yang tidak bisa dipilih di aplikasi (payroll, K6) tetap seperti sebelumnya
    kept = company.l10n_id_layes_service_ids.filtered(lambda s: not s.selectable) if company else Service
    return chosen | kept


def _manager_user(env, user_id):
    if not user_id:
        return env['res.users']
    user = _staff_users(env).filtered(lambda u: u.id == int(user_id))
    if not user:
        raise BadRequest('Penanggung jawab harus staf internal yang aktif')
    return user


def _contacts(value):
    if not isinstance(value, list):
        raise BadRequest('contacts harus daftar')
    rows = []
    for c in value:
        if not isinstance(c, dict):
            raise BadRequest('Setiap kontak harus objek')
        _check_fields(c, CONTACT_FIELDS)
        name = _text(c, 'name')
        if not name:
            raise BadRequest('Nama kontak PIC wajib diisi')
        email = _text(c, 'email')
        if email and '@' not in email:
            raise BadRequest(f'Email {name} tidak valid')
        rows.append({'id': c.get('id'), 'name': name, 'function': _text(c, 'function'), 'phone': _text(c, 'phone', 40),
                     'email': email, 'primary': bool(c.get('primary')),
                     'vault_access': bool(c.get('vault_access'))})
    if sum(r['primary'] for r in rows) > 1:
        raise BadRequest('Hanya satu kontak PIC utama')
    if rows and not any(r['primary'] for r in rows):
        rows[0]['primary'] = True
    return rows


def _profile_vals(env, body, company=None):
    """Isian profil -> (nilai res.company, tambahan {tku, contacts}) setelah divalidasi. company None = klien baru."""
    vals, extra = {}, {}
    if 'name' in body or not company:
        vals['name'] = _text(body, 'name')
        if not vals['name']:
            raise BadRequest('Nama klien wajib diisi')
    for key, field, choices in (('legal_form', 'l10n_id_layes_legal_form', LEGAL_FORMS),
                                ('business_type', 'l10n_id_layes_business_type', BUSINESS_TYPES)):
        if key in body:
            if body[key] not in (None, '', *dict(choices)):
                raise BadRequest(f'{key} tidak dikenal')
            vals[field] = body[key] or False
    if not company and not vals.get('l10n_id_layes_legal_form'):
        raise BadRequest('Bentuk usaha wajib dipilih')
    if 'klu' in body:
        vals['l10n_id_layes_klu'] = _digits(body['klu']) or False
    if 'vat' in body:
        vals['vat'] = _vat(body)
    if 'tku_branch' in body:
        tku = _digits(body['tku_branch'])
        if tku and not re.fullmatch(r'\d{6}', tku):
            raise BadRequest('Kode cabang NITKU harus 6 angka')
        extra['tku'] = tku or '000000'
    if 'pkp' in body or not company:
        vals['l10n_id_pkp'] = bool(body.get('pkp'))
    for key, field in (('pkp_number', 'l10n_id_pkp_number'), ('kpp', 'l10n_id_kpp'), ('street', 'street'),
                       ('street2', 'street2'), ('city', 'city'), ('zip', 'zip'), ('phone', 'phone'),
                       ('kpp_phone', 'l10n_id_layes_kpp_phone'), ('ar_name', 'l10n_id_layes_ar_name'),
                       ('ar_phone', 'l10n_id_layes_ar_phone')):
        if key in body:
            vals[field] = _text(body, key)
    if 'pkp_date' in body:
        vals['l10n_id_pkp_date'] = _to_date(body['pkp_date'], 'pkp_date')
    if not vals.get('l10n_id_pkp', company.l10n_id_pkp if company else False):
        vals.update(l10n_id_pkp_number=False, l10n_id_pkp_date=False)
    if 'ar_email' in body:
        vals['l10n_id_layes_ar_email'] = _text(body, 'ar_email')
        if vals['l10n_id_layes_ar_email'] and '@' not in vals['l10n_id_layes_ar_email']:
            raise BadRequest('Email AR tidak valid')
    if 'books_mode' in body:
        if body['books_mode'] not in ('app', 'import'):
            raise BadRequest('books_mode harus app atau import')
        vals['l10n_id_layes_books_mode'] = body['books_mode']
    if 'email' in body:
        vals['email'] = _text(body, 'email')
        if vals['email'] and '@' not in vals['email']:
            raise BadRequest('Email kantor tidak valid')
    if 'state_id' in body:
        state = body['state_id'] and env['res.country.state'].search(
            [('id', '=', int(body['state_id'])), ('country_id.code', '=', 'ID')])
        if body['state_id'] and not state:
            raise BadRequest('Provinsi tidak dikenal')
        vals['state_id'] = state.id if state else False
    if 'books_start' in body or not company:
        vals['account_opening_date'] = _to_date(body.get('books_start'), 'books_start', required=True)
    month = body.get('fiscal_year_end_month', company and int(company.fiscalyear_last_month) or 12)
    day = body.get('fiscal_year_end_day', company and company.fiscalyear_last_day or 31)
    if 'fiscal_year_end_month' in body or 'fiscal_year_end_day' in body or not company:
        try:
            month, day = int(month), int(day)
            valid = 1 <= month <= 12 and 1 <= day <= monthrange(2025, month)[1]  # 2025: bukan tahun kabisat
        except (TypeError, ValueError):
            valid = False
        if not valid:
            raise BadRequest('Akhir tahun buku tidak valid')
        vals.update(fiscalyear_last_month=str(month), fiscalyear_last_day=day)
    if 'filing_since' in body or not company:
        vals['l10n_id_layes_filing_since'] = _month_start(body.get('filing_since'), 'filing_since')
    if 'services' in body or not company:
        services = _services(env, body.get('services') or [], company)
        if not services:
            raise BadRequest('Pilih minimal satu layanan')
        vals['l10n_id_layes_service_ids'] = [Command.set(services.ids)]
    if 'manager_id' in body:
        vals['l10n_id_layes_manager_id'] = _manager_user(env, body['manager_id']).id or False
    if 'logo' in body:
        vals['logo'] = _logo(body['logo'])
    if 'contacts' in body:
        extra['contacts'] = _contacts(body['contacts'])
    return vals, extra


def _check_name(env, name, company=None):
    domain = [('name', '=ilike', name)] + ([('id', '!=', company.id)] if company else [])
    if env['res.company'].sudo().with_context(active_test=False).search_count(domain, limit=1):
        raise UserError(f'Nama "{name}" sudah dipakai klien lain. Nama klien harus unik.')


def _write_extra(company, extra):
    """Kode cabang NITKU dan kontak PIC (anak partner company). company: record sudo."""
    partner = company.partner_id
    if 'tku' in extra:
        partner._set_additional_identifier('ID_TKU', extra['tku'])
    if 'contacts' in extra:
        existing = _contact_records(company)
        seen = company.env['res.partner']
        for row in extra['contacts']:
            vals = {'name': row['name'], 'function': row['function'], 'phone': row['phone'], 'email': row['email'],
                    'l10n_id_layes_pic_primary': row['primary'], 'l10n_id_layes_vault_access': row['vault_access']}
            if row['id']:
                contact = existing.filtered(lambda p: p.id == row['id'])
                if not contact:
                    raise BadRequest('Kontak tidak ditemukan di klien ini')
                contact.write(vals)
            else:
                contact = company.env['res.partner'].create({
                    **vals, 'parent_id': partner.id, 'type': 'contact', 'company_id': company.id})
            seen |= contact
        # kontak yang dihapus diarsipkan saja: bisa jadi sudah dipakai di pesan/dokumen
        (existing - seen).write({'active': False})


def _contact_records(company):
    return company.partner_id.sudo().child_ids.filtered(lambda p: p.type == 'contact' and p.active)


# ----------------------------------------------------------------------
# Rekening bank
# ----------------------------------------------------------------------
def _bank_input(value, partial=False):
    if not isinstance(value, dict):
        raise BadRequest('Rekening harus objek')
    _check_fields(value, BANK_PATCH_FIELDS if partial else BANK_FIELDS)
    row = {}
    if 'bank_name' in value or not partial:
        row['bank_name'] = _text(value, 'bank_name', 60)
        if not row['bank_name']:
            raise BadRequest('Nama bank wajib diisi')
    if 'account_number' in value or not partial:
        row['account_number'] = _digits(_text(value, 'account_number', 40) or '')
        if not re.fullmatch(r'\d{5,30}', row['account_number']):
            raise BadRequest('Nomor rekening harus 5–30 angka')
    if 'holder_name' in value:
        row['holder_name'] = _text(value, 'holder_name', 120)
    if 'active' in value:
        row['active'] = bool(value['active'])
    return row


def _bank_label(bank_name, account_number):
    return f'Bank {bank_name} {account_number[-4:]}' if not bank_name.lower().startswith('bank') \
        else f'{bank_name} {account_number[-4:]}'


def _has_entries(journal):
    return bool(journal.env['account.move.line'].sudo().search_count([('journal_id', '=', journal.id)], limit=1))


def _next_code(env, company):
    """Kode akun bank berikutnya di blok 105xx-00 dan kode jurnal BNKn yang belum dipakai."""
    accounts = env['account.account'].with_context(active_test=False).search(
        [('company_ids', 'in', company.id), ('code', '=like', '105__-00')])
    number = max([int(a.code[:5]) for a in accounts] or [10500]) + 1
    if number >= 10600:
        raise UserError('Blok kode akun bank 105xx-00 sudah penuh. Tambahkan akun bank di Odoo.')
    Journal = env['account.journal'].with_context(active_test=False)
    n = 1
    while Journal.search_count([('company_id', '=', company.id), ('code', '=', f'BNK{n}')]):
        n += 1
    return f'{number}-00', f'BNK{n}'


def _add_bank(env, company, row):
    """Rekening baru: pakai ulang jurnal bank templat yang masih kosong (diberi nama bank klien), atau buat jurnal +
    akun 105xx-00 baru. env = env klien (tanpa sudo) dengan company aktif."""
    name = _bank_label(row['bank_name'], row['account_number'])
    bank = env['res.partner.bank'].sudo().create({
        'partner_id': company.partner_id.id, 'account_number': row['account_number'], 'bank_name': row['bank_name'],
        'holder_name': row.get('holder_name') or company.name, 'company_id': company.id})
    Journal = env['account.journal'].with_context(active_test=False)
    journal = Journal.search([('company_id', '=', company.id), ('type', '=', 'bank'),
                              ('code', 'in', TEMPLATE_BANK_CODES), ('bank_account_id', '=', False)], order='id')
    journal = journal.filtered(lambda j: not _has_entries(j))[:1]
    if journal:
        journal.write({'name': name, 'active': True, 'bank_account_id': bank.id})
        journal.default_account_id.write({'name': name, 'active': True})
        return journal
    code, journal_code = _next_code(env, company)
    # tanpa context ini Odoo membuat jurnal BNKn sendiri untuk setiap akun kas/bank baru
    account = env['account.account'].with_context(skip_auto_account_journal_creation=True).create({
        'code': code, 'name': name, 'account_type': 'asset_cash', 'company_ids': [Command.set([company.id])],
        'l10n_id_report_category_id': env.ref(BANK_CATEGORY).id})
    journal = Journal.create({'name': name, 'type': 'bank', 'code': journal_code, 'company_id': company.id,
                              'default_account_id': account.id, 'bank_account_id': bank.id})
    # sama dengan _post_load_data templat: pembayaran langsung ke akun bank (Community tanpa rekonsiliasi bank)
    (journal.inbound_payment_method_line_ids | journal.outbound_payment_method_line_ids).payment_account_id = account
    return journal


def _bank_journals(company, include_archived=True):
    # with_company: kode akun Odoo 20 bergantung company aktif (default_account_id.code)
    Journal = company.env['account.journal'].sudo().with_company(company).with_context(active_test=not include_archived)
    return Journal.search([('company_id', '=', company.id), ('type', '=', 'bank')], order='active desc, id')


def _bank(journal):
    acc = journal.bank_account_id
    return {
        'journal_id': journal.id, 'name': journal.name, 'code': journal.code, 'active': journal.active,
        'bank_name': acc.bank_name or None, 'account_number': acc.account_number or None,
        'holder_name': acc.holder_name or None, 'account_code': journal.default_account_id.code or None,
        'has_entries': _has_entries(journal),
    }


# ----------------------------------------------------------------------
# Respons
# ----------------------------------------------------------------------
def _staff_of(company):
    # __system__ (SUPERUSER) otomatis mendapat setiap company baru; bukan staf
    users = company.env['res.users'].sudo().search(
        [('company_ids', 'in', company.id), ('share', '=', False), ('id', '!=', SUPERUSER_ID)], order='name')
    return users.filtered(lambda u: u.has_group('account.group_account_readonly'))


def _logo_url(company):
    if company.uses_default_logo:  # gambar "Your logo" bawaan Odoo bukan logo klien
        return None
    return f'/web/image/res.company/{company.id}/logo/128x128?unique={int(company.write_date.timestamp())}'


def _issues(company, contacts):
    services = company._l10n_id_layes_services()
    issues = []
    if not company.vat:
        issues.append('NPWP kosong')
    if company.l10n_id_pkp and not company.l10n_id_pkp_number:
        issues.append('No. pengukuhan PKP kosong')
    if 'tax' in services and not company.l10n_id_kpp:
        issues.append('KPP kosong')
    if 'tax' in services and not company.l10n_id_layes_filing_since:
        issues.append('Dipantau sejak kosong')
    if not contacts:
        issues.append('Tanpa kontak PIC')
    return issues


def _row(company):
    company = company.sudo()
    return {
        'id': company.id, 'name': company.name, 'active': company.active, 'logo_url': _logo_url(company),
        'legal_form': company.l10n_id_layes_legal_form or None, 'business_type': company.l10n_id_layes_business_type or None,
        'vat': company.vat or None, 'pkp': company.l10n_id_pkp, 'kpp': company.l10n_id_kpp or None,
        'city': company.city or None, 'services': company._l10n_id_layes_services(),
        'manager': {'id': company.l10n_id_layes_manager_id.id, 'name': company.l10n_id_layes_manager_id.name}
        if company.l10n_id_layes_manager_id else None,
        'issues': _issues(company, _contact_records(company)),
    }


def _contact(p):
    return {'id': p.id, 'name': p.name, 'function': p.function or None, 'phone': p.phone or None,
            'email': p.email or None, 'primary': p.l10n_id_layes_pic_primary, 'whatsapp': _wa_number(p.phone),
            'vault_access': p.l10n_id_layes_vault_access}


def _profile(env, company):
    company = company.sudo()
    partner = company.partner_id
    contacts = _contact_records(company).sorted(lambda p: (not p.l10n_id_layes_pic_primary, p.id))
    tku = partner._l10n_id_efaktur_tku_branch()
    return {
        **_row(company),
        'tku_branch': tku, 'nitku': company.vat + tku if company.vat and len(company.vat) == 16 else None,
        'pkp_number': company.l10n_id_pkp_number or None, 'pkp_date': company.l10n_id_pkp_date,
        'klu': company.l10n_id_layes_klu or None,
        'kpp_phone': company.l10n_id_layes_kpp_phone or None, 'ar_name': company.l10n_id_layes_ar_name or None,
        'ar_phone': company.l10n_id_layes_ar_phone or None, 'ar_email': company.l10n_id_layes_ar_email or None,
        'ar_whatsapp': _wa_number(company.l10n_id_layes_ar_phone), 'books_mode': company.l10n_id_layes_books_mode,
        'street': company.street or None, 'street2': company.street2 or None, 'zip': company.zip or None,
        'state': {'id': company.state_id.id, 'name': company.state_id.name} if company.state_id else None,
        'phone': company.phone or None, 'email': company.email or None,
        'contacts': [_contact(p) for p in contacts],
        'books_start': company.account_opening_date,
        'fiscal_year_end': {'month': int(company.fiscalyear_last_month), 'day': company.fiscalyear_last_day},
        'filing_since': company.l10n_id_layes_filing_since,
        'lock_date': company.fiscalyear_lock_date, 'tax_lock_date': company.tax_lock_date,
        'banks': [_bank(j) for j in _bank_journals(company)],
        'staff': [{'id': u.id, 'name': u.name, 'login': u.login} for u in _staff_of(company)],
        'created': {'date': company.create_date.date() if company.create_date else None,
                    'by': company.create_uid.name or None},
        'can_manage': _is_manager(env),
    }


# ----------------------------------------------------------------------
# Routes
# ----------------------------------------------------------------------
class ConsultantClientsApi(http.Controller):

    @http.route(API + '/client-profiles', type='json2', auth='user', methods=['GET'], readonly=True)
    def client_profiles(self):
        """?status=active|archived|all&q=: profil ringkas klien di Allowed Companies user, untuk menu Kelola klien."""
        env = request.env
        status = _arg('status', 'active')
        if status not in ('active', 'archived', 'all'):
            raise BadRequest('status harus active, archived atau all')
        companies = _my_companies(env).sorted('name')
        if status != 'all':
            companies = companies.filtered(lambda c: c.active == (status == 'active'))
        if q := (_arg('q') or '').strip().lower():
            digits = _digits(q)
            companies = companies.filtered(lambda c: q in c.name.lower() or (digits and digits in (c.vat or '')))
        counts = {'active': 0, 'archived': 0}
        for c in _my_companies(env):
            counts['active' if c.active else 'archived'] += 1
        return {'clients': [_row(c) for c in companies], 'counts': counts, 'can_create': _is_manager(env)}

    @http.route(API + '/client-form-options', type='json2', auth='user', methods=['GET'], readonly=True)
    def client_form_options(self):
        env = request.env
        today = _today(env)
        return {
            'legal_forms': [{'value': v, 'label': label} for v, label in LEGAL_FORMS],
            'business_types': [{'value': v, 'label': label} for v, label in BUSINESS_TYPES],
            'services': [{'code': s.code, 'name': s.name, 'selectable': s.selectable}
                         for s in env['l10n_id_layes.service'].search([])],
            'states': [{'id': s.id, 'name': s.name} for s in env['res.country.state'].search(
                [('country_id.code', '=', 'ID')], order='name')],
            'staff': [{'id': u.id, 'name': u.name, 'login': u.login} for u in _staff_users(env)]
            if _is_manager(env) else [],
            'defaults': {
                'books_start': today.replace(month=1, day=1),
                'filing_since': (today.replace(day=1) - relativedelta(months=1)).strftime('%Y-%m'),
                'fiscal_year_end_month': 12, 'fiscal_year_end_day': 31,
                'services': ['bookkeeping', 'tax', 'annual'],
            },
        }

    @http.route(API + '/clients/check', type='json2', auth='user', methods=['POST'], readonly=True)
    def check(self, **body):
        """{name?, vat?, exclude_id?} -> nama sudah dipakai? klien lain dengan NPWP sama (peringatan, tidak memblokir:
        satu NPWP bisa punya beberapa cabang/NITKU)."""
        env = request.env
        _require_json()
        _manager(env)
        _check_fields(body, {'name', 'vat', 'exclude_id'})
        exclude = [('id', '!=', int(body['exclude_id']))] if body.get('exclude_id') else []
        All = env['res.company'].sudo().with_context(active_test=False)
        name = _text(body, 'name')
        vat = _vat(body) if body.get('vat') else False
        mine = _my_companies(env)
        same_vat = All.search([('vat', '=', vat), *exclude]) if vat else All
        return {
            'name_taken': bool(name and All.search_count([('name', '=ilike', name), *exclude], limit=1)),
            # klien di luar Allowed Companies tidak disebut namanya (K7)
            'vat_matches': [{'id': c.id, 'name': c.name, 'active': c.active} if c in mine
                            else {'id': None, 'name': None, 'active': c.active} for c in same_vat],
        }

    @http.route(API + '/clients', type='json2', auth='user', methods=['POST'])
    def create_client(self, **body):
        """Wizard klien baru: company + bagan akun id_layes + profil + rekening + staf, dalam satu transaksi."""
        env = request.env
        _require_json()
        _manager(env)
        _check_fields(body, PROFILE_FIELDS | {'banks', 'staff_ids'})
        vals, extra = _profile_vals(env, body)
        _check_name(env, vals['name'])
        banks = body.get('banks') or []
        if not isinstance(banks, list):
            raise BadRequest('banks harus daftar')
        banks = [_bank_input(b) for b in banks]
        staff_ids = body.get('staff_ids') or []
        if not isinstance(staff_ids, list):
            raise BadRequest('staff_ids harus daftar')
        eligible = _staff_users(env)
        staff = eligible.filtered(lambda u: u.id in staff_ids)
        if len(staff) != len(set(staff_ids)):
            raise BadRequest('Staf tidak dikenal atau tidak aktif')

        # Bagan akun dimuat sebelum field tahun buku/saldo awal agar templat tidak menimpanya.
        late = {k: vals.pop(k) for k in ('account_opening_date', 'fiscalyear_last_month', 'fiscalyear_last_day')
                if k in vals}
        # chart_template_load: tanpa ini account.install_l10n_modules mendaftarkan precommit yang memuat bagan akun
        # tebakan negara ('id' generik) saat commit dan menimpa id_layes di bawah (hanya terjadi di luar mode test).
        company = env['res.company'].sudo().with_context(chart_template_load=True).create({
            **vals, 'country_id': env.ref('base.id').id, 'currency_id': env.ref('base.IDR').id})
        (env.user | staff).sudo().write({'company_ids': [Command.link(company.id)]})
        env['account.chart.template'].sudo().try_loading('id_layes', company, install_demo=False)
        company.write(late)
        _write_extra(company, extra)
        cenv = env(context=dict(env.context, allowed_company_ids=[company.id]))
        for row in banks:
            _add_bank(cenv, company.with_env(cenv), row)
        if banks:
            # jurnal bank templat (Mandiri/BNI COA Excel) yang tidak dipakai: arsip agar tidak muncul di form kas
            unused = cenv['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'bank'),
                                                     ('code', 'in', TEMPLATE_BANK_CODES), ('bank_account_id', '=', False)])
            unused.default_account_id.write({'active': False})
            unused.write({'active': False})
        _audit(env, company, f'membuat (staf {staff.mapped("login")}, {len(banks)} rekening)')
        return {'id': company.id}

    @http.route(CLIENT + '/profile', type='json2', auth='user', methods=['GET', 'PATCH'])
    def profile(self, client_id, **body):
        env = request.env
        company = _my_company(env, client_id)
        if request.httprequest.method == 'PATCH':
            _require_json()
            _manager(env)
            if not company.active:
                raise UserError('Klien diarsipkan. Aktifkan lagi sebelum mengubah profilnya.')
            _check_fields(body, PROFILE_FIELDS)
            vals, extra = _profile_vals(env, body, company)
            if 'name' in vals:
                _check_name(env, vals['name'], company)
            company.sudo().write(vals)
            _write_extra(company.sudo(), extra)
            _audit(env, company, 'mengubah profil (%s)' % ', '.join(sorted(body)))
        return _profile(env, company)

    @http.route(CLIENT + '/staff', type='json2', auth='user', methods=['PUT'])
    def staff(self, client_id, **body):
        """{user_ids, manager_id?}: staf yang boleh membuka klien ini. Pemanggil selalu tetap punya akses."""
        env = request.env
        _require_json()
        _manager(env)
        company = _my_company(env, client_id)
        _check_fields(body, {'user_ids', 'manager_id'})
        ids = body.get('user_ids')
        if not isinstance(ids, list):
            raise BadRequest('user_ids harus daftar')
        eligible = _staff_users(env)
        wanted = eligible.filtered(lambda u: u.id in ids)
        if len(wanted) != len(set(ids)):
            raise BadRequest('Staf tidak dikenal atau tidak aktif')
        wanted |= env.user
        current = _staff_of(company)
        removed = current - wanted
        blocked = removed.filtered(lambda u: u.company_id == company)
        if blocked:
            raise UserError('%s adalah company default %s. Ganti company default-nya di Odoo dulu.'
                            % (company.name, ', '.join(blocked.mapped('name'))))
        removed.sudo().write({'company_ids': [Command.unlink(company.id)]})
        (wanted - current).sudo().write({'company_ids': [Command.link(company.id)]})
        if 'manager_id' in body:
            company.sudo().l10n_id_layes_manager_id = _manager_user(env, body['manager_id'])
        _audit(env, company, f'mengatur staf {wanted.mapped("login")}')
        return _profile(env, company)

    @http.route(CLIENT + '/bank-accounts', type='json2', auth='user', methods=['POST'])
    def add_bank(self, client_id, **body):
        env = request.env
        _require_json()
        _manager(env)
        company = _my_company(env, client_id)
        if not company.active:
            raise UserError('Klien diarsipkan.')
        cenv = env(context=dict(env.context, allowed_company_ids=[company.id]))
        _add_bank(cenv, company.with_env(cenv), _bank_input(body))
        _audit(env, company, 'menambah rekening')
        return _profile(env, company)

    @http.route(CLIENT + '/bank-accounts/<int:journal_id>', type='json2', auth='user', methods=['PATCH'])
    def edit_bank(self, client_id, journal_id, **body):
        env = request.env
        _require_json()
        _manager(env)
        company = _my_company(env, client_id)
        cenv = env(context=dict(env.context, allowed_company_ids=[company.id], active_test=False))
        journal = cenv['account.journal'].search([('id', '=', journal_id), ('company_id', '=', company.id),
                                                  ('type', '=', 'bank')])
        if not journal:
            raise NotFound('Rekening tidak ditemukan')
        row = _bank_input(body, partial=True)
        bank_vals = {k: row[k] for k in ('bank_name', 'account_number', 'holder_name') if k in row}
        if bank_vals:
            if journal.bank_account_id:
                journal.bank_account_id.sudo().write(bank_vals)
            else:
                if not {'bank_name', 'account_number'} <= set(bank_vals):
                    raise BadRequest('Isi nama bank dan nomor rekening')
                journal.bank_account_id = cenv['res.partner.bank'].sudo().create({
                    **bank_vals, 'partner_id': company.partner_id.id, 'company_id': company.id,
                    'holder_name': bank_vals.get('holder_name') or company.name})
            acc = journal.bank_account_id
            name = _bank_label(acc.bank_name or '', acc.account_number)
            journal.name = name
            journal.default_account_id.name = name
        if 'active' in row:
            journal.active = row['active']
        _audit(env, company, f'mengubah rekening {journal.code}')
        return _profile(env, company)

    @http.route(CLIENT + '/archive', type='json2', auth='user', methods=['POST'])
    def archive(self, client_id):
        env = request.env
        _require_json()
        _manager(env)
        company = _my_company(env, client_id)
        users = env['res.users'].sudo().search([('company_id', '=', company.id)])
        if users:
            raise UserError('%s adalah company default %s. Ganti company default-nya di Odoo dulu, lalu arsipkan.'
                            % (company.name, ', '.join(users.mapped('name'))))
        company.sudo().active = False
        _audit(env, company, 'mengarsipkan')
        return _profile(env, company)

    @http.route(CLIENT + '/restore', type='json2', auth='user', methods=['POST'])
    def restore(self, client_id):
        env = request.env
        _require_json()
        _manager(env)
        company = _my_company(env, client_id)
        company.sudo().active = True
        _audit(env, company, 'mengaktifkan lagi')
        return _profile(env, company)
