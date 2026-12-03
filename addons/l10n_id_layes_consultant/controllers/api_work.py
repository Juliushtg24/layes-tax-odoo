# -*- coding: utf-8 -*-
"""Endpoint kerja konsultan: checklist lapor SPT Masa, catatan tim per klien, tutup buku (lock date).
Konvensi sama dengan api.py: json2, auth user, tanpa sudo kecuali lock date (lihat lock_dates)."""
import base64
import binascii
from datetime import date

from dateutil.relativedelta import relativedelta
from werkzeug.exceptions import BadRequest, Forbidden, NotFound

from odoo import fields, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request
from odoo.http.stream import content_disposition

from odoo.addons.l10n_id_layes.wizard.financial_report import BULAN

from ..models.client_vault import DOCUMENT_KINDS
from ..models.consultant import ANNUAL_CODE, OBLIGATION_CODES, YEAR_END_CODES
from .api import CLIENT, _client, _filing, _holidays, _int, _obligations, _period, _require_json, _today

FILING_FIELDS = {'period', 'obligation', 'report_date', 'bpe_number', 'ntpn', 'payment_date', 'note', 'attachment'}
NOTE_FIELDS = {'body', 'pinned'}
LOCK_FIELDS = ('fiscalyear_lock_date', 'tax_lock_date')
MAX_ATTACHMENT = 10 * 1024 * 1024  # 10 MB setelah decode
ATTACHMENT_TYPES = {'application/pdf', 'image/png', 'image/jpeg'}


def _check_fields(body, allowed):
    unknown = set(body) - allowed
    if unknown:
        raise BadRequest('Field tidak dikenal: %s' % ', '.join(sorted(unknown)))


def _to_date(value, name, required=False):
    if value in (None, ''):
        if required:
            raise BadRequest(f'{name} wajib diisi')
        return False
    try:
        return fields.Date.to_date(value)
    except ValueError:
        raise BadRequest(f'{name} harus tanggal YYYY-MM-DD')


def _decode_attachment(payload):
    """payload {name, mimetype, data(base64)} -> nilai ir.attachment (divalidasi sebelum menulis apa pun)."""
    if not isinstance(payload, dict) or not payload.get('data') or not payload.get('name'):
        raise BadRequest('attachment harus {name, mimetype, data (base64)}')
    if payload.get('mimetype') not in ATTACHMENT_TYPES:
        raise BadRequest('Berkas harus PDF, PNG atau JPG')
    try:
        raw = base64.b64decode(payload['data'], validate=True)
    except (binascii.Error, ValueError):
        raise BadRequest('attachment.data bukan base64')
    if len(raw) > MAX_ATTACHMENT:
        raise BadRequest('Berkas maksimal 10 MB')
    return {'name': payload['name'][:200], 'raw': raw, 'mimetype': payload['mimetype']}


def _attach(env, filing, vals):
    """Pasang lampiran baru (vals dari _decode_attachment) atau hapus (vals None); lampiran lama dihapus."""
    old = filing.attachment_id
    filing.attachment_id = vals and env['ir.attachment'].create({
        **vals, 'res_model': filing._name, 'res_id': filing.id, 'company_id': filing.company_id.id})
    old.unlink()


def _filing_vals(body, company):
    _check_fields(body, FILING_FIELDS)
    vals = {}
    if 'period' in body:
        try:
            vals['period'] = date(int(body['period'][:4]), int(body['period'][5:7]), 1)
        except (TypeError, ValueError):
            raise BadRequest('period harus YYYY-MM')
    if 'obligation' in body:
        if body['obligation'] not in dict(OBLIGATION_CODES):
            raise BadRequest('obligation tidak dikenal')
        if body['obligation'] == 'ppn' and not company.l10n_id_pkp:
            raise UserError('Klien bukan PKP, jadi tidak ada SPT Masa PPN.')
        vals['obligation'] = body['obligation']
        if vals['obligation'] == ANNUAL_CODE and vals.get('period') \
                and vals['period'] != company._l10n_id_layes_year_end(vals['period']):
            raise BadRequest('SPT Tahunan dicatat di masa terakhir tahun buku')
    if 'report_date' in body:
        vals['report_date'] = _to_date(body['report_date'], 'report_date', required=True)
    if 'payment_date' in body:
        vals['payment_date'] = _to_date(body['payment_date'], 'payment_date')
    for key in ('bpe_number', 'ntpn', 'note'):
        if key in body:
            vals[key] = (body[key] or '').strip() or False
    return vals


def _note(rec, user):
    return {
        'id': rec.id, 'body': rec.body, 'pinned': rec.pinned,
        'author': {'id': rec.create_uid.id, 'name': rec.create_uid.name}, 'created': rec.create_date,
        'updated': rec.write_date if rec.write_date and rec.write_date != rec.create_date else None,
        'can_edit': rec.create_uid == user or user.has_group('account.group_account_manager'),
    }


def _require_bookkeeper(env):
    if not env.user.has_group('account.group_account_user'):
        raise Forbidden('Dokumen dan akun klien hanya untuk konsultan (grup Accounting).')


def _get(env, model, record_id, company, label):
    rec = env[model].search([('id', '=', record_id), ('company_id', '=', company.id)])
    if not rec:
        raise NotFound(f'{label} tidak ditemukan')
    return rec


class ConsultantWorkApi(http.Controller):

    # -- Checklist lapor SPT Masa ------------------------------------------
    @http.route(CLIENT + '/filings', type='json2', auth='user', methods=['GET', 'POST'])
    def filings(self, client_id, **body):
        """GET ?year=: per masa (Jan-Des) setiap kewajiban: status setor (buku besar) + status lapor dan bukti.
        POST {period, obligation, report_date, bpe_number?, ntpn?, payment_date?, note?, attachment?}: tandai
        SPT Masa sudah dilapor (butuh grup Accounting/Bookkeeper)."""
        env, company = _client(client_id)
        if request.httprequest.method == 'POST':
            _require_json()
            payload = body.pop('attachment', None)
            attachment = _decode_attachment(payload) if payload is not None else None
            vals = _filing_vals(body, company)
            missing = {'period', 'obligation', 'report_date'} - set(vals)
            if missing:
                raise BadRequest('Wajib diisi: %s' % ', '.join(sorted(missing)))
            filing = env['l10n_id_layes.tax.filing'].create({**vals, 'company_id': company.id})
            if attachment:
                _attach(env, filing, attachment)
            return _filing(filing)

        today = _today(env)
        year = _int('year', today.year)
        holidays = _holidays(env, company, date(year, 1, 1), date(year + 1, 2, 28))
        months = []
        for m in range(1, 13):
            start = date(year, m, 1)
            end = start + relativedelta(months=1, days=-1)
            months.append({
                'month': start.strftime('%Y-%m'), 'label': BULAN[m - 1], 'ended': end < today,
                'obligations': _obligations(env, company, start, end, None, holidays, carry_annual=False)
                if start <= today else [],
            })
        return {'year': year, 'today': today, 'months': months}

    @http.route(CLIENT + '/filings/<int:filing_id>', type='json2', auth='user', methods=['PATCH', 'DELETE'])
    def filing(self, client_id, filing_id, **body):
        """PATCH: ubah data lapor (attachment: objek baru menggantikan, null menghapus). DELETE: batalkan tanda
        lapor beserta lampirannya."""
        _require_json()
        env, company = _client(client_id)
        rec = _get(env, 'l10n_id_layes.tax.filing', filing_id, company, 'Data lapor SPT')
        if request.httprequest.method == 'DELETE':
            rec.unlink()
            return {'id': filing_id, 'deleted': True}
        has_attachment = 'attachment' in body
        payload = body.pop('attachment', None)
        attachment = _decode_attachment(payload) if payload is not None else None
        vals = _filing_vals(body, company)
        if {'period', 'obligation'} & set(vals):
            raise BadRequest('Masa dan jenis SPT tidak bisa diubah; hapus lalu tandai ulang.')
        rec.write(vals)
        if has_attachment:
            _attach(env, rec, attachment)
        return _filing(rec)

    @http.route(CLIENT + '/filings/<int:filing_id>/attachment', type='http', auth='user', methods=['GET'],
                readonly=True)
    def filing_attachment(self, client_id, filing_id, **_kw):
        """Unduh bukti lapor (link biasa)."""
        env, company = _client(client_id)
        rec = _get(env, 'l10n_id_layes.tax.filing', filing_id, company, 'Data lapor SPT')
        attachment = rec.attachment_id
        if not attachment:
            raise NotFound('Belum ada bukti lapor')
        return request.make_response(attachment.raw.content, [
            ('Content-Type', attachment.mimetype or 'application/octet-stream'),
            ('Content-Disposition', content_disposition(attachment.name, 'inline'))])

    # -- Pajak yang ditangani ----------------------------------------------
    @http.route(CLIENT + '/tax-plan', type='json2', auth='user', methods=['GET', 'PUT'])
    def tax_plan(self, client_id, **body):
        """GET ?period=: pilihan pajak klien di masa itu. PUT {period, codes, once}: ganti daftarnya, hanya untuk masa
        itu (once) atau mulai masa itu dan seterusnya. Data lapor yang sudah dicatat tidak berubah."""
        env, company = _client(client_id)
        Plan = env['l10n_id_layes.tax.plan']
        if request.httprequest.method == 'PUT':
            _require_json()
            _check_fields(body, {'period', 'codes', 'once'})
            codes = body.get('codes')
            if not isinstance(codes, list) or not set(codes) <= set(dict(OBLIGATION_CODES)):
                raise BadRequest('codes harus daftar kode pajak yang dikenal')
            start, _end = _period(env)
            once = bool(body.get('once'))
            plans = Plan.search([('company_id', '=', company.id), ('period', '=', start)])
            # Pilihan "seterusnya" juga berlaku di masa ini, jadi pengecualian satu masa yang lama dibuang.
            plans.filtered(lambda p: p.once or not once).unlink()
            Plan.create({'company_id': company.id, 'period': start, 'once': once, 'codes': ','.join(sorted(set(codes)))})
        else:
            start, _end = _period(env)
        plans = Plan.search([('company_id', '=', company.id), ('period', '<=', start)])
        active = company._l10n_id_layes_tax_codes(start)
        recurring = company._l10n_id_layes_recurring_codes(plans)
        return {
            'period': start.strftime('%Y-%m'), 'once': any(p.once and p.period == start for p in plans),
            'taxes': [{'code': code, 'label': label, 'active': code in active, 'recurring': code in recurring,
                       'year_end': code in YEAR_END_CODES or code == ANNUAL_CODE}
                      for code, label in OBLIGATION_CODES if code != 'ppn' or company.l10n_id_pkp],
        }

    # -- Dokumen perusahaan --------------------------------------------------
    @http.route(CLIENT + '/company-documents', type='json2', auth='user', methods=['GET', 'POST'])
    def company_documents(self, client_id, **body):
        """GET: daftar dokumen perusahaan. POST {kind, attachment {name, mimetype, data}}: unggah."""
        env, company = _client(client_id)
        _require_bookkeeper(env)
        Document = env['l10n_id_layes.client.document']
        if request.httprequest.method == 'POST':
            _require_json()
            _check_fields(body, {'kind', 'attachment'})
            if body.get('kind') not in dict(DOCUMENT_KINDS):
                raise BadRequest('kind tidak dikenal')
            vals = _decode_attachment(body.get('attachment'))
            doc = Document.create({'company_id': company.id, 'kind': body['kind'], 'name': vals['name']})
            doc.attachment_id = env['ir.attachment'].create({
                **vals, 'res_model': doc._name, 'res_id': doc.id, 'company_id': company.id})
        return {
            'kinds': [{'value': v, 'label': label} for v, label in DOCUMENT_KINDS],
            'documents': [{'id': d.id, 'kind': d.kind, 'name': d.name, 'size': d.attachment_id.file_size,
                           'uploaded': d.create_date, 'by': d.create_uid.name}
                          for d in Document.search([('company_id', '=', company.id)])],
        }

    @http.route(CLIENT + '/company-documents/<int:document_id>', type='json2', auth='user', methods=['DELETE'])
    def delete_company_document(self, client_id, document_id):
        _require_json()
        env, company = _client(client_id)
        _require_bookkeeper(env)
        _get(env, 'l10n_id_layes.client.document', document_id, company, 'Dokumen').unlink()
        return {'id': document_id, 'deleted': True}

    @http.route(CLIENT + '/company-documents/<int:document_id>/file', type='http', auth='user', methods=['GET'],
                readonly=True)
    def company_document_file(self, client_id, document_id, **_kw):
        env, company = _client(client_id)
        _require_bookkeeper(env)
        doc = _get(env, 'l10n_id_layes.client.document', document_id, company, 'Dokumen')
        return request.make_response(doc.attachment_id.raw.content, [
            ('Content-Type', doc.attachment_id.mimetype or 'application/octet-stream'),
            ('Content-Disposition', content_disposition(doc.name))])

    # -- Catatan tim -------------------------------------------------------
    @http.route(CLIENT + '/notes', type='json2', auth='user', methods=['GET', 'POST'])
    def notes(self, client_id, **body):
        """GET: catatan klien (disematkan dulu, terbaru dulu). POST {body, pinned?}: tambah catatan."""
        env, company = _client(client_id)
        Note = env['l10n_id_layes.client.note']
        if request.httprequest.method == 'GET':
            return {'notes': [_note(n, env.user) for n in Note.search([('company_id', '=', company.id)])]}
        _require_json()
        _check_fields(body, NOTE_FIELDS)
        text = (body.get('body') or '').strip()
        if not text:
            raise BadRequest('Catatan tidak boleh kosong')
        return _note(Note.create({'company_id': company.id, 'body': text, 'pinned': bool(body.get('pinned'))}),
                     env.user)

    @http.route(CLIENT + '/notes/<int:note_id>', type='json2', auth='user', methods=['PATCH', 'DELETE'])
    def note(self, client_id, note_id, **body):
        """PATCH {body?, pinned?} / DELETE. Isi catatan hanya bisa diubah/dihapus penulisnya atau Accounting
        Administrator; semat/lepas semat boleh siapa saja yang bisa menulis catatan."""
        _require_json()
        env, company = _client(client_id)
        rec = _get(env, 'l10n_id_layes.client.note', note_id, company, 'Catatan')
        owner = rec.create_uid == env.user or env.user.has_group('account.group_account_manager')
        if request.httprequest.method == 'DELETE':
            if not owner:
                raise AccessError('Hanya penulis catatan atau Accounting Administrator yang bisa menghapusnya.')
            rec.unlink()
            return {'id': note_id, 'deleted': True}
        _check_fields(body, NOTE_FIELDS)
        vals = {}
        if 'body' in body:
            if not owner:
                raise AccessError('Hanya penulis catatan atau Accounting Administrator yang bisa mengubah isinya.')
            vals['body'] = (body['body'] or '').strip()
            if not vals['body']:
                raise BadRequest('Catatan tidak boleh kosong')
        if 'pinned' in body:
            vals['pinned'] = bool(body['pinned'])
        rec.write(vals)
        return _note(rec, env.user)

    # -- Tutup buku --------------------------------------------------------
    @http.route(CLIENT + '/lock-dates', type='json2', auth='user', methods=['PATCH'])
    def lock_dates(self, client_id, **body):
        """PATCH {fiscalyear_lock_date?, tax_lock_date?}: YYYY-MM-DD atau null (buka kunci).

        Hanya Accounting Administrator. res.company di Community hanya boleh ditulis Administration/Settings,
        jadi setelah cek grup kedua field ini ditulis dengan sudo (validasi lock date Odoo tetap berjalan).
        Ditolak bila masih ada entri draft sampai tanggal kunci: entri itu tidak akan bisa diposting di masanya."""
        _require_json()
        env, company = _client(client_id)
        if not env.user.has_group('account.group_account_manager'):
            raise Forbidden('Tutup buku hanya untuk grup Accounting Administrator di Odoo.')
        _check_fields(body, set(LOCK_FIELDS))
        if not body:
            raise BadRequest('Isi fiscalyear_lock_date dan/atau tax_lock_date')
        vals = {k: _to_date(body[k], k) for k in LOCK_FIELDS if k in body}
        latest = max([d for d in vals.values() if d] or [None], key=lambda d: d or date.min)
        if latest:
            if latest >= _today(env):
                raise UserError('Tanggal kunci harus sebelum hari ini.')
            drafts = env['account.move'].search_count(
                [('company_id', '=', company.id), ('state', '=', 'draft'), ('date', '<=', latest)])
            if drafts:
                raise UserError(f'Masih ada {drafts} dokumen draft bertanggal sampai {latest.strftime("%d/%m/%Y")}. '
                                'Posting atau hapus dulu di Odoo sebelum mengunci periode ini.')
        company.sudo().write(vals)
        return {'lock_date': company.fiscalyear_lock_date, 'tax_lock_date': company.tax_lock_date}

    # -- Lapor SPT dipantau sejak ---------------------------------------
    @http.route(CLIENT + '/filing-since', type='json2', auth='user', methods=['PATCH'])
    def filing_since(self, client_id, **body):
        """PATCH {since: "YYYY-MM" | null}: masa pertama yang lapor SPT-nya dicatat di aplikasi ini. Masa sebelumnya
        berstatus lapor `luar` (tidak dipantau), bukan terlambat. Hanya Accounting Administrator; ditulis dengan
        sudo seperti lock date karena res.company hanya boleh ditulis Administration/Settings."""
        _require_json()
        env, company = _client(client_id)
        if not env.user.has_group('account.group_account_manager'):
            raise Forbidden('Mengatur masa pantau lapor SPT hanya untuk grup Accounting Administrator di Odoo.')
        _check_fields(body, {'since'})
        if 'since' not in body:
            raise BadRequest('Isi since (YYYY-MM) atau null')
        since = False
        if body['since']:
            since = _to_date(f"{body['since']}-01" if len(str(body['since'])) == 7 else body['since'], 'since')
            since = since.replace(day=1)
            if since > _today(env):
                raise UserError('Masa pantau tidak boleh di masa depan.')
        company.sudo().write({'l10n_id_layes_filing_since': since})
        return {'filing_since': company.l10n_id_layes_filing_since}
