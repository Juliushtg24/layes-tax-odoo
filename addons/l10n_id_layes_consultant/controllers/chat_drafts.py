# -*- coding: utf-8 -*-
"""Kazu AI F3: usulan draft (docs/prd-asisten-chat.md §5.4, K1).

Tool di sini tidak menyimpan apa pun. Model menulis *nama* (mitra, produk, akun, pajak, jurnal); server mencarinya di
klien itu, menyusun body `POST /moves` / `POST /notes` dan menjalankan pratinjau Odoo yang sama dengan form. Body
untuk kartu disusun dari hasil pratinjau, jadi yang disimpan staf lewat "Simpan draft" sama dengan yang tampil di
kartu. Nama yang tidak ditemukan atau ambigu dikembalikan ke model sebagai galat supaya ia bertanya ke staf.
"""
from dateutil.relativedelta import relativedelta

from odoo import fields

from .api import _client, _obligations, _today
from .api_ai import _masa, _month, ai_available, reminder_facts
from .api_books import CASH_JOURNALS, MOVE_TYPES
from .api_master import _partner_domain, system_journals
from .api_moves import INVOICE_TYPES, _invoice_lines, _move_vals, _totals

MAX_LINES = 20
MAX_NOTE = 2000


class ToolError(Exception):
    """Galat yang dijelaskan ke model (bukan 500)."""


# ----------------------------------------------------------------------
# Nama -> record klien
# ----------------------------------------------------------------------
def _escape(text):
    return text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def _pick(found, label, query, show):
    if len(found) == 1:
        return found
    if not found:
        raise ToolError(f'{label} "{query}" tidak ditemukan di klien ini. Tanya staf nama yang benar; data baru '
                        'ditambahkan staf di form.')
    names = '; '.join(show(r) for r in found[:6])
    raise ToolError(f'{label} "{query}" cocok dengan beberapa: {names}. Tanya staf yang mana, lalu pakai nama persisnya.')


def _find(Model, domain, query, fnames, label, show):
    """Persis (tanpa beda huruf besar) -> mengandung -> semua kata ada di nama. Lebih dari satu = ambigu."""
    q = ' '.join(str(query).split())
    if not q:
        raise ToolError(f'{label} kosong.')
    for op, value in (('=ilike', _escape(q)), ('ilike', q)):
        found = Model.search(domain + ['|'] * (len(fnames) - 1) + [(f, op, value) for f in fnames], limit=7)
        if found:
            return _pick(found, label, q, show)
    words = [('name', 'ilike', w) for w in q.split()]
    return _pick(Model.search(domain + words, limit=7), label, q, show)


def _partner(env, company, name):
    return _find(env['res.partner'], _partner_domain(company), name, ('name', 'vat'), 'Mitra', lambda p: p.name)


def _product(env, company, name):
    return _find(env['product.product'], [('company_id', 'in', (False, company.id))], name, ('default_code', 'name'),
                 'Produk', lambda p: p.display_name)


def _account(env, company, text):
    Account = env['account.account']
    domain = [('company_ids', 'in', company.id), ('active', '=', True)]
    q = str(text).strip()
    code = q.split()[0] if q else q
    for leaf in (('code', '=', code), ('code', '=like', _escape(code) + '%')):
        found = Account.search(domain + [leaf], limit=7)
        if found:
            return _pick(found, 'Akun', q, lambda a: f'{a.code} {a.name}')
    return _find(Account, domain, q, ('name',), 'Akun', lambda a: f'{a.code} {a.name}')


def _tax(env, company, name, use):
    return _find(env['account.tax'], [('company_id', '=', company.id), ('type_tax_use', '=', use)], name, ('name',),
                 'Pajak ' + ('penjualan' if use == 'sale' else 'pembelian'), lambda t: t.name)


def _journals(env, company):
    return [('company_id', '=', company.id), ('type', 'in', ('general', *CASH_JOURNALS)),
            ('id', 'not in', system_journals(company).ids)]


def _journal(env, company, name):
    return _find(env['account.journal'], _journals(env, company), name, ('code', 'name'), 'Jurnal',
                 lambda j: f'{j.name} ({j.code})')


def _date(value):
    if not value:
        return None
    try:
        return fields.Date.to_date(value)
    except ValueError:
        raise ToolError('date harus YYYY-MM-DD')


def _rp(amount):
    return 'Rp ' + f'{round(amount):,}'.replace(',', '.')


def _ref(rec, *fnames):
    return {'id': rec.id, **{f: rec[f] for f in fnames}} if rec else None


# ----------------------------------------------------------------------
# Baris: salin dari dokumen asal, timpa isian yang disebut model
# ----------------------------------------------------------------------
def _merge(base, over):
    """Baris ke-i usulan = baris ke-i dokumen asal ditimpa isian model yang tidak null. over None = salin semua."""
    if over is None:
        return [(b, {}) for b in base]
    if len(over) > MAX_LINES:
        raise ToolError(f'Maksimal {MAX_LINES} baris.')
    return [(base[i] if i < len(base) else None, o or {}) for i, o in enumerate(over)] + \
        [(b, {}) for b in base[len(over):]]


def _invoice_row(env, company, use, base, over):
    row = {}
    if base:
        row = {'product_id': base['product'] and base['product']['id'], 'name': base['name'],
               'account_id': base['account'] and base['account']['id'], 'quantity': base['quantity'],
               'price_unit': base['price_unit'], 'discount': base['discount'], 'tax_ids': base['tax_ids'],
               'analytic_account_id': base['analytic_account_id']}
    if over.get('product'):
        # produk lain: akun, pajak, harga dan keterangan ikut default produk itu kecuali disebut
        row = {k: v for k, v in row.items() if k in ('quantity', 'discount', 'analytic_account_id')}
        row['product_id'] = _product(env, company, over['product']).id
    if over.get('description'):
        row['name'] = over['description'].strip()[:500]
    if over.get('account'):
        row['account_id'] = _account(env, company, over['account']).id
    for key in ('quantity', 'price_unit'):
        if over.get(key) is not None:
            row[key] = over[key]
    if over.get('taxes') is not None:
        row['tax_ids'] = [_tax(env, company, t, use).id for t in over['taxes']]
    if not row.get('product_id') and not row.get('name'):
        raise ToolError('Setiap baris butuh produk atau keterangan (description).')
    return {k: v for k, v in row.items() if v not in (None, False, '') or k == 'tax_ids'}


def _entry_row(env, company, base, over):
    row = dict(base or {})
    if over.get('account'):
        row['account_id'] = _account(env, company, over['account']).id
    if over.get('partner'):
        row['partner_id'] = _partner(env, company, over['partner']).id
    if over.get('description'):
        row['name'] = over['description'].strip()[:500]
    if over.get('debit') is not None or over.get('credit') is not None:
        row['debit'], row['credit'] = over.get('debit') or 0.0, over.get('credit') or 0.0
    if not row.get('account_id'):
        raise ToolError('Setiap baris jurnal butuh akun (account).')
    return row


# ----------------------------------------------------------------------
# Tool
# ----------------------------------------------------------------------
def _list_of(move_type, journal):
    if move_type.startswith('out_'):
        return 'penjualan'
    if move_type.startswith('in_'):
        return 'pembelian'
    return 'kas' if journal.type in CASH_JOURNALS else 'jurnal'


def _title(move_type, journal):
    if move_type in INVOICE_TYPES:
        return MOVE_TYPES[move_type]
    return 'Kas & bank' if journal.type in CASH_JOURNALS else 'Jurnal umum'


def _warnings(env, company, move_type, partner, when, total):
    out = []
    lock = company.fiscalyear_lock_date
    if lock and when <= lock:
        out.append(f'Tanggal {when} masih dalam periode yang dikunci (sampai {lock}): draft bisa disimpan, tetapi tidak '
                   'bisa diposting di tanggal itu.')
    if move_type in INVOICE_TYPES and partner:
        start = when.replace(day=1)
        same = env['account.move'].search([
            ('company_id', '=', company.id), ('move_type', '=', move_type), ('partner_id', '=', partner.id),
            ('state', '!=', 'cancel'), ('date', '>=', start), ('date', '<', start + relativedelta(months=1)),
            ('amount_total', '>=', total - 1), ('amount_total', '<=', total + 1)], limit=1)
        if same:
            out.append(f'Sudah ada {MOVE_TYPES[move_type].lower()} {same.name if same.name != "/" else f"Draft #{same.id}"} '
                       f'untuk {partner.name} di bulan yang sama dengan total yang sama. Pastikan tidak dobel.')
    return out


def propose_move(client_id, move_type, copy_from_move_id=None, partner=None, date=None, ref=None, journal=None,
                 lines=None):
    env, company = _client(client_id)
    source = env['account.move']
    if copy_from_move_id:
        source = source.search([('id', '=', copy_from_move_id), ('company_id', '=', company.id)])
        if not source:
            raise ToolError('Dokumen asal tidak ditemukan di klien ini.')
        if source.move_type != move_type:
            raise ToolError(f'Dokumen asal adalah {MOVE_TYPES.get(source.move_type, source.move_type)}, bukan '
                            f'{MOVE_TYPES[move_type]}.')
    when = _date(date) or _today(env)
    body = {'move_type': move_type, **({'ref': ref.strip()[:200]} if (ref or '').strip() else {})}
    if move_type in INVOICE_TYPES:
        use = INVOICE_TYPES[move_type]
        mitra = _partner(env, company, partner) if partner else source.partner_id
        if not mitra:
            raise ToolError('Sebutkan mitra (pelanggan/pemasok), atau dokumen yang disalin.')
        rows = _merge(_invoice_lines(source) if source else [], lines)
        if not rows:
            raise ToolError('Isi minimal satu baris (lines), atau dokumen yang disalin.')
        body.update(partner_id=mitra.id, invoice_date=str(when),
                    lines=[_invoice_row(env, company, use, b, o) for b, o in rows])
        move = env['account.move'].new(_move_vals(env, company, body))
        preview = _invoice_lines(move)
        # body akhir = isian pratinjau, supaya Simpan draft menyimpan persis yang tampil
        body['lines'] = [{'product_id': ln['product'] and ln['product']['id'], 'name': ln['name'],
                          'account_id': ln['account'] and ln['account']['id'], 'quantity': ln['quantity'],
                          'price_unit': ln['price_unit'], 'discount': ln['discount'], 'tax_ids': ln['tax_ids'],
                          'analytic_account_id': ln['analytic_account_id']} for ln in preview]
        for ln in body['lines']:
            if not ln['product_id']:
                del ln['product_id']
        totals = _totals(move)
        journal_rec = move.journal_id._origin
        tax_names = {t.id: t.name for t in env['account.tax'].browse({i for ln in preview for i in ln['tax_ids']})}
        card_lines = [{'label': ln['name'] or (ln['product'] or {}).get('display_name') or '',
                       'account': ln['account'] and f"{ln['account']['code']} {ln['account']['name']}",
                       'quantity': ln['quantity'], 'price_unit': ln['price_unit'], 'discount': ln['discount'],
                       'taxes': [tax_names[i] for i in ln['tax_ids']], 'subtotal': ln['subtotal']} for ln in preview]
        form_lines = preview
        total = totals['total']
        model_lines = [{'keterangan': c['label'], 'kuantitas': c['quantity'], 'harga': c['price_unit'],
                        'pajak': c['taxes'], 'subtotal': c['subtotal']} for c in card_lines]
        model_total = {'sebelum_pajak': totals['untaxed'], 'pajak': totals['tax'], 'total': totals['total']}
    else:
        mitra = env['res.partner']
        base = [{'account_id': ln.account_id.id, 'partner_id': ln.partner_id.id or None, 'name': ln.name or '',
                 'debit': ln.debit, 'credit': ln.credit, 'analytic_account_id': None} for ln in source.line_ids]
        rows = [_entry_row(env, company, b, o) for b, o in _merge(base, lines)]
        if journal:
            journal_rec = _journal(env, company, journal)
        elif source:
            journal_rec = source.journal_id
        else:
            # baris memakai akun kas/bank sebuah jurnal = transaksi kas & bank: masuk jurnal itu (daftar Kas & bank),
            # bukan jurnal umum
            Journal = env['account.journal']
            cash_journals = Journal.search(_journals(env, company) + [
                ('type', 'in', CASH_JOURNALS), ('default_account_id', 'in', [r['account_id'] for r in rows])])
            journal_rec = cash_journals if len(cash_journals) == 1 else                 Journal.search(_journals(env, company) + [('type', '=', 'general')], limit=1)
        cash = journal_rec.default_account_id
        if journal_rec.type in CASH_JOURNALS and cash and cash.id not in {r['account_id'] for r in rows}:
            # kas & bank: model cukup menulis akun lawan; baris kas/bank penyeimbang dari akun default jurnal (seperti form)
            diff = round(sum(r['debit'] - r['credit'] for r in rows), 2)
            if abs(diff) >= 0.5:
                rows.append({'account_id': cash.id, 'partner_id': None, 'name': (ref or '').strip()[:200],
                             'debit': max(-diff, 0.0), 'credit': max(diff, 0.0), 'analytic_account_id': None})
        if len(rows) < 2:
            raise ToolError('Jurnal butuh minimal dua baris (debit dan kredit).')
        body.update(journal_id=journal_rec.id, date=str(when), lines=rows)
        debit = round(sum(ln['debit'] for ln in body['lines']), 2)
        credit = round(sum(ln['credit'] for ln in body['lines']), 2)
        if abs(debit - credit) >= 0.5:
            raise ToolError(f'Debit {_rp(debit)} dan kredit {_rp(credit)} belum seimbang. Jangan menebak: tanya staf '
                            'nominal yang benar.')
        _move_vals(env, company, body)  # validasi sama dengan POST /moves (akun, mitra, jurnal milik klien)
        accounts = {a.id: a for a in env['account.account'].browse({ln['account_id'] for ln in body['lines']})}
        partners = {p.id: p for p in env['res.partner'].browse({ln['partner_id'] for ln in body['lines'] if ln.get('partner_id')})}
        form_lines = [{'id': None, 'account': _ref(accounts[ln['account_id']], 'code', 'name'),
                       'partner': _ref(partners.get(ln.get('partner_id')), 'name'), 'name': ln.get('name') or '',
                       'debit': ln['debit'], 'credit': ln['credit'], 'analytic_account_id': None} for ln in body['lines']]
        card_lines = [{'label': ln['name'], 'account': f"{ln['account']['code']} {ln['account']['name']}",
                       'partner': ln['partner'] and ln['partner']['name'], 'debit': ln['debit'], 'credit': ln['credit']}
                      for ln in form_lines]
        totals = {'debit': debit, 'credit': credit}
        total = debit
        model_lines = [{'akun': c['account'], 'mitra': c['partner'], 'keterangan': c['label'], 'debit': c['debit'],
                        'kredit': c['credit']} for c in card_lines]
        model_total = {'debit': debit, 'kredit': credit}
    title = _title(move_type, journal_rec)
    warnings = _warnings(env, company, move_type, mitra, when, total)
    origin = {'id': source.id, 'name': source.name if source.name and source.name != '/' else f'Draft #{source.id}'} \
        if source else None
    card = {
        'kind': 'move', 'status': 'proposed', 'client': {'id': company.id, 'name': company.name},
        'title': title, 'list': _list_of(move_type, journal_rec), 'move_type': move_type,
        'partner': mitra.name or None, 'date': str(when), 'ref': body.get('ref') or '',
        'journal': journal_rec.name or None, 'copied_from': origin,
        'lines': card_lines, 'totals': totals, 'warnings': warnings, 'body': body,
        # bentuk MoveDetail untuk "Ubah di form" (DocumentForm.fromDetail)
        'form': {'move_type': move_type, 'journal': _ref(journal_rec, 'name', 'code', 'type'),
                 'partner': _ref(mitra, 'name'), 'date': str(when), 'invoice_date': str(when), 'invoice_date_due': None,
                 'ref': body.get('ref') or '', 'kode_transaksi': None, 'reversed_entry': None, 'lines': form_lines},
        'move_id': None,
    }
    return {'status': 'kartu_usulan_tampil_belum_disimpan',
            'jenis': title, 'klien': company.name, 'mitra': mitra.name or None, 'tanggal': when, 'jurnal': journal_rec.name,
            'disalin_dari': origin and origin['name'], 'baris': model_lines, 'total': model_total,
            'peringatan': warnings, '_card': card}


def propose_note(client_id, text, pinned=False):
    env, company = _client(client_id)
    text = (text or '').strip()
    if not 0 < len(text) <= MAX_NOTE:
        raise ToolError(f'Isi catatan 1-{MAX_NOTE} karakter.')
    card = {'kind': 'note', 'status': 'proposed', 'client': {'id': company.id, 'name': company.name},
            'title': 'Catatan tim', 'body': {'body': text, 'pinned': bool(pinned)}, 'note_id': None}
    return {'status': 'kartu_catatan_tampil_belum_disimpan',
            'klien': company.name, '_card': card}


def propose_reminder(client_id, period=None, channel='whatsapp', instructions=None):
    env, company = _client(client_id)
    if not ai_available():
        raise ToolError('Draf pengingat AI belum aktif di server.')
    today = _today(env)
    start = _month(period) if period else today.replace(day=1) - relativedelta(months=1)
    if not start:
        raise ToolError('period harus YYYY-MM')
    facts = reminder_facts(_obligations(env, company, start, start + relativedelta(months=1, days=-1)), start, today)
    if not facts:
        raise ToolError(f'Tidak ada setoran atau lapor SPT masa {_masa(start)} {company.name} yang perlu diingatkan.')
    card = {'kind': 'reminder', 'status': 'proposed', 'client': {'id': company.id, 'name': company.name},
            'title': 'Pengingat ke klien', 'period': start.strftime('%Y-%m'), 'channel': channel,
            'instructions': (instructions or '').strip()[:500], 'facts': [f['text'] for f in facts]}
    return {'status': 'kartu_pengingat_tampil_pesan_belum_dibuat',
            'klien': company.name, 'masa': _masa(start), 'yang_diingatkan': card['facts'], '_card': card}


ACCOUNT_KINDS = {
    'beban': ('expense', 'expense_depreciation', 'expense_direct_cost'),
    'pendapatan': ('income', 'income_other'),
    'kas_bank': ('asset_cash',),
    'aset': ('asset_receivable', 'asset_current', 'asset_prepayments', 'asset_non_current', 'asset_fixed'),
    'kewajiban': ('liability_payable', 'liability_current', 'liability_credit_card', 'liability_non_current'),
    'modal': ('equity', 'equity_unaffected'),
}


def list_accounts(client_id, kind):
    """Bagan akun klien per kelompok, untuk memilih akun baris jurnal dari uraian staf."""
    env, company = _client(client_id)
    accounts = env['account.account'].search([('company_ids', 'in', company.id), ('active', '=', True),
                                              ('account_type', 'in', ACCOUNT_KINDS[kind])], order='code', limit=120)
    return {'kelompok': kind, 'akun': [f'{a.code} {a.name}' for a in accounts]}


DRAFT_FUNCS = {f.__name__: f for f in (propose_move, propose_note, propose_reminder, list_accounts)}


def _n(t):
    return [t, 'null']


def _tool(name, desc, props):
    return {'type': 'function', 'name': name, 'description': desc, 'strict': True,
            'parameters': {'type': 'object', 'properties': props, 'required': list(props), 'additionalProperties': False}}


CID = {'type': 'integer', 'description': 'client_id dari konteks halaman atau dari daftar klien'}
LINE = {'type': 'object', 'additionalProperties': False, 'required': [
    'description', 'product', 'account', 'quantity', 'price_unit', 'taxes', 'partner', 'debit', 'credit'], 'properties': {
    'description': {'type': _n('string'), 'description': 'keterangan baris'},
    'product': {'type': _n('string'), 'description': 'nama/kode produk atau jasa (faktur/tagihan)'},
    'account': {'type': _n('string'), 'description': 'kode atau nama akun'},
    'quantity': {'type': _n('number')}, 'price_unit': {'type': _n('number'), 'description': 'harga satuan sebelum pajak'},
    'taxes': {'type': _n('array'), 'items': {'type': 'string'},
              'description': 'nama pajak persis seperti di Odoo; [] = tanpa pajak; null = ikut dokumen asal / default produk'},
    'partner': {'type': _n('string'), 'description': 'mitra baris (jurnal saja)'},
    'debit': {'type': _n('number'), 'description': 'jurnal saja'}, 'credit': {'type': _n('number'), 'description': 'jurnal saja'},
}}
TOOLS = [
    _tool('propose_move', 'Siapkan USULAN draft dokumen (faktur, tagihan, retur, kas & bank, jurnal umum) sebagai kartu. '
          'Tidak menyimpan: staf yang menekan Simpan draft. Total dan pajak dihitung Odoo. Untuk "seperti bulan lalu / '
          'seperti dokumen X": cari dulu dengan find_documents, lalu isi copy_from_move_id; mitra, jurnal dan baris disalin, '
          'dan baris ke-i di lines hanya menimpa isian yang tidak null di baris ke-i dokumen asal (lines null = salin semua).',
          {'client_id': CID,
           'move_type': {'type': 'string', 'enum': ['out_invoice', 'in_invoice', 'out_refund', 'in_refund', 'entry'],
                         'description': 'out_invoice faktur penjualan, in_invoice tagihan pembelian, *_refund retur, entry '
                                        'kas & bank atau jurnal umum'},
           'copy_from_move_id': {'type': _n('integer'), 'description': 'id dokumen jenis sama yang disalin'},
           'partner': {'type': _n('string'), 'description': 'nama mitra; null = dari dokumen asal'},
           'date': {'type': _n('string'), 'description': 'YYYY-MM-DD; null = hari ini'},
           'ref': {'type': _n('string'), 'description': 'referensi / nomor dokumen / keterangan, HANYA bila disebut staf; '
                                                        'jangan mengarang'},
           'journal': {'type': _n('string'), 'description': 'entry saja: nama/kode jurnal (mis. Kas, Bank Mandiri); null = '
                                                            'jurnal dokumen asal atau jurnal umum. Untuk kas & bank cukup '
                                                            'baris akun lawan: baris kas/bank penyeimbang dibuat server'},
           'lines': {'type': _n('array'), 'items': LINE}}),
    _tool('list_accounts', 'Daftar akun klien (kode dan nama, sebagian berbahasa Inggris) per kelompok, untuk memilih akun '
          'baris jurnal atau kas & bank dari uraian staf (mis. listrik -> beban: Electricity).',
          {'client_id': CID, 'kind': {'type': 'string', 'enum': list(ACCOUNT_KINDS)}}),
    _tool('propose_note', 'Siapkan USULAN catatan tim untuk satu klien sebagai kartu. Tidak menyimpan: staf menekan Simpan.',
          {'client_id': CID, 'text': {'type': 'string'}, 'pinned': {'type': 'boolean', 'description': 'sematkan di atas'}}),
    _tool('propose_reminder', 'Siapkan kartu pengingat setor/lapor pajak ke klien. Kartu membuka draf pesan WhatsApp/email '
          'yang diperiksa dan dikirim staf sendiri. Isinya dari kewajiban masa itu yang belum beres.',
          {'client_id': CID, 'period': {'type': _n('string'), 'description': 'masa YYYY-MM, biasanya masa di konteks halaman; null = bulan lalu'},
           'channel': {'type': 'string', 'enum': ['whatsapp', 'email']},
           'instructions': {'type': _n('string'), 'description': 'HANYA permintaan khusus staf tentang isi atau nada pesan '
                                                                 '(mis. "nada lebih tegas", "minta faktur pajak masukan"); null '
                                                                 'bila staf tidak menyebutnya. Fakta pajak diisi server.'}}),
]
