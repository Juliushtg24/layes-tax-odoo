# -*- coding: utf-8 -*-
# Asisten AI: aturan pemeriksaan dihitung di Python, jadi diuji tanpa memanggil API (panggilan Claude di-mock).
import base64
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from odoo import Command
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import mute_logger
from werkzeug.exceptions import ServiceUnavailable

from ..controllers import api_ai
from ..controllers.api_ai import EXTRACT_SCHEMA, check_draft, reminder_facts, review_extraction

API = '/layes/api/v1/clients/%s'
META = {'provider': 'openai', 'model': 'test-model', 'input_tokens': 1200, 'output_tokens': 80}
PDF = base64.b64encode(b'%PDF-1.4 uji').decode()


def _extracted(**over):
    data = {'document_kind': 'bpe', 'tax_type': 'pph21', 'period': '2026-10', 'report_date': '2026-11-18',
            'bpe_number': 'BPE-00123/2026', 'ntpn': None, 'payment_date': None, 'npwp': '012345678901000',
            'taxpayer_name': 'PT Uji', 'amendment': None, 'amount': 1500000, 'notes': ''}
    data.update(over)
    return data


@tagged('post_install', '-at_install')
class TestAiRules(TransactionCase):

    def test_review_extraction_matching_document(self):
        fields, warnings, doc = review_extraction(
            _extracted(), date(2026, 10, 1), 'pph21', '01.234.567.8-901.000', date(2026, 12, 2))
        self.assertEqual(fields, {'report_date': '2026-11-18', 'bpe_number': 'BPE-00123/2026'})
        self.assertEqual(warnings, [])  # NPWP 15 digit klien = 16 digit berawalan 0 di dokumen
        self.assertEqual(doc['tax_label'], 'PPh 21')

    def test_review_extraction_flags_mismatches(self):
        fields, warnings, _doc = review_extraction(
            _extracted(tax_type='ppn', period='2026-09', npwp='0999888777666555', report_date='2026-12-30',
                       ntpn='abc 123', amendment=1, notes='Cap tanggal kabur.'),
            date(2026, 10, 1), 'pph21', '012345678901000', date(2026, 12, 2))
        text = ' | '.join(warnings)
        for expected in ('untuk PPN, bukan PPh 21', 'September 2026, bukan Oktober 2026', 'bukan NPWP klien',
                         'setelah hari ini', '16 huruf/angka', 'Cap tanggal kabur.'):
            self.assertIn(expected, text)
        self.assertNotIn('report_date', fields)  # tanggal di masa depan tidak diisi
        self.assertEqual(fields['ntpn'], 'ABC123')
        self.assertEqual(fields['note'], 'SPT pembetulan ke-1')

    def test_review_extraction_report_date_checked_against_document_period(self):
        # Dokumen masa Oktober dilapor 28 Nov: wajar untuk Oktober, jadi hanya peringatan beda masa.
        _f, warnings, _d = review_extraction(_extracted(period='2026-10', report_date='2026-11-28'),
                                             date(2026, 11, 1), 'pph21', False, date(2026, 12, 2))
        self.assertEqual(warnings, ['Masa pajak di dokumen Oktober 2026, bukan November 2026.'])

    def test_review_extraction_payment_proof_does_not_fill_report_date(self):
        fields, _w, _d = review_extraction(
            _extracted(document_kind='bpn', report_date='2026-11-14', payment_date='2026-11-14',
                       ntpn='0A1B2C3D4E5F6G7H', bpe_number=None),
            date(2026, 10, 1), 'pph21', False, date(2026, 12, 2))
        self.assertEqual(fields, {'payment_date': '2026-11-14', 'ntpn': '0A1B2C3D4E5F6G7H'})

    def test_reminder_facts_and_draft_check(self):
        obligations = [
            {'code': 'ppn', 'label': 'PPN', 'status': 'terlambat', 'outstanding': 12500000.0, 'arrears': 2500000.0,
             'days_left': -2, 'pay_deadline': date(2026, 11, 30), 'report_status': 'terlambat',
             'report_days_left': -2, 'report_deadline': date(2026, 11, 30)},
            {'code': 'pph21', 'label': 'PPh 21', 'status': 'lunas', 'outstanding': 0.0, 'arrears': 0.0,
             'days_left': -17, 'pay_deadline': date(2026, 11, 16), 'report_status': 'dilapor',
             'report_days_left': -12, 'report_deadline': date(2026, 11, 20)},
        ]
        facts = reminder_facts(obligations, date(2026, 10, 1), date(2026, 12, 2))
        self.assertEqual([(f['kind'], f['code']) for f in facts], [('setor', 'ppn'), ('lapor', 'ppn')])
        self.assertIn('Rp 12.500.000, sudah lewat tenggat 30 November 2026', facts[0]['text'])
        self.assertIn('tunggakan masa sebelumnya Rp 2.500.000)', facts[0]['text'])
        # Masa ini belum jatuh tempo tetapi tunggakannya sudah: dikatakan eksplisit ke klien.
        current = reminder_facts([{**obligations[0], 'days_left': 29}], date(2026, 10, 1), date(2026, 12, 2))
        self.assertIn('Rp 2.500.000 yang sudah lewat tenggat)', current[0]['text'])
        # Seluruh sisa adalah tunggakan: tenggat masa ini tidak disebut.
        only_arrears = reminder_facts([{**obligations[0], 'days_left': 29, 'outstanding': 155240.0, 'arrears': 155240.0}],
                                      date(2026, 10, 1), date(2026, 12, 2))[0]['text']
        self.assertEqual(only_arrears, 'Setor PPN: tunggakan masa sebelumnya Rp 155.240 yang sudah lewat tenggat '
                                       '(masa Oktober 2026 tidak menambah PPN terutang)')
        ok = 'Mohon setor PPN Rp 12.500.000 termasuk tunggakan Rp 2.500.000 (tenggat 30 Nov 2026) dan lapor SPT-nya.'
        self.assertEqual(check_draft(ok, facts), [])
        bad = 'Total Rp 15.000.000, paling lambat 5 Des 2026.'
        warnings = check_draft(bad, facts)
        self.assertEqual(len(warnings), 4)  # 2 dikarang + 2 fakta tidak disebut
        # Tunggakan dihilangkan dari draf (terjadi dengan gpt-5.4-mini): diperingatkan.
        dropped = check_draft('Mohon setor PPN Rp 12.500.000, tenggat 30 November 2026.', facts)
        self.assertEqual(dropped, [f'Draf tidak menyebut Rp 2.500.000 dari data: "{facts[0]["text"]}".'])
        # Prompt: fakta dikelompokkan per jenis pajak, masa disebut sekali di konteks.
        prompt = api_ai.reminder_prompt('whatsapp', 'PT Uji', 'Staf', date(2026, 12, 2), date(2026, 10, 1),
                                        facts + [{'kind': 'lapor', 'code': 'pph21', 'status': 'belum', 'text': 'Lapor X'}],
                                        '')
        self.assertIn('Masa pajak: Oktober 2026', prompt)
        self.assertIn(f'PPN:\n- {facts[0]["text"]}\n- {facts[1]["text"]}\nPPh 21:\n- Lapor X', prompt)
        # Masa yang belum berakhir: belum ada pengingat lapor.
        self.assertEqual([f['kind'] for f in reminder_facts(obligations, date(2026, 12, 1), date(2026, 12, 2))],
                         ['setor'])


    def _attachment(self):
        return {'name': 'b.pdf', 'mimetype': 'application/pdf', 'raw': b'%PDF-1.4 uji'}

    def test_openai_request_shape(self):
        sent = {}

        class FakeOpenAI:
            def __init__(self, **kw):
                self.responses = SimpleNamespace(create=self.create)

            def create(self, **kw):
                sent.update(kw)
                return SimpleNamespace(status='completed', output=[], output_text=json.dumps({'ok': 1}), model='gpt-x')

        import openai

        with patch.object(api_ai, 'ai_provider', return_value='openai'), patch.object(openai, 'OpenAI', FakeOpenAI), \
                patch.dict('os.environ', {'OPENAI_MODEL': ''}):
            data, model = api_ai._llm('sistem', 'baca', EXTRACT_SCHEMA, 'bukti_lapor', attachment=self._attachment())
        self.assertEqual(data, {'ok': 1})
        self.assertEqual((model['provider'], model['model']), ('openai', 'gpt-x'))
        self.assertEqual(sent['model'], api_ai.OPENAI_DEFAULT_MODEL)
        self.assertFalse(sent['store'])
        self.assertEqual(sent['text']['format']['type'], 'json_schema')
        self.assertTrue(sent['text']['format']['strict'])
        file_part, text_part = sent['input'][0]['content']
        self.assertEqual(file_part['type'], 'input_file')
        self.assertEqual(file_part['file_data'], 'data:application/pdf;base64,' + base64.b64encode(b'%PDF-1.4 uji').decode())
        self.assertEqual(text_part, {'type': 'input_text', 'text': 'baca'})

    def test_anthropic_request_shape(self):
        sent = {}

        class FakeAnthropic:
            def __init__(self, **kw):
                self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

            def create(self, **kw):
                sent.update(kw)
                block = SimpleNamespace(type='text', text=json.dumps({'ok': 1}))
                return SimpleNamespace(stop_reason='end_turn', content=[block], model='claude-x')

        import anthropic

        with patch.object(api_ai, 'ai_provider', return_value='anthropic'), \
                patch.object(anthropic, 'Anthropic', FakeAnthropic):
            data, model = api_ai._llm('sistem', 'baca', EXTRACT_SCHEMA, 'bukti_lapor', attachment=self._attachment())
        self.assertEqual(data, {'ok': 1})
        self.assertEqual((model['provider'], model['model']), ('anthropic', 'claude-x'))
        doc, text = sent['messages'][0]['content']
        self.assertEqual(doc['type'], 'document')
        self.assertEqual(sent['output_config']['format']['schema'], EXTRACT_SCHEMA)


@tagged('post_install', '-at_install')
class TestAiApi(HttpCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.ref('base.user_admin').company_id
        self.url = API % self.company.id
        self.authenticate('admin', 'admin')

    def send(self, path, body):
        return self.url_open(self.url + path, json=body, method='POST')

    def test_ai_disabled_without_key(self):
        with patch.object(api_ai, 'ai_provider', return_value=None):
            me = self.url_open('/layes/api/v1/me').json()
            self.assertFalse(me['ai'])
            self.assertIsNone(me['ai_provider'])
            res = self.send('/ai/filing-extract', {'period': '2026-10', 'obligation': 'pph21',
                                                   'attachment': {'name': 'b.pdf', 'mimetype': 'application/pdf',
                                                                  'data': PDF}})
            self.assertEqual(res.status_code, 503)

    def test_filing_extract_sends_document_and_reviews_answer(self):
        calls = []

        def fake(system, prompt, schema, schema_name, max_tokens=4096, attachment=None):
            calls.append(attachment)
            return _extracted(npwp=None, period='2026-09'), META

        with patch.object(api_ai, 'ai_provider', return_value='openai'), patch.object(api_ai, '_llm', fake):
            res = self.send('/ai/filing-extract', {'period': '2026-10', 'obligation': 'pph21',
                                                   'attachment': {'name': 'b.pdf', 'mimetype': 'application/pdf',
                                                                  'data': PDF}})
            self.assertEqual(res.status_code, 200, res.text)
            body = res.json()
            self.assertEqual(body['fields']['bpe_number'], 'BPE-00123/2026')
            self.assertIn('September 2026, bukan Oktober 2026', ' '.join(body['warnings']))
            self.assertEqual(body['model'], 'test-model')
            self.assertEqual(calls[0]['raw'], base64.b64decode(PDF))
            self.assertEqual(calls[0]['mimetype'], 'application/pdf')
            # Lampiran ditolak sebelum memanggil AI.
            bad = self.send('/ai/filing-extract', {'period': '2026-10', 'obligation': 'pph21',
                                                   'attachment': {'name': 'x.exe', 'mimetype': 'application/x-msdownload',
                                                                  'data': 'AAAA'}})
            self.assertEqual(bad.status_code, 400)
            self.assertEqual(len(calls), 1)

    def test_reminder_draft_uses_only_ledger_facts(self):
        prompts = []

        def fake(system, prompt, schema, schema_name, max_tokens=4096, attachment=None):
            prompts.append(prompt)
            return {'subject': 'Pengingat', 'body': 'Bapak/Ibu, mohon setor sebesar Rp 99.999.999.'}, META

        facts = [{'kind': 'setor', 'code': 'ppn', 'status': 'segera', 'text': 'Setor PPN masa Oktober 2026: Rp 1.000'}]
        with patch.object(api_ai, 'ai_provider', return_value='openai'), patch.object(api_ai, '_llm', fake), \
                patch.object(api_ai, 'reminder_facts', return_value=facts):
            res = self.send('/ai/reminder-draft', {'period': '2026-10', 'channel': 'whatsapp',
                                                   'instructions': 'minta faktur masukan'})
            self.assertEqual(res.status_code, 200, res.text)
            body = res.json()
            self.assertIsNone(body['subject'])  # WhatsApp tanpa subjek
            self.assertIn('Rp 99.999.999', body['warnings'][0])
            self.assertIn('- Setor PPN masa Oktober 2026: Rp 1.000', prompts[0])
            self.assertIn('minta faktur masukan', prompts[0])
            self.assertNotIn(self.company.vat or '\0', prompts[0])  # NPWP tidak dikirim
        with patch.object(api_ai, 'ai_provider', return_value='openai'), \
                patch.object(api_ai, 'reminder_facts', return_value=[]):
            self.assertEqual(self.send('/ai/reminder-draft', {'period': '2026-10', 'channel': 'email'}).status_code,
                             422)

    def test_move_extract_matches_partner_tax_and_totals(self):
        vendor = self.env['res.partner'].create({'name': 'Pemasok Baca AI', 'company_id': self.company.id,
                                                 'vat': '0915432876012000', 'country_id': self.env.ref('base.id').id})
        ppn = self.env['account.tax'].search([('company_id', '=', self.company.id), ('l10n_id_tax_type', '=', 'ppn_in'),
                                              ('type_tax_use', '=', 'purchase')], limit=1)
        vat = 2_000_000 * ppn.amount / 100
        doc = {'issuer_name': 'PT Pemasok', 'issuer_npwp': '0915.4328.7601.2000', 'recipient_name': self.company.name,
               'recipient_npwp': self.company.vat, 'document_number': 'INV/77', 'tax_invoice_number': '04002600000012345',
               'date': '2026-11-03', 'due_date': '2099-01-31', 'notes': '',
               'lines': [{'description': 'Sewa genset', 'quantity': 2, 'unit_price': 1_000_000, 'discount_amount': None}],
               'subtotal': 2_000_000, 'vat_amount': vat, 'total': 2_000_000 + vat}
        body = {'move_type': 'in_invoice', 'attachment': {'name': 't.pdf', 'mimetype': 'application/pdf', 'data': PDF}}
        with patch.object(api_ai, 'ai_provider', return_value='openai'),                 patch.object(api_ai, '_llm', lambda *a, **k: (doc, META)):
            res = self.send('/ai/move-extract', body)
            self.assertEqual(res.status_code, 200, res.text)
            out = res.json()
            self.assertEqual(out['warnings'], [])
            f = out['fields']
            self.assertEqual((f['partner']['id'], f['invoice_date']), (vendor.id, '2026-11-03'))
            self.assertEqual(len(f['ref']), 17)  # nomor faktur pajak pemasok, bukan nomor invoice
            self.assertEqual(f['lines'][0]['tax_ids'], ppn.ids)  # dipilih server dari nilai PPN dokumen

            other = dict(doc, issuer_npwp=None, issuer_name='Toko Tak Dikenal', recipient_npwp='0011223344556677',
                         total=1)
            with patch.object(api_ai, '_llm', lambda *a, **k: (other, META)):
                warn = ' '.join(self.send('/ai/move-extract', body).json()['warnings'])
            self.assertIn('bukan NPWP klien', warn)
            self.assertIn('belum ada', warn)
            self.assertIn('Total menurut Odoo', warn)
            self.assertEqual(self.send('/ai/move-extract', dict(body, move_type='entry')).status_code, 400)


@tagged('post_install', '-at_install')
class TestAiLog(HttpCase):
    """Log pemakaian, batas harian per staf, riwayat dan pengaturan batas."""

    def setUp(self):
        super().setUp()
        self.company = self.env.ref('base.user_admin').company_id
        self.url = API % self.company.id
        self.Log = self.env['l10n_id_layes.ai.log'].sudo()
        self.staff = self.env['res.users'].create({
            'name': 'Staf AI', 'login': 'staf_ai', 'password': 'staf_ai_pw1', 'tz': 'Asia/Jakarta',
            'company_id': self.company.id, 'company_ids': [Command.set(self.company.ids)],
            'group_ids': [Command.link(self.env.ref('account.group_account_user').id)]})
        self.env['ir.config_parameter'].sudo().set_int('l10n_id_layes_consultant.ai_daily_limit', 2)
        self.extract = {'period': '2026-10', 'obligation': 'pph21',
                        'attachment': {'name': 'b.pdf', 'mimetype': 'application/pdf', 'data': PDF}}

    def post(self, path, body):
        return self.url_open(self.url + path, json=body, method='POST')

    def get(self, path):
        return self.url_open('/layes/api/v1' + path)

    def capture(self):
        """Di mode test semua cursor berbagi satu transaksi, jadi log request yang gagal ikut di-rollback bersama
        request-nya (di produksi cursor-nya terpisah dan tetap tersimpan). Untuk request gagal, periksa nilai yang
        dikirim ke _write_log."""
        written = []
        original = api_ai._write_log

        def spy(env, vals):
            written.append(vals)
            return original(env, vals)
        return written, patch.object(api_ai, '_write_log', spy)

    def test_daily_limit_and_logs(self):
        self.authenticate('staf_ai', 'staf_ai_pw1')
        ok = lambda *a, **k: (_extracted(), META)
        written, spy = self.capture()
        with patch.object(api_ai, 'ai_provider', return_value='openai'), patch.object(api_ai, '_llm', ok), spy:
            first = self.post('/ai/filing-extract', self.extract)
            self.assertEqual(first.json()['usage'], {'used': 1, 'limit': 2})
            self.assertEqual(self.post('/ai/filing-extract', self.extract).status_code, 200)
            limited = self.post('/ai/filing-extract', self.extract)
            self.assertEqual(limited.status_code, 429)
            self.assertIn('Batas harian asisten AI (2 permintaan', limited.json()['message'])
        self.assertEqual([v['status'] for v in written], ['ok', 'ok', 'limited'])
        logs = self.Log.search([('user_id', '=', self.staff.id)])
        self.assertEqual(logs.mapped('status'), ['ok', 'ok'])
        done = logs[:1]
        self.assertEqual((done.model, done.input_tokens, done.feature), ('test-model', 1200, 'filing_extract'))
        self.assertEqual(done.summary, 'SPT Masa PPh 21 Oktober 2026, b.pdf')
        self.assertEqual(done.result['fields']['bpe_number'], 'BPE-00123/2026')

    def test_failed_call_is_logged_and_not_counted(self):
        self.authenticate('staf_ai', 'staf_ai_pw1')

        def down(*a, **k):
            raise ServiceUnavailable('Layanan AI sedang bermasalah. Coba lagi nanti.')

        written, spy = self.capture()
        with patch.object(api_ai, 'ai_provider', return_value='openai'), patch.object(api_ai, '_llm', down), spy, \
                mute_logger('odoo.http'):
            for _i in range(3):
                self.assertEqual(self.post('/ai/filing-extract', self.extract).status_code, 503)
        self.assertEqual([v['status'] for v in written], ['error'] * 3)  # tidak pernah kena batas 2: gagal tidak dihitung
        self.assertEqual(written[0]['error'], 'Layanan AI sedang bermasalah. Coba lagi nanti.')

    def test_history_visibility_and_settings(self):
        admin = self.env.ref('base.user_admin')
        mine = self.Log.create({'user_id': self.staff.id, 'company_id': self.company.id, 'feature': 'reminder_draft',
                                'status': 'ok', 'summary': 'WhatsApp, masa Oktober 2026', 'result': {'body': 'Halo'}})
        other = self.Log.create({'user_id': admin.id, 'company_id': self.company.id, 'feature': 'filing_extract',
                                 'status': 'ok', 'summary': 'punya admin'})
        self.authenticate('staf_ai', 'staf_ai_pw1')
        history = self.get('/ai/history').json()
        self.assertEqual([l['id'] for l in history['logs']], [mine.id])
        self.assertFalse(history['can_manage'])
        self.assertEqual(self.get(f'/ai/history/{mine.id}').json()['result'], {'body': 'Halo'})
        self.assertEqual(self.get(f'/ai/history/{other.id}').status_code, 404)
        self.assertEqual(self.get('/ai/history?scope=all').status_code, 403)
        self.assertEqual(self.url_open('/layes/api/v1/ai/settings', json={'daily_limit': 99}, method='PATCH').status_code,
                         403)
        self.authenticate('admin', 'admin')
        everyone = self.get('/ai/history?scope=all&feature=reminder_draft').json()
        ids = [l['id'] for l in everyone['logs']]  # DB bisa sudah berisi log nyata: cek milik tes ini saja
        self.assertEqual(ids[0], mine.id)  # terbaru dulu
        self.assertNotIn(other.id, ids)  # filter feature
        self.assertTrue(everyone['can_manage'])
        self.assertEqual(self.get(f'/ai/history/{mine.id}').json()['user']['name'], 'Staf AI')
        res = self.url_open('/layes/api/v1/ai/settings', json={'daily_limit': 50}, method='PATCH')
        self.assertEqual(res.json(), {'daily_limit': 50})
        self.assertEqual(self.get('/ai/history').json()['usage']['limit'], 50)
        self.assertEqual(self.url_open('/layes/api/v1/ai/settings', json={'daily_limit': -1}, method='PATCH').status_code,
                         400)
