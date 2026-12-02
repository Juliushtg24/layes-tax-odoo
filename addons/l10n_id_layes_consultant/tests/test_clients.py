# -*- coding: utf-8 -*-
# Menu Kelola klien (docs/prd-klien.md): klien baru lewat wizard, profil, staf, rekening, arsip, filter dashboard.
import base64
import io
from unittest.mock import patch

from PIL import Image

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import HttpCase, tagged

API = '/layes/api/v1'
_buf = io.BytesIO()
Image.new('RGB', (4, 4), (13, 48, 97)).save(_buf, 'PNG')
PNG = base64.b64encode(_buf.getvalue()).decode()


@tagged('post_install', '-at_install')
class TestClientsApi(HttpCase):

    def setUp(self):
        super().setUp()
        self.home = self.env.ref('base.user_admin').company_id
        g = self.env.ref
        self.manager = self.env['res.users'].create({
            'name': 'Manajer Uji Klien', 'login': 'mgr_klien_uji', 'password': 'mgr_klien_uji',
            'group_ids': [Command.set([g('base.group_user').id, g('account.group_account_manager').id])],
            'company_ids': [Command.set(self.home.ids)], 'company_id': self.home.id})
        self.bookkeeper = self.env['res.users'].create({
            'name': 'Staf Uji Klien', 'login': 'staf_klien_uji', 'password': 'staf_klien_uji',
            'group_ids': [Command.set([g('base.group_user').id, g('account.group_account_user').id])],
            'company_ids': [Command.set(self.home.ids)], 'company_id': self.home.id})
        self.assertFalse(self.manager.has_group('base.group_erp_manager'))  # pengecualian sudo memang diperlukan

    def call(self, method, path, body=None, user='mgr_klien_uji'):
        self.authenticate(user, user)
        return self.url_open(API + path, json=body or {}, method=method) if method != 'GET' \
            else self.url_open(API + path)

    def wizard(self, **over):
        return {
            'name': 'PT Uji Wizard Klien', 'legal_form': 'pt', 'business_type': 'jasa', 'klu': '62019',
            'vat': '09.154.328.7-601.2000', 'tku_branch': '000001', 'pkp': True, 'pkp_number': 'S-123/PKP/2026',
            'pkp_date': '2026-01-05', 'kpp': 'KPP Pratama Uji', 'city': 'Bandung', 'email': 'kantor@uji.test',
            'books_start': '2026-01-01', 'fiscal_year_end_month': 12, 'fiscal_year_end_day': 31,
            'filing_since': '2026-10', 'services': ['bookkeeping', 'tax'], 'manager_id': self.manager.id,
            'logo': PNG,
            'contacts': [{'name': 'Bu Sari', 'function': 'Finance', 'phone': '0812-1111-2222'},
                         {'name': 'Pak Andi', 'email': 'andi@uji.test'}],
            'banks': [{'bank_name': 'BCA', 'account_number': '1234567890'},
                      {'bank_name': 'Bank BRI', 'account_number': '0987-6543-21'}],
            'staff_ids': [self.bookkeeper.id],
            **over,
        }

    def test_create_client_full(self):
        res = self.call('POST', '/clients', self.wizard())
        self.assertEqual(res.status_code, 200, res.text)
        company = self.env['res.company'].browse(res.json()['id'])
        self.assertEqual(company.chart_template, 'id_layes')
        Account = self.env['account.account'].with_context(active_test=False)
        self.assertEqual(Account.search_count([('company_ids', 'in', company.id)]), 115)
        # akun bank templat yang tidak dipakai (BNI) ikut diarsipkan bersama jurnalnya
        self.assertEqual(self.env['account.account'].search_count([('company_ids', 'in', company.id)]), 114)
        self.assertIn(company, self.manager.company_ids)
        self.assertIn(company, self.bookkeeper.company_ids)
        self.assertEqual(company.create_uid, self.manager)
        self.assertEqual((str(company.account_opening_date), str(company.l10n_id_layes_filing_since)),
                         ('2026-01-01', '2026-10-01'))
        self.assertEqual(sorted(company._l10n_id_layes_services()), ['bookkeeping', 'tax'])
        self.assertEqual(company.partner_id._l10n_id_efaktur_tku_branch(), '000001')
        self.assertTrue(company.logo)

        banks = self.env['account.journal'].with_context(active_test=False).search(
            [('company_id', '=', company.id), ('type', '=', 'bank')], order='id')
        by_code = {j.code: j for j in banks}
        # rekening 1 & 2 memakai ulang jurnal templat; jurnal templat sisa (BNI) diarsipkan
        self.assertEqual(by_code['MDR1'].name, 'Bank BCA 7890')
        self.assertEqual(by_code['MDR1'].default_account_id.name, 'Bank BCA 7890')
        self.assertEqual(by_code['MDR2'].bank_account_id.account_number, '0987654321')
        self.assertFalse(by_code['BNI'].active)

        profile = self.call('GET', f'/clients/{company.id}/profile').json()
        self.assertEqual(profile['nitku'], '0915432876012000000001')
        self.assertEqual([c['name'] for c in profile['contacts']], ['Bu Sari', 'Pak Andi'])
        self.assertTrue(profile['contacts'][0]['primary'])
        self.assertEqual(profile['contacts'][0]['whatsapp'], '6281211112222')
        self.assertEqual(profile['issues'], [])
        self.assertTrue(profile['logo_url'])
        self.assertEqual({s['login'] for s in profile['staff']}, {'mgr_klien_uji', 'staf_klien_uji'})

        # rekening ketiga & keempat: tidak ada lagi jurnal templat kosong selain BNI (diarsipkan, dipakai ulang)
        self.call('POST', f'/clients/{company.id}/bank-accounts', {'bank_name': 'Mandiri', 'account_number': '11112222'})
        res = self.call('POST', f'/clients/{company.id}/bank-accounts', {'bank_name': 'BNI', 'account_number': '33334444'})
        self.assertEqual(res.status_code, 200, res.text)
        new = [b for b in res.json()['banks'] if b['code'] == 'BNK1']
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]['account_code'], '10521-00')
        account = self.env['account.journal'].browse(new[0]['journal_id']).default_account_id.with_company(company)
        self.assertEqual((account.code, account.l10n_id_report_category_id),
                         ('10521-00', self.env.ref('l10n_id_layes.cat_1_2_bank')))

        # dokumen pertama langsung bisa dibuat di klien baru
        cenv = self.env(context={'allowed_company_ids': [company.id]})
        partner = cenv['res.partner'].create({'name': 'Pelanggan Uji', 'company_id': company.id})
        move = cenv['account.move'].create({'move_type': 'out_invoice', 'partner_id': partner.id,
                                            'invoice_date': '2026-11-03',
                                            'invoice_line_ids': [Command.create({'name': 'Jasa', 'price_unit': 1000})]})
        move.action_post()
        self.assertEqual(move.state, 'posted')

    def test_create_survives_commit_hooks(self):
        """Di server (bukan test) res.company.create mendaftarkan precommit yang memuat bagan akun tebakan negara
        ('id' generik) bila company belum punya bagan. Hook itu tidak boleh menimpa id_layes saat commit."""
        from odoo.addons.base.models.res_company import ResCompany
        with patch.object(ResCompany, 'install_l10n_modules', return_value=True):  # perilaku di luar mode test
            res = self.call('POST', '/clients', self.wizard(name='PT Uji Precommit', vat=None, banks=[]))
        self.assertEqual(res.status_code, 200, res.text)
        self.env.cr.precommit.run()  # yang terjadi saat request di-commit
        company = self.env['res.company'].browse(res.json()['id'])
        company.invalidate_recordset()
        self.assertEqual(company.chart_template, 'id_layes')
        Account = self.env['account.account'].with_context(active_test=False)
        self.assertEqual(Account.search_count([('company_ids', 'in', company.id)]), 115)

    def test_create_validation(self):
        self.assertEqual(self.call('POST', '/clients', self.wizard(vat='1234')).status_code, 400)
        self.assertEqual(self.call('POST', '/clients', self.wizard(logo='aGVsbG8=')).status_code, 400)
        self.assertEqual(self.call('POST', '/clients', self.wizard(services=['payroll'])).status_code, 400)
        self.assertEqual(self.call('POST', '/clients', self.wizard(services=[])).status_code, 400)
        self.assertEqual(self.call('POST', '/clients', self.wizard(fiscal_year_end_day=31,
                                                                  fiscal_year_end_month=2)).status_code, 400)
        self.assertEqual(self.call('POST', '/clients', self.wizard(legal_form=None)).status_code, 400)
        self.assertEqual(self.call('POST', '/clients', self.wizard(sudo=True)).status_code, 400)
        res = self.call('POST', '/clients', self.wizard(name=self.home.name.upper()))
        self.assertEqual(res.status_code, 422, res.text)
        check = self.call('POST', '/clients/check', {'name': self.home.name, 'vat': self.home.vat or ''}).json()
        self.assertTrue(check['name_taken'])

    def test_create_rolls_back_when_chart_fails(self):
        before = self.env['res.company'].with_context(active_test=False).search_count([])
        with patch.object(self.registry['account.chart.template'], 'try_loading',
                          side_effect=UserError('templat rusak')):
            res = self.call('POST', '/clients', self.wizard())
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual(self.env['res.company'].with_context(active_test=False).search_count([]), before)
        self.manager.invalidate_recordset()
        self.assertEqual(self.manager.company_ids, self.home)

    def test_bookkeeper_read_only(self):
        url = f'/clients/{self.home.id}'
        self.assertEqual(self.call('POST', '/clients', self.wizard(), user='staf_klien_uji').status_code, 403)
        self.assertEqual(self.call('PATCH', url + '/profile', {'city': 'X'}, user='staf_klien_uji').status_code, 403)
        self.assertEqual(self.call('PUT', url + '/staff', {'user_ids': []}, user='staf_klien_uji').status_code, 403)
        self.assertEqual(self.call('POST', url + '/archive', user='staf_klien_uji').status_code, 403)
        res = self.call('GET', url + '/profile', user='staf_klien_uji')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertFalse(res.json()['can_manage'])
        self.assertEqual(self.call('GET', '/client-form-options', user='staf_klien_uji').json()['staff'], [])
        other = self.env['res.company'].create({'name': 'Klien Bukan Milik Staf'})
        self.assertEqual(self.call('GET', f'/clients/{other.id}/profile', user='staf_klien_uji').status_code, 404)

    def test_staff_and_archive(self):
        client = self.env['res.company'].create({'name': 'Klien Uji Staf'})
        other = self.env['res.company'].create({'name': 'Klien Uji Lain'})
        self.manager.company_ids |= client
        self.bookkeeper.company_ids |= client | other
        portal = self.env['res.users'].create({'name': 'Portal Uji', 'login': 'portal_klien_uji',
                                               'group_ids': [Command.set([self.env.ref('base.group_portal').id])]})
        url = f'/clients/{client.id}'
        self.assertEqual(self.call('PUT', url + '/staff', {'user_ids': [portal.id]}).status_code, 400)
        res = self.call('PUT', url + '/staff', {'user_ids': [], 'manager_id': self.manager.id})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual([s['login'] for s in res.json()['staff']], ['mgr_klien_uji'])  # pemanggil tetap
        self.bookkeeper.invalidate_recordset()
        self.assertNotIn(client, self.bookkeeper.company_ids)
        self.assertIn(other, self.bookkeeper.company_ids)  # company lain tidak tersentuh

        res = self.call('POST', url + '/archive')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertFalse(res.json()['active'])
        me = self.call('GET', '/me').json()
        self.assertNotIn(client.id, [c['id'] for c in me['clients']])
        archived = self.call('GET', '/client-profiles?status=archived').json()
        self.assertEqual([c['id'] for c in archived['clients']], [client.id])
        self.assertEqual(self.call('PATCH', url + '/profile', {'city': 'X'}).status_code, 422)
        self.call('POST', url + '/restore')
        self.assertIn(client.id, [c['id'] for c in self.call('GET', '/me').json()['clients']])

        # company default user tidak bisa diarsipkan
        res = self.call('POST', f'/clients/{self.home.id}/archive')
        self.assertEqual(res.status_code, 422, res.text)

    def test_profile_patch_and_dashboard_filter(self):
        client = self.env['res.company'].create({'name': 'Klien Uji Profil'})
        self.manager.company_ids |= client
        self.assertEqual(sorted(client._l10n_id_layes_services()), ['annual', 'bookkeeping', 'tax'])
        url = f'/clients/{client.id}/profile'
        res = self.call('PATCH', url, {'services': ['bookkeeping'], 'pkp': False, 'pkp_number': 'X',
                                       'contacts': [{'name': 'PIC Satu', 'phone': '0811'}]})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()['services'], res.json()['pkp_number']), (['bookkeeping'], None))
        pic = res.json()['contacts'][0]
        res = self.call('PATCH', url, {'contacts': [{'id': pic['id'], 'name': 'PIC Satu', 'phone': '0822'},
                                                    {'name': 'PIC Dua', 'primary': True}]})
        contacts = res.json()['contacts']
        self.assertEqual([(c['name'], c['primary']) for c in contacts], [('PIC Dua', True), ('PIC Satu', False)])
        self.assertEqual(self.call('PATCH', url, {'contacts': []}).json()['contacts'], [])

        from ..controllers.api_ai import _reminder_contact
        client.phone = '021-555'
        self.assertEqual(_reminder_contact(client)['whatsapp'], '6221555')

        dash = self.call('GET', '/clients').json()
        self.assertNotIn(client.id, [c['id'] for c in dash['clients']])
        self.assertGreaterEqual(dash['hidden'], 1)
        self.assertIn(client.id, [c['id'] for c in self.call('GET', '/clients?all=1').json()['clients']])
        # layanan payroll (tidak bisa dipilih) tidak hilang saat layanan lain diubah
        payroll = self.env.ref('l10n_id_layes_consultant.service_payroll')
        client.l10n_id_layes_service_ids |= payroll
        res = self.call('PATCH', url, {'services': ['tax']})
        self.assertEqual(sorted(res.json()['services']), ['payroll', 'tax'])
