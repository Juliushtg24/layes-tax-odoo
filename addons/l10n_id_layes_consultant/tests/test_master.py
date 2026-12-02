# -*- coding: utf-8 -*-
# Data induk dari frontend (docs/prd-input-frontend.md fase 0): mitra, produk, pilihan form, hapus draft.
from datetime import date

from odoo import Command
from odoo.tests import HttpCase, tagged

API = '/layes/api/v1/clients/%s'


@tagged('post_install', '-at_install')
class TestMasterApi(HttpCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.ref('base.user_admin').company_id
        self.other = self.env['res.company'].create({'name': 'Klien Lain Uji'})
        self.url = API % self.company.id
        self.authenticate('admin', 'admin')

    def send(self, method, path, body=None):
        return self.url_open(self.url + path, json=body or {}, method=method)

    def get(self, path):
        return self.url_open(self.url + path)

    def test_form_options_only_client_taxes(self):
        res = self.get('/form-options')
        self.assertEqual(res.status_code, 200, res.text)
        ids = {t['id'] for t in res.json()['taxes']}
        self.assertTrue(ids)
        self.assertEqual(set(self.env['account.tax'].browse(ids).company_id.ids), {self.company.id})
        self.assertIn('04', [k['value'] for k in res.json()['kode_transaksi']])

    def test_partner_create_search_update(self):
        res = self.send('POST', '/partners', {'name': 'Mitra Uji Fase0', 'vat': '07.362.518.8-431.000',
                                              'kode_transaksi': '01', 'email': 'a@b.test'})
        self.assertEqual(res.status_code, 200, res.text)
        p = res.json()
        self.assertEqual((p['vat'], p['kode_transaksi'], p['country']['code'], p['shared']),
                         ('073625188431000', '01', 'ID', False))
        self.assertEqual(self.env['res.partner'].browse(p['id']).company_id, self.company)

        found = self.get('/partners?q=Fase0').json()
        self.assertEqual([x['id'] for x in found['partners']], [p['id']])
        self.assertTrue(found['can_create'])

        self.assertEqual(self.send('PATCH', f'/partners/{p["id"]}', {'vat': '1234'}).status_code, 400)
        # mitra lama tanpa negara: Odoo tidak memeriksa NPWP, API tetap menolak format salah
        old = self.env['res.partner'].create({'name': 'Mitra Lama Tanpa Negara', 'company_id': self.company.id})
        self.assertEqual(self.send('PATCH', f'/partners/{old.id}', {'vat': '1234'}).status_code, 400)
        self.assertIsNone(self.send('PATCH', f'/partners/{old.id}', {'city': 'Bogor'}).json()['country'])
        self.assertFalse(old.vat)
        self.assertEqual(self.send('PATCH', f'/partners/{p["id"]}', {'document_type': 'SIM'}).status_code, 400)
        self.assertEqual(self.send('PATCH', f'/partners/{p["id"]}', {'nik': '1'}).status_code, 400)  # field asing
        ok = self.send('PATCH', f'/partners/{p["id"]}', {'vat': '0915432876012000', 'city': 'Bandung'}).json()
        self.assertEqual((ok['vat'], ok['city']), ('0915432876012000', 'Bandung'))
        self.assertEqual(self.send('POST', '/partners', {'name': '  '}).status_code, 400)

        foreign = self.env['res.partner'].create({'name': 'Mitra Klien Lain', 'company_id': self.other.id})
        self.assertEqual(self.send('PATCH', f'/partners/{foreign.id}', {'city': 'X'}).status_code, 404)
        self.assertNotIn(foreign.id, [x['id'] for x in self.get('/partners?q=Klien Lain').json()['partners']])

    def _user(self, login, *groups):
        return self.env['res.users'].create({
            'name': login, 'login': login, 'password': login + '_pw1',
            'company_id': self.company.id, 'company_ids': [Command.set(self.company.ids)],
            'group_ids': [Command.link(self.env.ref(g).id) for g in groups]})

    def test_rights_bookkeeper_plus_odoo_acl(self):
        mitra = self.env['res.partner'].create({'name': 'Mitra Uji Hak', 'company_id': self.company.id})
        cases = [  # (grup, boleh buat/ubah mitra, boleh buat produk)
            (('account.group_account_readonly',), (False, False), False),  # ACL res.partner sendiri mengizinkan write
            (('account.group_account_user',), (False, False), False),  # record rule res.partner
            (('account.group_account_user', 'base.group_partner_manager', 'product.group_product_manager'),
             (True, True), True),
        ]
        for groups, (partner_create, partner_edit), product_create in cases:
            login = 'staf_' + str(len(groups)) + groups[0].split('_')[-1]
            self._user(login, *groups)
            self.authenticate(login, login + '_pw1')
            listing = self.get('/partners?q=Uji Hak').json()
            self.assertEqual((listing['can_create'], listing['partners'][0]['editable']), (partner_create, partner_edit),
                             groups)
            self.assertEqual(self.send('POST', '/partners', {'name': 'Mitra ' + login}).status_code,
                             200 if partner_create else 403, groups)
            self.assertEqual(self.send('PATCH', f'/partners/{mitra.id}', {'city': login}).status_code,
                             200 if partner_edit else 403, groups)
            self.assertEqual(self.get('/products').json()['can_create'], product_create, groups)
            self.assertEqual(self.send('POST', '/products', {'name': 'Jasa ' + login}).status_code,
                             200 if product_create else 403, groups)

    def test_product_rules(self):
        Tax = self.env['account.tax']
        sale = Tax.search([('company_id', '=', self.company.id), ('type_tax_use', '=', 'sale')], limit=1)
        purchase = Tax.search([('company_id', '=', self.company.id), ('type_tax_use', '=', 'purchase')], limit=1)
        res = self.send('POST', '/products', {'name': 'Jasa Konsultasi Uji', 'list_price': 2_500_000,
                                              'sale_tax_ids': sale.ids, 'purchase_tax_ids': purchase.ids})
        self.assertEqual(res.status_code, 200, res.text)
        prod = res.json()
        self.assertEqual((prod['type'], prod['is_storable'], prod['editable'], prod['list_price']),
                         ('service', False, True, 2_500_000))
        self.assertEqual([t['id'] for t in prod['sale_taxes']], sale.ids)

        group = self.env['account.tax.group'].create({'name': 'PPN', 'company_id': self.other.id})
        other_tax = Tax.create({'name': 'PPN Klien Lain', 'amount': 11, 'type_tax_use': 'sale',
                                'company_id': self.other.id, 'tax_group_id': group.id,
                                'country_id': self.env.ref('base.id').id})
        self.assertEqual(self.send('PATCH', f'/products/{prod["id"]}', {'sale_tax_ids': other_tax.ids}).status_code, 400)
        self.assertEqual(self.send('PATCH', f'/products/{prod["id"]}', {'sale_tax_ids': purchase.ids}).status_code, 400)
        self.assertEqual(self.send('PATCH', f'/products/{prod["id"]}', {'list_price': -1}).status_code, 400)
        self.assertEqual(self.send('POST', '/products', {'name': 'Barang', 'type': 'combo'}).status_code, 400)
        upd = self.send('PATCH', f'/products/{prod["id"]}', {'standard_price': 1_000_000, 'sale_tax_ids': []}).json()
        self.assertEqual((upd['standard_price'], upd['sale_taxes']), (1_000_000, []))

        shared = self.env['product.product'].create({'name': 'Produk Bersama Uji', 'type': 'service'})
        self.assertFalse(self.get('/products?q=Bersama Uji').json()['products'][0]['editable'])
        self.assertEqual(self.send('PATCH', f'/products/{shared.id}', {'list_price': 1}).status_code, 422)
        foreign = self.env['product.product'].create({'name': 'Produk Klien Lain', 'company_id': self.other.id})
        self.assertEqual(self.send('PATCH', f'/products/{foreign.id}', {'list_price': 1}).status_code, 404)

    def test_delete_draft_only(self):
        Move = self.env['account.move'].with_company(self.company)
        partner = self.env['res.partner'].create({'name': 'Mitra Uji Hapus'})

        def invoice():
            return Move.create({'move_type': 'out_invoice', 'partner_id': partner.id, 'invoice_date': date(2025, 6, 10),
                                'invoice_line_ids': [Command.create({'name': 'Jasa', 'quantity': 1, 'price_unit': 500,
                                                                     'tax_ids': []})]})

        draft, posted = invoice(), invoice()
        posted.action_post()
        self.assertEqual(self.send('DELETE', f'/documents/{posted.id}').status_code, 422)
        res = self.send('DELETE', f'/documents/{draft.id}')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertFalse(draft.exists())
        self.assertEqual(self.send('DELETE', f'/documents/{draft.id}').status_code, 404)
