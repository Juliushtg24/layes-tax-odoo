# -*- coding: utf-8 -*-
"""JSON API untuk frontend konsultan pajak (folder ../frontend di samping repo ini). Satu company Odoo = satu klien.

* type='json2': body dan respons JSON polos; error = kode status HTTP (400 parameter, 403 hak akses, 404 klien/data
  tidak ada, 415 bukan JSON, 422 UserError) dengan body {"name", "message", ...}.
  GET membaca parameter dari query string, POST/PATCH/DELETE dari body JSON.
* auth='user': cookie session Odoo. Login lewat POST /web/session/authenticate (JSON-RPC bawaan Odoo).
* Tanpa sudo: grup dan hak akses Odoo user yang login tetap berlaku. Klien yang boleh dibuka = company di
  "Allowed Companies" user; tiap request dibatasi ke satu klien lewat allowed_company_ids.
"""
from datetime import UTC, date, timedelta
from zoneinfo import ZoneInfo

from dateutil.relativedelta import relativedelta
from werkzeug.exceptions import BadRequest, Forbidden, NotFound, UnsupportedMediaType

from odoo import Command, fields, http
from odoo.exceptions import UserError
from odoo.http import request
from odoo.http.stream import content_disposition

from odoo.addons.l10n_id_layes.wizard.financial_report import BULAN, REPORT_TYPES, TAX_CREDIT_ACCOUNTS

from ..models.consultant import ANNUAL_CODE

API = '/layes/api/v1'
CLIENT = API + '/clients/<int:client_id>'

# Kewajiban pajak masa: (kode, label, akun hutang, tanggal setor, tanggal lapor); 'eom' = akhir bulan berikutnya.
# Akun None = tidak dihitung dari buku besar: status setor mengikuti yang dicatat staf.
# PMK 81/2024: setor PPh potong/pungut tgl 15 dan PPN akhir bulan berikutnya; lapor SPT Masa PPh tgl 20 dan
# SPT Masa PPN akhir bulan berikutnya. Tenggat pada Sabtu, Minggu, libur nasional atau cuti bersama bergeser ke hari
# kerja berikutnya. Konfirmasi ke konsultan pajak.
OBLIGATIONS = [
    ('ppn', 'PPN', '22103-00', 'eom', 'eom'),
    ('pph21', 'PPh 21', '22000-00', 15, 20),
    ('pph23', 'PPh 23', '22101-00', 15, 20),
    ('pph4_2', 'PPh 4(2)', '22105-00', 15, 20),
    ('pph25', 'PPh 25', None, 15, 15),
    ('pph_final', 'PPh Final UMKM', None, 15, 15),
    ('pph22', 'PPh 22', '22106-00', 15, 20),
    ('pph15', 'PPh 15', None, 15, 20),
    ('pph26', 'PPh 26', '22107-00', 15, 20),
    ('spt_tahunan', 'SPT Tahunan', None, 'annual', 'annual'),
]
# Cukup disetor: setoran ber-NTPN dianggap sudah lapor, jadi tidak ada SPT Masa terpisah.
PAY_ONLY = {'pph25', 'pph_final'}
# PPN Masukan yang belum dikompensasikan ke PPN Keluaran mengurangi sisa PPN yang harus disetor.
PPN_INPUT_ACCOUNT = '13604-00'
# Libur nasional bertanggal tetap. Libur berpindah (Imlek, Idul Fitri, ...) dan cuti bersama dari SKB 3 Menteri diisi
# tiap tahun di Odoo sebagai cuti global kalender kerja (Settings → Technical → Resource → Time Off / "Public Holidays").
FIXED_HOLIDAYS = {(1, 1), (5, 1), (6, 1), (8, 17), (12, 25)}
JAKARTA = ZoneInfo('Asia/Jakarta')
DUE_SOON_DAYS = 7
INCOME_TYPES = ('income', 'income_other')
EXPENSE_TYPES = ('expense', 'expense_depreciation', 'expense_direct_cost')
CORRECTION_FIELDS = {'year', 'account_id', 'kind', 'amount', 'name'}
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


# ----------------------------------------------------------------------
# Parameter & konteks klien
# ----------------------------------------------------------------------
def _arg(name, default=None):
    """Parameter dari body JSON / path, atau dari query string (GET json2 tidak meneruskan query string)."""
    value = request.params.get(name)
    if value is None:
        value = request.httprequest.args.get(name)
    return default if value in (None, '') else value


def _int(name, default=None):
    value = _arg(name, default)
    try:
        return None if value is None else int(value)
    except (TypeError, ValueError):
        raise BadRequest(f'{name} harus berupa angka')


def _date(name, default=None):
    value = _arg(name)
    if value is None:
        return default
    try:
        return fields.Date.to_date(value)
    except ValueError:
        raise BadRequest(f'{name} harus tanggal YYYY-MM-DD')


def _target_states():
    target = _arg('target_move', 'posted')
    if target not in ('posted', 'all'):
        raise BadRequest('target_move harus posted atau all')
    return target, ('posted',) if target == 'posted' else ('draft', 'posted')


def _today(env):
    return fields.Date.context_today(env.user)


def _period(env):
    """Masa pajak ?period=YYYY-MM -> (awal, akhir). Default bulan lalu: masa yang sedang disetor/dilapor."""
    value = _arg('period')
    if value:
        try:
            start = date(int(value[:4]), int(value[5:7]), 1)
        except ValueError:
            raise BadRequest('period harus YYYY-MM')
    else:
        start = _today(env).replace(day=1) - relativedelta(months=1)
    return start, start + relativedelta(months=1, days=-1)


def _require_json():
    """Penulisan hanya lewat body JSON. Browser tidak bisa mengirim Content-Type ini lintas situs tanpa preflight
    CORS, jadi ini menggantikan token CSRF (json2 tidak memeriksa CSRF, cookie session Odoo tidak SameSite=Strict)."""
    if request.httprequest.mimetype != 'application/json':
        raise UnsupportedMediaType('Gunakan Content-Type: application/json')


def _require_staff(env):
    """Login portal (direktur/PIC klien) punya company klien, tapi hanya boleh memakai endpoint akun & login."""
    if not env.user.has_group('account.group_account_readonly'):
        raise Forbidden('Halaman ini hanya untuk staf Layes.')


def _client(client_id):
    """(env klien, company). 404 bila company tidak ada di Allowed Companies user."""
    _require_staff(request.env)
    company = request.env.user.company_ids.filtered(lambda c: c.id == client_id)
    if not company:
        raise NotFound('Klien tidak ditemukan')
    env = request.env(context=dict(request.env.context, allowed_company_ids=[company.id]))
    return env, company.with_env(env)


def _ref(record, *fnames):
    return {'id': record.id, **{f: record[f] for f in fnames}} if record else None


def _posted(company, *domain):
    return [('company_id', '=', company.id), ('parent_state', '=', 'posted'), *domain]


def _accounts_by_code(env, codes):
    return {a.code: a for a in env['account.account'].search([('code', 'in', list(codes))])}


def _holidays(env, company, date_from, date_to):
    """Tanggal libur dari cuti global kalender kerja (tanpa karyawan) milik klien atau semua company."""
    days = set()
    for leave in env['resource.calendar.leaves'].search([
            ('resource_id', '=', False), ('company_id', 'in', (company.id, False)),
            ('date_from', '<=', fields.Datetime.to_datetime(date_to) + timedelta(days=1)),
            ('date_to', '>=', fields.Datetime.to_datetime(date_from))]):
        day, last = (dt.replace(tzinfo=UTC).astimezone(JAKARTA).date() for dt in (leave.date_from, leave.date_to))
        while day <= last:
            days.add(day)
            day += timedelta(days=1)
    return days


def _deadline(period_end, day, holidays):
    """Tenggat masa yang berakhir period_end, digeser ke hari kerja berikutnya (PMK 81/2024)."""
    first = period_end + relativedelta(days=1)
    return _workday(first + relativedelta(day=31) if day == 'eom' else first.replace(day=day), holidays)


def _workday(due, holidays):
    while due.weekday() >= 5 or (due.month, due.day) in FIXED_HOLIDAYS or due in holidays:
        due += timedelta(days=1)
    return due


# ----------------------------------------------------------------------
# Perhitungan
# ----------------------------------------------------------------------
def _ppn_months(env, company, date_from, date_to):
    """{awal bulan: [keluaran, masukan]} dari baris pajak PPN terposting (retur ikut mengurangi)."""
    domain = _posted(company, ('tax_line_id.l10n_id_tax_type', 'in', ('ppn_out', 'ppn_in')), ('date', '<=', date_to))
    if date_from:
        domain.append(('date', '>=', date_from))
    result = {}
    for month, tax, balance in env['account.move.line']._read_group(
            domain, ['date:month', 'tax_line_id'], ['balance:sum']):
        row = result.setdefault(month, [0.0, 0.0])
        if tax.l10n_id_tax_type == 'ppn_out':
            row[0] -= balance
        else:
            row[1] += balance
    return result


def _month_end(start):
    return start + relativedelta(months=1, days=-1)


def _obligations(env, company, start, end, codes=None, holidays=None, carry_annual=True):
    """Kewajiban masa [start, end]: codes, atau pajak yang ditangani untuk klien di masa itu. SPT Tahunan yang belum
    dilapor ikut tampil di masa-masa berikutnya (carry_annual)."""
    if codes is None:
        codes = company._l10n_id_layes_tax_codes(start)
        year_end = company._l10n_id_layes_year_end(start)
        annual = ANNUAL_CODE in codes
        codes = codes - {ANNUAL_CODE}
        if annual and (start == year_end or carry_annual):
            row = _annual_obligation(env, company, year_end)
            # Lewat tenggat tetap tampil hanya bila lapornya dipantau; tanpa masa pantau, riwayat lama tidak ikut muncul.
            tracked = row['report_status'] != 'terlambat' or company.l10n_id_layes_filing_since
            if start == year_end or (not row['filing'] and row['report_status'] != 'luar' and tracked):
                return _period_obligations(env, company, start, end, codes, holidays) + [row]
    return _period_obligations(env, company, start, end, codes, holidays)


def _annual_obligation(env, company, year_end):
    """SPT Tahunan: badan 4 bulan, orang pribadi 3 bulan setelah tahun buku berakhir."""
    end = _month_end(year_end)
    months = 3 if company.l10n_id_layes_legal_form == 'perorangan' else 4
    due = end + relativedelta(months=months, day=31)
    due = _workday(due, _holidays(env, company, due, due + relativedelta(days=15)))
    filing = env['l10n_id_layes.tax.filing'].search(
        [('company_id', '=', company.id), ('period', '=', year_end), ('obligation', '=', ANNUAL_CODE)], limit=1)
    return _manual_row(company, ANNUAL_CODE, 'SPT Tahunan', year_end, end, due, due, filing, _today(env))


def _manual_row(company, code, label, start, end, due, report_due, filing, today):
    """Kewajiban yang setorannya dicatat staf, bukan dihitung dari buku besar."""
    since = company.l10n_id_layes_filing_since
    pay_only = code in PAY_ONLY
    if filing:
        status = 'lunas' if pay_only or filing.payment_date or filing.ntpn else 'nihil'
    elif since and start < since:
        status = 'nihil'
    elif today > due:
        status = 'terlambat'
    else:
        status = 'segera' if today > end and (due - today).days <= DUE_SOON_DAYS else 'belum'
    report = _report_status(filing, start, end, report_due, today, since)
    return {
        'code': code, 'label': label, 'period': start.strftime('%Y-%m'), 'account_code': '', 'manual': True,
        'pay_only': pay_only, 'amount': 0.0, 'outstanding': 0.0, 'arrears': 0.0,
        'pay_deadline': due, 'report_deadline': report_due,
        'days_left': (due - today).days, 'status': status,
        'report_days_left': (report_due - today).days,
        'report_status': report if filing or not pay_only else 'luar',
        'filing': _filing(filing),
    }


def _period_obligations(env, company, start, end, codes, holidays=None):
    """Status setor kewajiban masa [start, end].

    Terutang = kredit akun hutang pajak selama masa (PPN: keluaran - masukan). Sisa = semua kredit s.d. akhir masa -
    semua debit (setoran / kompensasi) s.d. hari ini; sisa <= 0 berarti masa ini dan sebelumnya lunas. Untuk PPN, sisa
    dikurangi PPN Masukan yang belum dikompensasikan (debit s.d. akhir masa - kredit s.d. hari ini), jadi sisa PPN =
    kurang bayar, bukan saldo bruto akun keluaran. Tunggakan = bagian sisa yang berasal dari masa sebelumnya.
    """
    today = _today(env)
    if holidays is None:
        holidays = _holidays(env, company, start, end + relativedelta(months=2))
    specs = [o for o in OBLIGATIONS if o[0] in codes]
    ledger = company.l10n_id_layes_books_mode == 'app'  # data impor datang belakangan: buku besar bukan status setor
    with_ppn = any(o[0] == 'ppn' for o in specs)
    accounts = _accounts_by_code(env, [o[2] for o in specs if o[2]] + ([PPN_INPUT_ACCOUNT] if with_ppn else []))
    ppn_input_account = accounts.pop(PPN_INPUT_ACCOUNT, None)
    filings = {f.obligation: f for f in env['l10n_id_layes.tax.filing'].search(
        [('company_id', '=', company.id), ('period', '=', start)])}
    ids = [a.id for a in accounts.values()]
    Line = env['account.move.line']

    def total(domain, agg):
        return dict(Line._read_group(_posted(company, ('account_id', 'in', ids), *domain), ['account_id'], [agg]))

    in_period = total([('date', '>=', start), ('date', '<=', end)], 'credit:sum')
    credit_to_end = total([('date', '<=', end)], 'credit:sum')
    debit_to_today = total([('date', '<=', today)], 'debit:sum')
    ppn = _ppn_months(env, company, start, end).get(start, [0.0, 0.0]) if with_ppn else None
    ppn_input_open = 0.0
    if ppn_input_account:
        input_lines = _posted(company, ('account_id', '=', ppn_input_account.id))
        [(debit_to_end,)] = Line._read_group(input_lines + [('date', '<=', end)], [], ['debit:sum'])
        [(credit_to_today,)] = Line._read_group(input_lines + [('date', '<=', today)], [], ['credit:sum'])
        ppn_input_open = (debit_to_end or 0.0) - (credit_to_today or 0.0)
    cur = company.currency_id

    result = []
    for code, label, account_code, pay_day, report_day in specs:
        account = accounts.get(account_code)
        if not account or not ledger:
            result.append(_manual_row(company, code, label, start, end, _deadline(end, pay_day, holidays),
                                      _deadline(end, report_day, holidays), filings.get(code), today))
            continue
        accrued = in_period.get(account, 0.0)
        outstanding = credit_to_end.get(account, 0.0) - debit_to_today.get(account, 0.0)
        if code == 'ppn':
            accrued = ppn[0] - ppn[1]
            outstanding -= ppn_input_open
        arrears = max(0.0, outstanding - max(accrued, 0.0))
        due = _deadline(end, pay_day, holidays)
        previous_due = _deadline(start - relativedelta(days=1), pay_day, holidays)
        if cur.compare_amounts(outstanding, 0.0) <= 0:
            status = 'lunas' if not cur.is_zero(accrued) else 'nihil'
        elif today > due or (not cur.is_zero(arrears) and today > previous_due):
            status = 'terlambat'
        elif (due - today).days <= DUE_SOON_DAYS:
            status = 'segera'
        else:
            status = 'belum'
        report_due = _deadline(end, report_day, holidays)
        filing = filings.get(code)
        row = {
            'code': code, 'label': label, 'period': start.strftime('%Y-%m'), 'account_code': account_code,
            'manual': False, 'pay_only': False,
            'amount': accrued,
            'outstanding': max(0.0, outstanding), 'arrears': arrears,
            'pay_deadline': due, 'report_deadline': report_due,
            'days_left': (due - today).days, 'status': status,
            'report_days_left': (report_due - today).days,
            'report_status': _report_status(filing, start, end, report_due, today, company.l10n_id_layes_filing_since),
            'filing': _filing(filing),
        }
        if code == 'ppn':
            row.update(output=ppn[0], input=ppn[1])
        result.append(row)
    return result


def _report_status(filing, period_start, period_end, report_due, today, since=False):
    """Status lapor SPT Masa: dilapor / belum (masa belum berakhir atau tenggat jauh) / segera / terlambat, atau
    luar (masa sebelum "dipantau sejak" klien: lapornya tidak dicatat di aplikasi ini, jadi bukan terlambat)."""
    if filing:
        return 'dilapor'
    if since and period_start < since:
        return 'luar'
    if today <= period_end:
        return 'belum'
    if today > report_due:
        return 'terlambat'
    return 'segera' if (report_due - today).days <= DUE_SOON_DAYS else 'belum'


def _filing(rec):
    if not rec:
        return None
    return {
        'id': rec.id, 'period': rec.period.strftime('%Y-%m'), 'obligation': rec.obligation,
        'report_date': rec.report_date, 'bpe_number': rec.bpe_number or '', 'ntpn': rec.ntpn or '',
        'payment_date': rec.payment_date or None, 'note': rec.note or '',
        'attachment': _ref(rec.attachment_id, 'name', 'mimetype'),
        'user': rec.write_uid.name, 'updated': rec.write_date,
    }


def _rights(user):
    Slip = user.env['l10n_id_layes.payslip'] if 'l10n_id_layes.payslip' in user.env else None
    return {
        'read': user.has_group('account.group_account_readonly'),
        'edit': user.has_group('account.group_account_user'),  # lapor SPT, catatan
        'manage': user.has_group('account.group_account_manager'),  # koreksi fiskal, tutup buku
        'payroll': bool(Slip is not None and Slip.has_access('read')),
    }


def _client_card(env, company, start, end):
    Move = env['account.move']
    last = Move.search([('company_id', '=', company.id), ('state', '=', 'posted')], order='date desc', limit=1)
    return {
        'id': company.id,
        'name': company.name,
        'vat': company.vat or '',
        'pkp': company.l10n_id_pkp,
        'kpp': company.l10n_id_kpp or '',
        'books_mode': company.l10n_id_layes_books_mode,
        'currency': company.currency_id.name,
        'lock_date': company.fiscalyear_lock_date,
        'tax_lock_date': company.tax_lock_date,
        'filing_since': company.l10n_id_layes_filing_since,
        'draft_entries': Move.search_count([('company_id', '=', company.id), ('state', '=', 'draft')]),
        'last_entry_date': last.date,
        'obligations': _obligations(env, company, start, end),
    }


def _monthly_pl(env, company, year):
    """Pendapatan usaha, biaya, laba per bulan (untuk grafik tren)."""
    rows = {m: {'revenue': 0.0, 'expense': 0.0, 'profit': 0.0} for m in range(1, 13)}
    for month, account_type, balance in env['account.move.line']._read_group(
            _posted(company, ('date', '>=', date(year, 1, 1)), ('date', '<=', date(year, 12, 31)),
                    ('account_id.account_type', 'in', INCOME_TYPES + EXPENSE_TYPES)),
            ['date:month', 'account_id.account_type'], ['balance:sum']):
        row = rows[month.month]
        row['profit'] -= balance
        if account_type == 'income':
            row['revenue'] -= balance
        elif account_type in EXPENSE_TYPES:
            row['expense'] += balance
    return [{'month': f'{year}-{m:02d}', 'label': BULAN[m - 1], **v} for m, v in rows.items()]


def _position(env, company):
    """Saldo per hari ini: kas & bank, piutang usaha, hutang usaha."""
    sums = dict(env['account.move.line']._read_group(
        _posted(company, ('account_id.account_type', 'in', ('asset_cash', 'asset_receivable', 'liability_payable'))),
        ['account_id.account_type'], ['balance:sum']))
    return {
        'cash': sums.get('asset_cash', 0.0),
        'receivable': sums.get('asset_receivable', 0.0),
        'payable': -sums.get('liability_payable', 0.0),
    }


def _report_wizard(client_id, report_type):
    if report_type not in dict(REPORT_TYPES):
        raise NotFound(f'Jenis laporan tidak dikenal: {report_type}')
    env, _company = _client(client_id)
    target, _states = _target_states()
    return env['l10n_id_layes.financial.report.wizard'].create({
        'report_type': report_type, 'date_to': _date('date_to', _today(env)), 'target_move': target,
    })


def _correction(rec):
    return {
        'id': rec.id, 'year': rec.year, 'kind': rec.kind, 'amount': rec.amount, 'name': rec.name, 'auto': rec.auto,
        'account': _ref(rec.account_id, 'code', 'name'), 'asset': _ref(rec.asset_id, 'name'),
    }


def _corrections_payload(env, company, year):
    recs = env['l10n_id_layes.fiscal.correction'].search([('company_id', '=', company.id), ('year', '=', year)])
    return {
        'year': year,
        'corrections': [_correction(r) for r in recs],
        'totals': {k: sum(recs.filtered(lambda r: r.kind == k).mapped('amount')) for k in ('positif', 'negatif')},
    }


def _correction_vals(env, body):
    unknown = set(body) - CORRECTION_FIELDS
    if unknown:
        raise BadRequest('Field tidak dikenal: %s' % ', '.join(sorted(unknown)))
    vals = dict(body)
    if 'kind' in vals and vals['kind'] not in ('positif', 'negatif'):
        raise BadRequest('kind harus positif atau negatif')
    if 'account_id' in vals and not env['account.account'].search_count(
            [('id', '=', vals['account_id']), ('internal_group', 'in', ('income', 'expense'))]):
        raise UserError('Akun koreksi fiskal harus akun pendapatan atau biaya milik klien ini.')
    return vals


# ----------------------------------------------------------------------
# Routes
# ----------------------------------------------------------------------
class ConsultantApi(http.Controller):

    @http.route(API + '/me', type='json2', auth='user', methods=['GET'], readonly=True)
    def me(self):
        """User login, hak aksesnya, daftar klien yang boleh dibuka, dan apakah asisten AI aktif di server."""
        from .api_ai import PROVIDER_LABELS, ai_provider  # api_ai mengimpor modul ini
        from .api_chat import chat_flags
        from .api_vault import client_side_companies
        user = request.env.user
        if not user.has_group('account.group_account_readonly'):  # direktur/PIC klien: hanya akun & login miliknya
            return {'user': {'id': user.id, 'name': user.name, 'login': user.login},
                    'rights': {'read': False, 'edit': False, 'manage': False, 'payroll': False},
                    'ai': False, 'ai_provider': None, 'chat': chat_flags(request.env), 'clients': [],
                    'own_companies': [{'id': c.id, 'name': c.name} for c in client_side_companies(user)]}
        provider = ai_provider()
        return {
            'user': {'id': user.id, 'name': user.name, 'login': user.login},
            'rights': _rights(user),
            'ai': bool(provider),
            'ai_provider': PROVIDER_LABELS.get(provider),
            'chat': chat_flags(request.env),
            'own_companies': [],
            'clients': [{'id': c.id, 'name': c.name, 'vat': c.vat or '', 'services': c._l10n_id_layes_services(),
                         'books_mode': c.l10n_id_layes_books_mode}
                        for c in user.company_ids.sorted('name')],
        }

    @http.route(API + '/clients', type='json2', auth='user', methods=['GET'], readonly=True)
    def clients(self):
        """Dashboard semua klien: status kewajiban pajak untuk masa ?period=YYYY-MM (default bulan lalu).
        Hanya klien dengan layanan "Pajak masa" kecuali ?all=1 (docs/prd-klien.md K5); `hidden` = jumlah yang disaring."""
        _require_staff(request.env)
        start, end = _period(request.env)
        show_all = _arg('all') in ('1', 'true')
        companies = request.env.user.company_ids.sorted('name')
        shown = companies if show_all else companies.filtered(lambda c: 'tax' in c._l10n_id_layes_services())
        rows = []
        for company in shown:
            env, company = _client(company.id)
            rows.append(_client_card(env, company, start, end))
        return {'period': start.strftime('%Y-%m'), 'today': _today(request.env), 'clients': rows,
                'hidden': len(companies - shown)}

    @http.route(CLIENT, type='json2', auth='user', methods=['GET'], readonly=True)
    def client(self, client_id):
        """Ringkasan satu klien: kewajiban masa, posisi kas/piutang/hutang, tren laba rugi ?year= per bulan."""
        env, company = _client(client_id)
        start, end = _period(env)
        year = _int('year', end.year)
        return {
            **_client_card(env, company, start, end),
            'period': start.strftime('%Y-%m'),
            'position': _position(env, company),
            'year': year,
            'monthly': _monthly_pl(env, company, year),
        }

    # -- Pajak ------------------------------------------------------------
    @http.route(CLIENT + '/tax/ppn', type='json2', auth='user', methods=['GET'], readonly=True)
    def tax_ppn(self, client_id):
        """Sheet "Hutang PPN" ?year=: keluaran, masukan, lebih bayar dibawa ke bulan berikutnya, kurang bayar,
        dan status setor per masa."""
        env, company = _client(client_id)
        today = _today(env)
        year = _int('year', today.year)
        months = _ppn_months(env, company, None, date(year, 12, 31))
        carry = 0.0
        for month in sorted(m for m in months if m.year < year):  # lebih bayar dari tahun-tahun sebelumnya
            output, input_ = months[month]
            available = input_ + carry
            carry = available - min(max(output, 0.0), available)
        holidays = _holidays(env, company, date(year, 1, 1), date(year + 1, 2, 28))
        rows = []
        for m in range(1, 13):
            start = date(year, m, 1)
            end = start + relativedelta(months=1, days=-1)
            output, input_ = months.get(start, [0.0, 0.0])
            available = input_ + carry
            used = min(max(output, 0.0), available)
            # status hanya untuk masa yang sudah berakhir
            obligation = (_obligations(env, company, start, end, {'ppn'}, holidays) or [{}])[0] \
                if end < today else {}
            rows.append({
                'month': start.strftime('%Y-%m'), 'label': BULAN[m - 1],
                'output': output, 'input': input_, 'carry_in': carry, 'payable': output - used,
                'carry_out': available - used,
                'pay_deadline': _deadline(end, 'eom', holidays), 'status': obligation.get('status'),
                'outstanding': obligation.get('outstanding'),
            })
            carry = available - used
        return {'year': year, 'months': rows}

    @http.route(CLIENT + '/tax/pph21', type='json2', auth='user', methods=['GET'], readonly=True)
    def tax_pph21(self, client_id):
        """Rekap PPh 21 ?year= per bulan: kredit akun Hutang PPh 21 di buku besar, dan bila user boleh melihat
        data gaji: jumlah karyawan, bruto, PPh 21 dari slip gaji terposting."""
        env, company = _client(client_id)
        year = _int('year', _today(env).year)
        in_year = [('date', '>=', date(year, 1, 1)), ('date', '<=', date(year, 12, 31))]
        account = _accounts_by_code(env, ['22000-00']).get('22000-00')
        ledger = dict(env['account.move.line']._read_group(
            _posted(company, ('account_id', '=', account.id), *in_year), ['date:month'], ['credit:sum'])) if account else {}
        payroll = {}
        Slip = env['l10n_id_layes.payslip'] if 'l10n_id_layes.payslip' in env else None
        access = bool(Slip is not None and Slip.has_access('read'))
        if access:
            for month, count, gross, taxable, pph21 in Slip._read_group(
                    [('company_id', '=', company.id), ('state', '=', 'posted'), *in_year], ['date:month'],
                    ['__count', 'gross:sum', 'taxable_gross:sum', 'pph21:sum']):
                payroll[month] = {'employees': count, 'gross': gross, 'taxable_gross': taxable, 'pph21': pph21}
        rows = []
        for m in range(1, 13):
            start = date(year, m, 1)
            rows.append({'month': start.strftime('%Y-%m'), 'label': BULAN[m - 1],
                         'ledger_pph21': ledger.get(start, 0.0), **payroll.get(start, {})})
        return {'year': year, 'payroll_access': access, 'months': rows}

    @http.route(CLIENT + '/tax/credits', type='json2', auth='user', methods=['GET'], readonly=True)
    def tax_credits(self, client_id):
        """Daftar Kredit Pajak PPh 22/23/25 ?year= (sheet P255-P257): debit akun Uang Muka Pajak."""
        env, company = _client(client_id)
        year = _int('year', _today(env).year)
        accounts = _accounts_by_code(env, [code for code, _n in TAX_CREDIT_ACCOUNTS])
        labels = {accounts[code]: name for code, name in TAX_CREDIT_ACCOUNTS if code in accounts}
        lines = env['account.move.line'].search(_posted(
            company, ('account_id', 'in', [a.id for a in labels]), ('debit', '>', 0),
            ('date', '>=', date(year, 1, 1)), ('date', '<=', date(year, 12, 31))), order='date, id')
        totals = {name: 0.0 for name in labels.values()}
        rows = []
        for line in lines:
            kind = labels[line.account_id]
            totals[kind] += line.debit
            rows.append({
                'id': line.id, 'date': line.date, 'type': kind, 'move': _ref(line.move_id, 'name'),
                'ref': line.move_id.ref or '', 'label': line.name or '', 'partner': line.partner_id.name or '',
                'partner_vat': line.partner_id.vat or '', 'amount': line.debit,
            })
        return {'year': year, 'lines': rows, 'totals': totals}

    # -- Laporan keuangan -------------------------------------------------
    @http.route(CLIENT + '/reports/<string:report_type>', type='json2', auth='user', methods=['GET'])
    def report(self, client_id, report_type):
        """Laporan dari wizard l10n_id_layes ?date_to=&target_move=. report_type: neraca, laba_rugi, modal,
        arus_kas, rasio, pph_final, fiskal. style baris: header/category/detail/total/ratio."""
        wizard = _report_wizard(client_id, report_type)
        return {
            'report_type': report_type, 'title': wizard._title(),
            'date_to': wizard.date_to, 'target_move': wizard.target_move,
            'columns': [{'key': f, 'label': label, 'date_from': s, 'date_to': e}
                        for f, label, s, e in wizard._get_columns()],
            'lines': [{'name': line['name'], 'style': line['style'],
                       'account': _ref(line.get('account'), 'code', 'name'), 'values': line['values']}
                      for line in wizard._compute_report_lines()],
        }

    @http.route(CLIENT + '/reports/<string:report_type>/export', type='http', auth='user', methods=['GET'])
    def report_export(self, client_id, report_type, **_kw):
        """Unduh laporan ?format=pdf|xlsx (parameter lain sama dengan endpoint layar)."""
        wizard = _report_wizard(client_id, report_type)
        fmt = _arg('format', 'xlsx')
        if fmt == 'pdf':
            content, _t = wizard.env['ir.actions.report']._render_qweb_pdf(
                'l10n_id_layes.action_report_financial', wizard.ids)
            mime = 'application/pdf'
        elif fmt == 'xlsx':
            wizard.action_export_xlsx()
            attachment = wizard.env['ir.attachment'].search(
                [('res_model', '=', wizard._name), ('res_id', '=', wizard.id)], limit=1)
            content = attachment.raw.content  # Odoo 20: raw adalah BinaryValue, bukan bytes
            attachment.unlink()
            mime = XLSX
        else:
            raise BadRequest('format harus pdf atau xlsx')
        filename = f'{wizard._title()} {wizard.env.company.name} {wizard.date_to}.{fmt}'
        return request.make_response(content, [('Content-Type', mime),
                                               ('Content-Disposition', content_disposition(filename))])

    @http.route(CLIENT + '/trial-balance', type='json2', auth='user', methods=['GET'], readonly=True)
    def trial_balance(self, client_id):
        """Neraca Saldo ?date_from=&date_to=&target_move=: saldo awal, debit, kredit, saldo akhir per akun.
        Akun laba rugi mulai dari 1 Januari tahun date_from; laba rugi tahun-tahun sebelumnya jadi satu baris
        agar neraca saldo tetap seimbang (tahun buku = tahun kalender, seperti laporan lain)."""
        env, company = _client(client_id)
        today = _today(env)
        date_from = _date('date_from', today.replace(month=1, day=1))
        date_to = _date('date_to', today)
        target, states = _target_states()
        base = [('company_id', '=', company.id), ('parent_state', 'in', states),
                ('display_type', 'not in', ('line_section', 'line_note'))]
        Line = env['account.move.line']
        opening = dict(Line._read_group(base + [('date', '<', date_from)], ['account_id'], ['balance:sum']))
        movement = {a: (d, c) for a, d, c in Line._read_group(
            base + [('date', '>=', date_from), ('date', '<=', date_to)], ['account_id'], ['debit:sum', 'credit:sum'])}
        year_start = date(date_from.year, 1, 1)
        pl_this_year = dict(Line._read_group(
            base + [('date', '>=', year_start), ('date', '<', date_from),
                    ('account_id.internal_group', 'in', ('income', 'expense'))], ['account_id'], ['balance:sum']))
        prior_pl = 0.0
        rows = []
        for account in sorted(set(opening) | set(movement), key=lambda a: a.code or ''):
            start = opening.get(account, 0.0)
            if account.internal_group in ('income', 'expense'):
                prior_pl += start - pl_this_year.get(account, 0.0)
                start = pl_this_year.get(account, 0.0)
            debit, credit = movement.get(account, (0.0, 0.0))
            if company.currency_id.is_zero(abs(start) + debit + credit):
                continue
            rows.append({'account': _ref(account, 'code', 'name', 'account_type'), 'opening': start,
                         'debit': debit, 'credit': credit, 'closing': start + debit - credit})
        if not company.currency_id.is_zero(prior_pl):
            rows.append({'account': None, 'name': 'Laba (Rugi) Tahun-tahun Sebelumnya', 'opening': prior_pl,
                         'debit': 0.0, 'credit': 0.0, 'closing': prior_pl})
        totals = {k: sum(r[k] for r in rows) for k in ('opening', 'debit', 'credit', 'closing')}
        return {'date_from': date_from, 'date_to': date_to, 'target_move': target, 'rows': rows, 'totals': totals}

    @http.route(CLIENT + '/ledger', type='json2', auth='user', methods=['GET'])
    def ledger(self, client_id):
        """Buku Besar satu akun ?account_id=&date_from=&date_to=&target_move= (wizard l10n_id_layes)."""
        env, _company = _client(client_id)
        account = env['account.account'].search([('id', '=', _int('account_id'))])
        if not account:
            raise NotFound('Akun tidak ditemukan')
        today = _today(env)
        target, _states = _target_states()
        wizard = env['l10n_id_layes.gl.wizard'].create({
            'date_from': _date('date_from', today.replace(day=1)), 'date_to': _date('date_to', today),
            'target_move': target, 'account_ids': [Command.set(account.ids)],
        })
        lines = wizard._generate_lines()
        return {
            'account': _ref(account, 'code', 'name'), 'date_from': wizard.date_from, 'date_to': wizard.date_to,
            'lines': [{'date': l.date or None, 'opening': l.is_opening, 'move': _ref(l.move_id, 'name'),
                       'partner': l.partner_id.name or '', 'label': l.name or '', 'debit': l.debit,
                       'credit': l.credit, 'balance': l.balance} for l in lines],
            'totals': {'debit': sum(lines.mapped('debit')), 'credit': sum(lines.mapped('credit')),
                       'closing': lines[-1:].balance},
        }

    @http.route(CLIENT + '/accounts', type='json2', auth='user', methods=['GET'], readonly=True)
    def accounts(self, client_id):
        """Bagan akun klien untuk pilihan di form. ?internal_group=income,expense untuk menyaring."""
        env, _company = _client(client_id)
        groups = _arg('internal_group')
        domain = [('internal_group', 'in', groups.split(','))] if groups else []
        return {'accounts': [_ref(a, 'code', 'name', 'account_type', 'internal_group')
                             for a in env['account.account'].search(domain, order='code')]}

    # -- Koreksi fiskal ---------------------------------------------------
    @http.route(CLIENT + '/fiscal-corrections', type='json2', auth='user', methods=['GET', 'POST'])
    def fiscal_corrections(self, client_id, **body):
        """GET ?year=: daftar koreksi + total positif/negatif. POST {year, account_id, kind, amount, name}: tambah
        koreksi manual (butuh grup Accounting Administrator)."""
        env, company = _client(client_id)
        if request.httprequest.method == 'GET':
            return _corrections_payload(env, company, _int('year', _today(env).year))
        _require_json()
        rec = env['l10n_id_layes.fiscal.correction'].create(
            {**_correction_vals(env, body), 'company_id': company.id})
        return _correction(rec)

    @http.route(CLIENT + '/fiscal-corrections/<int:correction_id>', type='json2', auth='user',
                methods=['PATCH', 'DELETE'])
    def fiscal_correction(self, client_id, correction_id, **body):
        """PATCH: ubah field koreksi manual. DELETE: hapus. Koreksi otomatis tidak bisa diubah di sini."""
        _require_json()
        env, company = _client(client_id)
        rec = env['l10n_id_layes.fiscal.correction'].search(
            [('id', '=', correction_id), ('company_id', '=', company.id)])
        if not rec:
            raise NotFound('Koreksi fiskal tidak ditemukan')
        if rec.auto:
            raise UserError('Koreksi otomatis dibuat ulang setiap kali "Hitung Otomatis" dijalankan. '
                            'Tambahkan koreksi manual untuk penyesuaian.')
        if request.httprequest.method == 'DELETE':
            rec.unlink()
            return {'id': correction_id, 'deleted': True}
        rec.write(_correction_vals(env, body))
        return _correction(rec)

    @http.route(CLIENT + '/fiscal-corrections/generate', type='json2', auth='user', methods=['POST'])
    def fiscal_corrections_generate(self, client_id, year=None):
        """Hitung ulang koreksi otomatis tahun {year}: selisih penyusutan komersial vs fiskal, pelepasan aset,
        akun non-fiskal. Koreksi manual tidak disentuh."""
        _require_json()
        env, company = _client(client_id)
        year = int(year or _today(env).year)
        env['l10n_id_layes.fiscal.correction']._generate(year, company)
        return _corrections_payload(env, company, year)
