# -*- coding: utf-8 -*-
"""Proses bulanan dari frontend (docs/prd-input-frontend.md fase 2): aset tetap dan penggajian.

Logika tetap di model Layes (jadwal penyusutan, pelepasan, hitung slip TER/BPJS, jurnal gaji); endpoint hanya
memvalidasi id milik klien dan menjalankan tombol model. Onchange model (akun default, masa manfaat fiskal) tidak
berjalan lewat ORM, jadi diterapkan di sini dengan helper model yang sama. Tanpa sudo; ACL Odoo menentukan sisanya
(aset: Bookkeeper, batch gaji: HR Administrator).
"""
import re
from datetime import date

from dateutil.relativedelta import relativedelta
from werkzeug.exceptions import BadRequest, NotFound

from odoo import Command, http
from odoo.exceptions import UserError
from odoo.http import request

from odoo.addons.l10n_id_layes.models.asset import FISCAL_LIFE

from .api import CLIENT, _client, _int, _require_json, _today
from .api_books import _payroll_env
from .api_moves import _account, _analytic, _analytic_id, _get_move, _number, _one, _ref, _require_bookkeeper
from .api_work import _check_fields, _to_date

ASSET_FIELDS = {'name', 'acquisition_date', 'depreciation_start_date', 'value', 'salvage_value', 'method', 'useful_life',
                'opening_accumulated', 'fiscal_group', 'account_asset_id', 'account_depreciation_id',
                'account_expense_id', 'analytic_account_id'}
EMPLOYEE_FIELDS = {'name', 'nik', 'job_title', 'wage', 'ptkp', 'bpjs', 'cost_center_id', 'email'}
PTKP = ('TK/0', 'TK/1', 'TK/2', 'TK/3', 'K/0', 'K/1', 'K/2', 'K/3')


# ----------------------------------------------------------------------
# Aset tetap
# ----------------------------------------------------------------------
def _asset(a):
    bookkeeper = a.env.user.has_group('account.group_account_user')
    return {
        'id': a.id, 'name': a.name, 'state': a.state, 'acquisition_date': a.acquisition_date,
        'depreciation_start_date': a.depreciation_start_date, 'value': a.value, 'salvage_value': a.salvage_value,
        'method': a.method, 'useful_life': a.useful_life, 'opening_accumulated': a.opening_accumulated,
        'fiscal_group': a.fiscal_group or None,
        'account_asset': _ref(a.account_asset_id, 'code', 'name'),
        'account_depreciation': _ref(a.account_depreciation_id, 'code', 'name'),
        'account_expense': _ref(a.account_expense_id, 'code', 'name'),
        'account_disposal': _ref(a.account_disposal_id, 'code', 'name'),
        'analytic_account_id': _analytic_id(a),
        'accumulated': a.accumulated, 'book_value': a.book_value, 'disposal_date': a.disposal_date or None,
        'disposal_move': _ref(a.disposal_move_id, 'name'), 'invoice': _ref(a.invoice_id, 'name'),
        'lines': [{'date': l.date, 'amount': l.amount, 'move': _ref(l.move_id, 'name')} for l in a.line_ids],
        'editable': bookkeeper and a.state == 'draft',
        'can_dispose': bookkeeper and a.state in ('running', 'closed'),
        # kembali ke draft hanya selama belum ada jurnal penyusutan (aturan model)
        'can_reset': bookkeeper and a.state in ('running', 'closed') and not a.line_ids.move_id,
    }


def _asset_vals(env, company, body, asset=None):
    _check_fields(body, ASSET_FIELDS)
    Asset = env['l10n_id_layes.asset']
    vals = {}
    if 'name' in body or not asset:
        vals['name'] = (body.get('name') or '').strip()
        if not vals['name']:
            raise BadRequest('Nama aset wajib diisi')
    for key in ('acquisition_date', 'depreciation_start_date'):
        if key in body:
            vals[key] = _to_date(body[key], key, required=True)
    for key in ('value', 'salvage_value', 'opening_accumulated'):
        if key in body:
            vals[key] = _number(body[key], key)
    if 'method' in body:
        if body['method'] not in ('linear', 'degressive'):
            raise BadRequest('method harus linear atau degressive')
        vals['method'] = body['method']
    if 'useful_life' in body:
        vals['useful_life'] = int(_number(body['useful_life'], 'Masa manfaat', 1))
    if 'fiscal_group' in body:
        if body['fiscal_group'] and body['fiscal_group'] not in FISCAL_LIFE:
            raise BadRequest('fiscal_group tidak dikenal')
        vals['fiscal_group'] = body['fiscal_group'] or False
        if body['fiscal_group'] and 'useful_life' not in body:  # onchange model: masa manfaat kelompok Pasal 11
            vals['useful_life'] = FISCAL_LIFE[body['fiscal_group']]
        if (body['fiscal_group'] or '').startswith('bangunan'):
            vals['method'] = 'linear'
    if body.get('account_asset_id'):
        account = _account(env, company, body['account_asset_id'], 'Akun aset')
        if account.account_type != 'asset_fixed':
            raise BadRequest('Akun aset harus akun aset tetap')
        vals['account_asset_id'] = account.id
        # onchange model: akun akumulasi & biaya default dari akun aset (kosong untuk mis. Tanah)
        defaults = Asset._default_accounts(account)
        for key in ('account_depreciation_id', 'account_expense_id'):
            if not body.get(key) and defaults.get(key):
                vals[key] = defaults[key]
    for key, check in (('account_depreciation_id', lambda a: a.account_type == 'asset_fixed'),
                       ('account_expense_id', lambda a: a.internal_group == 'expense')):
        if body.get(key):
            account = _account(env, company, body[key])
            if not check(account):
                raise BadRequest('Akun akumulasi harus akun aset tetap' if key == 'account_depreciation_id'
                                 else 'Akun biaya penyusutan harus akun biaya')
            vals[key] = account.id
    if 'analytic_account_id' in body:
        vals['analytic_distribution'] = _analytic(env, company, body['analytic_account_id'])
    if not asset:
        if 'acquisition_date' not in vals:
            raise BadRequest('Tanggal perolehan wajib diisi')
        vals.setdefault('depreciation_start_date', vals['acquisition_date'] + relativedelta(months=1, day=1))
        missing = [label for key, label in (('account_asset_id', 'akun aset'), ('account_depreciation_id', 'akun akumulasi'),
                                            ('account_expense_id', 'akun biaya penyusutan')) if not vals.get(key)]
        if missing:
            raise BadRequest('Isi %s' % ', '.join(missing))
        vals['company_id'] = company.id
    return vals


def _get_asset(env, company, asset_id):
    asset = env['l10n_id_layes.asset'].search([('id', '=', asset_id), ('company_id', '=', company.id)])
    if not asset:
        raise NotFound('Aset tidak ditemukan')
    return asset


# ----------------------------------------------------------------------
# Penggajian
# ----------------------------------------------------------------------
def _employee(e):
    return {
        'id': e.id, 'name': e.name, 'nik': e.identification_id or None, 'job_title': e.job_title or None,
        'wage': e.wage, 'ptkp': e.l10n_id_ptkp or 'TK/0', 'bpjs': e.l10n_id_bpjs,
        'cost_center_id': e.l10n_id_cost_center_id.id or None, 'email': e.work_email or None,
    }


def _employee_vals(env, company, body, employee=None):
    _check_fields(body, EMPLOYEE_FIELDS)
    vals = {}
    if 'name' in body or not employee:
        vals['name'] = (body.get('name') or '').strip()
        if not vals['name']:
            raise BadRequest('Nama karyawan wajib diisi')
    if 'nik' in body:
        nik = re.sub(r'\s', '', body['nik'] or '')
        if nik and not re.fullmatch(r'\d{16}', nik):
            raise BadRequest('NIK harus 16 angka')  # BPMP Coretax memakai NIK sebagai NPWP pegawai
        vals['identification_id'] = nik or False
    if 'job_title' in body:
        vals['job_title'] = (body['job_title'] or '').strip() or False
    if 'wage' in body:
        vals['wage'] = _number(body['wage'], 'Gaji pokok')
    if 'ptkp' in body:
        if body['ptkp'] not in PTKP:
            raise BadRequest('ptkp harus salah satu dari ' + ', '.join(PTKP))
        vals['l10n_id_ptkp'] = body['ptkp']
    if 'bpjs' in body:
        vals['l10n_id_bpjs'] = bool(body['bpjs'])
    if 'cost_center_id' in body:
        vals['l10n_id_cost_center_id'] = body['cost_center_id'] and _one(
            env, 'account.analytic.account', body['cost_center_id'], [('company_id', 'in', (False, company.id))],
            'Cost center').id
    if 'email' in body:
        vals['work_email'] = (body['email'] or '').strip() or False
    if not employee:
        vals['company_id'] = company.id
    return vals


def _slip(s):
    return {
        'id': s.id, 'employee': _ref(s.employee_id, 'name'), 'ptkp_status': s.ptkp_status, 'final': s.final,
        'gross': s.gross, 'bpjs_employer': s.bpjs_employer, 'bpjs_employee': s.bpjs_employee, 'ter_rate': s.ter_rate,
        'pph21': s.pph21, 'deduction': s.deduction, 'net': s.net,
        'lines': [{'id': l.id, 'component_id': l.component_id.id, 'name': l.component_id.name, 'type': l.type,
                   'amount': l.amount} for l in s.line_ids],
    }


def _run(run, detail=False):
    out = {
        'id': run.id, 'name': run.name, 'period': run.date.strftime('%Y-%m'), 'date': run.date, 'state': run.state,
        'slip_count': len(run.slip_ids), 'gross': run.total_gross, 'pph21': run.total_pph21, 'net': run.total_net,
        'move': _ref(run.move_id, 'name'), 'editable': run.state == 'draft' and run.has_access('write'),
    }
    if detail:
        out['slips'] = [_slip(s) for s in run.slip_ids.sorted(lambda s: s.employee_id.name or '')]
        out['components'] = [{'id': c.id, 'code': c.code, 'name': c.name, 'type': c.type}
                             for c in run.env['l10n_id_layes.payroll.component'].search([])]
    return out


def _get_run(env, company, run_id):
    run = env['l10n_id_layes.payslip.run'].search([('id', '=', run_id), ('company_id', '=', company.id)])
    if not run:
        raise NotFound('Batch gaji tidak ditemukan')
    return run


class ConsultantProcessApi(http.Controller):

    # -- Aset tetap ----------------------------------------------------------
    @http.route(CLIENT + '/assets/drafts', type='json2', auth='user', methods=['GET'], readonly=True)
    def asset_drafts(self, client_id):
        """Aset Draft (belum disusutkan); daftar GET /assets hanya memuat aset yang sudah dikonfirmasi."""
        env, company = _client(client_id)
        assets = env['l10n_id_layes.asset'].search([('company_id', '=', company.id), ('state', '=', 'draft')])
        return {'assets': [_asset(a) for a in assets],
                'can_create': env.user.has_group('account.group_account_user')
                and env['l10n_id_layes.asset'].has_access('create')}

    @http.route(CLIENT + '/assets', type='json2', auth='user', methods=['POST'])
    def asset_create(self, client_id, **body):
        _require_json()
        env, company = _client(client_id)
        _require_bookkeeper(env)
        return _asset(env['l10n_id_layes.asset'].create(_asset_vals(env, company, body)))

    @http.route(CLIENT + '/assets/<int:asset_id>', type='json2', auth='user', methods=['GET', 'PATCH', 'DELETE'])
    def asset(self, client_id, asset_id, **body):
        """GET: aset + jadwal penyusutan. PATCH: Draft bebas, berjalan hanya nama & kelompok fiskal. DELETE: Draft."""
        env, company = _client(client_id)
        asset = _get_asset(env, company, asset_id)
        method = request.httprequest.method
        if method != 'GET':
            _require_json()
            _require_bookkeeper(env)
            if method == 'DELETE':
                asset.unlink()  # model: hanya Draft
                return {'id': asset_id, 'deleted': True}
            if asset.state != 'draft':
                # aset berjalan: hanya nama & kelompok fiskal (untuk koreksi fiskal); jadwal komersial tetap
                if set(body) - {'name', 'fiscal_group'}:
                    raise UserError('Aset yang sudah dikonfirmasi hanya bisa diubah nama dan kelompok harta fiskalnya.')
                vals = _asset_vals(env, company, body, asset)
                asset.write({k: v for k, v in vals.items() if k in ('name', 'fiscal_group')})
                return _asset(asset)
            asset.write(_asset_vals(env, company, body, asset))
        return _asset(asset)

    @http.route(CLIENT + '/assets/<int:asset_id>/<any(confirm,draft,dispose):action>', type='json2', auth='user',
                methods=['POST'])
    def asset_action(self, client_id, asset_id, action, **body):
        """confirm: buat jadwal & posting penyusutan bulan yang sudah lewat. draft: kembali (belum ada jurnal).
        dispose {disposal_date, account_disposal_id?}: jurnal pelepasan sebesar nilai buku."""
        _require_json()
        env, company = _client(client_id)
        _require_bookkeeper(env)
        asset = _get_asset(env, company, asset_id)
        if action == 'confirm':
            if asset.state != 'draft':
                raise UserError('Aset ini sudah dikonfirmasi.')
            asset.action_confirm()
        elif action == 'draft':
            if asset.state not in ('running', 'closed'):
                raise UserError('Hanya aset berjalan yang bisa dikembalikan ke Draft.')
            asset.action_draft()
        else:
            _check_fields(body, {'disposal_date', 'account_disposal_id'})
            if asset.state not in ('running', 'closed'):
                raise UserError('Hanya aset berjalan atau habis disusutkan yang bisa dilepas.')
            vals = {'disposal_date': _to_date(body.get('disposal_date'), 'disposal_date', required=True)}
            if body.get('account_disposal_id'):
                vals['account_disposal_id'] = _account(env, company, body['account_disposal_id']).id
            asset.write(vals)
            asset.action_dispose()
        return _asset(asset)

    @http.route(CLIENT + '/moves/<int:move_id>/assets', type='json2', auth='user', methods=['POST'])
    def assets_from_bill(self, client_id, move_id, **body):
        """Satu aset Draft per baris tagihan terposting yang berakun aset tetap (tombol Buat Aset Odoo)."""
        _require_json()
        env, company = _client(client_id)
        _require_bookkeeper(env)
        move = _get_move(env, company, move_id)
        if not move.l10n_id_can_create_asset:
            raise UserError('Tagihan ini tidak punya baris akun aset tetap yang belum menjadi aset.')
        before = env['l10n_id_layes.asset'].search([('company_id', '=', company.id)])
        move.action_l10n_id_create_assets()
        created = env['l10n_id_layes.asset'].search([('company_id', '=', company.id)]) - before
        return {'assets': [_asset(a) for a in created]}

    # -- Karyawan ------------------------------------------------------------
    @http.route(CLIENT + '/employees', type='json2', auth='user', methods=['GET', 'POST'])
    def employees(self, client_id, **body):
        env, company = _payroll_env(client_id)
        Employee = env['hr.employee']
        if request.httprequest.method == 'GET':
            return {'employees': [_employee(e) for e in Employee.search([('company_id', '=', company.id)], order='name')],
                    'can_create': Employee.has_access('create')}
        _require_json()
        return _employee(Employee.create(_employee_vals(env, company, body)))

    @http.route(CLIENT + '/employees/<int:employee_id>', type='json2', auth='user', methods=['PATCH'])
    def employee(self, client_id, employee_id, **body):
        _require_json()
        env, company = _payroll_env(client_id)
        employee = env['hr.employee'].search([('id', '=', employee_id), ('company_id', '=', company.id)])
        if not employee:
            raise NotFound('Karyawan tidak ditemukan')
        employee.write(_employee_vals(env, company, body, employee))
        return _employee(employee)

    # -- Batch gaji ----------------------------------------------------------
    @http.route(CLIENT + '/payroll/runs', type='json2', auth='user', methods=['GET', 'POST'])
    def runs(self, client_id, **body):
        """GET ?year=: batch gaji setahun. POST {period: YYYY-MM}: batch baru + slip semua karyawan (Generate)."""
        env, company = _payroll_env(client_id)
        Run = env['l10n_id_layes.payslip.run']
        if request.httprequest.method == 'GET':
            year = _int('year', _today(env).year)
            runs = Run.search([('company_id', '=', company.id), ('date', '>=', date(year, 1, 1)),
                               ('date', '<=', date(year, 12, 31))])
            return {'year': year, 'runs': [_run(r) for r in runs], 'can_create': Run.has_access('create')}
        _require_json()
        _check_fields(body, {'period'})
        try:
            start = date(int(body['period'][:4]), int(body['period'][5:7]), 1)
        except (KeyError, TypeError, ValueError):
            raise BadRequest('period harus YYYY-MM')
        if Run.search_count([('company_id', '=', company.id), ('date', '>=', start),
                             ('date', '<', start + relativedelta(months=1))]):
            raise UserError('Sudah ada batch gaji untuk masa ini.')
        run = Run.create({'company_id': company.id, 'date': start})
        run.action_generate()
        return _run(run, detail=True)

    @http.route(CLIENT + '/payroll/runs/<int:run_id>', type='json2', auth='user', methods=['GET', 'DELETE'])
    def run(self, client_id, run_id, **body):
        env, company = _payroll_env(client_id)
        run = _get_run(env, company, run_id)
        if request.httprequest.method == 'DELETE':
            _require_json()
            run.unlink()  # model: hanya Draft
            return {'id': run_id, 'deleted': True}
        return _run(run, detail=True)

    @http.route(CLIENT + '/payroll/runs/<int:run_id>/<any(compute,post,draft):action>', type='json2', auth='user',
                methods=['POST'])
    def run_action(self, client_id, run_id, action, **body):
        """compute: hitung ulang slip. post: jurnal gaji. draft: hapus jurnal gaji, batch bisa diubah lagi."""
        _require_json()
        env, company = _payroll_env(client_id)
        run = _get_run(env, company, run_id)
        if action != 'draft' and run.state != 'draft':
            raise UserError('Batch sudah diposting; kembalikan ke Draft dulu.')
        getattr(run, f'action_{action}')()
        return _run(run, detail=True)

    @http.route(CLIENT + '/payroll/slips/<int:slip_id>', type='json2', auth='user', methods=['PATCH'])
    def slip(self, client_id, slip_id, **body):
        """{lines: [{component_id, amount}], ptkp_status?, final?}: ganti komponen slip lalu hitung ulang slip itu."""
        _require_json()
        env, company = _payroll_env(client_id)
        _check_fields(body, {'lines', 'ptkp_status', 'final'})
        slip = env['l10n_id_layes.payslip'].search([('id', '=', slip_id), ('company_id', '=', company.id)])
        if not slip:
            raise NotFound('Slip gaji tidak ditemukan')
        if slip.state != 'draft':
            raise UserError('Batch sudah diposting; kembalikan ke Draft dulu.')
        vals = {}
        if 'ptkp_status' in body:
            if body['ptkp_status'] not in PTKP:
                raise BadRequest('ptkp_status tidak dikenal')
            vals['ptkp_status'] = body['ptkp_status']
        if 'final' in body:
            vals['final'] = bool(body['final'])
        if 'lines' in body:
            lines = body['lines'] or []
            components = env['l10n_id_layes.payroll.component'].search([('id', 'in', [l.get('component_id') for l in lines])])
            if len(components) != len({l.get('component_id') for l in lines}) or len(lines) != len(components):
                raise BadRequest('Komponen tidak dikenal atau dobel')
            vals['line_ids'] = [Command.clear()] + [
                Command.create({'component_id': l['component_id'], 'amount': _number(l.get('amount'), 'Jumlah')})
                for l in lines]
        slip.write(vals)
        slip._compute_sheet()
        return _slip(slip)
