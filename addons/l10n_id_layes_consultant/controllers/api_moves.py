# -*- coding: utf-8 -*-
"""Dokumen akuntansi dari frontend (docs/prd-input-frontend.md fase 1): faktur, tagihan, retur, jurnal (kas/bank &
jurnal umum), pembayaran.

Logika akuntansi tetap milik Odoo: endpoint hanya memvalidasi bahwa setiap id milik klien lalu menyusun nilai ORM.
Pratinjau memakai account.move.new(vals).tax_totals (spike S1: cocok 202/202 dengan dokumen tersimpan), jadi baris yang
hanya berisi produk mendapat akun, pajak dan harga default dari Odoo sendiri. Tanpa sudo; tulis butuh Bookkeeper.
"""
from werkzeug.exceptions import BadRequest, Forbidden, NotFound

from odoo import Command, http
from odoo.exceptions import UserError
from odoo.http import request

from .api import CLIENT, _client, _require_json
from .api_books import MOVE_TYPES
from .api_master import _partner_domain, system_journals
from .api_work import _check_fields, _to_date

INVOICE_TYPES = {'out_invoice': 'sale', 'out_refund': 'sale', 'in_invoice': 'purchase', 'in_refund': 'purchase'}
HEADER_FIELDS = {'move_type', 'journal_id', 'partner_id', 'invoice_date', 'date', 'invoice_date_due', 'ref', 'narration',
                 'kode_transaksi', 'reversed_entry_id', 'lines', 'post'}
INVOICE_LINE_FIELDS = {'product_id', 'name', 'account_id', 'quantity', 'price_unit', 'discount', 'tax_ids',
                       'analytic_account_id'}
ENTRY_LINE_FIELDS = {'account_id', 'partner_id', 'name', 'debit', 'credit', 'analytic_account_id'}
PAYMENT_FIELDS = {'journal_id', 'date', 'amount', 'memo'}


# ----------------------------------------------------------------------
# Validasi: setiap id harus milik klien
# ----------------------------------------------------------------------
def _one(env, model, value, domain, label):
    try:
        rec = env[model].search([('id', '=', int(value)), *domain])
    except (TypeError, ValueError):
        raise BadRequest(f'{label} harus id angka')
    if not rec:
        raise BadRequest(f'{label} tidak dikenal di klien ini')
    return rec


def _number(value, label, minimum=0.0):
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        raise BadRequest(f'{label} harus angka')
    if n < minimum:
        raise BadRequest(f'{label} tidak boleh kurang dari {minimum:g}')
    return n


def _analytic(env, company, value):
    if not value:
        return False
    rec = _one(env, 'account.analytic.account', value, [('company_id', 'in', (False, company.id))], 'Cost center')
    return {str(rec.id): 100}


def _account(env, company, value, label='Akun'):
    return _one(env, 'account.account', value, [('company_ids', 'in', company.id)], label)


def _invoice_line(env, company, line, use):
    """Hanya kunci yang dikirim yang dipakai: baris berisi produk saja diisi default oleh Odoo (akun, pajak, harga)."""
    if not isinstance(line, dict):
        raise BadRequest('Setiap baris harus objek')
    _check_fields(line, INVOICE_LINE_FIELDS)
    vals = {}
    if line.get('product_id'):
        product = _one(env, 'product.product', line['product_id'], [('company_id', 'in', (False, company.id))], 'Produk')
        if product.is_storable:
            raise UserError(f'{product.display_name} adalah barang persediaan; faktur/tagihan barang persediaan dibuat '
                            'di Odoo lewat pesanan penjualan/pembelian.')
        vals['product_id'] = product.id
    elif not (line.get('name') or '').strip():
        raise BadRequest('Setiap baris butuh produk atau keterangan')
    if 'name' in line and (line['name'] or '').strip():
        vals['name'] = line['name'].strip()
    if line.get('account_id'):
        vals['account_id'] = _account(env, company, line['account_id']).id
    if 'quantity' in line:
        vals['quantity'] = _number(line['quantity'], 'Kuantitas', 0.0001)
    if 'price_unit' in line:
        vals['price_unit'] = _number(line['price_unit'], 'Harga')
    if 'discount' in line:
        vals['discount'] = _number(line['discount'], 'Diskon')
        if vals['discount'] > 100:
            raise BadRequest('Diskon maksimal 100%')
    if 'tax_ids' in line:
        ids = line['tax_ids'] or []
        taxes = env['account.tax'].search([('id', 'in', ids), ('company_id', '=', company.id), ('type_tax_use', '=', use)])
        if len(taxes) != len(set(ids)):
            raise BadRequest(f'Pajak {"penjualan" if use == "sale" else "pembelian"} tidak dikenal di klien ini')
        vals['tax_ids'] = [Command.set(taxes.ids)]
    if 'analytic_account_id' in line:
        vals['analytic_distribution'] = _analytic(env, company, line['analytic_account_id'])
    return vals


def _entry_line(env, company, line):
    if not isinstance(line, dict):
        raise BadRequest('Setiap baris harus objek')
    _check_fields(line, ENTRY_LINE_FIELDS)
    debit, credit = _number(line.get('debit'), 'Debit'), _number(line.get('credit'), 'Kredit')
    if debit and credit:
        raise BadRequest('Satu baris jurnal hanya debit atau kredit')
    vals = {'account_id': _account(env, company, line.get('account_id')).id, 'debit': debit, 'credit': credit,
            'name': (line.get('name') or '').strip() or False,
            'analytic_distribution': _analytic(env, company, line.get('analytic_account_id'))}
    if line.get('partner_id'):
        vals['partner_id'] = _one(env, 'res.partner', line['partner_id'], _partner_domain(company), 'Mitra').id
    return vals


def _move_vals(env, company, body, move=None):
    """Body form -> vals account.move. move = dokumen draft yang diubah (jenis tidak bisa diganti)."""
    _check_fields(body, HEADER_FIELDS)
    move_type = move.move_type if move else body.get('move_type')
    if move_type not in (*INVOICE_TYPES, 'entry'):
        raise BadRequest('move_type harus out_invoice, out_refund, in_invoice, in_refund atau entry')
    use = INVOICE_TYPES.get(move_type)
    vals = {} if move else {'move_type': move_type, 'company_id': company.id}
    if body.get('journal_id'):
        journal_types = (use,) if use else ('general', 'cash', 'bank')
        vals['journal_id'] = _one(env, 'account.journal', body['journal_id'], [
            ('company_id', '=', company.id), ('type', 'in', journal_types),
            ('id', 'not in', system_journals(company).ids)], 'Jurnal').id
    elif not move and not use:
        raise BadRequest('Jurnal wajib diisi')
    for key in ('ref', 'narration'):
        if key in body:
            vals[key] = (body[key] or '').strip() or False
    if use:
        if 'partner_id' in body:
            vals['partner_id'] = body['partner_id'] and _one(
                env, 'res.partner', body['partner_id'], _partner_domain(company), 'Mitra').id
        for key in ('invoice_date', 'invoice_date_due', 'date'):
            if key in body:
                vals[key] = _to_date(body[key], key)
        if body.get('kode_transaksi') and move_type in ('out_invoice', 'out_refund'):
            vals['l10n_id_kode_transaksi'] = body['kode_transaksi']
        if body.get('reversed_entry_id'):
            if move_type not in ('out_refund', 'in_refund'):
                raise BadRequest('reversed_entry_id hanya untuk retur')
            origin_type = 'out_invoice' if move_type == 'out_refund' else 'in_invoice'
            vals['reversed_entry_id'] = _one(env, 'account.move', body['reversed_entry_id'], [
                ('company_id', '=', company.id), ('move_type', '=', origin_type), ('state', '=', 'posted')],
                'Dokumen asal retur').id
    elif 'date' in body or not move:
        vals['date'] = _to_date(body.get('date'), 'date', required=True)
    if 'lines' in body or not move:
        lines = body.get('lines') or []
        if not isinstance(lines, list) or not lines:
            raise BadRequest('Isi minimal satu baris')
        if use:
            commands = [Command.create(_invoice_line(env, company, line, use)) for line in lines]
            vals['invoice_line_ids'] = ([Command.clear()] if move else []) + commands
        else:
            commands = [Command.create(_entry_line(env, company, line)) for line in lines]
            vals['line_ids'] = ([Command.clear()] if move else []) + commands
    return vals


# ----------------------------------------------------------------------
# Serialisasi
# ----------------------------------------------------------------------
def _ref(rec, *fnames):
    rec = rec._origin if rec else rec  # record baru (pratinjau) membawa NewId
    return {'id': rec.id, **{f: rec[f] for f in fnames}} if rec else None


def _totals(move):
    """tax_totals Odoo. base = dasar pengenaan per kelompok pajak: l10n_id mengecilkannya ke 11/12 untuk PPN non-mewah
    (DPP nilai lain) dan menambah " (on DPP)" berbahasa Inggris ke nama; nama dikembalikan, DPP-nya dikirim sendiri."""
    t = move.tax_totals or {}
    return {
        'untaxed': t.get('base_amount', 0.0), 'tax': t.get('tax_amount', 0.0), 'total': t.get('total_amount', 0.0),
        'taxes': [{'name': g['group_name'].removesuffix(' (on DPP)'), 'amount': g['tax_amount'],
                   'base': g.get('display_base_amount') if g.get('display_base_amount') is not False else None}
                  for sub in t.get('subtotals', []) for g in sub.get('tax_groups', [])],
    }


def _analytic_id(line):
    dist = line.analytic_distribution or {}
    return int(next(iter(dist)).split(',')[0]) if dist else None


def _invoice_lines(move):
    return [{
        'id': line._origin.id or None, 'product': _ref(line.product_id, 'display_name'), 'name': line.name or '',
        'account': _ref(line.account_id, 'code', 'name'), 'quantity': line.quantity, 'price_unit': line.price_unit,
        'discount': line.discount, 'tax_ids': line.tax_ids._origin.ids, 'analytic_account_id': _analytic_id(line),
        'subtotal': line.price_subtotal,
    } for line in move.invoice_line_ids if line.display_type == 'product']


def _detail(move):
    env = move.env
    bookkeeper = env.user.has_group('account.group_account_user')
    invoice = move.move_type in INVOICE_TYPES
    generated = move.origin_payment_id or move.statement_line_id
    return {
        'id': move.id, 'name': move.name if move.name and move.name != '/' else None, 'move_type': move.move_type,
        'type_label': MOVE_TYPES.get(move.move_type, move.move_type), 'state': move.state,
        'journal': _ref(move.journal_id, 'name', 'code', 'type'), 'partner': _ref(move.partner_id, 'name'),
        'date': move.date, 'invoice_date': move.invoice_date or None, 'invoice_date_due': move.invoice_date_due or None,
        'ref': move.ref or '', 'narration': move.narration and str(move.narration) or '',
        'kode_transaksi': move.l10n_id_kode_transaksi or None,
        'reversed_entry': _ref(move.reversed_entry_id, 'name'),
        'payment_state': move.payment_state if invoice else None,
        'residual': move.amount_residual if invoice else None,
        'totals': _totals(move) if invoice else None,
        'lines': _invoice_lines(move) if invoice else [{
            'id': line.id, 'account': _ref(line.account_id, 'code', 'name'), 'partner': _ref(line.partner_id, 'name'),
            'name': line.name or '', 'debit': line.debit, 'credit': line.credit, 'analytic_account_id': _analytic_id(line),
        } for line in move.line_ids],
        # jurnal pembayaran / mutasi bank diubah lewat pembayarannya, bukan barisnya
        'generated': bool(generated),
        'editable': bookkeeper and move.state == 'draft' and not generated,
        'can_pay': bookkeeper and invoice and move.state == 'posted' and move.payment_state in ('not_paid', 'partial'),
        'can_create_asset': bookkeeper and move.l10n_id_can_create_asset,
        'url': f'/odoo/action-account.action_move_journal_line/{move.id}',
    }


def _get_move(env, company, move_id):
    move = env['account.move'].search([('id', '=', move_id), ('company_id', '=', company.id)])
    if not move:
        raise NotFound('Dokumen tidak ditemukan')
    return move


def _require_bookkeeper(env):
    if not env.user.has_group('account.group_account_user'):
        raise Forbidden('Membuat dan mengubah dokumen hanya untuk grup Bookkeeper (Show Full Accounting Features) di Odoo.')


class ConsultantMovesApi(http.Controller):

    @http.route(CLIENT + '/moves/preview', type='json2', auth='user', methods=['POST'], readonly=True)
    def preview(self, client_id, **body):
        """Total, pajak & nilai default baris faktur/tagihan/retur tanpa menyimpan (account.move.new)."""
        _require_json()
        env, company = _client(client_id)
        if body.get('move_type') not in INVOICE_TYPES:
            raise BadRequest('Pratinjau hanya untuk faktur, tagihan dan retur')
        body = {k: v for k, v in body.items() if k != 'post'}
        move = env['account.move'].new(_move_vals(env, company, body))
        return {'totals': _totals(move), 'lines': _invoice_lines(move)}

    @http.route(CLIENT + '/moves', type='json2', auth='user', methods=['POST'])
    def create(self, client_id, **body):
        """Buat dokumen draft; post=true langsung posting (gagal posting -> 422 dan tidak ada yang tersimpan)."""
        _require_json()
        env, company = _client(client_id)
        _require_bookkeeper(env)
        move = env['account.move'].create(_move_vals(env, company, body))
        move.message_post(body='Dibuat dari aplikasi konsultan')  # ukuran pemakaian (PRD §10)
        if body.get('post'):
            move.action_post()
        return _detail(move)

    @http.route(CLIENT + '/moves/<int:move_id>', type='json2', auth='user', methods=['GET', 'PATCH'])
    def move(self, client_id, move_id, **body):
        """GET: dokumen + baris untuk form. PATCH: ubah draft (lines = ganti semua baris); post=true lalu posting."""
        env, company = _client(client_id)
        move = _get_move(env, company, move_id)
        if request.httprequest.method == 'PATCH':
            _require_json()
            _require_bookkeeper(env)
            if not _detail(move)['editable']:
                raise UserError('Hanya dokumen draft yang dibuat dari faktur, tagihan atau jurnal yang bisa diubah.')
            move.write(_move_vals(env, company, body, move))
            if body.get('post'):
                move.action_post()
        return _detail(move)

    @http.route(CLIENT + '/moves/<int:move_id>/payments', type='json2', auth='user', methods=['POST'])
    def payment(self, client_id, move_id, **body):
        """{journal_id, date, amount, memo?}: catat pembayaran faktur/tagihan terposting (wizard Register Payment)."""
        _require_json()
        env, company = _client(client_id)
        _require_bookkeeper(env)
        _check_fields(body, PAYMENT_FIELDS)
        move = _get_move(env, company, move_id)
        if not _detail(move)['can_pay']:
            raise UserError('Pembayaran hanya untuk faktur/tagihan terposting yang belum lunas.')
        journal = _one(env, 'account.journal', body.get('journal_id'),
                       [('company_id', '=', company.id), ('type', 'in', ('bank', 'cash'))], 'Jurnal kas/bank')
        amount = _number(body.get('amount'), 'Jumlah', 0.01)
        if amount > move.amount_residual + 0.005:
            raise BadRequest('Jumlah melebihi sisa tagihan')  # lebih bayar / selisih: tangani di Odoo
        wizard = env['account.payment.register'].with_context(active_model='account.move', active_ids=move.ids).create({
            'journal_id': journal.id, 'amount': amount,
            'payment_date': _to_date(body.get('date'), 'date', required=True),
            **({'communication': body['memo'].strip()} if (body.get('memo') or '').strip() else {}),
        })
        wizard._create_payments()
        return _detail(move)
