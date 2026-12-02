# -*- coding: utf-8 -*-
# Proses bulanan dari frontend (docs/prd-input-frontend.md fase 2): aset tetap, karyawan, batch gaji.
from odoo import Command, fields
from odoo.tests import HttpCase, tagged

API = '/layes/api/v1/clients/%s'


@tagged('post_install', '-at_install')
class TestProcessApi(HttpCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.ref('base.user_admin').company_id  # WM Company: COA Layes + komponen gaji
        self.url = API % self.company.id
        self.authenticate('admin', 'admin')
        Account = self.env['account.account'].with_company(self.company)
        self.equipment = Account.search([('code', '=', '15200-00')], limit=1)
        self.land_or_other = Account.search([('account_type', '=', 'asset_fixed'), ('code', 'not in', (
            '15000-00', '15200-00', '15300-00', '15400-00'))], limit=1)

    def send(self, method, path, body=None):
        return self.url_open(self.url + path, json=body or {}, method=method)

    def get(self, path):
        return self.url_open(self.url + path)

    def test_asset_defaults_confirm_dispose(self):
        res = self.send('POST', '/assets', {'name': 'Laptop Uji', 'acquisition_date': '2025-01-10', 'value': 24_000_000,
                                            'account_asset_id': self.equipment.id, 'fiscal_group': 'kelompok_1'})
        self.assertEqual(res.status_code, 200, res.text)
        asset = res.json()
        # onchange model diterapkan: akun akumulasi & biaya dari akun aset, masa manfaat kelompok 1, mulai bulan depan
        self.assertEqual((asset['account_depreciation']['code'], asset['account_expense']['code']), ('16200-00', '64020-00'))
        self.assertEqual((asset['useful_life'], asset['depreciation_start_date']), (4, '2025-02-01'))
        self.assertTrue(asset['editable'])

        confirmed = self.send('POST', f'/assets/{asset["id"]}/confirm').json()
        self.assertEqual(confirmed['state'], 'running')
        self.assertEqual(len(confirmed['lines']), 48)
        self.assertTrue(confirmed['lines'][0]['move'])  # bulan yang sudah lewat langsung diposting
        self.assertFalse(confirmed['can_reset'])
        self.assertEqual(self.send('PATCH', f'/assets/{asset["id"]}', {'value': 1}).status_code, 422)
        renamed = self.send('PATCH', f'/assets/{asset["id"]}', {'name': 'Laptop Uji 2', 'fiscal_group': 'kelompok_2'}).json()
        self.assertEqual((renamed['name'], renamed['fiscal_group'], renamed['useful_life']), ('Laptop Uji 2', 'kelompok_2', 4))
        self.assertEqual(self.send('POST', f'/assets/{asset["id"]}/draft').status_code, 422)  # sudah ada jurnal

        # sebelum jurnal penyusutan terakhir ditolak model; pelepasan hari ini berhasil
        self.assertEqual(self.send('POST', f'/assets/{asset["id"]}/dispose', {'disposal_date': '2025-06-30'}).status_code, 422)
        today = fields.Date.to_string(fields.Date.context_today(self.env.user))
        disposed = self.send('POST', f'/assets/{asset["id"]}/dispose', {'disposal_date': today})
        self.assertEqual(disposed.status_code, 200, disposed.text)
        self.assertEqual((disposed.json()['state'], disposed.json()['book_value']), ('disposed', 0))
        self.assertTrue(disposed.json()['disposal_move'])

    def test_asset_validation_and_draft_delete(self):
        self.assertEqual(self.send('POST', '/assets', {'name': 'Tanpa tanggal', 'value': 1,
                                                       'account_asset_id': self.equipment.id}).status_code, 400)
        expense = self.env['account.account'].with_company(self.company).search(
            [('account_type', '=', 'expense')], limit=1)
        self.assertEqual(self.send('POST', '/assets', {'name': 'Akun salah', 'acquisition_date': '2025-01-10', 'value': 1,
                                                       'account_asset_id': expense.id}).status_code, 400)
        if self.land_or_other:  # akun aset tanpa default akumulasi/biaya: staf harus memilih sendiri
            res = self.send('POST', '/assets', {'name': 'Tanah', 'acquisition_date': '2025-01-10', 'value': 1,
                                                'account_asset_id': self.land_or_other.id})
            self.assertEqual(res.status_code, 400)
            self.assertIn('akun akumulasi', res.json()['message'])
        future = self.send('POST', '/assets', {'name': 'Mesin Uji', 'acquisition_date': '2099-01-10', 'value': 1_200_000,
                                               'account_asset_id': self.equipment.id, 'useful_life': 1}).json()
        drafts = self.get('/assets/drafts').json()
        self.assertIn(future['id'], [a['id'] for a in drafts['assets']])
        running = self.send('POST', f'/assets/{future["id"]}/confirm').json()
        self.assertTrue(running['can_reset'])  # belum ada jurnal (bulan depan semua)
        self.assertEqual(self.send('POST', f'/assets/{future["id"]}/draft').json()['state'], 'draft')
        self.assertEqual(self.send('DELETE', f'/assets/{future["id"]}').status_code, 200)

    def test_assets_from_bill(self):
        partner = self.env['res.partner'].create({'name': 'Toko Komputer Uji', 'company_id': self.company.id})
        bill = self.env['account.move'].with_company(self.company).create({
            'move_type': 'in_invoice', 'partner_id': partner.id, 'invoice_date': '2025-03-05',
            'invoice_line_ids': [Command.create({'name': 'Server', 'account_id': self.equipment.id, 'quantity': 1,
                                                 'price_unit': 30_000_000, 'tax_ids': []})]})
        bill.action_post()
        self.assertTrue(self.get(f'/moves/{bill.id}').json()['can_create_asset'])
        res = self.send('POST', f'/moves/{bill.id}/assets')
        self.assertEqual(res.status_code, 200, res.text)
        [asset] = res.json()['assets']
        self.assertEqual((asset['value'], asset['invoice']['id'], asset['state']), (30_000_000, bill.id, 'draft'))
        self.assertFalse(self.get(f'/moves/{bill.id}').json()['can_create_asset'])
        self.assertEqual(self.send('POST', f'/moves/{bill.id}/assets').status_code, 422)

    def test_employee_and_payroll_run(self):
        self.assertEqual(self.send('POST', '/employees', {'name': 'Pegawai Uji', 'nik': '123'}).status_code, 400)
        res = self.send('POST', '/employees', {'name': 'Pegawai Uji', 'nik': '3171 0123 4567 8999', 'wage': 8_000_000,
                                               'ptkp': 'K/1', 'bpjs': False, 'job_title': 'Admin'})
        self.assertEqual(res.status_code, 200, res.text)
        employee = res.json()
        self.assertEqual((employee['nik'], employee['ptkp'], employee['wage']), ('3171012345678999', 'K/1', 8_000_000))

        run = self.send('POST', '/payroll/runs', {'period': '2020-03'})
        self.assertEqual(run.status_code, 200, run.text)
        run = run.json()
        self.assertEqual((run['period'], run['state']), ('2020-03', 'draft'))
        [slip] = [s for s in run['slips'] if s['employee']['id'] == employee['id']]
        self.assertEqual(slip['gross'], 8_000_000)
        self.assertEqual(self.send('POST', '/payroll/runs', {'period': '2020-03'}).status_code, 422)

        bonus = next(c for c in run['components'] if c['code'] == 'BONUS')
        lines = [{'component_id': l['component_id'], 'amount': l['amount']} for l in slip['lines']]
        edited = self.send('PATCH', f'/payroll/slips/{slip["id"]}', {'lines': lines + [{'component_id': bonus['id'],
                                                                                        'amount': 2_000_000}]})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()['gross'], 10_000_000)
        self.assertGreater(edited.json()['pph21'], slip['pph21'])

        posted = self.send('POST', f'/payroll/runs/{run["id"]}/post').json()
        self.assertEqual(posted['state'], 'posted')
        self.assertTrue(posted['move'])
        self.assertEqual(self.send('POST', f'/payroll/runs/{run["id"]}/compute').status_code, 422)
        self.assertEqual(self.send('PATCH', f'/payroll/slips/{slip["id"]}', {'final': True}).status_code, 422)
        self.assertEqual(self.send('POST', f'/payroll/runs/{run["id"]}/draft').json()['state'], 'draft')
        self.assertEqual(self.send('DELETE', f'/payroll/runs/{run["id"]}').status_code, 200)

    def test_payroll_needs_hr_rights(self):
        self.env['res.users'].create({
            'name': 'Bookkeeper Tanpa HR', 'login': 'bk_nohr', 'password': 'bk_nohr_pw1', 'company_id': self.company.id,
            'company_ids': [Command.set(self.company.ids)],
            'group_ids': [Command.link(self.env.ref('account.group_account_user').id)]})
        self.authenticate('bk_nohr', 'bk_nohr_pw1')
        self.assertEqual(self.get('/payroll/runs').status_code, 403)
        self.assertEqual(self.get('/employees').status_code, 403)
        self.assertEqual(self.get('/assets/drafts').status_code, 200)  # aset = hak akuntansi
