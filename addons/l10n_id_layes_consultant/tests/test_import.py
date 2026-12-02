# -*- coding: utf-8 -*-
# Impor Excel (docs/prd-input-frontend.md fase 3): templat, periksa (dry run), simpan semua sebagai draft.
import base64
import io

import openpyxl

from odoo.tests import HttpCase, tagged

API = '/layes/api/v1/clients/%s'


def _xlsx(header, rows):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(header)
    for row in rows:
        sheet.append(row)
    buf = io.BytesIO()
    book.save(buf)
    return {'name': 'impor.xlsx', 'data': base64.b64encode(buf.getvalue()).decode()}


INVOICE_HEADER = ['No Dokumen', 'Tanggal', 'Mitra', 'NPWP Mitra', 'Referensi', 'Jatuh Tempo', 'Kode Produk', 'Keterangan',
                  'Akun', 'Kuantitas', 'Harga Satuan', 'Diskon %', 'Diskon (Rp)', 'Pajak', 'Cost Center']


@tagged('post_install', '-at_install')
class TestImportApi(HttpCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.ref('base.user_admin').company_id
        self.url = API % self.company.id
        self.authenticate('admin', 'admin')
        self.partner = self.env['res.partner'].create({'name': 'Pelanggan Impor Uji', 'company_id': self.company.id,
                                                       'vat': '0915432876012000', 'country_id': self.env.ref('base.id').id})
        Account = self.env['account.account'].with_company(self.company)
        self.income = Account.search([('account_type', '=', 'income')], limit=1)
        self.expense = Account.search([('account_type', '=', 'expense')], limit=1)
        self.cash = Account.search([('account_type', '=', 'asset_cash')], limit=1)
        self.tax = self.env['account.tax'].search([('company_id', '=', self.company.id), ('type_tax_use', '=', 'sale'),
                                                   ('amount', '>', 0)], limit=1)
        Journal = self.env['account.journal']
        self.misc = Journal.search([('company_id', '=', self.company.id), ('type', '=', 'general')], limit=1)
        self.kas = Journal.search([('company_id', '=', self.company.id), ('type', '=', 'cash')], limit=1)

    def send(self, body):
        return self.url_open(self.url + '/imports', json=body, method='POST')

    def test_template(self):
        res = self.url_open(self.url + '/imports/template?kind=faktur')
        self.assertEqual(res.status_code, 200)
        book = openpyxl.load_workbook(io.BytesIO(res.content))
        self.assertEqual(book.sheetnames, ['Data', 'Contoh', 'Referensi', 'Petunjuk'])
        self.assertEqual([c.value for c in book['Data'][1]][:3], ['No Dokumen', 'Tanggal', 'Mitra'])
        self.assertEqual(self.url_open(self.url + '/imports/template?kind=x').status_code, 400)

    def test_invoices_dry_run_all_or_nothing_and_duplicates(self):
        good = [
            ['F-1', '2025-05-02', '', '0915 4328 7601 2000', 'PO-9', None, None, 'Jasa A', self.income.code, 2, '1.000.000',
             None, None, self.tax.name, None],
            ['F-1', '2025-05-02', None, None, None, None, None, 'Jasa B', self.income.code, 1, 500000, 10, None, 'tanpa', None],
            ['F-2', '02/05/2025', 'pelanggan impor uji', None, None, None, None, 'Jasa C', self.income.code, 1, 300000,
             None, 30000, None, None],
        ]
        bad = good + [['F-3', '2025-05-02', 'Mitra Tidak Ada', None, None, None, None, 'X', self.income.code, 1, 1, None,
                       None, None, None]]
        res = self.send({'kind': 'faktur', 'file': _xlsx(INVOICE_HEADER, bad)})
        self.assertEqual(res.status_code, 200, res.text)
        report = res.json()
        self.assertEqual((report['total'], report['failed']), (3, 1), [d['errors'] for d in report['documents']])
        self.assertIn('belum ada', report['documents'][2]['errors'][0])
        Move = self.env['account.move']
        before = Move.search_count([('company_id', '=', self.company.id)])
        self.assertEqual(self.send({'kind': 'faktur', 'file': _xlsx(INVOICE_HEADER, bad), 'commit': True}).status_code, 422)
        self.assertEqual(Move.search_count([('company_id', '=', self.company.id)]), before)

        done = self.send({'kind': 'faktur', 'file': _xlsx(INVOICE_HEADER, good), 'commit': True}).json()
        self.assertEqual(len(done['created']), 2)
        f1, f2 = (Move.browse(c['id']) for c in done['created'])
        self.assertEqual((f1.state, f1.partner_id, f1.ref, len(f1.invoice_line_ids)), ('draft', self.partner, 'PO-9', 2))
        self.assertEqual(f1.amount_untaxed, 2_000_000 + 450_000)  # diskon 10%
        self.assertEqual((f2.ref, f2.amount_untaxed, f2.amount_tax), ('F-2', 270_000, 0))  # diskon Rp 30.000, tanpa pajak
        again = self.send({'kind': 'faktur', 'file': _xlsx(INVOICE_HEADER, good)}).json()
        self.assertEqual(again['warnings'], 2)  # impor ulang berkas yang sama

    def test_journal_and_cash(self):
        header = ['No Dokumen', 'Tanggal', 'Jurnal', 'Referensi', 'Akun', 'Mitra', 'Keterangan', 'Debit', 'Kredit', 'Cost Center']
        rows = [['J-1', '2025-05-31', self.misc.code, 'Saldo awal', self.expense.code, None, 'a', 100, None, None],
                ['J-1', '2025-05-31', None, None, self.cash.code, 'Pelanggan Impor Uji', 'b', None, 90, None]]
        report = self.send({'kind': 'jurnal', 'file': _xlsx(header, rows)}).json()
        self.assertIn('tidak seimbang', report['documents'][0]['errors'][0])
        rows[1][8] = 100
        self.assertEqual(len(self.send({'kind': 'jurnal', 'file': _xlsx(header, rows), 'commit': True}).json()['created']), 1)

        header = ['No Dokumen', 'Tanggal', 'Jurnal', 'Akun Kas', 'Arah', 'Referensi', 'Akun Lawan', 'Mitra', 'Keterangan',
                  'Jumlah', 'Cost Center']
        rows = [['K-1', '2025-05-10', self.kas.code, self.cash.code, 'keluar', 'BKK-1', self.expense.code, None, 'Bensin',
                 250000, None],
                ['K-1', '2025-05-10', None, None, None, None, self.expense.code, None, 'Parkir', 50000, None]]
        done = self.send({'kind': 'kas', 'file': _xlsx(header, rows), 'commit': True}).json()
        move = self.env['account.move'].browse(done['created'][0]['id'])
        cash_line = move.line_ids.filtered(lambda l: l.account_id == self.cash)
        self.assertEqual((cash_line.credit, len(move.line_ids)), (300_000, 3))

    def test_csv_and_missing_columns(self):
        csv_text = 'No Dokumen;Tanggal;Jurnal;Akun;Debit;Kredit\nJ-9;2025-05-31;%s;%s;10;\nJ-9;2025-05-31;;%s;;10\n' % (
            self.misc.code, self.expense.code, self.cash.code)
        f = {'name': 'jurnal.csv', 'data': base64.b64encode(csv_text.encode()).decode()}
        report = self.send({'kind': 'jurnal', 'file': f}).json()
        self.assertEqual((report['total'], report['failed']), (1, 0), report)
        res = self.send({'kind': 'faktur', 'file': f})
        self.assertEqual(res.status_code, 400)
        self.assertIn('Kolom wajib', res.json()['message'])
