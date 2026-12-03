# -*- coding: utf-8 -*-
"""Endpoint baca: umur piutang & hutang, aset tetap & penyusutan (komersial vs fiskal), PPh 21 per karyawan
(1721-A1), dan daftar dokumen. Konvensi sama dengan api.py (json2, auth user, tanpa sudo)."""
import math
from collections import defaultdict
from datetime import date

from werkzeug.exceptions import BadRequest, Forbidden, NotFound

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request

from .api import API, CLIENT, _arg, _client, _date, _int, _ref, _require_json, _today
from .xlsx import xlsx_response

# Kelompok umur (hari lewat jatuh tempo): (kunci, label, batas atas inklusif; None = tak terbatas)
AGING_BUCKETS = [('current', 'Belum jatuh tempo', 0), ('d30', '1–30 hari', 30), ('d60', '31–60 hari', 60),
                 ('d90', '61–90 hari', 90), ('d90plus', '> 90 hari', None)]
AGING_KINDS = {'receivable': ('asset_receivable', 'Umur Piutang'), 'payable': ('liability_payable', 'Umur Hutang')}
MOVE_TYPES = {
    'out_invoice': 'Faktur penjualan', 'out_refund': 'Retur penjualan', 'in_invoice': 'Tagihan pembelian',
    'in_refund': 'Retur pembelian', 'entry': 'Jurnal', 'out_receipt': 'Kuitansi penjualan',
    'in_receipt': 'Kuitansi pembelian',
}
# Entri di jurnal ini = pembayaran & mutasi kas/bank: jenis "cash" (Kas & bank), dipisah dari "entry" (Jurnal)
CASH_JOURNALS = ('bank', 'cash', 'credit')
DOCUMENT_LIMIT_MAX = 200


def _bucket(days_overdue):
    for key, _label, upper in AGING_BUCKETS:
        if upper is None or days_overdue <= upper:
            return key
    return AGING_BUCKETS[-1][0]


def _aging(env, company, kind, as_of):
    """Sisa per baris piutang/hutang per tanggal as_of: saldo - pelunasan (partial reconcile) s.d. as_of.
    Piutang positif = tagihan ke pelanggan; hutang dibalik tandanya agar positif = kewajiban ke pemasok."""
    account_type, _title = AGING_KINDS[kind]
    sign = 1 if kind == 'receivable' else -1
    cur = company.currency_id
    lines = env['account.move.line'].search([
        ('company_id', '=', company.id), ('parent_state', '=', 'posted'),
        ('account_id.account_type', '=', account_type), ('date', '<=', as_of),
        # sudah lunas sebelum as_of tidak perlu dihitung
        '|', ('reconciled', '=', False), ('full_reconcile_id.partial_reconcile_ids.max_date', '>', as_of),
    ], order='date_maturity, date, id')
    partners = {}
    for line in lines:
        residual = line.balance \
            - sum(p.amount for p in line.matched_credit_ids if p.max_date <= as_of) \
            + sum(p.amount for p in line.matched_debit_ids if p.max_date <= as_of)
        residual *= sign
        if cur.is_zero(residual):
            continue
        due = line.date_maturity or line.date
        overdue = (as_of - due).days
        bucket = _bucket(overdue)
        key = line.partner_id.id or 0
        group = partners.setdefault(key, {
            'partner': _ref(line.partner_id, 'name', 'vat') if line.partner_id else None,
            'buckets': {k: 0.0 for k, _l, _u in AGING_BUCKETS}, 'total': 0.0, 'lines': [],
        })
        group['buckets'][bucket] += residual
        group['total'] += residual
        group['lines'].append({
            'id': line.id, 'move': _ref(line.move_id, 'name'), 'ref': line.move_id.ref or '',
            'date': line.date, 'due_date': due, 'days_overdue': max(overdue, 0), 'bucket': bucket,
            'original': line.balance * sign, 'residual': residual,
        })
    rows = sorted(partners.values(), key=lambda g: -g['total'])
    totals = {k: sum(g['buckets'][k] for g in rows) for k, _l, _u in AGING_BUCKETS}
    return rows, totals


def _asset_rows(env, company, year):
    """Per aset: penyusutan komersial (jadwal terposting) dan fiskal (UU PPh Pasal 11) untuk tahun pajak."""
    from odoo.addons.l10n_id_layes.models.asset import FISCAL_GROUPS, FISCAL_LIFE

    start, end = date(year, 1, 1), date(year, 12, 31)
    groups = dict(FISCAL_GROUPS)
    assets = env['l10n_id_layes.asset'].search([
        ('company_id', '=', company.id), ('state', '!=', 'draft'), ('acquisition_date', '<=', end),
        '|', ('disposal_date', '=', False), ('disposal_date', '>=', start)], order='acquisition_date, id')
    rows = []
    for asset in assets:
        disposed = asset.state == 'disposed' and asset.disposal_date <= end
        posted = asset.line_ids.filtered(lambda l: l.move_id.state == 'posted')
        com_before = asset.opening_accumulated + sum(posted.filtered(lambda l: l.date < start).mapped('amount'))
        com_year = sum(posted.filtered(lambda l: start <= l.date <= end).mapped('amount'))
        row = {
            'id': asset.id, 'name': asset.name, 'state': asset.state,
            'acquisition_date': asset.acquisition_date, 'value': asset.value,
            'disposal_date': asset.disposal_date or None,
            'account': _ref(asset.account_asset_id, 'code', 'name'),
            'commercial': {
                'method': asset.method, 'life': asset.useful_life, 'salvage': asset.salvage_value,
                'opening_book': asset.value - com_before, 'depreciation': com_year,
                'accumulated': com_before + com_year,
                'closing_book': 0.0 if disposed else asset.value - com_before - com_year,
            },
            'fiscal': None,
        }
        if asset.fiscal_group:
            last = asset.disposal_date if disposed else end
            # Pasal 11: mulai bulan perolehan, tanpa nilai residu, masa manfaat kelompok, bangunan garis lurus
            schedule = asset.new({
                'company_id': company.id, 'value': asset.value, 'salvage_value': 0.0,
                'depreciation_start_date': asset.acquisition_date, 'useful_life': FISCAL_LIFE[asset.fiscal_group],
                'method': 'linear' if asset.fiscal_group.startswith('bangunan') else asset.method,
            })._schedule()
            fis_before = sum(a for d, a in schedule if d < start)
            fis_year = sum(a for d, a in schedule if start <= d <= last)
            row['fiscal'] = {
                'group': asset.fiscal_group, 'group_label': groups[asset.fiscal_group],
                'method': 'linear' if asset.fiscal_group.startswith('bangunan') else asset.method,
                'life': FISCAL_LIFE[asset.fiscal_group],
                'opening_book': asset.value - fis_before, 'depreciation': fis_year,
                'accumulated': fis_before + fis_year,
                'closing_book': 0.0 if disposed else asset.value - fis_before - fis_year,
                'difference': com_year - fis_year,  # > 0: koreksi positif
            }
        rows.append(row)
    return rows


def _payroll_rows(env, company, year):
    """PPh 21 per karyawan setahun dari slip gaji terposting + perhitungan 1721-A1 (Pasal 17 atas setahun),
    rumus sama dengan masa terakhir di l10n_id_layes_payroll."""
    from odoo.addons.l10n_id_layes_payroll.models.payroll import (
        BIAYA_JABATAN_MONTHLY_MAX, BIAYA_JABATAN_RATE, PTKP, _pasal_17)

    slips = env['l10n_id_layes.payslip'].search([
        ('company_id', '=', company.id), ('state', '=', 'posted'),
        ('date', '>=', date(year, 1, 1)), ('date', '<=', date(year, 12, 31))], order='date')
    show_nik = env.user.has_group('hr.group_hr_user')
    by_employee = defaultdict(lambda: env['l10n_id_layes.payslip'])
    for slip in slips:
        by_employee[slip.employee_id] |= slip
    rows = []
    for employee, emp_slips in sorted(by_employee.items(), key=lambda kv: kv[0].name or ''):
        last = emp_slips[-1]
        bruto = sum(emp_slips.mapped('taxable_gross'))
        pension = sum(emp_slips.mapped('pension_employee'))
        biaya_jabatan = min(bruto * BIAYA_JABATAN_RATE, BIAYA_JABATAN_MONTHLY_MAX * len(emp_slips))
        neto = bruto - biaya_jabatan - pension
        ptkp = PTKP[last.ptkp_status]
        pkp = max(neto - ptkp, 0.0) // 1000 * 1000
        annual = math.floor(_pasal_17(pkp))
        withheld = sum(emp_slips.mapped('pph21'))
        rows.append({
            'employee': {'id': employee.id, 'name': employee.name,
                         'nik': (employee.identification_id or '') if show_nik else None},
            'ptkp_status': last.ptkp_status, 'months_count': len(emp_slips),
            'first_month': emp_slips[0].date.month, 'last_month': last.date.month, 'final': last.final,
            'months': {s.date.month: {'gross': s.gross, 'taxable_gross': s.taxable_gross, 'ter_rate': s.ter_rate,
                                      'pph21': s.pph21, 'final': s.final} for s in emp_slips},
            'a1': {'bruto': bruto, 'biaya_jabatan': biaya_jabatan, 'pension': pension, 'neto': neto,
                   'ptkp': ptkp, 'pkp': pkp, 'pph21_annual': annual, 'pph21_withheld': withheld,
                   'difference': annual - withheld},
        })
    return rows


def _payroll_env(client_id):
    env, company = _client(client_id)
    Slip = env['l10n_id_layes.payslip'] if 'l10n_id_layes.payslip' in env else None
    if Slip is None:
        raise BadRequest('Modul penggajian Layes (l10n_id_layes_payroll) belum terpasang.')
    if not Slip.has_access('read'):
        raise Forbidden('Rincian gaji karyawan hanya untuk grup HR Administrator di Odoo.')
    return env, company


def _year(env):
    return _int('year', _today(env).year)


def _aging_kind():
    kind = _arg('kind', 'receivable')
    if kind not in AGING_KINDS:
        raise BadRequest('kind harus receivable atau payable')
    return kind


def move_type_label(move):
    if move.move_type == 'entry' and move.journal_id.type in CASH_JOURNALS:
        return 'Kas & bank'
    return MOVE_TYPES.get(move.move_type, move.move_type)


def _type_domain(types):
    """Domain ATAU untuk filter jenis dokumen; 'cash' dan 'entry' sama-sama move_type entry, dibedakan jurnalnya."""
    leaves = []
    for t in types:
        if t in ('cash', 'entry'):
            leaves.append(['&', ('move_type', '=', 'entry'),
                           ('journal_id.type', 'in' if t == 'cash' else 'not in', CASH_JOURNALS)])
        else:
            leaves.append([('move_type', '=', t)])
    return ['|'] * (len(leaves) - 1) + [term for leaf in leaves for term in leaf]


def _cash_flow(move):
    """(masuk, keluar) dari baris kas/bank. Pindah antar kas mengisi keduanya. Pembayaran yang masih lewat akun
    perantara (belum menyentuh akun kas) memakai arah pembayarannya."""
    if move.move_type != 'entry' or move.journal_id.type not in CASH_JOURNALS:
        return None, None
    cash = move.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_cash')
    payment = move.origin_payment_id
    if not cash and payment:
        return (move.amount_total, 0.0) if payment.payment_type == 'inbound' else (0.0, move.amount_total)
    return sum(cash.mapped('debit')), sum(cash.mapped('credit'))


def _document(m):
    cash_in, cash_out = _cash_flow(m)
    return {
        'id': m.id, 'name': m.name if m.name and m.name != '/' else 'Draft', 'date': m.date,
        'move_type': m.move_type, 'type_label': move_type_label(m),
        'journal': m.journal_id.name, 'journal_type': m.journal_id.type, 'partner': m.partner_id.name or '', 'ref': m.ref or '',
        'state': m.state, 'payment_state': m.payment_state if m.is_invoice(include_receipts=True) else None,
        'due_date': m.invoice_date_due or None, 'amount': m.amount_total,
        'residual': m.amount_residual if m.is_invoice(include_receipts=True) else None,
        'cash_in': cash_in, 'cash_out': cash_out,
        # jurnal pembayaran / mutasi bank: dikembalikan ke draft lewat pembayarannya, bukan dari daftar
        'generated': bool(m.origin_payment_id or m.statement_line_id),
        'url': f'/odoo/account.move/{m.id}',
    }


class ConsultantBooksApi(http.Controller):

    # -- Umur piutang & hutang ---------------------------------------------
    @http.route(CLIENT + '/aging', type='json2', auth='user', methods=['GET'], readonly=True)
    def aging(self, client_id):
        """Umur piutang/hutang ?kind=receivable|payable&date= per mitra dan per dokumen, dikelompokkan menurut
        hari lewat jatuh tempo."""
        env, company = _client(client_id)
        kind = _aging_kind()
        as_of = _date('date', _today(env))
        rows, totals = _aging(env, company, kind, as_of)
        return {
            'kind': kind, 'date': as_of,
            'buckets': [{'key': k, 'label': label} for k, label, _u in AGING_BUCKETS],
            'partners': rows, 'totals': totals, 'total': sum(totals.values()),
        }

    @http.route(CLIENT + '/aging/export', type='http', auth='user', methods=['GET'])
    def aging_export(self, client_id, **_kw):
        env, company = _client(client_id)
        kind = _aging_kind()
        as_of = _date('date', _today(env))
        rows, totals = _aging(env, company, kind, as_of)
        title = AGING_KINDS[kind][1]
        columns = [('Mitra / dokumen', 'text', 36), ('NPWP', 'text', 20), ('Tanggal', 'date', 12),
                   ('Jatuh tempo', 'date', 12), ('Hari lewat', 'int', 10)] + \
                  [(label, 'money', 16) for _k, label, _u in AGING_BUCKETS] + [('Total', 'money', 18)]
        table = []
        for group in rows:
            partner = group['partner']
            table.append([partner['name'] if partner else 'Tanpa mitra', partner and partner['vat'] or None,
                          None, None, None] + [group['buckets'][k] for k, _l, _u in AGING_BUCKETS] + [group['total']])
            for line in group['lines']:
                table.append(['    ' + line['move']['name'] + (f" · {line['ref']}" if line['ref'] else ''), None,
                              line['date'], line['due_date'], line['days_overdue']] +
                             [line['residual'] if line['bucket'] == k else None for k, _l, _u in AGING_BUCKETS] +
                             [line['residual']])
        return xlsx_response(
            f'{title} {company.name} {as_of}.xlsx', title, f'{company.name} · per {as_of.strftime("%d/%m/%Y")}',
            columns, table, ['Total', None, None, None, None] + [totals[k] for k, _l, _u in AGING_BUCKETS] +
            [sum(totals.values())])

    # -- Aset tetap --------------------------------------------------------
    @http.route(CLIENT + '/assets', type='json2', auth='user', methods=['GET'], readonly=True)
    def assets(self, client_id):
        """Daftar aset ?year=: penyusutan komersial vs fiskal tahun pajak, nilai buku awal & akhir tahun."""
        env, company = _client(client_id)
        year = _year(env)
        rows = _asset_rows(env, company, year)

        def total(side, key):
            return sum(r[side][key] for r in rows if r[side])
        return {
            'year': year, 'assets': rows,
            'totals': {
                'value': sum(r['value'] for r in rows),
                'commercial': {k: total('commercial', k) for k in ('depreciation', 'accumulated', 'closing_book')},
                'fiscal': {k: total('fiscal', k) for k in ('depreciation', 'accumulated', 'closing_book', 'difference')},
            },
            'without_fiscal_group': sum(1 for r in rows if not r['fiscal']),
        }

    @http.route(CLIENT + '/assets/export', type='http', auth='user', methods=['GET'])
    def assets_export(self, client_id, **_kw):
        """Lampiran daftar penyusutan fiskal (format lampiran 1A SPT 1771, per kelompok harta)."""
        env, company = _client(client_id)
        year = _year(env)
        rows = sorted(_asset_rows(env, company, year),
                      key=lambda r: (r['fiscal']['group'] if r['fiscal'] else 'zz', r['acquisition_date']))
        method = {'linear': 'Garis lurus', 'degressive': 'Saldo menurun'}
        columns = [('Nama harta', 'text', 34), ('Kelompok harta', 'text', 26), ('Tanggal perolehan', 'date', 12),
                   ('Harga perolehan', 'money', 18), ('Nilai sisa buku fiskal awal tahun', 'money', 18),
                   ('Metode fiskal', 'text', 14), ('Penyusutan fiskal tahun ini', 'money', 18),
                   ('Nilai sisa buku fiskal akhir tahun', 'money', 18), ('Penyusutan komersial tahun ini', 'money', 18),
                   ('Selisih (koreksi)', 'money', 16), ('Keterangan', 'text', 24)]
        table = []
        for r in rows:
            f = r['fiscal']
            note = f"Dilepas {r['disposal_date'].strftime('%d/%m/%Y')}" if r['disposal_date'] else ''
            table.append([r['name'], f['group_label'] if f else 'Kelompok belum diisi', r['acquisition_date'],
                          r['value'], f and f['opening_book'], f and method[f['method']], f and f['depreciation'],
                          f and f['closing_book'], r['commercial']['depreciation'], f and f['difference'],
                          note or None])
        fsum = lambda k: sum(r['fiscal'][k] for r in rows if r['fiscal'])  # noqa: E731
        return xlsx_response(
            f'Daftar Penyusutan Fiskal {company.name} {year}.xlsx', 'Daftar Penyusutan Fiskal',
            f'{company.name} · tahun pajak {year}', columns, table,
            ['Total', None, None, sum(r['value'] for r in rows), fsum('opening_book'), None, fsum('depreciation'),
             fsum('closing_book'), sum(r['commercial']['depreciation'] for r in rows), fsum('difference'), None])

    # -- PPh 21 per karyawan -----------------------------------------------
    @http.route(CLIENT + '/payroll', type='json2', auth='user', methods=['GET'], readonly=True)
    def payroll(self, client_id):
        """PPh 21 per karyawan ?year= dari slip gaji terposting + perhitungan 1721-A1. Butuh akses slip gaji."""
        env, company = _payroll_env(client_id)
        year = _year(env)
        rows = _payroll_rows(env, company, year)
        keys = ('bruto', 'biaya_jabatan', 'pension', 'neto', 'pkp', 'pph21_annual', 'pph21_withheld', 'difference')
        return {
            'year': year, 'employees': rows,
            'last_month': max((r['last_month'] for r in rows), default=None),
            'totals': {k: sum(r['a1'][k] for r in rows) for k in keys},
        }

    @http.route(CLIENT + '/payroll/export', type='http', auth='user', methods=['GET'])
    def payroll_export(self, client_id, **_kw):
        env, company = _payroll_env(client_id)
        year = _year(env)
        rows = _payroll_rows(env, company, year)
        columns = [('Nama karyawan', 'text', 28), ('NIK / NPWP', 'text', 20), ('PTKP', 'text', 8),
                   ('Masa', 'text', 10), ('Penghasilan bruto', 'money', 18), ('Biaya jabatan', 'money', 15),
                   ('Iuran pensiun / JHT', 'money', 15), ('Penghasilan neto', 'money', 18), ('PTKP setahun', 'money', 15),
                   ('PKP (dibulatkan)', 'money', 18), ('PPh 21 Pasal 17 setahun', 'money', 18),
                   ('PPh 21 sudah dipotong', 'money', 18), ('Kurang (lebih) potong', 'money', 18)]
        table = [[r['employee']['name'], r['employee']['nik'] or None, r['ptkp_status'],
                  f"{r['first_month']:02d}–{r['last_month']:02d}", *(r['a1'][k] for k in (
                      'bruto', 'biaya_jabatan', 'pension', 'neto', 'ptkp', 'pkp', 'pph21_annual', 'pph21_withheld',
                      'difference'))] for r in rows]
        keys = ('bruto', 'biaya_jabatan', 'pension', 'neto', 'ptkp', 'pkp', 'pph21_annual', 'pph21_withheld',
                'difference')
        return xlsx_response(
            f'Rekap 1721-A1 {company.name} {year}.xlsx', 'Rekap 1721-A1', f'{company.name} · tahun pajak {year}',
            columns, table, ['Total', None, None, None, *(sum(r['a1'][k] for r in rows) for k in keys)])

    # -- Dokumen -----------------------------------------------------------
    @http.route(CLIENT + '/documents', type='json2', auth='user', methods=['GET'], readonly=True)
    def documents(self, client_id):
        """Dokumen akuntansi ?state=draft|posted|all&type=out_invoice,entry,cash,...&q=&date_from=&date_to=
        &limit=&offset=, terbaru dulu. `counts` memakai filter yang sama kecuali state. Posting/draft lewat document_action; pengeditan isi tetap di Odoo (url)."""
        env, company = _client(client_id)
        state = _arg('state', 'all')
        if state not in ('draft', 'posted', 'all'):
            raise BadRequest('state harus draft, posted atau all')
        domain = [('company_id', '=', company.id), ('state', 'in', ('draft', 'posted'))]
        types = [t for t in (_arg('type') or '').split(',') if t]
        if any(t not in MOVE_TYPES and t != 'cash' for t in types):
            raise BadRequest('type tidak dikenal')
        if types:
            domain += _type_domain(types)
        if search := _arg('q'):
            domain += ['|', '|', ('name', 'ilike', search), ('ref', 'ilike', search),
                       ('partner_id.name', 'ilike', search)]
        if date_from := _date('date_from'):
            domain.append(('date', '>=', date_from))
        if date_to := _date('date_to'):
            domain.append(('date', '<=', date_to))
        limit = min(max(_int('limit', 50), 1), DOCUMENT_LIMIT_MAX)
        offset = max(_int('offset', 0), 0)
        Move = env['account.move']
        counts = dict(Move._read_group(domain, ['state'], ['__count']))
        if state != 'all':
            domain.append(('state', '=', state))
        moves = Move.search(domain, order='date desc, id desc', limit=limit, offset=offset)
        return {
            'total': Move.search_count(domain), 'limit': limit, 'offset': offset,
            'counts': {'draft': counts.get('draft', 0), 'posted': counts.get('posted', 0)},
            'documents': [_document(m) for m in moves],
        }

    @http.route(CLIENT + '/documents/<int:move_id>/<any(post,draft):action>', type='json2', auth='user', methods=['POST'])
    def document_action(self, client_id, move_id, action, **body):
        """POST .../post (posting draft) atau .../draft (kembalikan ke draft). Dengan hak user sendiri, tanpa sudo:
        cek Odoo (tanggal kunci, field wajib, entri terkunci hash, hak grup) tetap berlaku -> 422/403."""
        _require_json()
        env, company = _client(client_id)
        if not env.user.has_group('account.group_account_user'):
            raise Forbidden('Posting dokumen hanya untuk grup Bookkeeper (Show Full Accounting Features) di Odoo.')
        move = env['account.move'].search([('id', '=', move_id), ('company_id', '=', company.id)])
        if not move:
            raise NotFound('Dokumen tidak ditemukan')
        if action == 'post':
            if move.state != 'draft':
                raise UserError('Hanya dokumen draft yang bisa diposting.')
            move.action_post()
        else:
            if move.state != 'posted':
                raise UserError('Hanya dokumen terposting yang bisa dikembalikan ke draft.')
            # button_draft Odoo melepas rekonsiliasi pembayaran diam-diam; untuk itu staf harus sadar dan pakai Odoo
            if move.is_invoice(include_receipts=True) and move.payment_state in ('paid', 'in_payment', 'partial'):
                raise UserError('Dokumen ini sudah ada pembayarannya. Kembalikan ke draft di Odoo bila memang perlu '
                                '(pembayaran akan dilepas dari dokumen).')
            move.button_draft()
        return _document(move)

    @http.route(CLIENT + '/documents/<int:move_id>', type='json2', auth='user', methods=['DELETE'])
    def document_delete(self, client_id, move_id, **body):
        """DELETE: hapus dokumen draft. Aturan Odoo tetap berlaku (mis. draft yang pernah diposting) -> 422."""
        _require_json()
        env, company = _client(client_id)
        if not env.user.has_group('account.group_account_user'):
            raise Forbidden('Menghapus dokumen hanya untuk grup Bookkeeper (Show Full Accounting Features) di Odoo.')
        move = env['account.move'].search([('id', '=', move_id), ('company_id', '=', company.id)])
        if not move:
            raise NotFound('Dokumen tidak ditemukan')
        if move.state != 'draft':
            raise UserError('Hanya dokumen draft yang bisa dihapus.')
        move.unlink()
        return {'id': move_id, 'deleted': True}
