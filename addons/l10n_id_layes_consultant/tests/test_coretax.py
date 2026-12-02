# -*- coding: utf-8 -*-
# Unit test Coretax (docs/prd-coretax.md): e-Faktur, XML e-Bupot BPPU & BPMP, rekonsiliasi PPN.
import base64
from datetime import date

from lxml import etree

from odoo import Command
from odoo.tests import HttpCase, TransactionCase, tagged

from ..controllers.api_coretax import (
    _bpmp, _bpmp_xml, _bpu_rows, _bpu_xml, _num, _npwp16, _parse_num, _ppn_recon, _retur_rows, _retur_xml, _withholder)

API = '/layes/api/v1/clients/%s'
BPU_ORDER = ['TaxPeriodMonth', 'TaxPeriodYear', 'CounterpartTin', 'IDPlaceOfBusinessActivityOfIncomeRecipient',
             'TaxCertificate', 'TaxObjectCode', 'TaxBase', 'Rate', 'Document', 'DocumentNumber', 'DocumentDate',
             'IDPlaceOfBusinessActivity', 'GovTreasurerOpt', 'SP2DNumber', 'WithholdingDate']
RETUR_DOC_ORDER = ['InvoiceNumber', 'SellerTIN', 'ReturnDate', 'ReturnTaxBase', 'ReturnOtherTaxBase', 'ReturnVAT',
                   'ReturnSTLG']
RETUR_ROW_ORDER = ['Type', 'Name', 'Code', 'Quantity', 'Unit', 'UnitPrice', 'STLGRate', 'ReturnQuantity', 'ReturnDiscount',
                   'ReturnTaxBase', 'ReturnOtherTaxBase', 'ReturnOtherTaxBaseCheck', 'ReturnVAT', 'ReturnSTLG']
BPMP_ORDER = ['TaxPeriodMonth', 'TaxPeriodYear', 'CounterpartOpt', 'CounterpartPassport', 'CounterpartTin',
              'StatusTaxExemption', 'Position', 'TaxCertificate', 'TaxObjectCode', 'Gross', 'Rate',
              'IDPlaceOfBusinessActivity', 'WithholdingDate']


def _children(xml, item):
    root = etree.fromstring(xml)
    record = root.find(f'.//{item}')
    return root, record, {child.tag: child for child in record}, [child.tag for child in record]


class CoretaxData:
    """Data uji di company admin (WM Company, PKP, NPWP 16 digit), masa 2020 agar tidak bentrok data demo."""

    @classmethod
    def _setup_data(cls, env):
        cls.company = env.ref('base.user_admin').company_id
        Tax = env['account.tax']
        cls.ppn_out = Tax.search([('company_id', '=', cls.company.id), ('l10n_id_tax_type', '=', 'ppn_out'),
                                  ('type_tax_use', '=', 'sale')], limit=1)
        cls.ppn_in = Tax.search([('company_id', '=', cls.company.id), ('l10n_id_tax_type', '=', 'ppn_in')], limit=1)
        cls.pph23 = Tax.search([('company_id', '=', cls.company.id), ('l10n_id_tax_type', '=', 'pph23'),
                                ('type_tax_use', '=', 'purchase')], limit=1)
        indonesia = env.ref('base.id')
        cls.customer = env['res.partner'].create({'name': 'Pembeli Uji Coretax', 'vat': '0915432876012000',
                                                  'country_id': indonesia.id, 'l10n_id_kode_transaksi': '04'})
        cls.vendor = env['res.partner'].create({'name': 'Pemasok Uji Coretax', 'vat': '073625188431000',
                                                'country_id': indonesia.id})

    @classmethod
    def _move(cls, env, move_type, partner, tax, when, price=1_000_000, ref=False, booked=None):
        move = env['account.move'].with_company(cls.company).create({
            'move_type': move_type, 'partner_id': partner.id, 'invoice_date': when, 'date': booked or when, 'ref': ref,
            'invoice_line_ids': [Command.create({'name': 'Jasa', 'quantity': 1, 'price_unit': price,
                                                 'tax_ids': [Command.set(tax.ids)]})]})
        move.action_post()
        return move


@tagged('post_install', '-at_install')
class TestCoretaxLogic(CoretaxData, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_data(cls.env)

    def test_formats(self):
        self.assertEqual(_npwp16('07.362.518.8-431.000'), '0073625188431000')
        self.assertEqual(_npwp16('0011223344556677'), '0011223344556677')
        self.assertIsNone(_npwp16('12345'))
        self.assertEqual([_num(1_000_000.0), _num(2.0), _num(0.25), _num(1234.5)], ['1000000', '2', '0.25', '1234.5'])
        self.assertEqual([_parse_num(v) for v in ('1.234.567,50', '1,234,567.50', 'Rp 1.000', '110000', 2.5, None)],
                         [1234567.5, 1234567.5, 1000.0, 110000.0, 2.5, 0.0])

    def test_bpu_rows_and_xml(self):
        bill = self._move(self.env, 'in_invoice', self.vendor, self.pph23, date(2020, 3, 10), ref='TAG-77')
        start, end = date(2020, 3, 1), date(2020, 3, 31)
        self.pph23.l10n_id_tax_object_code = False
        [row] = [r for r in _bpu_rows(self.env, self.company, start, end) if r['move']['id'] == bill.id]
        self.assertIn('Kode objek pajak', row['issues'][0])

        self.pph23.l10n_id_tax_object_code = '24-104-14'
        [row] = [r for r in _bpu_rows(self.env, self.company, start, end) if r['move']['id'] == bill.id]
        self.assertFalse(row['issues'])
        self.assertEqual((row['base'], row['rate'], row['amount']), (1_000_000, 2.0, 20_000))
        root, _record, el, order = _children(_bpu_xml(_withholder(self.company), start, [row]), 'Bpu')
        self.assertEqual(root.tag, 'BpuBulk')
        self.assertEqual(root.findtext('TIN'), _npwp16(self.company.vat))
        self.assertEqual(order, BPU_ORDER)
        self.assertEqual(el['CounterpartTin'].text, '0073625188431000')
        self.assertEqual(el['IDPlaceOfBusinessActivityOfIncomeRecipient'].text, '0073625188431000000000')
        self.assertEqual((el['TaxObjectCode'].text, el['TaxBase'].text, el['Rate'].text),
                         ('24-104-14', '1000000', '2'))
        self.assertEqual((el['DocumentNumber'].text, el['DocumentDate'].text, el['WithholdingDate'].text),
                         ('TAG-77', '2020-03-10', '2020-03-10'))
        self.assertEqual(el['SP2DNumber'].get('{http://www.w3.org/2001/XMLSchema-instance}nil'), 'true')

    def test_bpmp_rows_and_xml(self):
        employee = self.env['hr.employee'].create({
            'name': 'Karyawan Uji BPMP', 'company_id': self.company.id, 'wage': 10_000_000, 'l10n_id_ptkp': 'TK/0',
            'l10n_id_bpjs': False, 'identification_id': '3171 0123 4567 8901', 'job_title': 'Staf Akuntansi'})
        run = self.env['l10n_id_layes.payslip.run'].create({'company_id': self.company.id, 'date': date(2020, 5, 1)})
        run.action_generate()
        run.action_post()
        admin_env = self.env(user=self.env.ref('base.user_admin'))
        bpmp = _bpmp(admin_env, self.company, date(2020, 5, 1), date(2020, 5, 31))
        self.assertTrue(bpmp['access'])
        [row] = [r for r in bpmp['rows'] if r['employee']['id'] == employee.id]
        self.assertFalse(row['issues'])
        _root, _record, el, order = _children(_bpmp_xml(_withholder(self.company), date(2020, 5, 1), [row]),
                                              'MmPayroll')
        self.assertEqual(order, BPMP_ORDER)
        self.assertEqual((el['CounterpartTin'].text, el['StatusTaxExemption'].text, el['Position'].text),
                         ('3171012345678901', 'TK/0', 'Staf Akuntansi'))
        self.assertEqual((el['TaxObjectCode'].text, el['Gross'].text), ('21-100-01', _num(row['gross'])))
        self.assertEqual(el['Rate'].text, _num(row['rate']))
        self.assertEqual(el['CounterpartPassport'].get('{http://www.w3.org/2001/XMLSchema-instance}nil'), 'true')

    def test_retur_rows_and_xml(self):
        bill = self.env['account.move'].with_company(self.company).create({
            'move_type': 'in_invoice', 'partner_id': self.vendor.id, 'invoice_date': date(2020, 10, 2),
            'date': date(2020, 10, 2), 'ref': '04002500000000123',  # nomor faktur pajak 17 angka
            'invoice_line_ids': [Command.create({'name': 'Kertas A4', 'quantity': 10, 'price_unit': 120_000,
                                                 'tax_ids': [Command.set(self.ppn_in.ids)]})]})
        bill.action_post()
        refund = bill._reverse_moves([{'invoice_date': date(2020, 10, 20), 'date': date(2020, 10, 20)}])
        refund.invoice_line_ids.quantity = 4  # retur 4 dari 10
        refund.action_post()
        [row] = [r for r in _retur_rows(self.env, self.company, date(2020, 10, 1), date(2020, 10, 31))
                 if r['id'] == refund.id]
        self.assertFalse(row['issues'])
        self.assertEqual(row['number'], '04002500000000123')
        [line] = row['lines']
        self.assertEqual((line['quantity'], line['return_quantity'], line['tax_base']), (10, 4, 480_000))
        self.assertEqual((line['other_tax_base'], line['vat']), (440_000, 52_800))  # 11/12 DPP, 12% x DPP lain
        root = etree.fromstring(_retur_xml(_npwp16(self.company.vat), [row]))
        doc = root.find('.//TransactionDocumentData')
        self.assertEqual([c.tag for c in doc], RETUR_DOC_ORDER)
        self.assertEqual((doc.findtext('ReturnDate'), doc.findtext('SellerTIN'), doc.findtext('ReturnVAT')),
                         ('20-10-2020', '0073625188431000', '52800'))
        rows = root.find('.//TransactionDetailsData/Rows')
        self.assertEqual([c.tag for c in rows], RETUR_ROW_ORDER)
        self.assertEqual(rows.findtext('ReturnOtherTaxBaseCheck'), 'true')
        self.assertEqual(root.findtext('.//FooterRow/ReturnVATTotal'), '52800')

        bill.ref = 'tanpa nomor'
        [row] = [r for r in _retur_rows(self.env, self.company, date(2020, 10, 1), date(2020, 10, 31))
                 if r['id'] == refund.id]
        self.assertIn('harus 17 angka', row['issues'][0])

    def test_ppn_recon_findings(self):
        start, end = date(2020, 6, 1), date(2020, 6, 30)
        invoice = self._move(self.env, 'out_invoice', self.customer, self.ppn_out, date(2020, 6, 5))
        # faktur pemasok Januari baru dibukukan Juni: lewat 3 masa, tanpa nomor faktur (ref)
        old_bill = self._move(self.env, 'in_invoice', self.vendor, self.ppn_in, date(2020, 1, 15),
                              booked=date(2020, 6, 20))
        recon = _ppn_recon(self.env, self.company, start, end)
        kinds = {(f['kind'], f['move']['id']) for f in recon['findings']}
        self.assertIn(('no_efaktur', invoice.id), kinds)
        self.assertIn(('late_credit', old_bill.id), kinds)
        self.assertIn(('no_tax_invoice_number', old_bill.id), kinds)
        self.assertIn(('date_mismatch', old_bill.id), kinds)
        self.assertAlmostEqual(recon['net'], recon['keluaran']['ledger'] - recon['masukan']['ledger'])


@tagged('post_install', '-at_install')
class TestCoretaxApi(CoretaxData, HttpCase):

    def setUp(self):
        super().setUp()
        self._setup_data(self.env)
        self.url = API % self.company.id
        self.authenticate('admin', 'admin')

    def send(self, method, path, body):
        return self.url_open(self.url + path, json=body, method=method)

    def test_efaktur_generate_download_delete(self):
        ready = self._move(self.env, 'out_invoice', self.customer, self.ppn_out, date(2020, 4, 7))
        no_npwp = self._move(self.env, 'out_invoice', self.env['res.partner'].create({'name': 'Tanpa NPWP'}),
                             self.ppn_out, date(2020, 4, 8))
        listing = self.url_open(self.url + '/efaktur?period=2020-04').json()
        rows = {i['id']: i for i in listing['invoices']}
        self.assertFalse(rows[ready.id]['issues'])
        self.assertTrue(any('NPWP pembeli' in i for i in rows[no_npwp.id]['issues']))

        res = self.send('POST', '/efaktur', {'invoice_ids': [ready.id]})
        self.assertEqual(res.status_code, 200, res.text)
        doc = res.json()['document']
        self.assertEqual(doc['invoices'], [ready.name])
        xml = self.url_open(f"{self.url}/efaktur/documents/{doc['id']}/xml")
        self.assertEqual(xml.status_code, 200)
        self.assertIn(f'<RefDesc>{ready.name}</RefDesc>'.encode(), xml.content)
        self.assertEqual(self.send('POST', '/efaktur', {'invoice_ids': [ready.id]}).status_code, 422)  # sudah ada
        self.assertEqual(self.send('POST', '/efaktur', {'invoice_ids': [no_npwp.id]}).status_code, 422)  # validasi Odoo

        recon = self.url_open(self.url + '/ppn-recon?period=2020-04').json()
        self.assertIn(('not_uploaded', ready.id), {(f['kind'], f['move']['id']) for f in recon['findings']})
        self.assertEqual(self.send('POST', '/efaktur/numbers', {'items': [{'id': ready.id, 'nsfp': '123'}]}).status_code,
                         422)
        saved = self.send('POST', '/efaktur/numbers', {'items': [{'id': ready.id, 'nsfp': '040.026-00.00000001-1'}]})
        self.assertEqual(saved.json(), {'saved': 1})
        self.assertEqual(ready.l10n_id_layes_nsfp, '04002600000000011')
        recon = self.url_open(self.url + '/ppn-recon?period=2020-04').json()
        self.assertNotIn(ready.id, [f['move']['id'] for f in recon['findings'] if f['kind'] == 'not_uploaded'])

        self.assertEqual(self.send('DELETE', f"/efaktur/documents/{doc['id']}", {}).status_code, 200)
        self.assertFalse(ready.l10n_id_coretax_document)

    def test_bupot_export_requires_complete_data(self):
        self._move(self.env, 'in_invoice', self.vendor, self.pph23, date(2020, 7, 3), ref='TAG-1')
        self.pph23.l10n_id_tax_object_code = False
        export = f'{self.url}/bupot/export?period=2020-07&kind=bpu'
        self.assertEqual(self.url_open(export).status_code, 422)
        self.assertEqual(self.send('PATCH', f'/taxes/{self.pph23.id}', {'tax_object_code': '24104'}).status_code, 422)
        self.assertEqual(self.send('PATCH', f'/taxes/{self.pph23.id}', {'tax_object_code': '24-104-14'}).json()['code'],
                         '24-104-14')
        res = self.url_open(export)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(etree.fromstring(res.content).tag, 'BpuBulk')
        [row] = [r for r in self.url_open(self.url + '/bupot?period=2020-07').json()['bpu']['rows']
                 if r['document_number'] == 'TAG-1']
        self.assertEqual(self.send('POST', '/bupot/numbers', {'items': [{'id': row['id'], 'number': ' 2000001234 '}]}
                                   ).json(), {'saved': 1})
        self.assertEqual(self.env['account.move.line'].browse(row['id']).l10n_id_layes_bupot_number, '2000001234')

    def test_coretax_upload_matching(self):
        invoice = self._move(self.env, 'out_invoice', self.customer, self.ppn_out, date(2020, 8, 4))
        other = self._move(self.env, 'out_invoice', self.customer, self.ppn_out, date(2020, 8, 9), price=500_000)
        ppn = abs(sum(invoice.line_ids.filtered('tax_line_id').mapped('balance')))
        csv_text = ('Nomor Faktur Pajak;Tanggal Faktur Pajak;NPWP Pembeli;Referensi;Harga Jual/DPP;PPN;PPnBM;Status\n'
                    f'04002000000001;04/08/2020;0915432876012000;{invoice.name};1.000.000;{ppn:.0f};0;Approved\n'
                    f'04002000000002;09/08/2020;0915432876012000;{other.name};500.000;1;0;Approved\n'
                    '04002000000003;10/08/2020;0099999999999999;XYZ;10;1;0;Approved\n'
                    '04002000000004;11/08/2020;0099999999999999;XYZ2;10;1;0;Batal\n')
        res = self.send('POST', '/ppn-recon/coretax', {
            'period': '2020-08', 'side': 'keluaran',
            'file': {'name': 'keluaran.csv', 'data': base64.b64encode(csv_text.encode()).decode()}})
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertIn(invoice.id, [p['odoo']['id'] for p in data['matched']])
        self.assertIn(other.id, [p['odoo']['id'] for p in data['mismatched']])
        self.assertEqual([r['reference'] for r in data['only_coretax']], ['XYZ'])
        self.assertEqual(data['cancelled'], 1)
        bad = self.send('POST', '/ppn-recon/coretax', {
            'period': '2020-08', 'side': 'keluaran',
            'file': {'name': 'x.csv', 'data': base64.b64encode(b'a;b\n1;2\n').decode()}})
        self.assertEqual(bad.status_code, 422)
