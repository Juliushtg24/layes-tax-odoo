# -*- coding: utf-8 -*-
"""Log pemakaian asisten AI (controllers/api_ai.py): satu baris per permintaan, juga yang gagal atau ditolak batas.

Ditulis dengan sudo di cursor terpisah oleh controller, jadi user tidak punya hak tulis dan log tetap tercatat walau
permintaannya gagal. Staf hanya membaca log miliknya; Accounting Administrator membaca semua (security/ir.access.csv).
"""
from odoo import fields, models

DAILY_LIMIT_PARAM = 'l10n_id_layes_consultant.ai_daily_limit'
DEFAULT_DAILY_LIMIT = 30


class AiLog(models.Model):
    _name = 'l10n_id_layes.ai.log'
    _description = 'Log Asisten AI'
    _order = 'create_date desc, id desc'
    _rec_name = 'summary'

    user_id = fields.Many2one('res.users', string='Staf', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', string='Klien', required=True, index=True, ondelete='cascade')
    feature = fields.Selection([('filing_extract', 'Baca bukti lapor'), ('reminder_draft', 'Draf pengingat'),
                                ('move_extract', 'Baca faktur/tagihan'),
                                ('balance_extract', 'Baca neraca saldo'), ('chat', 'Kazu AI')],
                               string='Fitur', required=True)
    status = fields.Selection([('ok', 'Berhasil'), ('error', 'Gagal'), ('limited', 'Ditolak batas harian')],
                              string='Status', required=True)
    summary = fields.Char(string='Ringkasan', help='Mis. "SPT Masa PPN November 2026, bpe.pdf".')
    provider = fields.Char(string='Penyedia')
    model = fields.Char(string='Model')
    duration_ms = fields.Integer(string='Durasi (ms)')
    input_tokens = fields.Integer(string='Token masuk')
    output_tokens = fields.Integer(string='Token keluar')
    result = fields.Json(string='Hasil', help='Usulan yang dikembalikan ke staf (isian form / draf pesan).')
    error = fields.Char(string='Pesan error')

    _user_date_idx = models.Index('(user_id, create_date)')
