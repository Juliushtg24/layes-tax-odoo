# -*- coding: utf-8 -*-
# Unit test API konsultan v2. Jalankan:
#   docker compose run --rm odoo odoo -d layes_fase1 -u l10n_id_layes_consultant --test-enable \
#     --test-tags /l10n_id_layes_consultant --stop-after-init
from datetime import date

from odoo import Command
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import mute_logger

from ..controllers.api import _report_status
from ..controllers.api_books import _aging, _asset_rows, _bucket, _payroll_rows

API = '/layes/api/v1/clients/%s'


@tagged('post_install', '-at_install')
class TestConsultantLogic(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.partner = cls.env['res.partner'].create({'name': 'Pelanggan Uji Aging'})

    def test_bucket_and_report_status(self):
        self.assertEqual([_bucket(d) for d in (-5, 0, 1, 30, 31, 90, 91)],
                         ['current', 'current', 'd30', 'd30', 'd60', 'd90', 'd90plus'])
        start, end, due = date(2026, 10, 1), date(2026, 10, 31), date(2026, 11, 20)
        self.assertEqual(_report_status(True, start, end, due, date(2026, 12, 25)), 'dilapor')
        self.assertEqual(_report_status(None, start, end, due, date(2026, 10, 15)), 'belum')  # masa belum berakhir
        self.assertEqual(_report_status(None, start, end, due, date(2026, 11, 2)), 'belum')
        self.assertEqual(_report_status(None, start, end, due, date(2026, 11, 13)), 'segera')
        self.assertEqual(_report_status(None, start, end, due, date(2026, 11, 21)), 'terlambat')
        # Masa sebelum "dipantau sejak": bukan terlambat; masa itu sendiri dan sesudahnya tetap dihitung.
        self.assertEqual(_report_status(None, start, end, due, date(2026, 12, 25), date(2026, 11, 1)), 'luar')
        self.assertEqual(_report_status(None, start, end, due, date(2026, 12, 25), date(2026, 10, 1)), 'terlambat')
        self.assertEqual(_report_status(True, start, end, due, date(2026, 12, 25), date(2026, 11, 1)), 'dilapor')

    def test_ppn_outstanding_net_of_input(self):
        """Sisa PPN = keluaran - masukan yang belum dikompensasikan, bukan saldo bruto akun PPN Keluaran."""
        from ..controllers.api import PPN_INPUT_ACCOUNT, _obligations
        accounts = {a.code: a for a in self.env['account.account'].search(
            [('code', 'in', ['22103-00', PPN_INPUT_ACCOUNT, '10100-00'])])}
        if len(accounts) < 3:
            self.skipTest('Bagan akun Layes tidak terpasang di company uji')
        # Masa dengan sisa PPN positif di data demo, supaya batas bawah 0 (max) tidak menutupi selisihnya.
        start, end = date(2026, 11, 1), date(2026, 11, 30)
        before = {o['code']: o for o in _obligations(self.env, self.company, start, end, {'ppn'})}.get('ppn')
        move = self.env['account.move'].create({'move_type': 'entry', 'date': date(2026, 11, 15), 'line_ids': [
            Command.create({'account_id': accounts['10100-00'].id, 'debit': 1000, 'credit': 0}),
            Command.create({'account_id': accounts['22103-00'].id, 'debit': 0, 'credit': 1100}),
            Command.create({'account_id': accounts[PPN_INPUT_ACCOUNT].id, 'debit': 100, 'credit': 0}),
        ]})
        move.action_post()
        after = {o['code']: o for o in _obligations(self.env, self.company, start, end, {'ppn'})}['ppn']
        # Keluaran 1.100 dikurangi masukan 100 yang belum dikompensasikan: sisa bertambah 1.000, bukan 1.100.
        self.assertAlmostEqual(after['outstanding'] - (before['outstanding'] if before else 0.0), 1000.0)

    def test_aging_as_of_date(self):
        """Sisa per tanggal lampau mengabaikan pelunasan sesudahnya; umur dari jatuh tempo."""
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'invoice_date': date(2025, 1, 10),
            'invoice_line_ids': [Command.create({'name': 'Jasa', 'quantity': 1, 'price_unit': 1000, 'tax_ids': []})],
        })
        invoice.action_post()
        self.env['account.payment.register'].with_context(active_model='account.move', active_ids=invoice.ids).create(
            {'amount': 400, 'payment_date': date(2025, 3, 1)})._create_payments()

        def mine(as_of):
            rows, _totals = _aging(self.env, self.company, 'receivable', as_of)
            return next(g for g in rows if g['partner'] and g['partner']['id'] == self.partner.id)

        before = mine(date(2025, 2, 1))
        self.assertAlmostEqual(before['total'], 1000)
        self.assertAlmostEqual(before['buckets']['d30'], 1000)  # lewat 22 hari
        after = mine(date(2025, 3, 31))
        self.assertAlmostEqual(after['total'], 600)
        self.assertAlmostEqual(after['buckets']['d90'], 600)  # lewat 80 hari
        self.assertEqual(after['lines'][0]['days_overdue'], 80)

    def test_asset_commercial_vs_fiscal(self):
        """Bangunan 20 th: fiskal mulai bulan perolehan, komersial bulan berikutnya -> selisih hanya di tahun 1."""
        Asset = self.env['l10n_id_layes.asset']
        account = self.env['account.account'].search([('code', '=', '15200-00')], limit=1)
        asset = Asset.create({
            'name': 'Gedung uji', 'acquisition_date': date(2024, 7, 1), 'depreciation_start_date': date(2024, 8, 1),
            'value': 1_200_000_000, 'useful_life': 20, 'method': 'linear', 'fiscal_group': 'bangunan_permanen',
            'account_asset_id': account.id, **Asset._default_accounts(account)})
        asset.action_confirm()

        def row(year):
            return next(r for r in _asset_rows(self.env, self.company, year) if r['id'] == asset.id)

        first, second = row(2024), row(2025)
        self.assertAlmostEqual(first['commercial']['depreciation'], 25_000_000)  # Agu-Des
        self.assertAlmostEqual(first['fiscal']['depreciation'], 30_000_000)  # Jul-Des
        self.assertAlmostEqual(first['fiscal']['difference'], -5_000_000)
        self.assertAlmostEqual(second['fiscal']['difference'], 0)
        self.assertAlmostEqual(second['fiscal']['closing_book'], 1_200_000_000 - 90_000_000)

    def test_payroll_a1(self):
        employee = self.env['hr.employee'].create({
            'name': 'Karyawan Uji A1', 'company_id': self.company.id, 'wage': 10_000_000, 'l10n_id_ptkp': 'TK/0',
            'l10n_id_bpjs': False})
        for month in (5, 6):
            run = self.env['l10n_id_layes.payslip.run'].create({'company_id': self.company.id, 'date': date(2025, month, 1)})
            run.action_generate()
            run.action_post()
        a1 = next(r for r in _payroll_rows(self.env, self.company, 2025) if r['employee']['id'] == employee.id)['a1']
        self.assertAlmostEqual(a1['bruto'], 20_000_000)
        self.assertAlmostEqual(a1['biaya_jabatan'], 1_000_000)  # 5%, maks 500 rb x 2 bulan
        self.assertAlmostEqual(a1['neto'], 19_000_000)
        self.assertEqual(a1['pkp'], 0)  # di bawah PTKP TK/0 54 jt
        self.assertAlmostEqual(a1['difference'], a1['pph21_annual'] - a1['pph21_withheld'])


@tagged('post_install', '-at_install')
class TestConsultantApi(HttpCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.ref('base.user_admin').company_id
        self.url = API % self.company.id
        self.authenticate('admin', 'admin')

    def send(self, method, path, body):
        return self.url_open(self.url + path, json=body, method=method)

    def test_filing_rejects_bad_attachment_before_saving(self):
        Filing = self.env['l10n_id_layes.tax.filing']
        before = Filing.search_count([])
        res = self.send('POST', '/filings', {
            'period': '2025-03', 'obligation': 'pph21', 'report_date': '2025-04-15',
            'attachment': {'name': 'x.exe', 'mimetype': 'application/x-msdownload', 'data': 'AAAA'}})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(Filing.search_count([]), before)
        ok = self.send('POST', '/filings', {'period': '2025-03', 'obligation': 'pph21', 'report_date': '2025-04-15'})
        self.assertEqual(ok.status_code, 200, ok.text)
        with mute_logger('odoo.sql_db'):  # pelanggaran unique memang diharapkan -> 422
            self.assertEqual(self.send('POST', '/filings', {'period': '2025-03', 'obligation': 'pph21',
                                                            'report_date': '2025-04-15'}).status_code, 422)

    def test_lock_dates_rules(self):
        today = self.url_open('/layes/api/v1/clients').json()['today']
        self.assertEqual(self.send('PATCH', '/lock-dates', {'tax_lock_date': today}).status_code, 422)
        self.assertEqual(self.send('PATCH', '/lock-dates', {'hard_lock_date': '2020-01-31'}).status_code, 400)
        self.env['account.move'].create({'move_type': 'entry', 'date': date(2019, 6, 1)})  # draft
        self.assertEqual(self.send('PATCH', '/lock-dates', {'fiscalyear_lock_date': '2019-12-31'}).status_code, 422)
        res = self.send('PATCH', '/lock-dates', {'fiscalyear_lock_date': '2019-05-31'})
        self.assertEqual(res.json()['lock_date'], '2019-05-31')

    def test_note_only_author_edits(self):
        note = self.send('POST', '/notes', {'body': 'Catatan admin'}).json()
        self.env['res.users'].create({
            'name': 'Staf Uji', 'login': 'staf_uji', 'password': 'staf_uji_pw1',
            'company_id': self.company.id, 'company_ids': [Command.set(self.company.ids)],
            'group_ids': [Command.link(self.env.ref('account.group_account_user').id)]})
        self.authenticate('staf_uji', 'staf_uji_pw1')
        self.assertEqual(self.send('DELETE', f'/notes/{note["id"]}', {}).status_code, 403)
        self.assertEqual(self.send('PATCH', f'/notes/{note["id"]}', {'body': 'diubah'}).status_code, 403)
        pinned = self.send('PATCH', f'/notes/{note["id"]}', {'pinned': True})
        self.assertTrue(pinned.json()['pinned'])  # semat boleh siapa saja yang bisa menulis

    def test_document_list_separates_cash_from_journal(self):
        Move = self.env['account.move'].with_company(self.company)
        Journal = self.env['account.journal'].with_company(self.company)
        ids = {}
        for kind in ('bank', 'general'):
            journal = Journal.create({'name': f'Uji {kind}', 'code': f'U{kind[:3].upper()}', 'type': kind,
                                      'company_id': self.company.id})
            ids[kind] = Move.create({'move_type': 'entry', 'journal_id': journal.id, 'date': date(2025, 6, 10),
                                     'ref': 'UJI-JENIS'}).id

        def listed(types):
            res = self.url_open(f'{self.url}/documents?q=UJI-JENIS&type={types}')
            self.assertEqual(res.status_code, 200, res.text)
            return {d['id']: (d['type_label'], d['journal_type']) for d in res.json()['documents']}

        cash, entry = {ids['bank']: ('Kas & bank', 'bank')}, {ids['general']: ('Jurnal', 'general')}
        self.assertEqual(listed('cash'), cash)
        self.assertEqual(listed('entry'), entry)
        self.assertEqual(listed('cash,entry,out_invoice'), {**cash, **entry})
        self.assertEqual(listed(''), {**cash, **entry})
        self.assertEqual(self.url_open(f'{self.url}/documents?type=bukan').status_code, 400)

    def test_document_list_cash_direction_and_counts(self):
        Move = self.env['account.move'].with_company(self.company)
        Account = self.env['account.account'].with_company(self.company)
        journal = self.env['account.journal'].with_company(self.company).create(
            {'name': 'Uji kas', 'code': 'UKAS', 'type': 'cash', 'company_id': self.company.id})
        cash, bank, other = (Account.create({'name': f'Uji {code}', 'code': code, 'account_type': kind}) for code, kind in
                             (('99911', 'asset_cash'), ('99912', 'asset_cash'), ('99913', 'expense')))

        def entry(debit, credit, day=10):
            return Move.create({'move_type': 'entry', 'journal_id': journal.id, 'date': date(2025, 6, day), 'ref': 'UJI-ARAH',
                                'line_ids': [Command.create({'account_id': debit.id, 'debit': 700, 'credit': 0}),
                                             Command.create({'account_id': credit.id, 'debit': 0, 'credit': 700})]})

        into, out, transfer = entry(cash, other), entry(other, cash), entry(bank, cash)
        entry(cash, other, day=30).action_post()
        res = self.url_open(f'{self.url}/documents?q=UJI-ARAH&type=cash&state=draft&date_to=2025-06-29').json()
        self.assertEqual({d['id']: (d['cash_in'], d['cash_out']) for d in res['documents']},
                         {into.id: (700, 0), out.id: (0, 700), transfer.id: (700, 700)})
        self.assertFalse(any(d['generated'] for d in res['documents']))
        self.assertEqual(res['counts'], {'draft': 3, 'posted': 0})  # yang terposting di luar rentang tanggal
        res = self.url_open(f'{self.url}/documents?q=UJI-ARAH&type=cash&state=draft').json()
        self.assertEqual((res['total'], res['counts']), (3, {'draft': 3, 'posted': 1}))

    def test_document_post_and_reset(self):
        Move = self.env['account.move'].with_company(self.company)
        partner = self.env['res.partner'].create({'name': 'Mitra Uji Posting'})

        def invoice():
            return Move.create({
                'move_type': 'out_invoice', 'partner_id': partner.id, 'invoice_date': date(2025, 6, 10),
                'invoice_line_ids': [Command.create({'name': 'Jasa', 'quantity': 1, 'price_unit': 500, 'tax_ids': []})]})

        inv = invoice()
        posted = self.send('POST', f'/documents/{inv.id}/post', {})
        self.assertEqual(posted.status_code, 200, posted.text)
        self.assertEqual(posted.json()['state'], 'posted')
        self.assertEqual(self.send('POST', f'/documents/{inv.id}/post', {}).status_code, 422)
        reset = self.send('POST', f'/documents/{inv.id}/draft', {})
        self.assertEqual(reset.json()['state'], 'draft')

        paid = invoice()
        paid.action_post()
        self.env['account.payment.register'].with_context(active_model='account.move', active_ids=paid.ids).create(
            {'amount': 100, 'payment_date': date(2025, 6, 20)})._create_payments()
        self.assertEqual(self.send('POST', f'/documents/{paid.id}/draft', {}).status_code, 422)  # pembayaran tak dilepas
        self.assertEqual(paid.state, 'posted')
        self.assertEqual(self.send('POST', '/documents/999999999/post', {}).status_code, 404)
