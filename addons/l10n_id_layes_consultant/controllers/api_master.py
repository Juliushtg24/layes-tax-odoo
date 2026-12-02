# -*- coding: utf-8 -*-
"""Data induk dari frontend (docs/prd-input-frontend.md fase 0): mitra, produk/jasa, pilihan form.

Tanpa sudo: tulis butuh Bookkeeper + hak Odoo (ACL dan record rule) atas record itu; respons memberi can_create per
daftar dan editable per record, jadi frontend tidak menebak grup. Tanpa cek Bookkeeper, user Readonly bisa mengubah
mitra (ACL bawaan res.partner). Mitra: grup "Contact Creation"; produk: "Product: Create".
Mitra dan produk baru milik klien (company_id). Data lama tanpa company dipakai bersama semua klien: mitra tetap boleh
diubah (NPWP satu badan sama di klien mana pun), produk bersama dan produk persediaan hanya dibaca (K1: stok di Odoo).
"""
import re

from werkzeug.exceptions import BadRequest, Forbidden, NotFound

from odoo import Command, http
from odoo.exceptions import UserError
from odoo.http import request

from odoo.addons.l10n_id_efaktur_coretax.models.account_move import TAX_TRANSACTION_CODE
from odoo.addons.l10n_id_layes.models.asset import FISCAL_GROUPS, FISCAL_LIFE

from .api import CLIENT, _arg, _client, _int, _require_json
from .api_work import _check_fields


def system_journals(company):
    """Jurnal otomatis Odoo (selisih kurs, PPN basis kas, valuasi stok): tidak untuk entri manual."""
    return company.currency_exchange_journal_id | company.tax_cash_basis_journal_id | company.account_stock_journal_id

SEARCH_LIMIT_MAX = 200
# Label Indonesia untuk staf (selection Odoo berbahasa Inggris); kode sama dengan TAX_TRANSACTION_CODE Odoo.
KODE_TRANSAKSI = {
    '01': 'Kepada pihak yang bukan pemungut PPN', '02': 'Kepada pemungut PPN instansi pemerintah',
    '03': 'Kepada pemungut PPN selain instansi pemerintah', '04': 'DPP nilai lain',
    '05': 'Besaran tertentu (Pasal 9A ayat (1) UU PPN)', '06': 'Kepada orang pribadi pemegang paspor luar negeri',
    '07': 'Penyerahan dengan PPN tidak dipungut', '08': 'Penyerahan dengan PPN dibebaskan',
    '09': 'Penyerahan aktiva (Pasal 16D UU PPN)', '10': 'Penyerahan lainnya',
}
DOCUMENT_TYPE_LABELS = {'TIN': 'NPWP (TIN)', 'NIK': 'NIK', 'Passport': 'Paspor', 'Other': 'Dokumen lain'}
DOCUMENT_TYPES = ('TIN', 'NIK', 'Passport', 'Other')
PARTNER_FIELDS = {'name', 'vat', 'country_id', 'document_type', 'document_number', 'kode_transaksi', 'email', 'phone',
                  'street', 'city'}
PRODUCT_FIELDS = {'name', 'default_code', 'type', 'list_price', 'standard_price', 'sale_tax_ids', 'purchase_tax_ids'}


def _text(body, key):
    return (body.get(key) or '').strip() or False


def _partner_domain(company):
    """Pelanggan/pemasok yang terlihat di klien: milik klien atau bersama, bukan kontak anak, user, atau company."""
    return [('company_id', 'in', (False, company.id)), ('parent_id', '=', False), ('partner_share', '=', True),
            ('ref_company_ids', '=', False)]


def _partner(p):
    return {
        'id': p.id, 'name': p.name, 'vat': p.vat or None,
        'country': {'id': p.country_id.id, 'name': p.country_id.name, 'code': p.country_id.code} if p.country_id else None,
        'document_type': p.l10n_id_buyer_document_type or 'TIN', 'document_number': p.l10n_id_buyer_document_number or None,
        'kode_transaksi': p.l10n_id_kode_transaksi or None, 'email': p.email or None, 'phone': p.phone or None,
        'street': p.street or None, 'city': p.city or None, 'shared': not p.company_id,
        'editable': _bookkeeper(p.env) and p.has_access('write'),
    }


def _partner_vals(env, body, partner=None):
    _check_fields(body, PARTNER_FIELDS)
    vals = {}
    if 'name' in body or not partner:
        vals['name'] = _text(body, 'name')
        if not vals['name']:
            raise BadRequest('Nama mitra wajib diisi')
    if 'vat' in body:
        # NPWP disimpan angka saja (format Coretax); format dicek di bawah
        vals['vat'] = re.sub(r'[\s.\-]', '', body['vat'] or '') or False
    if 'country_id' in body:
        country = body['country_id'] and env['res.country'].browse(int(body['country_id'])).exists()
        if body['country_id'] and not country:
            raise BadRequest('Negara tidak dikenal')
        vals['country_id'] = country.id if country else False
    if 'document_type' in body:
        if body['document_type'] not in DOCUMENT_TYPES:
            raise BadRequest('document_type harus TIN, NIK, Passport atau Other')
        vals['l10n_id_buyer_document_type'] = body['document_type']
    if 'document_number' in body:
        vals['l10n_id_buyer_document_number'] = _text(body, 'document_number')
    if 'kode_transaksi' in body:
        if body['kode_transaksi'] not in dict(TAX_TRANSACTION_CODE):
            raise BadRequest('kode_transaksi tidak dikenal')
        vals['l10n_id_kode_transaksi'] = body['kode_transaksi']
    for key in ('email', 'phone', 'street', 'city'):
        if key in body:
            vals[key] = _text(body, key)
    # Odoo hanya memeriksa NPWP bila negara mitra terisi (banyak mitra lama tanpa negara), jadi format Coretax dicek di sini
    country = env['res.country'].browse(vals['country_id']) if 'country_id' in vals else partner and partner.country_id
    vat = vals['vat'] if 'vat' in vals else partner and partner.vat
    if vat and (not country or country.code == 'ID') and not re.fullmatch(r'\d{15}|\d{16}', vat):
        raise BadRequest('NPWP harus 15 atau 16 angka')
    return vals


def _client_taxes(env, company, ids, use):
    taxes = env['account.tax'].search([('id', 'in', ids or []), ('company_id', '=', company.id),
                                       ('type_tax_use', '=', use)])
    if len(taxes) != len(set(ids or [])):
        raise BadRequest(f'Pajak {"penjualan" if use == "sale" else "pembelian"} tidak dikenal di klien ini')
    return taxes


def _product(p, company):
    tmpl = p.product_tmpl_id
    mine = lambda taxes: [{'id': t.id, 'name': t.name} for t in taxes if t.company_id == company]  # noqa: E731
    return {
        'id': p.id, 'name': p.name, 'default_code': p.default_code or None, 'type': tmpl.type,
        'is_storable': tmpl.is_storable, 'list_price': tmpl.list_price, 'standard_price': p.standard_price,
        'sale_taxes': mine(tmpl.taxes_id), 'purchase_taxes': mine(tmpl.supplier_taxes_id),
        'shared': not tmpl.company_id,
        # bersama: mengubahnya mengubah semua klien; persediaan: alur stok tetap di Odoo (K1)
        'editable': tmpl.company_id == company and not tmpl.is_storable and _bookkeeper(p.env) and p.has_access('write'),
    }


def _product_vals(env, company, body, creating):
    _check_fields(body, PRODUCT_FIELDS)
    vals = {}
    if 'name' in body or creating:
        vals['name'] = _text(body, 'name')
        if not vals['name']:
            raise BadRequest('Nama produk wajib diisi')
    if 'default_code' in body:
        vals['default_code'] = _text(body, 'default_code')
    if 'type' in body or creating:
        if body.get('type', 'service') not in ('service', 'consu'):
            raise BadRequest('type harus service atau consu (barang persediaan dikelola di Odoo)')
        vals.update(type=body.get('type', 'service'), is_storable=False)
    for key in ('list_price', 'standard_price'):
        if key in body:
            try:
                vals[key] = float(body[key] or 0)
            except (TypeError, ValueError):
                raise BadRequest(f'{key} harus angka')
            if vals[key] < 0:
                raise BadRequest(f'{key} tidak boleh negatif')
    if 'sale_tax_ids' in body:
        vals['taxes_id'] = [Command.set(_client_taxes(env, company, body['sale_tax_ids'], 'sale').ids)]
    if 'purchase_tax_ids' in body:
        vals['supplier_taxes_id'] = [Command.set(_client_taxes(env, company, body['purchase_tax_ids'], 'purchase').ids)]
    return vals


def _bookkeeper(env):
    return env.user.has_group('account.group_account_user')  # PRD §3


def _require(records, operation):
    """records = model kosong (create) atau record yang diubah (write: record rule ikut diperiksa) -> 403."""
    if not _bookkeeper(records.env):
        raise Forbidden('Mengubah data induk hanya untuk grup Bookkeeper (Show Full Accounting Features) di Odoo.')
    records.check_access(operation)


def _search(env, model, domain, fields_):
    if q := _arg('q'):
        domain = domain + ['|'] * (len(fields_) - 1) + [(f, 'ilike', q) for f in fields_]
    limit = min(max(_int('limit', 50), 1), SEARCH_LIMIT_MAX)
    return env[model].search(domain, limit=limit, order='name, id'), env[model].search_count(domain)


class ConsultantMasterApi(http.Controller):

    @http.route(CLIENT + '/form-options', type='json2', auth='user', methods=['GET'], readonly=True)
    def form_options(self, client_id):
        """Pilihan untuk form: pajak aktif klien, negara, jurnal, cost center, kode transaksi & jenis dokumen pembeli."""
        env, company = _client(client_id)
        taxes = env['account.tax'].search([('company_id', '=', company.id), ('type_tax_use', 'in', ('sale', 'purchase'))],
                                          order='type_tax_use, sequence, name')
        return {
            'taxes': [{'id': t.id, 'name': t.name, 'use': t.type_tax_use, 'amount': t.amount,
                       'kind': t.l10n_id_tax_type or None} for t in taxes],
            'countries': [{'id': c.id, 'name': c.name, 'code': c.code} for c in env['res.country'].search([])],
            'journals': [{'id': j.id, 'name': j.name, 'code': j.code, 'type': j.type,
                          'default_account_id': j.default_account_id.id or None}
                         for j in env['account.journal'].search([('company_id', '=', company.id)], order='sequence, id')
                         - system_journals(company)],
            'analytic_accounts': [{'id': a.id, 'name': a.name} for a in env['account.analytic.account'].search(
                [('company_id', 'in', (False, company.id))], order='name')],
            'fiscal_groups': [{'value': v, 'label': label, 'life': FISCAL_LIFE[v]} for v, label in FISCAL_GROUPS],
            'kode_transaksi': [{'value': v, 'label': f'{v} {KODE_TRANSAKSI.get(v, label)}'}
                               for v, label in TAX_TRANSACTION_CODE],
            'document_types': [{'value': v, 'label': DOCUMENT_TYPE_LABELS[v]} for v in DOCUMENT_TYPES],
        }

    # -- Mitra ---------------------------------------------------------------
    @http.route(CLIENT + '/partners', type='json2', auth='user', methods=['GET', 'POST'])
    def partners(self, client_id, **body):
        """GET ?q=&limit=: mitra klien (nama, NPWP, email). POST: mitra baru milik klien."""
        env, company = _client(client_id)
        Partner = env['res.partner']
        if request.httprequest.method == 'GET':
            found, total = _search(env, 'res.partner', _partner_domain(company), ('name', 'vat', 'email'))
            return {'total': total, 'can_create': _bookkeeper(env) and Partner.has_access('create'),
                    'partners': [_partner(p) for p in found]}
        _require_json()
        _require(Partner, 'create')
        vals = _partner_vals(env, body)
        vals.setdefault('country_id', env.ref('base.id').id)
        return _partner(Partner.create({**vals, 'company_id': company.id}))

    @http.route(CLIENT + '/partners/<int:partner_id>', type='json2', auth='user', methods=['GET', 'PATCH'])
    def partner(self, client_id, partner_id, **body):
        env, company = _client(client_id)
        partner = env['res.partner'].search([('id', '=', partner_id), *_partner_domain(company)])
        if not partner:
            raise NotFound('Mitra tidak ditemukan')
        if request.httprequest.method == 'PATCH':
            _require_json()
            _require(partner, 'write')
            partner.write(_partner_vals(env, body, partner))
        return _partner(partner)

    # -- Produk & jasa -------------------------------------------------------
    @http.route(CLIENT + '/products', type='json2', auth='user', methods=['GET', 'POST'])
    def products(self, client_id, **body):
        """GET ?q=&limit=: produk/jasa yang bisa dipakai klien. POST: jasa / barang non-persediaan milik klien."""
        env, company = _client(client_id)
        Product = env['product.product']
        if request.httprequest.method == 'GET':
            found, total = _search(env, 'product.product', [('company_id', 'in', (False, company.id))],
                                   ('name', 'default_code'))
            return {'total': total, 'can_create': _bookkeeper(env) and Product.has_access('create'),
                    'products': [_product(p, company) for p in found]}
        _require_json()
        _require(Product, 'create')
        return _product(Product.create({**_product_vals(env, company, body, creating=True), 'company_id': company.id}),
                        company)

    @http.route(CLIENT + '/products/<int:product_id>', type='json2', auth='user', methods=['PATCH'])
    def product(self, client_id, product_id, **body):
        _require_json()
        env, company = _client(client_id)
        product = env['product.product'].search([('id', '=', product_id), ('company_id', 'in', (False, company.id))])
        if not product:
            raise NotFound('Produk tidak ditemukan')
        _require(product, 'write')
        if not _product(product, company)['editable']:
            raise UserError('Produk ini dipakai bersama semua klien atau produk persediaan; ubah di Odoo.')
        product.write(_product_vals(env, company, body, creating=False))
        return _product(product, company)
