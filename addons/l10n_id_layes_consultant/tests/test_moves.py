# -*- coding: utf-8 -*-
# Dokumen dari frontend (docs/prd-input-frontend.md fase 1): pratinjau, buat/ubah/posting, retur, jurnal, pembayaran.
from odoo import Command
from odoo.tests import HttpCase, tagged

API = '/layes/api/v1/clients/%s'


@tagged('post_install', '-at_install')
class TestMovesApi(HttpCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.ref('base.user_admin').company_id
        self.url = API % self.company.id
        self.authenticate('admin', 'admin')
        Tax = self.env['account.tax']
        mine = [('company_id', '=', self.company.id)]
        self.ppn_out = Tax.search(mine + [('l10n_id_tax_type', '=', 'ppn_out'), ('type_tax_use', '=', 'sale')], limit=1)
        self.ppn_in = Tax.search(mine + [('l10n_id_tax_type', '=', 'ppn_in'), ('type_tax_use', '=', 'purchase')], limit=1)
        self.pph23 = Tax.search(mine + [('l10n_id_tax_type', '=', 'pph23'), ('type_tax_use', '=', 'purchase')], limit=1)
        self.partner = self.env['res.partner'].create({'name': 'Mitra Uji Dokumen', 'company_id': self.company.id})
        self.service = self.env['product.product'].create({
            'name': 'Jasa Uji Dokumen', 'type': 'service', 'list_price': 1_000_000, 'company_id': self.company.id,
            'taxes_id': [Command.set(self.ppn_out.ids)]})
        Account = self.env['account.account'].with_company(self.company)
        self.cash = Account.search([('account_type', '=', 'asset_cash'), ('company_ids', 'in', self.company.id)], limit=1)
        self.expense = Account.search([('account_type', '=', 'expense'), ('company_ids', 'in', self.company.id)], limit=1)
        self.misc = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'general')],
                                                       limit=1)
        self.bank = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'bank')],
                                                       limit=1)

    def send(self, method, path, body=None):
        return self.url_open(self.url + path, json=body or {}, method=method)

    def bill(self, **extra):
        return {'move_type': 'in_invoice', 'partner_id': self.partner.id, 'invoice_date': '2025-06-10',
                'ref': 'TAG-1', 'lines': [{'name': 'Sewa alat', 'account_id': self.expense.id, 'quantity': 1,
                                           'price_unit': 10_000_000, 'tax_ids': (self.ppn_in | self.pph23).ids}],
                **extra}

    def test_preview_fills_product_defaults_and_matches_create(self):
        body = {'move_type': 'out_invoice', 'partner_id': self.partner.id, 'invoice_date': '2025-06-10',
                'lines': [{'product_id': self.service.id, 'quantity': 2}]}
        res = self.send('POST', '/moves/preview', body)
        self.assertEqual(res.status_code, 200, res.text)
        preview = res.json()
        [line] = preview['lines']
        self.assertEqual((line['price_unit'], line['tax_ids'], line['subtotal']), (1_000_000, self.ppn_out.ids, 2_000_000))
        self.assertTrue(line['account'])
        created = self.send('POST', '/moves', body).json()
        self.assertEqual(created['totals'], preview['totals'])
        [ppn] = preview['totals']['taxes']
        self.assertFalse(ppn['name'].endswith('(on DPP)'))  # label Inggris l10n_id dibuang, DPP dikirim sendiri
        self.assertAlmostEqual(ppn['base'], preview['totals']['untaxed'] * 11 / 12, delta=1)  # DPP nilai lain
        self.assertEqual(created['state'], 'draft')
        self.assertIn('aplikasi konsultan', self.env['account.move'].browse(created['id']).message_ids[0].body)
        self.assertEqual(self.send('POST', '/moves/preview', {'move_type': 'entry'}).status_code, 400)

    def test_bill_with_withholding_post_and_edit_rules(self):
        res = self.send('POST', '/moves', self.bill(post=True))
        self.assertEqual(res.status_code, 200, res.text)
        bill = res.json()
        self.assertEqual(bill['state'], 'posted')
        self.assertLess(min(t['amount'] for t in bill['totals']['taxes']), 0)  # PPh 23 dipotong
        self.assertEqual(self.send('PATCH', f'/moves/{bill["id"]}', {'ref': 'X'}).status_code, 422)

        draft = self.send('POST', '/moves', self.bill()).json()
        edited = self.send('PATCH', f'/moves/{draft["id"]}', {
            'ref': 'TAG-2', 'lines': [{'name': 'Sewa alat', 'account_id': self.expense.id, 'price_unit': 500_000}]})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual((edited.json()['ref'], len(edited.json()['lines']), edited.json()['totals']['total']),
                         ('TAG-2', 1, 500_000))

    def test_rejects_foreign_ids_and_storable(self):
        other = self.env['res.company'].create({'name': 'Klien Lain Dokumen'})
        foreign_partner = self.env['res.partner'].create({'name': 'Mitra Lain', 'company_id': other.id})
        self.assertEqual(self.send('POST', '/moves', self.bill(partner_id=foreign_partner.id)).status_code, 400)
        self.assertEqual(self.send('POST', '/moves', self.bill(
            lines=[{'name': 'x', 'price_unit': 1, 'tax_ids': self.ppn_out.ids}])).status_code, 400)  # pajak jual
        sale_journal = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'sale')],
                                                          limit=1)
        self.assertEqual(self.send('POST', '/moves', self.bill(journal_id=sale_journal.id)).status_code, 400)
        storable = self.env['product.product'].create({'name': 'Barang Stok Uji', 'type': 'consu', 'is_storable': True})
        self.assertEqual(self.send('POST', '/moves', self.bill(
            lines=[{'product_id': storable.id, 'quantity': 1}])).status_code, 422)
        self.assertEqual(self.send('POST', '/moves', self.bill(lines=[])).status_code, 400)
        exch = self.company.currency_exchange_journal_id
        if exch:  # jurnal otomatis Odoo tidak untuk entri manual, dan tidak ditawarkan di form
            self.assertEqual(self.send('POST', '/moves', {'move_type': 'entry', 'journal_id': exch.id, 'date': '2025-06-11',
                                                          'lines': [{'account_id': self.expense.id, 'debit': 1}]}).status_code, 400)
            journals = self.url_open(self.url + '/form-options').json()['journals']
            self.assertNotIn(exch.id, [j['id'] for j in journals])

    def test_entry_balanced_and_refund_link(self):
        lines = [{'account_id': self.expense.id, 'debit': 250_000, 'name': 'Bensin'},
                 {'account_id': self.cash.id, 'credit': 250_000, 'partner_id': self.partner.id}]
        res = self.send('POST', '/moves', {'move_type': 'entry', 'journal_id': self.misc.id, 'date': '2025-06-11',
                                           'lines': lines, 'post': True})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()['state'], len(res.json()['lines'])), ('posted', 2))
        unbalanced = [lines[0], {**lines[1], 'credit': 1}]
        self.assertEqual(self.send('POST', '/moves', {'move_type': 'entry', 'journal_id': self.misc.id,
                                                      'date': '2025-06-11', 'lines': unbalanced}).status_code, 422)
        self.assertEqual(self.send('POST', '/moves', {'move_type': 'entry', 'date': '2025-06-11',
                                                      'lines': lines}).status_code, 400)  # jurnal wajib

        bill = self.send('POST', '/moves', self.bill(post=True)).json()
        refund = self.send('POST', '/moves', {**self.bill(), 'move_type': 'in_refund', 'reversed_entry_id': bill['id']})
        self.assertEqual(refund.status_code, 200, refund.text)
        self.assertEqual(refund.json()['reversed_entry']['id'], bill['id'])
        self.assertEqual(self.send('POST', '/moves', {**self.bill(), 'reversed_entry_id': bill['id']}).status_code, 400)

    def test_payment_partial_then_full(self):
        bill = self.send('POST', '/moves', self.bill(post=True)).json()
        pay = lambda amount: self.send('POST', f'/moves/{bill["id"]}/payments', {  # noqa: E731
            'journal_id': self.bank.id, 'date': '2025-06-20', 'amount': amount})
        self.assertEqual(pay(bill['residual'] + 1).status_code, 400)
        partial = pay(1_000_000).json()
        self.assertEqual(partial['payment_state'], 'partial')
        self.assertAlmostEqual(partial['residual'], bill['residual'] - 1_000_000)
        paid = pay(partial['residual']).json()
        self.assertIn(paid['payment_state'], ('paid', 'in_payment'))
        self.assertFalse(paid['can_pay'])
        self.assertEqual(pay(1).status_code, 422)

    def test_readonly_cannot_write(self):
        self.env['res.users'].create({
            'name': 'Readonly Dok', 'login': 'ro_dok', 'password': 'ro_dok_pw1', 'company_id': self.company.id,
            'company_ids': [Command.set(self.company.ids)],
            'group_ids': [Command.link(self.env.ref('account.group_account_readonly').id)]})
        self.authenticate('ro_dok', 'ro_dok_pw1')
        self.assertEqual(self.send('POST', '/moves', self.bill()).status_code, 403)
        self.assertEqual(self.send('POST', '/moves/preview', self.bill()).status_code, 200)  # pratinjau = baca
