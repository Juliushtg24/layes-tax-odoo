# -*- coding: utf-8 -*-
# Kazu AI F3: usulan draft. Model di-mock; tool, pratinjau Odoo, POST /moves dan /notes berjalan sungguhan.
import json
from unittest.mock import patch

from odoo import Command
from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from ..controllers import api_chat, chat_drafts
from .test_chat import API, FakeModel, _call, _resp

LINE = dict.fromkeys(chat_drafts.LINE['required'])


def line(**kw):
    return {**LINE, **kw}


@tagged('post_install', '-at_install')
class TestChatDrafts(HttpCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.ref('base.user_admin').company_id
        group = self.env.ref('account.group_account_user')
        self.staff = self.env['res.users'].create({
            'name': 'Staf Draft', 'login': 'staf_draft', 'password': 'staf_draft_pw1', 'tz': 'Asia/Jakarta',
            'company_id': self.company.id, 'company_ids': [Command.set(self.company.ids)], 'group_ids': [Command.link(group.id)]})
        self.vendor = self.env['res.partner'].create({'name': 'PT Sewa Gudang Kazu', 'company_id': self.company.id})
        self.env['res.partner'].create({'name': 'CV Kazu Satu', 'company_id': self.company.id})
        self.env['res.partner'].create({'name': 'CV Kazu Dua', 'company_id': self.company.id})
        Account = self.env['account.account'].with_company(self.company)
        self.expense = Account.search([('company_ids', 'in', self.company.id), ('account_type', '=', 'expense')], limit=1)
        self.liability = Account.search([('company_ids', 'in', self.company.id), ('account_type', '=', 'liability_current')], limit=1)
        self.cash_journal = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'cash'),
                                                                ('default_account_id', '!=', False)], limit=1)
        self.cash = self.cash_journal.default_account_id
        self.tax = self.env['account.tax'].search([('company_id', '=', self.company.id), ('type_tax_use', '=', 'purchase'),
                                                   ('amount_type', '=', 'percent'), ('amount', '>', 0)], limit=1)
        self.bill = self.env['account.move'].with_company(self.company).create({
            'move_type': 'in_invoice', 'partner_id': self.vendor.id, 'invoice_date': '2026-11-05', 'ref': 'SWA/11',
            'invoice_line_ids': [Command.create({'name': 'Sewa gudang November', 'account_id': self.expense.id,
                                                 'quantity': 1, 'price_unit': 12_000_000, 'tax_ids': [Command.set(self.tax.ids)]})]})
        self.ctx = {'client_id': self.company.id, 'period': '2026-11', 'route': f'/klien/{self.company.id}/pembelian'}
        self.available = patch.object(api_chat, 'chat_available', return_value=True)
        self.available.start()
        self.addCleanup(self.available.stop)
        self.authenticate('staf_draft', 'staf_draft_pw1')

    def req(self, method, path, body=None):
        return self.url_open(API + path, json=body if body is not None else {}, method=method)

    def turn(self, *calls, text='Usulan siap diperiksa di kartu.'):
        chat_id = self.req('POST', '/ai/chats', {'context': self.ctx}).json()['id']
        fake = FakeModel(_resp([_call(n, a, f'c{i}') for i, (n, a) in enumerate(calls)]), _resp(text=text))
        with patch.object(api_chat, '_respond', fake):
            res = self.req('POST', f'/ai/chats/{chat_id}/messages', {'text': 'Buatkan draft', 'context': self.ctx})
        self.assertEqual(res.status_code, 200, res.text)
        outputs = [json.loads(i['output']) for i in fake.calls[1]['items'] if i.get('type') == 'function_call_output']
        return chat_id, res.json()['message'], outputs, fake

    def move_args(self, **kw):
        return {'client_id': self.company.id, 'move_type': 'in_invoice', 'copy_from_move_id': None, 'partner': None,
                'date': None, 'ref': None, 'journal': None, 'lines': None, **kw}

    def test_copy_bill_preview_save_and_mark(self):
        args = self.move_args(copy_from_move_id=self.bill.id, date='2026-12-05', ref='SWA/12-KARANGAN',
                              lines=[line(description='Sewa gudang Desember', price_unit=12_500_000)])
        chat_id, msg, outputs, fake = self.turn(('propose_move', args))
        self.assertIn('propose_move', [t['name'] for t in fake.calls[0]['tools']])
        self.assertIn('USULAN draft', fake.calls[0]['instructions'])
        card, = msg['blocks']['drafts']
        self.assertEqual((card['key'], card['kind'], card['status'], card['list']), ('d1', 'move', 'proposed', 'pembelian'))
        self.assertEqual((card['partner'], card['date'], card['copied_from']['id']), (self.vendor.name, '2026-12-05', self.bill.id))
        self.assertEqual(card['lines'][0]['label'], 'Sewa gudang Desember')
        self.assertEqual(card['ref'], '')  # referensi yang tidak ditulis staf dibuang
        self.assertEqual(card['lines'][0]['taxes'], [self.tax.name])  # pajak ikut dokumen asal
        self.assertEqual(card['totals']['untaxed'], 12_500_000)
        self.assertNotIn('_card', outputs[0])
        self.assertEqual(outputs[0]['total']['total'], card['totals']['total'])
        self.assertEqual(msg['blocks']['sources'], ['propose_move'])  # pratinjau membaca data Odoo
        self.assertEqual(card['warnings'], [])
        bills = [('partner_id', '=', self.vendor.id), ('move_type', '=', 'in_invoice')]
        self.assertEqual(self.env['account.move'].search_count(bills), 1)  # tool tidak menyimpan apa pun
        # Simpan draft dari kartu = POST /moves dengan body kartu; hasilnya sama dengan pratinjau.
        saved = self.req('POST', f'/clients/{self.company.id}/moves', card['body'])
        self.assertEqual(saved.status_code, 200, saved.text)
        move = saved.json()
        self.assertEqual((move['state'], move['totals']['total']), ('draft', card['totals']['total']))
        path = f"/ai/chats/{chat_id}/messages/{msg['id']}/blocks/d1"
        marked = self.req('PATCH', path, {'status': 'saved', 'move_id': move['id']})
        self.assertEqual(marked.status_code, 200, marked.text)
        self.assertEqual((marked.json()['blocks']['drafts'][0]['status'], marked.json()['blocks']['drafts'][0]['move_id']),
                         ('saved', move['id']))
        with mute_logger('odoo.http'):
            self.assertEqual(self.req('PATCH', path, {'status': 'dismissed'}).status_code, 400)  # sudah disimpan
            self.assertEqual(self.req('PATCH', path.replace('/d1', '/d9'), {'status': 'dismissed'}).status_code, 404)

    def test_names_errors_and_entry(self):
        unknown = self.move_args(partner='PT Tidak Ada', lines=[line(description='Jasa', price_unit=1000)])
        ambiguous = self.move_args(partner='kazu', lines=[line(description='Jasa', price_unit=1000)])
        unbalanced = self.move_args(move_type='entry', lines=[line(account=self.expense.code, debit=100),
                                                              line(account=self.cash.code, credit=90)])
        entry = self.move_args(move_type='entry', ref='Akrual listrik', date='2026-11-30',
                               lines=[line(account=self.expense.code, debit=250_000, description='Listrik'),
                                      line(account=self.liability.code, credit=250_000)])
        # tanpa jurnal, tetapi satu baris memakai akun kas jurnal Kas: masuk jurnal Kas (daftar Kas & bank)
        inferred = self.move_args(move_type='entry', lines=[line(account=self.expense.code, debit=30_000),
                                                            line(account=self.cash.code, credit=30_000)])
        cash_journal = self.cash_journal
        # kas & bank: hanya akun lawan; baris kas penyeimbang dari akun default jurnal
        cash_out = self.move_args(move_type='entry', journal=cash_journal.code, date='2026-11-30',
                                  lines=[line(account=self.expense.code, debit=75_000, description='Parkir')])
        accounts = {'client_id': self.company.id, 'kind': 'beban'}
        _chat, msg, outputs, _fake = self.turn(('propose_move', unknown), ('propose_move', ambiguous),
                                               ('propose_move', unbalanced), ('propose_move', entry),
                                               ('propose_move', cash_out), ('list_accounts', accounts),
                                               ('propose_move', inferred))
        self.assertIn('tidak ditemukan', outputs[0]['error'])
        self.assertIn('cocok dengan beberapa', outputs[1]['error'])
        self.assertIn('belum seimbang', outputs[2]['error'])
        self.assertEqual([c['ok'] for c in msg['tool_calls']], [False, False, False, True, True, True, True])
        self.assertIn(f'{self.expense.code} {self.expense.name}', outputs[5]['akun'])
        card, cash_card, inferred_card = msg['blocks']['drafts']
        self.assertEqual((inferred_card['list'], inferred_card['body']['journal_id']), ('kas', cash_journal.id))
        self.assertEqual((cash_card['title'], cash_card['list']), ('Kas & bank', 'kas'))
        self.assertEqual([(ln['account_id'], ln['debit'], ln['credit']) for ln in cash_card['body']['lines']],
                         [(self.expense.id, 75_000, 0), (cash_journal.default_account_id.id, 0, 75_000)])
        self.assertEqual((card['title'], card['totals']), ('Jurnal umum', {'debit': 250_000, 'credit': 250_000}))
        self.assertEqual(card['form']['lines'][0]['account']['id'], self.expense.id)
        saved = self.req('POST', f'/clients/{self.company.id}/moves', card['body'])
        self.assertEqual(saved.status_code, 200, saved.text)

    def test_note_reminder_and_switch(self):
        note = {'client_id': self.company.id, 'text': 'Klien minta tagihan sewa tiap tanggal 5.', 'pinned': True}
        remind = {'client_id': self.company.id, 'period': '2026-11', 'channel': 'email', 'instructions': None}
        fact = [{'kind': 'setor', 'code': 'pph23', 'status': 'belum', 'text': 'Setor PPh 23 masa November 2026: Rp 240.000'}]
        with patch.object(chat_drafts, 'ai_available', return_value=True), \
                patch.object(chat_drafts, 'reminder_facts', return_value=fact):
            chat_id, msg, _out, _fake = self.turn(('propose_note', note), ('propose_reminder', remind))
        note_card, reminder_card = msg['blocks']['drafts']
        self.assertEqual((note_card['key'], reminder_card['key']), ('d1', 'd2'))
        self.assertEqual(reminder_card['facts'], [fact[0]['text']])
        created = self.req('POST', f'/clients/{self.company.id}/notes', note_card['body']).json()
        path = f"/ai/chats/{chat_id}/messages/{msg['id']}/blocks"
        self.assertEqual(self.req('PATCH', f'{path}/d1', {'status': 'saved', 'note_id': created['id']}).status_code, 200)
        self.assertEqual(self.req('PATCH', f'{path}/d2', {'status': 'dismissed'}).json()['blocks']['drafts'][1]['status'],
                         'dismissed')
        with mute_logger('odoo.http'):
            self.assertEqual(self.req('PATCH', f'{path}/d2', {'status': 'saved'}).status_code, 400)
        # Saklar usulan draft mati: tool tidak ditawarkan dan ditolak bila tetap dipanggil.
        self.env['ir.config_parameter'].sudo().set_bool('l10n_id_layes_consultant.chat_drafts_enabled', False)
        _chat, msg, outputs, fake = self.turn(('propose_note', note))
        self.assertNotIn('propose_note', [t['name'] for t in fake.calls[0]['tools']])
        self.assertIn('tidak bisa memposting, menyimpan', fake.calls[0]['instructions'])
        self.assertEqual(outputs, [{'error': 'Tool propose_note tidak tersedia.'}])
        self.assertEqual(msg['blocks']['drafts'], [])
