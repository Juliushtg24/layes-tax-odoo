# -*- coding: utf-8 -*-
# Pajak yang ditangani per klien, akun & login (siapa boleh membuka password), dokumen perusahaan, impor neraca saldo.
import base64
import os
from datetime import date
from unittest.mock import patch

from odoo import Command
from odoo.tests import HttpCase, TransactionCase, tagged

from ..controllers.api import _obligations
from ..controllers.api_ai import reminder_facts
from ..controllers.api_balance import _adjustments

API = '/layes/api/v1'
PDF = base64.b64encode(b'%PDF-1.4 uji').decode()


@tagged('post_install', '-at_install')
class TestTaxPlan(TransactionCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.company.write({'l10n_id_pkp': True, 'fiscalyear_last_month': '12', 'fiscalyear_last_day': 31})
        self.Plan = self.env['l10n_id_layes.tax.plan']
        self.Plan.search([('company_id', '=', self.company.id)]).unlink()

    def plan(self, period, codes, once=False):
        return self.Plan.create({'company_id': self.company.id, 'period': period, 'codes': codes, 'once': once})

    def test_recurring_once_and_year_end(self):
        codes = self.company._l10n_id_layes_tax_codes
        self.assertLessEqual({'ppn', 'pph21', 'pph23', 'pph4_2'}, codes(date(2026, 3, 1)))  # bawaan
        self.plan('2026-04-01', 'ppn,pph21,pph22')
        self.plan('2026-06-01', 'pph15,pph23', once=True)
        self.assertIn('pph4_2', codes(date(2026, 3, 1)))  # masa sebelum diatur tidak berubah
        self.assertEqual(codes(date(2026, 5, 1)), {'ppn', 'pph21'})  # PPh 22 menunggu akhir tahun buku
        self.assertEqual(codes(date(2026, 6, 1)), {'pph15', 'pph23'})  # pilihan satu masa dipakai apa adanya
        self.assertEqual(codes(date(2026, 7, 1)), {'ppn', 'pph21'})
        self.assertEqual(codes(date(2026, 12, 1)), {'ppn', 'pph21', 'pph22'})
        self.company.l10n_id_pkp = False
        self.assertNotIn('ppn', codes(date(2026, 5, 1)))

    def test_annual_return(self):
        self.plan('2025-01-01', 'pph21,spt_tahunan')
        self.company.l10n_id_layes_filing_since = False
        with patch('odoo.addons.l10n_id_layes_consultant.controllers.api._today', return_value=date(2026, 2, 10)):
            [pph21, annual] = _obligations(self.env, self.company, date(2026, 1, 1), date(2026, 1, 31))
            self.assertEqual((pph21['code'], annual['code'], annual['period']), ('pph21', 'spt_tahunan', '2025-12'))
            self.assertEqual((annual['pay_deadline'].year, annual['pay_deadline'].month), (2026, 4))
            # Masih jauh dari tenggat: belum diingatkan ke klien.
            self.assertNotIn('spt_tahunan', [f['code'] for f in reminder_facts([annual], date(2026, 1, 1), date(2026, 2, 10))])
            self.env['l10n_id_layes.tax.filing'].create({
                'company_id': self.company.id, 'period': '2025-12-01', 'obligation': 'spt_tahunan', 'report_date': '2026-02-09'})
            self.assertEqual([o['code'] for o in _obligations(self.env, self.company, date(2026, 1, 1), date(2026, 1, 31))],
                             ['pph21'])  # sudah dilapor: tidak ikut ke masa berikutnya

    def test_import_mode_is_manual(self):
        self.plan('2026-01-01', 'ppn')
        self.company.l10n_id_layes_books_mode = 'import'
        [ppn] = _obligations(self.env, self.company, date(2026, 10, 1), date(2026, 10, 31))
        self.assertEqual((ppn['manual'], ppn['outstanding']), (True, 0.0))
        [pay] = [f for f in reminder_facts([{**ppn, 'status': 'segera', 'days_left': 3, 'report_status': 'belum'}],
                                           date(2026, 10, 1), date(2026, 10, 31)) if f['kind'] == 'setor']
        self.assertNotIn('Rp', pay['text'])

    def test_balance_import_posts_difference(self):
        Account = self.env['account.account']
        accounts = {a.code: a for a in Account.search([('code', 'in', ['10100-00', '22000-00'])])}
        if len(accounts) < 2:
            self.skipTest('Bagan akun Layes tidak terpasang di company uji')
        cash, debt = accounts['10100-00'], accounts['22000-00']
        day = date(2031, 1, 31)
        base = _adjustments(self.env, self.company, day, {})
        wanted = {cash: 500.0, debt: -500.0}
        diff = _adjustments(self.env, self.company, day, wanted)
        self.assertAlmostEqual(diff.get(cash, 0.0) - base.get(cash, 0.0), 500.0)
        self.assertAlmostEqual(sum(diff.values()), 0.0, places=2)
        move = self.env['account.move'].create({'move_type': 'entry', 'date': day, 'line_ids': [
            Command.create({'account_id': a.id, 'debit': max(v, 0.0), 'credit': max(-v, 0.0)}) for a, v in diff.items()]})
        move.action_post()
        self.assertEqual(_adjustments(self.env, self.company, day, wanted), {})  # impor ulang: tidak dihitung dua kali


@tagged('post_install', '-at_install')
class TestVaultApi(HttpCase):

    def setUp(self):
        super().setUp()
        env_patch = patch.dict(os.environ, {'LAYES_VAULT_KEY': 'kunci-uji'})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        g = self.env.ref
        self.company = g('base.user_admin').company_id
        self.other = self.env['res.company'].create({'name': 'PT Uji Akun Lain'})
        self.staff = self.user('staf_akun_uji', [g('base.group_user').id, g('account.group_account_user').id])
        self.reader = self.user('baca_akun_uji', [g('base.group_user').id, g('account.group_account_readonly').id])
        # Direktur klien ini, pegawai biasa klien ini, dan direktur klien lain: semuanya login portal.
        self.director = self.contact_user('direktur_uji', self.company, True)
        self.employee = self.contact_user('pegawai_uji', self.company, False)
        self.stranger = self.contact_user('direktur_lain_uji', self.other, True)
        res = self.call('POST', '/logins', {'kind': 'coretax', 'name': 'Coretax', 'login': '123', 'password': 'rahasia!'})
        self.assertEqual(res.status_code, 200, res.text)
        self.login = self.env['l10n_id_layes.client.login'].browse(res.json()['logins'][-1]['id'])

    def user(self, login, groups, **vals):
        return self.env['res.users'].create({
            'name': login, 'login': login, 'password': login, 'group_ids': [Command.set(groups)],
            'company_ids': [Command.set(self.company.ids)], 'company_id': self.company.id, **vals})

    def contact_user(self, login, company, trusted):
        partner = self.env['res.partner'].create({
            'name': login, 'email': f'{login}@uji.test', 'parent_id': company.partner_id.id, 'type': 'contact',
            'l10n_id_layes_vault_access': trusted})
        return self.user(login, [self.env.ref('base.group_portal').id], partner_id=partner.id,
                         company_ids=[Command.set(company.ids)], company_id=company.id)

    def call(self, method, path, body=None, user='staf_akun_uji', company=None):
        self.authenticate(user, user)
        url = f'{API}/clients/{(company or self.company).id}{path}'
        return self.url_open(url) if method == 'GET' else self.url_open(url, json=body or {}, method=method)

    def reveal(self, user):
        return self.call('POST', f'/logins/{self.login.id}/reveal', user=user)

    def test_who_may_open_passwords(self):
        self.assertNotIn('rahasia!', self.login.secret)
        self.assertNotIn('rahasia!', self.call('GET', '/logins').text)  # daftar tidak pernah membawa password
        self.assertEqual(self.reveal('staf_akun_uji').json(), {'password': 'rahasia!'})
        self.assertEqual(self.reveal('direktur_uji').json(), {'password': 'rahasia!'})
        for blocked in ('baca_akun_uji', 'pegawai_uji', 'direktur_lain_uji'):
            self.assertIn(self.reveal(blocked).status_code, (403, 404), blocked)
            self.assertIn(self.call('GET', '/logins', user=blocked).status_code, (403, 404), blocked)
        logs = self.env['l10n_id_layes.client.login.log'].search([('login_id', '=', self.login.id)])
        self.assertEqual(logs.user_id, self.staff | self.director)

    def test_client_side_is_read_only_and_confined(self):
        path = f'/logins/{self.login.id}'
        self.assertEqual(self.call('PATCH', path, {'password': 'x'}, 'direktur_uji').status_code, 403)
        self.assertEqual(self.call('DELETE', path, user='direktur_uji').status_code, 403)
        self.assertEqual(self.call('PATCH', '/director', {'name': 'x', 'nik': ''}, 'direktur_uji').status_code, 403)
        for closed in ('', '/profile', '/company-documents', '/filings', '/tax-plan'):
            self.assertIn(self.call('GET', closed, user='direktur_uji').status_code, (403, 404), closed)
        me = self.url_open(API + '/me').json()
        self.assertEqual((me['clients'], [c['id'] for c in me['own_companies']]), ([], self.company.ids))
        self.assertFalse(any(me['rights'].values()))
        self.director.partner_id.l10n_id_layes_vault_access = False  # akses dicabut: langsung tertutup
        self.assertEqual(self.reveal('direktur_uji').status_code, 404)

    def test_login_is_confined_to_its_company(self):
        self.staff.company_ids = [Command.link(self.other.id)]
        res = self.call('POST', f'/logins/{self.login.id}/reveal', company=self.other)
        self.assertEqual(res.status_code, 404)

    def test_edit_keeps_password_and_checks_nik(self):
        self.assertEqual(self.call('PATCH', f'/logins/{self.login.id}', {'login': '456'}).status_code, 200)
        self.assertEqual(self.reveal('staf_akun_uji').json(), {'password': 'rahasia!'})
        self.assertEqual(self.call('PATCH', '/director', {'name': 'A', 'nik': '123'}).status_code, 400)
        res = self.call('PATCH', '/director', {'name': 'A', 'nik': '3100000000000001'})
        self.assertEqual(res.json()['director'], {'name': 'A', 'nik': '3100000000000001'})

    def test_invite_creates_portal_login(self):
        contact = self.env['res.partner'].create({
            'name': 'Direktur Baru', 'email': 'baru@uji.test', 'parent_id': self.company.partner_id.id, 'type': 'contact'})
        self.user('mgr_akun_uji', [self.env.ref('base.group_user').id, self.env.ref('account.group_account_manager').id])
        path = f'/contacts/{contact.id}/invite'
        self.assertEqual(self.call('POST', path).status_code, 403)  # bukan manajer
        self.assertEqual(self.call('POST', path, user='mgr_akun_uji').status_code, 422)  # belum dipercaya
        contact.l10n_id_layes_vault_access = True
        res = self.call('POST', path, user='mgr_akun_uji')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertIn('token=', res.json()['url'])
        user = self.env['res.users'].search([('login', '=', 'baru@uji.test')])
        self.assertTrue(user.share)
        self.assertEqual((user.partner_id, user.company_ids), (contact, self.company))

    def test_company_documents(self):
        body = {'kind': 'akta', 'attachment': {'name': 'akta.pdf', 'mimetype': 'application/pdf', 'data': PDF}}
        res = self.call('POST', '/company-documents', body)
        self.assertEqual(res.status_code, 200, res.text)
        [doc] = [d for d in res.json()['documents'] if d['name'] == 'akta.pdf']
        self.assertEqual(self.call('GET', f'/company-documents/{doc["id"]}/file').content, b'%PDF-1.4 uji')
        attachment = self.env['l10n_id_layes.client.document'].browse(doc['id']).attachment_id
        self.assertEqual(self.call('DELETE', f'/company-documents/{doc["id"]}').status_code, 200)
        self.assertFalse(attachment.exists())

    def test_tax_plan_endpoint(self):
        body = {'period': '2026-05', 'codes': ['pph21', 'pph22'], 'once': True}
        res = self.call('PUT', '/tax-plan', body)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual({t['code'] for t in res.json()['taxes'] if t['active']}, {'pph21', 'pph22'})
        self.assertEqual(self.call('PUT', '/tax-plan', {**body, 'codes': ['ngawur']}).status_code, 400)
        self.assertEqual(self.call('PUT', '/tax-plan', body, 'baca_akun_uji').status_code, 403)
