# -*- coding: utf-8 -*-
"""Coretax: XML e-Faktur (modul bawaan Odoo l10n_id_efaktur_coretax), XML e-Bupot BPPU & BPMP, rekonsiliasi PPN.
Desain dan sumber format: docs/prd-coretax.md. Konvensi sama dengan api.py: json2, auth user, tanpa sudo."""
import base64
import binascii
import csv
import io
import re

import openpyxl
from dateutil.relativedelta import relativedelta
from lxml import etree
from werkzeug.exceptions import BadRequest, Forbidden, NotFound, UnprocessableEntity

from odoo import http
from odoo.exceptions import RedirectWarning, UserError
from odoo.http import request
from odoo.http.stream import content_disposition

from .api import CLIENT, _arg, _client, _period, _require_json

XSI = 'http://www.w3.org/2001/XMLSchema-instance'
BPU_TYPES = ('pph23', 'pph4_2')  # PPh 26 (lawan luar negeri) dan PPh 21 bukan pegawai belum didukung
BPMP_OBJECT_CODE = '21-100-01'  # penghasilan pegawai tetap (templat BPMP DJP)
CREDIT_MONTHS = 3  # PPN Masukan dikreditkan paling lambat 3 masa setelah masa faktur (UU PPN Pasal 9 ayat 9)
MAX_UPLOAD = 5 * 1024 * 1024
MAX_ROWS = 5000
NPWP16 = re.compile(r'^\d{16}$')
CANCELLED = ('batal', 'cancel', 'reject', 'tolak', 'hapus', 'delete')


# ----------------------------------------------------------------------
# Identitas & XML
# ----------------------------------------------------------------------
def _npwp16(vat):
    """NPWP 16 digit Coretax; NPWP lama 15 digit -> '0' + 15 digit. None bila tidak valid."""
    digits = re.sub(r'\D', '', vat or '')
    if len(digits) == 15:
        digits = '0' + digits
    return digits if len(digits) == 16 else None


def _nitku(partner):
    """ID TKU 22 digit = NPWP 16 + kode cabang (identifier ID_TKU partner, default 000000)."""
    npwp = _npwp16(partner.vat)
    return npwp and npwp + partner._l10n_id_efaktur_tku_branch()


def _num(value):
    """Angka XML: maks 2 desimal, tanpa nol di belakang (1000000, 2, 0.25)."""
    return ('%.2f' % round(value, 2)).rstrip('0').rstrip('.')


def _xml(root_name, tin, list_name, item_name, items):
    """XML impor massal Coretax. items: [[(tag, nilai)]]; nilai None -> xsi:nil."""
    root = etree.Element(root_name, nsmap={'xsi': XSI})
    etree.SubElement(root, 'TIN').text = tin
    container = etree.SubElement(root, list_name)
    for item_fields in items:
        _add(etree.SubElement(container, item_name), item_fields)
    return etree.tostring(root, xml_declaration=True, encoding='UTF-8', pretty_print=True)


def _add(parent, item_fields):
    """Anak-anak elemen berurutan; nilai None -> xsi:nil."""
    for tag, value in item_fields:
        element = etree.SubElement(parent, tag)
        if value is None:
            element.set('{%s}nil' % XSI, 'true')
        else:
            element.text = str(value)
    return parent


def _move_ref(move):
    return {'id': move.id, 'name': move.name, 'url': f'/odoo/account.move/{move.id}'}


def _in_period(company, start, end, *domain):
    return [('company_id', '=', company.id), ('parent_state', '=', 'posted'), ('date', '>=', start),
            ('date', '<=', end), *domain]


def _ppn_by_move(env, company, start, end, tax_type, move_types):
    """{move: PPN (positif)} dari baris pajak PPN terposting di masa."""
    groups = env['account.move.line']._read_group(
        _in_period(company, start, end, ('tax_line_id.l10n_id_tax_type', '=', tax_type),
                   ('move_id.move_type', 'in', move_types)), ['move_id'], ['balance:sum'])
    return {move: abs(balance) for move, balance in groups}


# ----------------------------------------------------------------------
# e-Faktur
# ----------------------------------------------------------------------
def _company_efaktur_issues(company):
    issues = []
    if not company.l10n_id_pkp:
        issues.append('Klien bukan PKP: tidak membuat faktur pajak.')
    if not NPWP16.match(company.vat or ''):
        issues.append('NPWP klien harus 16 angka tanpa titik (NPWP lama 15 digit: tambahkan 0 di depan).')
    return issues


def _efaktur_issues(move):
    """Pemeriksaan data yang paling sering kurang, sebelum validasi lengkap Odoo saat XML dibuat."""
    partner = move.commercial_partner_id
    issues = []
    if not NPWP16.match(partner.vat or ''):
        issues.append('NPWP pembeli harus 16 angka tanpa titik (NPWP lama 15 digit: tambahkan 0 di depan)')
    if partner.l10n_id_buyer_document_type != 'TIN' and not partner.l10n_id_buyer_document_number:
        issues.append(f'Nomor dokumen pembeli ({partner.l10n_id_buyer_document_type}) kosong')
    if not partner.country_id:
        issues.append('Negara pembeli kosong')
    if not move.l10n_id_kode_transaksi:
        issues.append('Kode transaksi faktur kosong')
    elif move.l10n_id_kode_transaksi in ('07', '08') and not (
            move[f'l10n_id_coretax_add_info_{move.l10n_id_kode_transaksi}']
            and move[f'l10n_id_coretax_facility_info_{move.l10n_id_kode_transaksi}']):
        issues.append(f'Keterangan tambahan & cap fasilitas kode {move.l10n_id_kode_transaksi} kosong')
    return issues


def _efaktur_document(doc):
    return {'id': doc.id, 'name': doc.name, 'count': len(doc.invoice_ids), 'created': doc.create_date,
            'invoices': doc.invoice_ids.sorted('name').mapped('name'), 'has_file': bool(doc.attachment_id)}


def _get_efaktur_document(env, company, doc_id):
    doc = env['l10n_id_efaktur_coretax.document'].search([('id', '=', doc_id), ('company_id', '=', company.id)])
    if not doc:
        raise NotFound('Dokumen e-Faktur tidak ditemukan')
    return doc


def _retur_rows(env, company, start, end):
    """Nota retur pembelian ber-PPN Masukan di masa -> XML Retur Pajak Masukan Coretax (retur dibuat pihak pembeli).
    Angka per baris memakai pembangun baris e-Faktur Odoo (kode barang/jasa, satuan, DPP Nilai Lain 11/12, PPN)."""
    refunds = env['account.move'].browse(
        [m.id for m in _ppn_by_move(env, company, start, end, 'ppn_in', ('in_refund',))])
    rows = []
    for refund in refunds.sorted(lambda m: (m.invoice_date or m.date, m.name)):
        origin, partner = refund.reversed_entry_id, refund.commercial_partner_id
        number = re.sub(r'\D', '', origin.ref or '')
        issues = []
        if not origin:
            issues.append('Nota retur tidak terhubung ke tagihan asal (buat dari tagihan dengan tombol Credit Note)')
        elif len(number) != 17:
            issues.append(f'Nomor faktur pajak pemasok di tagihan {origin.name} (kolom Referensi) harus 17 angka')
        if not _npwp16(partner.vat):
            issues.append('NPWP pemasok kosong atau bukan 15/16 digit')
        base_lines, _rest = refund._l10n_id_coretax_dispatch_negative_lines()
        vals = {}
        for base_line in base_lines:
            base_line['record']._l10n_id_coretax_build_invoice_line_vals(vals, base_line)
        origin_qty = {(l.product_id.id, l.name): l.quantity for l in origin.invoice_line_ids}
        lines = []
        for base_line, v in zip(base_lines, vals.get('lines', [])):
            record = base_line['record']
            tax_base, other = float(v['TaxBase']), float(v['OtherTaxBase'])
            lines.append({
                'type': v['Opt'], 'name': v['Name'][:500] or record.product_id.display_name or '-', 'code': v['Code'],
                'quantity': origin_qty.get((record.product_id.id, record.name), record.quantity), 'unit': v['Unit'],
                'unit_price': float(v['Price']), 'stlg_rate': float(v['STLGRate']), 'return_quantity': v['Qty'],
                'discount': float(v['TotalDiscount']), 'tax_base': tax_base, 'other_tax_base': other,
                'other_check': other != tax_base, 'vat': float(v['VAT']), 'stlg': float(v['STLG']),
            })
        if not lines:
            issues.append('Tidak ada baris barang/jasa ber-PPN')
        total = lambda key: round(sum(l[key] for l in lines), 2)  # noqa: E731
        rows.append({
            'id': refund.id, 'move': _move_ref(refund), 'date': refund.invoice_date or refund.date,
            'partner': {'id': partner.id, 'name': partner.name}, 'npwp': _npwp16(partner.vat),
            'origin': _move_ref(origin) | {'ref': origin.ref or None} if origin else None, 'number': number or None,
            'tax_base': total('tax_base'), 'other_tax_base': total('other_tax_base'), 'vat': total('vat'),
            'stlg': total('stlg'), 'lines': lines, 'issues': issues,
        })
    return rows


def _retur_xml(tin, rows):
    root = etree.Element('InputTaxInvoiceReturn', nsmap={'xsi': XSI})
    etree.SubElement(root, 'TIN').text = tin
    container = etree.SubElement(root, 'InputReturnDataList')
    for r in rows:
        data = etree.SubElement(container, 'InputReturnData')
        _add(etree.SubElement(data, 'TransactionDocumentData'), [
            ('InvoiceNumber', r['number']), ('SellerTIN', r['npwp']), ('ReturnDate', r['date'].strftime('%d-%m-%Y')),
            ('ReturnTaxBase', _num(r['tax_base'])), ('ReturnOtherTaxBase', _num(r['other_tax_base'])),
            ('ReturnVAT', _num(r['vat'])), ('ReturnSTLG', _num(r['stlg']))])
        details = etree.SubElement(data, 'TransactionDetailsData')
        for line in r['lines']:
            _add(etree.SubElement(details, 'Rows'), [
                ('Type', line['type']), ('Name', line['name']), ('Code', line['code']),
                ('Quantity', _num(line['quantity'])), ('Unit', line['unit']), ('UnitPrice', _num(line['unit_price'])),
                ('STLGRate', _num(line['stlg_rate'])), ('ReturnQuantity', _num(line['return_quantity'])),
                ('ReturnDiscount', _num(line['discount'])), ('ReturnTaxBase', _num(line['tax_base'])),
                ('ReturnOtherTaxBase', _num(line['other_tax_base'])),
                ('ReturnOtherTaxBaseCheck', 'true' if line['other_check'] else 'false'),
                ('ReturnVAT', _num(line['vat'])), ('ReturnSTLG', _num(line['stlg']))])
        _add(etree.SubElement(details, 'FooterRow'), [
            ('ReturnTaxBaseTotal', _num(r['tax_base'])), ('ReturnOtherTaxBaseTotal', _num(r['other_tax_base'])),
            ('ReturnVATTotal', _num(r['vat'])), ('ReturnSTLGTotal', _num(r['stlg']))])
    return etree.tostring(root, xml_declaration=True, encoding='UTF-8', pretty_print=True)


def _number_items(body, key):
    """body {items: [{id, <key>: teks | null}]} -> {id: nilai bersih atau False}."""
    items = body.get('items')
    if not isinstance(items, list) or not items or not all(
            isinstance(i, dict) and isinstance(i.get('id'), int) and key in i for i in items):
        raise BadRequest(f'items harus daftar {{id, {key}}}')
    return {i['id']: (str(i[key] or '').strip() or False) for i in items}


# ----------------------------------------------------------------------
# e-Bupot
# ----------------------------------------------------------------------
def _withholder(company):
    npwp = _npwp16(company.vat)
    return {'npwp': npwp, 'nitku': _nitku(company.partner_id),
            'issues': [] if npwp else ['NPWP klien kosong atau bukan 15/16 digit']}


def _bpu_rows(env, company, start, end):
    """Satu bukti potong per baris pajak PPh 23 / 4(2) pada tagihan pembelian terposting di masa."""
    lines = env['account.move.line'].search(
        _in_period(company, start, end, ('tax_line_id.l10n_id_tax_type', 'in', BPU_TYPES),
                   ('move_id.move_type', '=', 'in_invoice')), order='date, id')
    rows = []
    for line in lines:
        move, tax, partner = line.move_id, line.tax_line_id, line.move_id.commercial_partner_id
        npwp = _npwp16(partner.vat)
        issues = []
        if not npwp:
            issues.append('NPWP pemasok kosong atau bukan 15/16 digit')
        if not tax.l10n_id_tax_object_code:
            issues.append(f'Kode objek pajak "{tax.name}" belum diisi')
        rows.append({
            'id': line.id, 'move': _move_ref(move), 'date': move.date,
            'partner': {'id': partner.id, 'name': partner.name}, 'npwp': npwp, 'nitku': npwp and _nitku(partner),
            'tax': {'id': tax.id, 'name': tax.name, 'type': tax.l10n_id_tax_type,
                    'code': tax.l10n_id_tax_object_code or None},
            'base': abs(line.tax_base_amount), 'rate': abs(tax.amount), 'amount': abs(line.balance),
            'document_number': move.ref or move.name, 'document_date': move.invoice_date or move.date,
            'number': line.l10n_id_layes_bupot_number or None, 'issues': issues,
        })
    return rows


def _bpu_xml(withholder, start, rows):
    return _xml('BpuBulk', withholder['npwp'], 'ListOfBpu', 'Bpu', [[
        ('TaxPeriodMonth', start.month), ('TaxPeriodYear', start.year),
        ('CounterpartTin', r['npwp']), ('IDPlaceOfBusinessActivityOfIncomeRecipient', r['nitku']),
        ('TaxCertificate', 'N/A'), ('TaxObjectCode', r['tax']['code']),
        ('TaxBase', _num(r['base'])), ('Rate', _num(r['rate'])),
        ('Document', 'CommercialInvoice'), ('DocumentNumber', r['document_number'][:200]),
        ('DocumentDate', r['document_date'].isoformat()),
        ('IDPlaceOfBusinessActivity', withholder['nitku']), ('GovTreasurerOpt', 'N/A'), ('SP2DNumber', None),
        ('WithholdingDate', r['date'].isoformat()),
    ] for r in rows])


def _bpmp(env, company, start, end):
    """Slip gaji terposting di masa (BPMP, tarif TER). Masa terakhir/Desember (Pasal 17) tidak memakai BPMP."""
    if 'l10n_id_layes.payslip' not in env:
        return {'available': False, 'access': False, 'rows': [], 'excluded_final': 0}
    Slip = env['l10n_id_layes.payslip']
    if not (Slip.has_access('read') and env.user.has_group('hr.group_hr_user')):
        return {'available': True, 'access': False, 'rows': [], 'excluded_final': 0}
    slips = Slip.search([('company_id', '=', company.id), ('state', '=', 'posted'), ('date', '>=', start),
                         ('date', '<=', end)]).sorted(lambda s: s.employee_id.name or '')
    rows = []
    for slip in slips.filtered(lambda s: not s.final):
        employee = slip.employee_id
        nik = re.sub(r'\D', '', employee.identification_id or '')
        position = (employee.job_title or employee.job_id.name or '').strip()
        issues = []
        if len(nik) != 16:
            issues.append('NIK karyawan harus 16 angka')
        if not position:
            issues.append('Jabatan karyawan kosong')
        rows.append({'id': slip.id, 'employee': {'id': employee.id, 'name': employee.name}, 'nik': nik or None,
                     'ptkp': slip.ptkp_status, 'position': position[:50] or None, 'gross': slip.taxable_gross,
                     'rate': slip.ter_rate, 'pph21': slip.pph21, 'date': slip.date, 'issues': issues})
    return {'available': True, 'access': True, 'rows': rows, 'excluded_final': len(slips.filtered('final'))}


def _bpmp_xml(withholder, start, rows):
    return _xml('MmPayrollBulk', withholder['npwp'], 'ListOfMmPayroll', 'MmPayroll', [[
        ('TaxPeriodMonth', start.month), ('TaxPeriodYear', start.year), ('CounterpartOpt', 'Resident'),
        ('CounterpartPassport', None), ('CounterpartTin', r['nik']), ('StatusTaxExemption', r['ptkp']),
        ('Position', r['position']), ('TaxCertificate', 'N/A'), ('TaxObjectCode', BPMP_OBJECT_CODE),
        ('Gross', _num(r['gross'])), ('Rate', _num(r['rate'])),
        ('IDPlaceOfBusinessActivity', withholder['nitku']), ('WithholdingDate', r['date'].isoformat()),
    ] for r in rows])


# ----------------------------------------------------------------------
# Rekonsiliasi PPN
# ----------------------------------------------------------------------
def _ppn_recon(env, company, start, end):
    """Baris pajak PPN masa: bagian dari faktur/tagihan vs jurnal lain, plus temuan per dokumen."""
    lines = env['account.move.line'].search(
        _in_period(company, start, end, ('tax_line_id.l10n_id_tax_type', 'in', ('ppn_out', 'ppn_in'))))
    sides = {'ppn_out': {'ledger': 0.0, 'documents': 0.0, 'other': 0.0},
             'ppn_in': {'ledger': 0.0, 'documents': 0.0, 'other': 0.0}}
    per_move = {}
    for line in lines:
        tax_type = line.tax_line_id.l10n_id_tax_type
        amount = -line.balance if tax_type == 'ppn_out' else line.balance
        side = sides[tax_type]
        side['ledger'] += amount
        side['documents' if line.move_id.is_invoice(include_receipts=True) else 'other'] += amount
        per_move.setdefault((line.move_id, tax_type), 0.0)
        per_move[(line.move_id, tax_type)] += amount

    findings = []

    def add(kind, severity, move, message, amount):
        findings.append({'kind': kind, 'severity': severity, 'move': _move_ref(move), 'message': message,
                         'amount': amount})

    for (move, tax_type), amount in sorted(per_move.items(), key=lambda kv: (kv[0][0].date, kv[0][0].id)):
        label = 'Keluaran' if tax_type == 'ppn_out' else 'Masukan'
        if not move.is_invoice(include_receipts=True):
            add('manual_journal', 'warn', move, f'Jurnal manual memakai pajak PPN {label}: tidak ada faktur pajaknya '
                'di Coretax. Pastikan memang koreksi yang disengaja.', amount)
            continue
        if move.invoice_date and (move.invoice_date.year, move.invoice_date.month) != (start.year, start.month):
            add('date_mismatch', 'warn', move, f'Tanggal faktur {move.invoice_date:%d/%m/%Y} beda masa dengan tanggal '
                f'jurnal {move.date:%d/%m/%Y}. Di Coretax faktur ini masuk masa tanggal fakturnya.', amount)
        if tax_type == 'ppn_out':
            if move.move_type == 'out_invoice' and not move.l10n_id_coretax_document:
                add('no_efaktur', 'todo', move, 'Belum dibuatkan XML e-Faktur.', amount)
            elif move.move_type == 'out_invoice' and not move.l10n_id_layes_nsfp:
                add('not_uploaded', 'todo', move, 'XML sudah dibuat, nomor faktur pajak Coretax belum dicatat.', amount)
            continue
        partner = move.commercial_partner_id
        if not _npwp16(partner.vat):
            add('vendor_npwp', 'error', move, f'Pemasok {partner.name} tanpa NPWP: PPN Masukan tidak bisa dikreditkan.',
                amount)
        if not (move.ref or '').strip():
            add('no_tax_invoice_number', 'warn', move, 'Nomor faktur pajak pemasok (Referensi tagihan) kosong.',
                amount)
        if move.invoice_date and move.invoice_date + relativedelta(months=CREDIT_MONTHS, day=31) < end:
            add('late_credit', 'error', move, f'Faktur pemasok {move.invoice_date:%d/%m/%Y} lewat {CREDIT_MONTHS} masa: '
                'PPN Masukan tidak bisa dikreditkan di masa ini.', amount)

    def summary(side):
        return {k: round(v, 2) for k, v in side.items()}

    out, inp = summary(sides['ppn_out']), summary(sides['ppn_in'])
    return {'keluaran': out, 'masukan': inp, 'net': round(out['ledger'] - inp['ledger'], 2), 'findings': findings}


# Judul kolom berkas Coretax -> kunci. Urutan penting: PPnBM & DPP Nilai Lain dikenali dulu supaya tidak tertukar.
COLUMN_RULES = [
    ('ppnbm', lambda h: 'ppnbm' in h),
    ('dpp_other', lambda h: 'dpp' in h and 'lain' in h),
    ('dpp', lambda h: 'dpp' in h or 'harga jual' in h),
    ('ppn', lambda h: re.match(r'^(jumlah |nilai |total )?ppn\b', h) is not None),
    ('status', lambda h: 'status' in h),
    ('date', lambda h: 'tanggal' in h),
    ('number', lambda h: 'faktur' in h and ('nomor' in h or re.search(r'\bno\b', h) is not None)),
    ('reference', lambda h: 'referensi' in h),
    ('npwp', lambda h: 'npwp' in h),
]


def _columns(header):
    found = {}
    for index, cell in enumerate(header):
        title = re.sub(r'\s+', ' ', str(cell or '')).strip().lower().replace('.', '')
        for key, rule in COLUMN_RULES:
            if key not in found and title and rule(title):
                found[key] = index
                break
    return found


def _parse_num(value):
    """Angka dari sel Excel/CSV: 1234567 | 1.234.567,00 | 1,234,567.00 | Rp 1.234.567."""
    if value is None or value == '':
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = re.sub(r'[^\d,.\-]', '', str(value))
    if ',' in text and '.' in text:
        decimal = ',' if text.rfind(',') > text.rfind('.') else '.'
        text = text.replace('.' if decimal == ',' else ',', '').replace(',', '.')
    elif ',' in text:
        text = text.replace(',', '.') if re.search(r',\d{1,2}$', text) else text.replace(',', '')
    elif text.count('.') > 1 or re.search(r'\.\d{3}$', text):
        text = text.replace('.', '')
    try:
        return float(text)
    except ValueError:
        raise BadRequest(f'Angka tidak dikenali: {value}')


def _read_table(name, raw):
    """Baris berkas XLSX/CSV sebagai list of list."""
    if name.lower().endswith('.xlsx'):
        try:
            sheet = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True).worksheets[0]
        except Exception:  # berkas rusak / bukan xlsx: openpyxl melempar banyak jenis error
            raise BadRequest('Berkas Excel tidak bisa dibaca')
        return [list(r) for _i, r in zip(range(MAX_ROWS), sheet.iter_rows(values_only=True))]
    if name.lower().endswith('.csv'):
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw.decode('latin-1')
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t')
        except csv.Error:
            dialect = csv.excel
        return [r for _i, r in zip(range(MAX_ROWS), csv.reader(io.StringIO(text), dialect))]
    raise BadRequest('Berkas harus .xlsx atau .csv')


def _coretax_rows(table):
    """(kolom dikenali, baris faktur, jumlah baris batal yang diabaikan) dari tabel ekspor Coretax."""
    for header_index, header in enumerate(table[:10]):
        columns = _columns(header)
        if 'ppn' in columns and ({'number', 'reference'} & set(columns)):
            break
    else:
        raise UserError('Kolom tidak dikenali. Berkas perlu judul kolom "PPN" dan "Nomor Faktur" atau "Referensi" '
                        '(boleh juga "NPWP", "Tanggal", "DPP", "Status") di 10 baris pertama.')

    def cell(row, key):
        index = columns.get(key)
        return row[index] if index is not None and index < len(row) else None

    rows, cancelled = [], 0
    for row in table[header_index + 1:]:
        if not any(c not in (None, '') for c in row):
            continue
        status = str(cell(row, 'status') or '').lower()
        if any(word in status for word in CANCELLED):
            cancelled += 1
            continue
        rows.append({
            'number': str(cell(row, 'number') or '').strip() or None,
            'reference': str(cell(row, 'reference') or '').strip() or None,
            'npwp': _npwp16(str(cell(row, 'npwp') or '')),
            'date': str(cell(row, 'date') or '').strip()[:10] or None,
            'dpp': _parse_num(cell(row, 'dpp')), 'ppn': _parse_num(cell(row, 'ppn')),
            'status': str(cell(row, 'status') or '').strip() or None,
        })
    return columns, rows, cancelled


def _match_coretax(side, odoo_docs, rows):
    """Cocokkan baris Coretax dengan dokumen Odoo. Kunci utama: keluaran Referensi = nomor faktur Odoo; masukan nomor
    faktur pajak = referensi tagihan (angka saja). Cadangan: NPWP + PPN sama. Selisih bila PPN beda > Rp1."""
    digits = lambda s: re.sub(r'\D', '', s or '')  # noqa: E731
    by_key, by_number = {}, {}
    for doc in odoo_docs:
        key = (doc['name'] or '').strip().upper() if side == 'keluaran' else digits(doc['ref'])
        if key:
            by_key.setdefault(key, doc)
        if doc.get('nsfp'):
            by_number.setdefault(doc['nsfp'], doc)
    used, matched, mismatched, only_coretax = set(), [], [], []
    for row in rows:
        key = (row['reference'] or '').strip().upper() if side == 'keluaran' else digits(row['number'])
        doc = (by_key.get(key) if key else None) or by_number.get(digits(row['number']))
        if doc is None or doc['id'] in used:
            doc = next((d for d in odoo_docs if d['id'] not in used and row['npwp'] and d['npwp'] == row['npwp']
                        and abs(d['ppn'] - row['ppn']) <= 1), None)
        if doc is None:
            only_coretax.append(row)
            continue
        used.add(doc['id'])
        pair = {'odoo': doc, 'coretax': row, 'difference': round(row['ppn'] - doc['ppn'], 2)}
        (matched if abs(pair['difference']) <= 1 else mismatched).append(pair)
    only_odoo = [d for d in odoo_docs if d['id'] not in used]
    return {
        'matched': matched, 'mismatched': mismatched, 'only_odoo': only_odoo, 'only_coretax': only_coretax,
        'totals': {'odoo': round(sum(d['ppn'] for d in odoo_docs), 2), 'coretax': round(sum(r['ppn'] for r in rows), 2)},
    }


def _odoo_ppn_docs(env, company, start, end, side):
    tax_type, move_types = ('ppn_out', ('out_invoice',)) if side == 'keluaran' else ('ppn_in', ('in_invoice',))
    docs = []
    for move, ppn in _ppn_by_move(env, company, start, end, tax_type, move_types).items():
        partner = move.commercial_partner_id
        docs.append({'id': move.id, 'name': move.name, 'ref': move.ref or None, 'url': f'/odoo/account.move/{move.id}',
                     'date': move.invoice_date or move.date, 'partner': partner.name, 'npwp': _npwp16(partner.vat),
                     'dpp': abs(move.amount_untaxed_signed), 'ppn': round(ppn, 2),
                     'nsfp': move.l10n_id_layes_nsfp or None})
    return sorted(docs, key=lambda d: (d['date'], d['id']))


def _decode_upload(payload):
    if not isinstance(payload, dict) or not payload.get('name') or not payload.get('data'):
        raise BadRequest('file harus {name, data (base64)}')
    try:
        raw = base64.b64decode(payload['data'], validate=True)
    except (binascii.Error, ValueError):
        raise BadRequest('file.data bukan base64')
    if len(raw) > MAX_UPLOAD:
        raise BadRequest('Berkas maksimal 5 MB')
    return payload['name'], raw


# ----------------------------------------------------------------------
# Controller
# ----------------------------------------------------------------------
class ConsultantCoretaxApi(http.Controller):

    def _require_edit(self, env):
        if not env.user.has_group('account.group_account_user'):
            raise Forbidden('Hanya untuk grup Bookkeeper (Show Full Accounting Features) di Odoo.')

    # -- e-Faktur ----------------------------------------------------------
    @http.route(CLIENT + '/efaktur', type='json2', auth='user', methods=['GET', 'POST'])
    def efaktur(self, client_id, **body):
        """GET ?period=YYYY-MM: faktur keluaran ber-PPN di masa + kendala per faktur + dokumen XML.
        POST {invoice_ids}: buat dokumen XML Coretax lewat account.move.download_efaktur() (validasi lengkap Odoo)."""
        env, company = _client(client_id)
        if request.httprequest.method == 'POST':
            _require_json()
            self._require_edit(env)
            ids = body.get('invoice_ids')
            if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids):
                raise BadRequest('invoice_ids harus daftar id faktur')
            moves = env['account.move'].search([('id', 'in', ids), ('company_id', '=', company.id)])
            if len(moves) != len(set(ids)):
                raise NotFound('Faktur tidak ditemukan')
            if done := moves.filtered('l10n_id_coretax_document'):
                raise UserError('Sudah ada XML e-Faktur untuk: %s. Hapus dokumennya dulu bila perlu dibuat ulang.'
                                % ', '.join(done.mapped('name')))
            try:
                moves.download_efaktur()
            except RedirectWarning as e:  # bukan UserError: tanpa ini json2 menjawab 500
                raise UserError(e.args[0])
            return {'document': _efaktur_document(moves.l10n_id_coretax_document)}

        start, end = _period(env)
        ppn = _ppn_by_move(env, company, start, end, 'ppn_out', ('out_invoice',))
        moves = env['account.move'].browse([m.id for m in ppn]).sorted(lambda m: (m.invoice_date or m.date, m.name))
        invoices = []
        for move in moves:
            partner = move.commercial_partner_id
            doc = move.l10n_id_coretax_document
            invoices.append({
                'id': move.id, 'name': move.name, 'date': move.invoice_date or move.date,
                'url': f'/odoo/account.move/{move.id}', 'partner': {'id': partner.id, 'name': partner.name},
                'partner_url': f'/odoo/res.partner/{partner.id}', 'npwp': partner.vat or None,
                'kode_transaksi': move.l10n_id_kode_transaksi or None, 'dpp': abs(move.amount_untaxed_signed),
                'ppn': round(ppn[move], 2), 'document': {'id': doc.id, 'name': doc.name} if doc else None,
                'nsfp': move.l10n_id_layes_nsfp or None,
                'issues': [] if doc else _efaktur_issues(move),
            })
        docs = moves.l10n_id_coretax_document.sorted('create_date', reverse=True)
        return {
            'pkp': company.l10n_id_pkp, 'company_issues': _company_efaktur_issues(company),
            'counts': {'total': len(invoices), 'generated': sum(1 for i in invoices if i['document']),
                       'uploaded': sum(1 for i in invoices if i['nsfp']),
                       'ready': sum(1 for i in invoices if not i['document'] and not i['issues'])},
            'invoices': invoices, 'documents': [_efaktur_document(d) for d in docs],
        }

    @http.route(CLIENT + '/efaktur/numbers', type='json2', auth='user', methods=['POST'])
    def efaktur_numbers(self, client_id, **body):
        """POST {items: [{id, nsfp}]}: catat nomor faktur pajak Coretax (17 angka; null = hapus) pada faktur keluaran
        terposting. Dipakai isian per faktur dan "simpan dari berkas Coretax" di rekonsiliasi."""
        _require_json()
        env, company = _client(client_id)
        self._require_edit(env)
        values = {k: v and re.sub(r'\D', '', v) for k, v in _number_items(body, 'nsfp').items()}
        moves = env['account.move'].search([('id', 'in', list(values)), ('company_id', '=', company.id),
                                            ('move_type', '=', 'out_invoice'), ('state', '=', 'posted')])
        if len(moves) != len(values):
            raise NotFound('Faktur keluaran terposting tidak ditemukan')
        for move in moves:
            move.l10n_id_layes_nsfp = values[move.id]
        return {'saved': len(moves)}

    @http.route(CLIENT + '/efaktur/documents/<int:doc_id>', type='json2', auth='user', methods=['DELETE'])
    def efaktur_document_delete(self, client_id, doc_id, **_body):
        """Hapus dokumen XML (faktur kembali bisa dibuatkan XML). Tidak menyentuh faktur yang sudah diunggah ke
        Coretax: hapus di Coretax sendiri bila perlu."""
        env, company = _client(client_id)
        self._require_edit(env)
        doc = _get_efaktur_document(env, company, doc_id)
        doc.unlink()
        return {'id': doc_id, 'deleted': True}

    @http.route(CLIENT + '/efaktur/documents/<int:doc_id>/xml', type='http', auth='user', methods=['GET'],
                readonly=True)
    def efaktur_document_xml(self, client_id, doc_id, **_kw):
        env, company = _client(client_id)
        attachment = _get_efaktur_document(env, company, doc_id).attachment_id
        if not attachment:
            raise NotFound('Dokumen belum punya berkas XML')
        return request.make_response(attachment.raw.content, [
            ('Content-Type', 'application/xml'), ('Content-Disposition', content_disposition(attachment.name))])

    # -- e-Bupot -----------------------------------------------------------
    @http.route(CLIENT + '/bupot', type='json2', auth='user', methods=['GET'], readonly=True)
    def bupot(self, client_id):
        """?period=YYYY-MM: calon bukti potong BPPU (PPh 23/4(2)) dan BPMP (PPh 21 pegawai tetap) + kendala."""
        env, company = _client(client_id)
        start, end = _period(env)
        bpu = _bpu_rows(env, company, start, end)
        bpmp = _bpmp(env, company, start, end)
        taxes = env['account.tax'].search([('company_id', '=', company.id), ('type_tax_use', '=', 'purchase'),
                                           ('l10n_id_tax_type', 'in', BPU_TYPES)], order='l10n_id_tax_type, name')
        return {
            'withholder': _withholder(company),
            'bpu': {'rows': bpu, 'issues_count': sum(1 for r in bpu if r['issues']),
                    'totals': {'base': sum(r['base'] for r in bpu), 'amount': sum(r['amount'] for r in bpu)}},
            'bpmp': {**bpmp, 'issues_count': sum(1 for r in bpmp['rows'] if r['issues'])},
            'taxes': [{'id': t.id, 'name': t.name, 'type': t.l10n_id_tax_type, 'rate': abs(t.amount),
                       'code': t.l10n_id_tax_object_code or None} for t in taxes],
        }

    @http.route(CLIENT + '/bupot/export', type='http', auth='user', methods=['GET'], readonly=True)
    def bupot_export(self, client_id, **_kw):
        """?period=YYYY-MM&kind=bpu|bpmp -> XML impor Coretax. Ditolak bila masih ada kendala: bukti potong yang
        terimpor sebagian lebih berbahaya daripada tidak terimpor."""
        env, company = _client(client_id)
        start, end = _period(env)
        kind = _arg('kind')
        withholder = _withholder(company)
        if kind == 'bpu':
            rows = _bpu_rows(env, company, start, end)
            labels = [f"{r['move']['name']} ({r['tax']['name']})" for r in rows]
        elif kind == 'bpmp':
            bpmp = _bpmp(env, company, start, end)
            if not bpmp['access']:
                raise Forbidden('BPMP memuat NIK: hanya untuk grup HR dengan akses slip gaji.')
            rows = bpmp['rows']
            labels = [r['employee']['name'] for r in rows]
        else:
            raise BadRequest('kind harus bpu atau bpmp')
        if not rows:
            raise UnprocessableEntity('Tidak ada bukti potong di masa ini.')
        problems = withholder['issues'] + [f'{label}: {issue}' for label, r in zip(labels, rows) for issue in r['issues']]
        if problems:
            raise UnprocessableEntity('Lengkapi dulu: ' + '; '.join(problems[:10]))
        content = (_bpu_xml if kind == 'bpu' else _bpmp_xml)(withholder, start, rows)
        filename = f"{kind.upper()} {company.name} {start:%Y-%m}.xml"
        return request.make_response(content, [
            ('Content-Type', 'application/xml'), ('Content-Disposition', content_disposition(filename))])

    @http.route(CLIENT + '/bupot/numbers', type='json2', auth='user', methods=['POST'])
    def bupot_numbers(self, client_id, **body):
        """POST {items: [{id (baris pajak BPPU), number}]}: catat nomor bukti potong Coretax (null = hapus)."""
        _require_json()
        env, company = _client(client_id)
        self._require_edit(env)
        values = _number_items(body, 'number')
        lines = env['account.move.line'].search([
            ('id', 'in', list(values)), ('company_id', '=', company.id), ('parent_state', '=', 'posted'),
            ('tax_line_id.l10n_id_tax_type', 'in', BPU_TYPES)])
        if len(lines) != len(values):
            raise NotFound('Baris bukti potong tidak ditemukan')
        for line in lines:
            line.l10n_id_layes_bupot_number = values[line.id] and values[line.id][:30]
        return {'saved': len(lines)}

    # -- Retur pajak masukan ------------------------------------------------
    @http.route(CLIENT + '/retur', type='json2', auth='user', methods=['GET'], readonly=True)
    def retur(self, client_id):
        """?period=YYYY-MM: nota retur pembelian ber-PPN Masukan + kendala (calon XML Retur Pajak Masukan)."""
        env, company = _client(client_id)
        start, end = _period(env)
        rows = _retur_rows(env, company, start, end)
        return {'rows': rows, 'issues_count': sum(1 for r in rows if r['issues']),
                'totals': {'vat': round(sum(r['vat'] for r in rows), 2)}}

    @http.route(CLIENT + '/retur/export', type='http', auth='user', methods=['GET'], readonly=True)
    def retur_export(self, client_id, **_kw):
        """?period=YYYY-MM -> XML InputTaxInvoiceReturn. Ditolak bila ada kendala."""
        env, company = _client(client_id)
        start, end = _period(env)
        tin = _npwp16(company.vat)
        rows = _retur_rows(env, company, start, end)
        if not rows:
            raise UnprocessableEntity('Tidak ada nota retur ber-PPN Masukan di masa ini.')
        problems = ([] if tin else ['NPWP klien kosong atau bukan 15/16 digit']) + [
            f"{r['move']['name']}: {issue}" for r in rows for issue in r['issues']]
        if problems:
            raise UnprocessableEntity('Lengkapi dulu: ' + '; '.join(problems[:10]))
        return request.make_response(_retur_xml(tin, rows), [
            ('Content-Type', 'application/xml'),
            ('Content-Disposition', content_disposition(f'RETUR PM {company.name} {start:%Y-%m}.xml'))])

    @http.route(CLIENT + '/taxes/<int:tax_id>', type='json2', auth='user', methods=['PATCH'])
    def tax_update(self, client_id, tax_id, **body):
        """PATCH {tax_object_code}: KOP Coretax pajak PPh klien. Accounting Administrator (hak tulis pajak Odoo)."""
        _require_json()
        env, company = _client(client_id)
        if not env.user.has_group('account.group_account_manager'):
            raise Forbidden('Kode objek pajak hanya bisa diubah grup Accounting Administrator di Odoo.')
        if set(body) != {'tax_object_code'}:
            raise BadRequest('Isi tepat satu field: tax_object_code')
        tax = env['account.tax'].search([('id', '=', tax_id), ('company_id', '=', company.id)])
        if not tax:
            raise NotFound('Pajak tidak ditemukan')
        tax.l10n_id_tax_object_code = (body['tax_object_code'] or '').strip() or False
        return {'id': tax.id, 'name': tax.name, 'code': tax.l10n_id_tax_object_code or None}

    # -- Rekonsiliasi PPN --------------------------------------------------
    @http.route(CLIENT + '/ppn-recon', type='json2', auth='user', methods=['GET'], readonly=True)
    def ppn_recon(self, client_id):
        """?period=YYYY-MM: PPN buku besar (baris pajak) vs dokumen + temuan yang perlu diperiksa sebelum lapor."""
        env, company = _client(client_id)
        start, end = _period(env)
        return _ppn_recon(env, company, start, end)

    @http.route(CLIENT + '/ppn-recon/coretax', type='json2', auth='user', methods=['POST'])
    def ppn_recon_coretax(self, client_id, **body):
        """POST {period, side: keluaran|masukan, file{name, data}}: cocokkan daftar faktur dari Coretax (XLSX/CSV)
        dengan faktur/tagihan Odoo masa itu. Berkas tidak disimpan."""
        _require_json()
        env, company = _client(client_id)
        start, end = _period(env)
        side = body.get('side')
        if side not in ('keluaran', 'masukan'):
            raise BadRequest('side harus keluaran atau masukan')
        name, raw = _decode_upload(body.get('file'))
        columns, rows, cancelled = _coretax_rows(_read_table(name, raw))
        result = _match_coretax(side, _odoo_ppn_docs(env, company, start, end, side), rows)
        return {**result, 'columns': sorted(columns), 'rows': len(rows), 'cancelled': cancelled}
