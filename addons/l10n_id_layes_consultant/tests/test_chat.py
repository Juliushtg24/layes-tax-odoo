# -*- coding: utf-8 -*-
# Kazu AI: model OpenAI di-mock di _respond; tool dijalankan sungguhan terhadap data Odoo.
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import mute_logger

from ..controllers import api_ai, api_chat
from ..controllers.api_chat import RULE_TOPICS, _rules, unknown_numbers

API = '/layes/api/v1'


def _call(name, args, call_id):
    raw = json.dumps(args)
    return SimpleNamespace(type='function_call', name=name, arguments=raw, call_id=call_id,
                           model_dump=lambda **kw: {'type': 'function_call', 'name': name, 'arguments': raw, 'call_id': call_id})


def _resp(output=(), text=''):
    return SimpleNamespace(output=list(output), output_text=text, model='gpt-uji', status='completed',
                           usage=SimpleNamespace(input_tokens=100, output_tokens=20))


class FakeModel:
    """Jawaban berurutan untuk _respond; menyimpan setiap panggilan."""

    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, model, instructions, items, tools, final):
        self.calls.append({'model': model, 'instructions': instructions, 'items': list(items), 'tools': tools, 'final': final})
        return self.responses.pop(0)


@tagged('post_install', '-at_install')
class TestChatRules(TransactionCase):

    def test_unknown_numbers(self):
        known = {68456000, 41501000, 6914477364}
        self.assertEqual(unknown_numbers('Kas Rp 68.456.000, piutang 41,5 jt, aset Rp 6.914.477.364,41', known), [])
        self.assertEqual(unknown_numbers('masa November 2026, 23 hari, 3 dokumen, /klien/2/umur?masa=2026-11', set()), [])
        self.assertEqual(unknown_numbers('Total Rp 99.000.000 dan 12 jt', known), ['Rp 99.000.000', '12 jt'])
        # Angka yang tertulis di teks hasil tool (mis. get_rules) juga dianggap dari data.
        from_text = api_chat._numbers({'aturan': 'omzet sampai Rp 50 miliar, sebanding Rp 4,8 miliar'}, set())
        self.assertEqual(unknown_numbers('Rp 50 miliar dan Rp 4,8 miliar', from_text), [])

    def test_rules_file(self):
        self.assertEqual(RULE_TOPICS, ['tenggat', 'status-setor', 'ppn', 'pph21', 'pph-badan', 'spt-tahunan', 'coretax'])
        self.assertIn('setor tanggal 15, lapor SPT Masa tanggal 20', _rules()['tenggat'])
        self.assertIn('22%', _rules()['pph-badan'])

    def test_upcoming_deadlines_separates_arrears(self):
        from contextlib import nullcontext
        from datetime import date

        def ob(code, status, pay, report, arrears=0.0, report_status='belum', pay_only=False):
            return {'code': code, 'label': code.upper(), 'status': status, 'pay_deadline': pay, 'report_deadline': report,
                    'report_status': report_status, 'outstanding': 500.0, 'arrears': arrears, 'pay_only': pay_only}

        data = {'period': '2026-11', 'today': date(2026, 12, 8), 'clients': [{'id': 7, 'name': 'PT Uji', 'obligations': [
            ob('pph21', 'segera', date(2026, 12, 15), date(2026, 12, 21)),
            ob('ppn', 'terlambat', date(2026, 12, 31), date(2026, 12, 31), arrears=300.0),
            ob('pph23', 'lunas', date(2026, 11, 15), date(2026, 11, 20), report_status='terlambat'),
            ob('pph25', 'lunas', date(2026, 12, 15), date(2026, 12, 15), pay_only=True),
        ]}]}
        fake = SimpleNamespace(clients=lambda: data)
        with patch.object(api_chat, '_params', lambda values: nullcontext()),                 patch.object(api_chat, 'ConsultantApi', lambda: fake):
            out = api_chat.upcoming_deadlines(7)
        self.assertEqual([(r['pajak'], r['langkah']) for r in out['tenggat_mendatang']], [('PPH21', 'setor')])
        self.assertEqual([(r['pajak'], r['langkah'], r['alasan']) for r in out['sudah_lewat_tenggat']],
                         [('PPH23', 'lapor', 'lewat tenggat'), ('PPN', 'setor', 'ada tunggakan masa sebelumnya')])
        self.assertEqual(out['sudah_lewat_tenggat'][1]['tunggakan_masa_lalu'], 300.0)

    def test_retention(self):
        Chat = self.env['l10n_id_layes.ai.chat'].sudo()
        old = Chat.create({'user_id': self.env.uid, 'last_message_at': fields.Datetime.now() - timedelta(days=200)})
        fresh = Chat.create({'user_id': self.env.uid, 'active': False})
        Chat._gc_old_chats()
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())  # diarsipkan tapi masih dalam masa retensi


@tagged('post_install', '-at_install')
class TestChatApi(HttpCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.ref('base.user_admin').company_id
        self.other = self.env['res.company'].create({'name': 'Klien Lain Kazu'})
        group = self.env.ref('account.group_account_user')
        self.staff = self.env['res.users'].create({
            'name': 'Staf Kazu', 'login': 'staf_kazu', 'password': 'staf_kazu_pw1', 'tz': 'Asia/Jakarta',
            'company_id': self.company.id, 'company_ids': [Command.set(self.company.ids)], 'group_ids': [Command.link(group.id)]})
        self.staff2 = self.env['res.users'].create({
            'name': 'Staf Lain', 'login': 'staf_lain', 'password': 'staf_lain_pw1',
            'company_id': self.company.id, 'company_ids': [Command.set(self.company.ids)], 'group_ids': [Command.link(group.id)]})
        self.ctx = {'client_id': self.company.id, 'period': '2026-10', 'route': f'/klien/{self.company.id}'}
        self.available = patch.object(api_chat, 'chat_available', return_value=True)
        self.available.start()
        self.addCleanup(self.available.stop)

    def req(self, method, path, body=None):
        return self.url_open(API + path, json=body if body is not None else {}, method=method) if method != 'GET' \
            else self.url_open(API + path)

    def new_chat(self):
        res = self.req('POST', '/ai/chats', {'context': self.ctx})
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()['id']

    def ask(self, chat_id, fake, text='Berapa piutang klien ini?', ctx=None):
        with patch.object(api_chat, '_respond', fake):
            return self.req('POST', f'/ai/chats/{chat_id}/messages', {'text': text, 'context': ctx or self.ctx})

    def test_turn_runs_every_tool_and_saves(self):
        self.authenticate('staf_kazu', 'staf_kazu_pw1')
        cid = self.company.id
        tools = [('list_clients_status', {'period': None}), ('upcoming_deadlines', {'days': 7}),
                 ('client_overview', {'client_id': cid, 'period': None}),
                 ('report', {'client_id': cid, 'report_type': 'laba_rugi', 'month': '2026-10', 'date_to': None}),
                 ('aging', {'client_id': cid, 'kind': 'receivable', 'date': None}),
                 ('find_documents', {'client_id': cid, 'list': 'semua', 'state': 'all', 'query': None, 'date_from': None,
                                     'date_to': None, 'limit': 5}),
                 ('get_rules', {'topic': 'tenggat'}),
                 ('link_to', {'target': 'umur-piutang', 'client_id': cid, 'period': '2026-10', 'report_type': None,
                              'move_id': None})]
        fake = FakeModel(_resp([_call(n, a, f'c{i}') for i, (n, a) in enumerate(tools)]),
                         _resp(text='Piutang tercatat. Ada juga Rp 99.999.999 yang tidak ada di data.'))
        chat_id = self.new_chat()
        res = self.ask(chat_id, fake)
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        msg = body['message']
        self.assertEqual([c['name'] for c in msg['tool_calls'] if not c['ok']], [])
        self.assertEqual(msg['blocks']['links'], [{'url': f'/klien/{cid}/umur?masa=2026-10',
                                                   'label': f'Umur piutang {self.company.name}'}])
        self.assertIn('get_rules', msg['blocks']['sources'])
        # Kartu tabel dari hasil tool report/aging: angka server, tautan dari peta rute.
        report_card, aging_card = msg['blocks']['reports']
        self.assertEqual((report_card['kind'], aging_card['kind']), ('report', 'aging'))
        self.assertEqual(report_card['link']['url'], f'/klien/{cid}/laporan?masa=2026-10&jenis=laba_rugi')
        self.assertEqual(aging_card['link']['url'], f'/klien/{cid}/umur?masa=2026-10')
        self.assertEqual(aging_card['rows'][-1]['style'], 'total')
        self.assertEqual([c['label'] for c in aging_card['columns']], ['Mitra', 'Lewat jatuh tempo', 'Total'])
        self.assertEqual(msg['warnings'], ['Rp 99.999.999'])
        self.assertEqual(body['chat']['name'], 'Berapa piutang klien ini?')
        self.assertEqual(body['usage']['used'], 1)
        # Konteks halaman dikirim sebagai pesan developer, hasil tool kembali ke model.
        first, second = fake.calls
        self.assertIn(f'klien {self.company.name} (client_id {cid})', first['items'][-2]['content'])
        self.assertEqual(len([i for i in second['items'] if i.get('type') == 'function_call_output']), len(tools))
        self.assertEqual((first['model'], first['final'], second['final']), ('gpt-5.4-nano', False, False))
        log = self.env['l10n_id_layes.ai.log'].sudo().search([('user_id', '=', self.staff.id), ('feature', '=', 'chat')])
        self.assertEqual((log.status, log.summary, log.input_tokens), ('ok', f'Percakapan #{chat_id}, 8 tool', 200))
        # Giliran kedua membawa riwayat.
        again = FakeModel(_resp(text='Baik.'))
        self.assertEqual(self.ask(chat_id, again, text='Terima kasih').status_code, 200)
        self.assertEqual([i.get('role') for i in again.calls[0]['items']], ['user', 'assistant', 'developer', 'user'])
        detail = self.req('GET', f'/ai/chats/{chat_id}').json()
        self.assertEqual([m['role'] for m in detail['messages']], ['user', 'assistant', 'user', 'assistant'])

    def test_other_client_is_refused(self):
        self.authenticate('staf_kazu', 'staf_kazu_pw1')
        oid = self.other.id
        fake = FakeModel(_resp([_call('client_overview', {'client_id': oid, 'period': None}, 'a'),
                                _call('link_to', {'target': 'pajak', 'client_id': oid, 'period': None, 'report_type': None,
                                                  'move_id': None}, 'b')]),
                         _resp(text='Data klien itu tidak bisa saya buka.'))
        chat_id = self.new_chat()
        msg = self.ask(chat_id, fake).json()['message']
        self.assertEqual([c['ok'] for c in msg['tool_calls']], [False, False])
        self.assertEqual(msg['blocks']['links'], [])
        outputs = [json.loads(i['output']) for i in fake.calls[1]['items'] if i.get('type') == 'function_call_output']
        self.assertEqual(outputs, [{'error': 'Klien tidak ditemukan'},
                                   {'error': 'Klien tidak ada atau tidak boleh dibuka user ini.'}])
        # Konteks halaman dengan klien yang tidak boleh dibuka ditolak sebelum memanggil model.
        res = self.ask(chat_id, FakeModel(), ctx={'client_id': oid})
        self.assertEqual(res.status_code, 404)

    def test_switches_rights_and_quota(self):
        self.authenticate('staf_kazu', 'staf_kazu_pw1')
        me = self.req('GET', '/me').json()
        self.assertEqual(me['chat'], {'enabled': True, 'widget': True, 'drafts': True, 'model': 'gpt-5.4-nano'})
        icp = self.env['ir.config_parameter'].sudo()
        chat_id = self.new_chat()
        icp.set_int('l10n_id_layes_consultant.chat_daily_limit', 1)
        written, original = [], api_ai._write_log
        with patch.object(api_ai, '_write_log', lambda env, vals: (written.append(vals), original(env, vals))):
            self.assertEqual(self.ask(chat_id, FakeModel(_resp(text='Satu.'))).status_code, 200)
            limited = self.ask(chat_id, FakeModel())
        self.assertEqual(limited.status_code, 429)
        self.assertIn('Batas harian Kazu AI (1 pesan', limited.json()['message'])
        self.assertEqual([v['status'] for v in written], ['ok', 'limited'])
        self.assertEqual(api_ai.usage_today(self.env(user=self.staff))['used'], 0)  # kuota fitur AI lain tidak terpakai
        icp.set_bool('l10n_id_layes_consultant.chat_widget_enabled', False)
        self.assertEqual(self.req('GET', '/me').json()['chat']['widget'], False)
        icp.set_bool('l10n_id_layes_consultant.chat_enabled', False)
        self.assertFalse(self.req('GET', '/me').json()['chat']['enabled'])
        with mute_logger('odoo.http'):
            self.assertEqual(self.req('POST', '/ai/chats', {}).status_code, 404)
            icp.set_bool('l10n_id_layes_consultant.chat_enabled', True)
            with patch.object(api_chat, 'chat_available', return_value=False):
                self.assertEqual(self.req('GET', '/ai/chats').status_code, 503)
            readonly = self.env['res.users'].create({
                'name': 'Baca Saja', 'login': 'baca_kazu', 'password': 'baca_kazu_pw1', 'company_id': self.company.id,
                'company_ids': [Command.set(self.company.ids)],
                'group_ids': [Command.link(self.env.ref('account.group_account_readonly').id)]})
            self.authenticate(readonly.login, 'baca_kazu_pw1')
            self.assertEqual(self.req('GET', '/ai/chats').status_code, 403)
            self.assertFalse(self.req('GET', '/me').json()['chat']['enabled'])

    def test_ownership_manager_view_and_feedback(self):
        self.authenticate('staf_kazu', 'staf_kazu_pw1')
        chat_id = self.new_chat()
        msg = self.ask(chat_id, FakeModel(_resp(text='Halo.'))).json()['message']
        self.assertEqual(self.req('PATCH', f'/ai/chats/{chat_id}', {'name': 'Rekap', 'pinned': True}).json()['pinned'], True)
        fb = self.req('POST', f'/ai/chats/{chat_id}/messages/{msg["id"]}/feedback', {'feedback': 'down', 'note': 'kurang'})
        self.assertEqual((fb.json()['feedback'], fb.json()['feedback_note']), ('down', 'kurang'))
        with mute_logger('odoo.http'):
            self.assertEqual(self.req('GET', '/ai/chats?scope=all').status_code, 403)
            self.authenticate('staf_lain', 'staf_lain_pw1')
            self.assertEqual(self.req('GET', f'/ai/chats/{chat_id}').status_code, 404)
            self.assertEqual(self.req('GET', '/ai/chats').json()['chats'], [])
            self.authenticate('admin', 'admin')  # Accounting Administrator: baca saja
            self.assertEqual(self.req('GET', f'/ai/chats/{chat_id}').json()['user']['name'], 'Staf Kazu')
            ids = [c['id'] for c in self.req('GET', f'/ai/chats?scope=all&user_id={self.staff.id}').json()['chats']]
            self.assertEqual(ids, [chat_id])
            self.assertEqual(self.req('PATCH', f'/ai/chats/{chat_id}', {'name': 'x'}).status_code, 404)
            self.authenticate('staf_kazu', 'staf_kazu_pw1')
            self.assertEqual(self.req('DELETE', f'/ai/chats/{chat_id}').json()['deleted'], True)
            self.assertEqual(self.req('GET', f'/ai/chats/{chat_id}').status_code, 404)

    def test_settings(self):
        with mute_logger('odoo.http'):
            self.authenticate('staf_kazu', 'staf_kazu_pw1')
            self.assertEqual(self.req('GET', '/ai/settings').status_code, 403)
            self.authenticate('admin', 'admin')
            res = self.req('PATCH', '/ai/settings', {'chat_model': 'gpt-5.4-mini', 'chat_drafts_enabled': False,
                                                     'chat_daily_limit': 20})
            self.assertEqual(res.json(), {'chat_model': 'gpt-5.4-mini', 'chat_drafts_enabled': False, 'chat_daily_limit': 20})
            got = self.req('GET', '/ai/settings').json()
            self.assertEqual((got['chat_model'], got['chat_drafts_enabled'], got['openai_key']), ('gpt-5.4-mini', False, True))
            for bad in ({'chat_model': 'GPT 5!'}, {'chat_enabled': 'ya'}, {'chat_max_tool_rounds': 0}, {'openai_key': 'x'}):
                self.assertEqual(self.req('PATCH', '/ai/settings', bad).status_code, 400, bad)

    def test_chat_stats(self):
        Log = self.env['l10n_id_layes.ai.log'].sudo()
        base = {'user_id': self.staff.id, 'company_id': self.company.id, 'feature': 'chat', 'provider': 'openai'}
        Log.create([{**base, 'status': 'ok', 'model': 'gpt-5.4-nano-2026-03-01', 'duration_ms': ms,
                     'input_tokens': 5000, 'output_tokens': 400} for ms in (1000, 2000, 3000, 9000)])
        Log.create([{**base, 'status': 'error', 'error': 'timeout'},
                    {**base, 'status': 'ok', 'model': 'model-lain', 'duration_ms': 500, 'input_tokens': 10, 'output_tokens': 1},
                    {**base, 'feature': 'reminder_draft', 'status': 'ok', 'model': 'gpt-5.4-nano', 'duration_ms': 100},
                    {**base, 'company_id': self.other.id, 'status': 'ok', 'model': 'gpt-5.4-nano', 'duration_ms': 100}])
        chat = self.env['l10n_id_layes.ai.chat'].sudo().create({'user_id': self.staff.id, 'company_id': self.company.id})
        drafts = [{'key': 'd1', 'kind': 'move', 'status': 'saved'}, {'key': 'd2', 'kind': 'note', 'status': 'dismissed'},
                  {'key': 'd3', 'kind': 'reminder', 'status': 'proposed'}]
        self.env['l10n_id_layes.ai.chat.message'].sudo().create([
            {'chat_id': chat.id, 'role': 'assistant', 'content': 'a', 'feedback': 'up', 'blocks': {'drafts': drafts},
             'tool_calls': [{'name': 'aging', 'ok': True}, {'name': 'propose_move', 'ok': False}]},
            {'chat_id': chat.id, 'role': 'assistant', 'content': 'b', 'feedback': 'down', 'warnings': ['Rp 9']},
            {'chat_id': chat.id, 'role': 'user', 'content': 'c'}])
        with mute_logger('odoo.http'):
            self.authenticate('staf_kazu', 'staf_kazu_pw1')
            self.assertEqual(self.req('GET', '/ai/chat-stats').status_code, 403)
            self.authenticate('admin', 'admin')
            self.assertEqual(self.req('GET', '/ai/chat-stats?days=0').status_code, 400)
        stats = self.req('GET', '/ai/chat-stats?days=7').json()
        t = stats['totals']
        # log klien di luar Allowed Companies admin (Klien Lain Kazu) dan fitur lain tidak dihitung
        self.assertEqual((t['messages'], t['errors'], t['users'], t['cost_unknown']), (5, 1, 1, 1))
        self.assertEqual((t['p50_ms'], t['p95_ms']), (2000, 9000))
        self.assertAlmostEqual(t['cost_usd'], round(4 * (5000 * 0.20 + 400 * 1.25) / 1e6, 4))
        self.assertEqual((t['tool_calls'], t['tool_errors'], t['feedback_up'], t['feedback_down'], t['number_warnings']),
                         (2, 1, 1, 1, 1))
        self.assertEqual((t['drafts_proposed'], t['drafts_saved'], t['drafts_dismissed']), (2, 1, 1))
        self.assertEqual(len(stats['daily']), 7)
        self.assertEqual(stats['daily'][-1]['messages'], 5)
        self.assertEqual(stats['models'][0], {'model': 'gpt-5.4-nano-2026-03-01', 'messages': 4})
