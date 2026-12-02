# -*- coding: utf-8 -*-
"""Impor Excel per jenis dokumen (docs/prd-input-frontend.md fase 3, K3: templat baru, satu sheet, kolom tetap).

Alur: unduh templat (sheet Data + Referensi berisi kode akun/pajak/jurnal klien + Petunjuk) -> unggah -> periksa
(dry run, tidak menyimpan) -> simpan. Simpan hanya bila semua dokumen lolos, dan semua dokumen dibuat sebagai DRAFT
lewat _move_vals fase 1, jadi validasinya sama persis dengan form. Baris dikelompokkan per "No Dokumen".
"""
import base64
import binascii
import io
import re
from collections import OrderedDict
from datetime import date, datetime

import xlsxwriter
from werkzeug.exceptions import BadRequest

from odoo import http
from odoo.exceptions import UserError, ValidationError
from odoo.http import request
from odoo.http.stream import content_disposition

from .api import CLIENT, _arg, _client, _require_json
from .api_coretax import _npwp16, _parse_num, _read_table
from .api_master import _partner_domain, system_journals
from .api_moves import _move_vals, _require_bookkeeper, _totals
from .api_work import _check_fields
from .xlsx import XLSX

MAX_FILE = 5 * 1024 * 1024
MAX_DOCUMENTS = 300
# (kunci, judul kolom di templat, wajib, contoh) per jenis. Judul mengikuti Excel lama bila ada padanannya.
COMMON = [('doc', 'No Dokumen', True, 'INV-001'), ('date', 'Tanggal', True, '2026-11-05')]
INVOICE_COLUMNS = COMMON + [
    ('partner', 'Mitra', True, 'PT Contoh Jaya'), ('npwp', 'NPWP Mitra', False, '0915432876012000'),
    ('ref', 'Referensi', False, 'PO-123 / no. faktur pajak pemasok'), ('due', 'Jatuh Tempo', False, '2026-12-05'),
    ('product', 'Kode Produk', False, 'S10001'), ('name', 'Keterangan', False, 'Jasa servis AC'),
    ('account', 'Akun', False, '45100-00'), ('qty', 'Kuantitas', False, '1'), ('price', 'Harga Satuan', True, '1500000'),
    ('disc_pct', 'Diskon %', False, ''), ('disc_rp', 'Diskon (Rp)', False, ''),
    ('taxes', 'Pajak', False, 'PPN Keluaran 12% (Non-Mewah)'), ('cc', 'Cost Center', False, ''),
]
KINDS = {
    'faktur': {'label': 'Faktur penjualan', 'move_type': 'out_invoice', 'columns': INVOICE_COLUMNS},
    'tagihan': {'label': 'Tagihan pembelian', 'move_type': 'in_invoice', 'columns': INVOICE_COLUMNS},
    'kas': {'label': 'Kas & bank', 'move_type': 'entry', 'columns': COMMON + [
        ('journal', 'Jurnal', True, 'KAS'), ('cash', 'Akun Kas', True, '10100-00'), ('direction', 'Arah', True, 'keluar'),
        ('ref', 'Referensi', False, 'BKK-0012'), ('account', 'Akun Lawan', True, '62010-00'),
        ('partner', 'Mitra', False, ''), ('name', 'Keterangan', False, 'Bensin operasional'),
        ('amount', 'Jumlah', True, '250000'), ('cc', 'Cost Center', False, '')]},
    'jurnal': {'label': 'Jurnal umum / saldo awal', 'move_type': 'entry', 'columns': COMMON + [
        ('journal', 'Jurnal', True, 'MISC'), ('ref', 'Referensi', False, 'Penyesuaian akhir bulan'),
        ('account', 'Akun', True, '61050-00'), ('partner', 'Mitra', False, ''), ('name', 'Keterangan', False, ''),
        ('debit', 'Debit', False, '500000'), ('credit', 'Kredit', False, ''), ('cc', 'Cost Center', False, '')]},
}
NO_TAX = {'tanpa', 'tanpa pajak', '-', '0'}


def _key(text):
    return re.sub(r'[^a-z0-9%]', '', str(text or '').lower())


def _kind(value):
    if value not in KINDS:
        raise BadRequest('kind harus faktur, tagihan, kas atau jurnal')
    return value


# ----------------------------------------------------------------------
# Templat
# ----------------------------------------------------------------------
def _template(env, company, kind):
    spec = KINDS[kind]
    buffer = io.BytesIO()
    book = xlsxwriter.Workbook(buffer, {'in_memory': True})
    head = book.add_format({'bold': True, 'bg_color': '#0d3061', 'font_color': '#ffffff', 'border': 1})
    need = book.add_format({'bold': True, 'bg_color': '#00626b', 'font_color': '#ffffff', 'border': 1})
    data = book.add_worksheet('Data')
    for col, (_k, label, required, _ex) in enumerate(spec['columns']):
        data.write(0, col, label, need if required else head)
        data.set_column(col, col, max(12, len(label) + 4))
    data.freeze_panes(1, 0)

    example = book.add_worksheet('Contoh')
    for col, (_k, label, _r, ex) in enumerate(spec['columns']):
        example.write(0, col, label, head)
        example.write(1, col, ex)
        example.set_column(col, col, max(12, len(label) + 4))

    ref = book.add_worksheet('Referensi')
    bold = book.add_format({'bold': True})
    blocks = [
        ('Akun (kode)', [(a.code, a.name) for a in env['account.account'].search([('company_ids', 'in', company.id)], order='code')]),
        ('Jurnal (kode)', [(j.code, j.name) for j in env['account.journal'].search(
            [('company_id', '=', company.id), ('type', 'in', ('cash', 'bank', 'general'))]) - system_journals(company)]),
        ('Pajak (nama persis)', [(t.name, 'penjualan' if t.type_tax_use == 'sale' else 'pembelian') for t in env['account.tax'].search(
            [('company_id', '=', company.id), ('type_tax_use', 'in', ('sale', 'purchase'))])]),
        ('Cost Center', [(a.name, '') for a in env['account.analytic.account'].search([('company_id', 'in', (False, company.id))])]),
    ]
    col = 0
    for title, rows in blocks:
        ref.write(0, col, title, bold)
        for i, (a, b) in enumerate(rows, 1):
            ref.write(i, col, a)
            ref.write(i, col + 1, b)
        ref.set_column(col, col, 18)
        ref.set_column(col + 1, col + 1, 34)
        col += 3

    tips = book.add_worksheet('Petunjuk')
    tips.set_column(0, 0, 120)
    lines = [
        f'Templat impor {spec["label"]} untuk {company.name}. Isi sheet Data mulai baris 2; judul kolom jangan diubah.',
        'Kolom berlatar hijau wajib. Satu dokumen boleh beberapa baris: baris dengan No Dokumen sama digabung jadi satu dokumen.',
        'Data kepala dokumen (tanggal, mitra, referensi, jurnal) diambil dari baris pertama dokumen itu.',
        'Tanggal: YYYY-MM-DD atau DD/MM/YYYY, atau sel tanggal Excel. Angka boleh 1.500.000 atau 1500000.',
        'Kode akun, jurnal, nama pajak dan cost center harus persis seperti di sheet Referensi.',
        'Semua dokumen disimpan sebagai DRAFT; periksa lalu posting dari aplikasi.',
    ]
    if kind in ('faktur', 'tagihan'):
        lines += [
            'Mitra dicocokkan lewat NPWP Mitra bila diisi, kalau tidak lewat nama persis. Mitra baru ditambahkan dulu di menu Mitra & produk.',
            'Kode Produk opsional: bila diisi, akun, pajak dan harga kosong diambil dari produk. Tanpa produk, Keterangan wajib.',
            'Pajak: nama pajak dipisah titik koma (;). Kosong = pajak bawaan produk (tanpa produk: tanpa pajak). Tulis "tanpa" untuk tanpa pajak.',
            'Diskon: isi Diskon % atau Diskon (Rp) per baris (Rp dihitung jadi persen dari kuantitas x harga).',
            'Dari Excel lama: Nama Customer/Supplier -> Mitra; Nama Barang -> Keterangan; Jumlah -> Kuantitas; COA Expenses -> Akun;'
            ' PPn% & PPh% -> Pajak (nama pajak, mis. "PPN Masukan 12% (Non-Mewah); PPh 23 Jasa (2%)").',
        ]
    elif kind == 'kas':
        lines += ['Arah: masuk atau keluar. Satu baris per akun lawan; baris kas dibuat otomatis dari total.',
                  'Dari Excel lama: sheet Kas Masuk/Kas Keluar -> Arah masuk/keluar; Cash Account -> Akun Kas; COA Transaksi -> Akun Lawan;'
                  ' Lawan Transaksi -> Mitra; kolom Kas Masuk/Kas Keluar -> Jumlah.']
    else:
        lines += ['Setiap dokumen harus seimbang (total Debit = total Kredit). Untuk saldo awal isi Referensi "Saldo awal".',
                  'Dari Excel lama: sheet Jurnal Umum -> COA Transaksi -> Akun; Lawan Transaksi -> Mitra; Debit/Kredit/Keterangan sama.']
    for i, text in enumerate(lines):
        tips.write(i, 0, text)
    book.close()
    return buffer.getvalue()


# ----------------------------------------------------------------------
# Baca & periksa
# ----------------------------------------------------------------------
def _cell_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or '').strip()
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y'):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise BadRequest(f'Tanggal tidak dikenali: {text or "(kosong)"}')


def _text(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # kode akun / NPWP yang dibaca Excel sebagai angka
    return str(value).strip()


class _Lookup:
    """Indeks data klien untuk mencocokkan isi sel (kode akun, nama pajak, ...) -> id."""

    def __init__(self, env, company):
        self.accounts = {a.code: a for a in env['account.account'].search([('company_ids', 'in', company.id)])}
        self.journals = {j.code.lower(): j for j in env['account.journal'].search([('company_id', '=', company.id)])
                         - system_journals(company)}
        self.taxes = {(t.type_tax_use, t.name.lower()): t for t in env['account.tax'].search([('company_id', '=', company.id)])}
        self.products = {p.default_code.lower(): p for p in env['product.product'].search(
            [('company_id', 'in', (False, company.id)), ('default_code', '!=', False)])}
        self.analytic = {a.name.lower(): a for a in env['account.analytic.account'].search(
            [('company_id', 'in', (False, company.id))])}
        self.partners_by_vat, self.partners_by_name = {}, {}
        for p in env['res.partner'].search(_partner_domain(company)):
            if _npwp16(p.vat):  # 15 digit lama dan 16 digit ("0" + 15) dianggap sama
                self.partners_by_vat.setdefault(_npwp16(p.vat), []).append(p)
            self.partners_by_name.setdefault(p.name.strip().lower(), []).append(p)

    def account(self, code, label='Akun'):
        if not code:
            return None
        if code not in self.accounts:
            raise BadRequest(f'{label} {code} tidak ada di bagan akun klien')
        return self.accounts[code].id

    def journal(self, code):
        if code.lower() not in self.journals:
            raise BadRequest(f'Jurnal {code or "(kosong)"} tidak dikenal (lihat sheet Referensi)')
        return self.journals[code.lower()]

    def partner(self, name, vat=''):
        found = self.partners_by_vat.get(_npwp16(vat)) if vat else None
        found = found or self.partners_by_name.get(name.strip().lower())
        if not found:
            raise BadRequest(f'Mitra "{name or vat}" belum ada; tambahkan dulu di Mitra & produk')
        if len(found) > 1:
            raise BadRequest(f'Ada {len(found)} mitra bernama "{name}"; isi NPWP Mitra supaya pasti')
        return found[0].id

    def cost_center(self, name):
        if not name:
            return None
        if name.lower() not in self.analytic:
            raise BadRequest(f'Cost center "{name}" tidak dikenal')
        return self.analytic[name.lower()].id


def _rows_by_document(table, spec):
    if not table:
        raise BadRequest('Berkas kosong')
    header = {_key(h): i for i, h in enumerate(table[0]) if h not in (None, '')}
    missing = [label for _k, label, required, _e in spec['columns'] if required and _key(label) not in header]
    if missing:
        raise BadRequest('Kolom wajib tidak ditemukan di baris judul: ' + ', '.join(missing) +
                         '. Pakai templat dari aplikasi (sheet pertama = Data).')
    index = {k: header.get(_key(label)) for k, label, _r, _e in spec['columns']}
    docs = OrderedDict()
    for number, row in enumerate(table[1:], start=2):
        cells = {k: (row[i] if i is not None and i < len(row) else None) for k, i in index.items()}
        if all(v in (None, '') for v in cells.values()):
            continue
        doc = _text(cells['doc'])
        docs.setdefault(doc, []).append((number, cells))
    if len(docs) > MAX_DOCUMENTS:
        raise BadRequest(f'Maksimal {MAX_DOCUMENTS} dokumen per berkas; pecah berkasnya')
    return docs


def _invoice_body(kind, rows, look):
    first = rows[0][1]
    body = {'move_type': KINDS[kind]['move_type'], 'invoice_date': _cell_date(first['date']).isoformat(),
            'partner_id': look.partner(_text(first['partner']), _text(first['npwp'])),
            'ref': _text(first['ref']) or _text(first['doc'])}
    if _text(first['due']):
        body['invoice_date_due'] = _cell_date(first['due']).isoformat()
    use = 'sale' if kind == 'faktur' else 'purchase'
    lines = []
    for number, c in rows:
        try:
            line = {}
            code = _text(c['product']).lower()
            if code:
                if code not in look.products:
                    raise BadRequest(f'Kode produk {_text(c["product"])} tidak dikenal')
                line['product_id'] = look.products[code].id
            if _text(c['name']):
                line['name'] = _text(c['name'])
            if _text(c['account']):
                line['account_id'] = look.account(_text(c['account']))
            qty = _parse_num(c['qty']) if _text(c['qty']) else 1.0
            price = _parse_num(c['price'])
            line.update(quantity=qty, price_unit=price)
            if _text(c['disc_pct']):
                line['discount'] = _parse_num(c['disc_pct'])
            elif _text(c['disc_rp']):
                line['discount'] = round(_parse_num(c['disc_rp']) / (qty * price) * 100, 6) if qty * price else 0.0
            taxes = _text(c['taxes'])
            if taxes.lower() in NO_TAX:
                line['tax_ids'] = []
            elif taxes:
                ids = []
                for name in (t.strip() for t in taxes.split(';') if t.strip()):
                    tax = look.taxes.get((use, name.lower()))
                    if not tax:
                        raise BadRequest(f'Pajak "{name}" tidak dikenal untuk {"penjualan" if use == "sale" else "pembelian"}')
                    ids.append(tax.id)
                line['tax_ids'] = ids
            elif not code:
                line['tax_ids'] = []
            if _text(c['cc']):
                line['analytic_account_id'] = look.cost_center(_text(c['cc']))
            lines.append(line)
        except BadRequest as e:
            raise BadRequest(f'Baris {number}: {e.description}')
    body['lines'] = lines
    return body


def _entry_body(kind, rows, look):
    first = rows[0][1]
    journal = look.journal(_text(first['journal']))
    body = {'move_type': 'entry', 'journal_id': journal.id, 'date': _cell_date(first['date']).isoformat(),
            'ref': _text(first['ref']) or _text(first['doc'])}
    lines = []
    for number, c in rows:
        try:
            partner = look.partner(_text(c['partner'])) if _text(c['partner']) else None
            line = {'account_id': look.account(_text(c['account']), 'Akun lawan' if kind == 'kas' else 'Akun'),
                    'partner_id': partner, 'name': _text(c['name']), 'analytic_account_id': look.cost_center(_text(c['cc']))}
            if not line['account_id']:
                raise BadRequest('Akun wajib diisi')
            if kind == 'kas':
                amount = _parse_num(c['amount'])
                if amount <= 0:
                    raise BadRequest('Jumlah harus lebih dari 0')
                into = _text(first['direction']).lower() == 'masuk'
                line.update(debit=0.0 if into else amount, credit=amount if into else 0.0)
            else:
                line.update(debit=_parse_num(c['debit']) if _text(c['debit']) else 0.0,
                            credit=_parse_num(c['credit']) if _text(c['credit']) else 0.0)
            lines.append(line)
        except BadRequest as e:
            raise BadRequest(f'Baris {number}: {e.description}')
    if kind == 'kas':
        if _text(first['direction']).lower() not in ('masuk', 'keluar'):
            raise BadRequest(f'Baris {rows[0][0]}: Arah harus masuk atau keluar')
        total = sum(l['debit'] + l['credit'] for l in lines)
        into = _text(first['direction']).lower() == 'masuk'
        lines.insert(0, {'account_id': look.account(_text(first['cash']), 'Akun kas'), 'name': body['ref'],
                         'debit': total if into else 0.0, 'credit': 0.0 if into else total})
    body['lines'] = lines
    return body


def _check(env, company, kind, docs):
    """[(laporan per dokumen, vals atau None)]. Tidak menulis apa pun."""
    look = _Lookup(env, company)
    Move = env['account.move']
    out = []
    for doc, rows in docs.items():
        report = {'doc': doc, 'rows': [n for n, _c in rows], 'errors': [], 'warnings': [], 'date': None,
                  'partner': None, 'lines': len(rows), 'total': 0.0}
        vals = None
        try:
            if not doc:
                raise BadRequest(f'Baris {rows[0][0]}: No Dokumen kosong')
            body = (_invoice_body if kind in ('faktur', 'tagihan') else _entry_body)(kind, rows, look)
            vals = _move_vals(env, company, body)
            report['date'] = body.get('invoice_date') or body.get('date')
            if body.get('partner_id'):
                report['partner'] = env['res.partner'].browse(body['partner_id']).name
            if kind in ('faktur', 'tagihan'):
                report['total'] = _totals(Move.new(vals))['total']
                same = [('company_id', '=', company.id), ('move_type', '=', vals['move_type']),
                        ('partner_id', '=', body['partner_id']), ('ref', '=', body['ref']), ('state', '!=', 'cancel')]
            else:
                debit = sum(l['debit'] for l in body['lines'])
                diff = debit - sum(l['credit'] for l in body['lines'])
                if abs(diff) >= 0.005:
                    raise BadRequest(f'Debit dan kredit tidak seimbang (selisih {diff:,.0f})'.replace(',', '.'))
                report['total'] = debit
                same = [('company_id', '=', company.id), ('journal_id', '=', body['journal_id']),
                        ('date', '=', body['date']), ('ref', '=', body['ref']), ('state', '!=', 'cancel')]
            if Move.search_count(same):  # impor ulang berkas yang sama
                report['warnings'].append(f'Sudah ada dokumen dengan referensi "{body["ref"]}" yang sama; kemungkinan ganda')
        except (BadRequest, UserError, ValidationError) as e:
            report['errors'].append(getattr(e, 'description', None) or e.args[0])
            vals = None
        out.append((report, vals))
    return out


class ConsultantImportApi(http.Controller):

    @http.route(CLIENT + '/imports/template', type='http', auth='user', methods=['GET'])
    def template(self, client_id, **_kw):
        """?kind=faktur|tagihan|kas|jurnal: templat Excel (Data, Contoh, Referensi akun/jurnal/pajak klien, Petunjuk)."""
        env, company = _client(client_id)
        kind = _kind(_arg('kind'))
        return request.make_response(_template(env, company, kind), [
            ('Content-Type', XLSX),
            ('Content-Disposition', content_disposition(f'Templat impor {KINDS[kind]["label"]} - {company.name}.xlsx'))])

    @http.route(CLIENT + '/imports', type='json2', auth='user', methods=['POST'])
    def run(self, client_id, **body):
        """{kind, file {name, data base64}, commit?}: periksa berkas (commit false) atau simpan semua sebagai draft
        (commit true, hanya bila tidak ada dokumen yang gagal; semuanya dalam satu transaksi)."""
        _require_json()
        env, company = _client(client_id)
        _require_bookkeeper(env)
        _check_fields(body, {'kind', 'file', 'commit'})
        kind = _kind(body.get('kind'))
        f = body.get('file') or {}
        try:
            raw = base64.b64decode(f.get('data') or '', validate=True)
        except (binascii.Error, ValueError):
            raise BadRequest('file.data bukan base64')
        if not raw or len(raw) > MAX_FILE:
            raise BadRequest('Berkas kosong atau lebih dari 5 MB')
        checked = _check(env, company, kind, _rows_by_document(_read_table(f.get('name') or '', raw), KINDS[kind]))
        reports = [r for r, _v in checked]
        failed = sum(1 for r in reports if r['errors'])
        created = []
        if body.get('commit'):
            if failed:
                raise UserError(f'{failed} dokumen masih gagal; perbaiki berkasnya dulu. Tidak ada yang disimpan.')
            for report, vals in checked:
                move = env['account.move'].create(vals)
                move.message_post(body=f'Diimpor dari Excel ({f.get("name")}, No Dokumen {report["doc"]})')
                created.append({'id': move.id, 'doc': report['doc']})
        return {'kind': kind, 'documents': reports, 'total': len(reports), 'failed': failed,
                'warnings': sum(1 for r in reports if r['warnings']), 'created': created}
