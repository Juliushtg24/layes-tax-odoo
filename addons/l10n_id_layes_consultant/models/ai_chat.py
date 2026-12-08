# -*- coding: utf-8 -*-
"""Percakapan Kazu AI (controllers/api_chat.py, docs/prd-asisten-chat.md §6).

Ditulis controller dengan sudo setelah memeriksa pemilik, seperti l10n_id_layes.ai.log: staf hanya membaca percakapannya
sendiri, Accounting Administrator membaca semua (security/ir.access.csv)."""
from datetime import timedelta

from odoo import api, fields, models

PARAM = 'l10n_id_layes_consultant.'
# (kunci, jenis, default) parameter Kazu AI di ir.config_parameter; lihat PRD §6.2.
CHAT_PARAMS = [
    ('chat_enabled', 'bool', True),
    ('chat_widget_enabled', 'bool', True),
    ('chat_drafts_enabled', 'bool', True),
    ('chat_cross_client', 'bool', True),
    ('chat_model', 'str', 'gpt-5.4-nano'),
    ('chat_model_escalate', 'str', ''),
    ('chat_daily_limit', 'int', 150),
    ('chat_max_tool_rounds', 'int', 6),
    ('chat_retention_days', 'int', 180),
]


def chat_settings(env):
    """Nilai parameter Kazu AI; yang belum pernah diisi memakai default."""
    icp = env['ir.config_parameter'].sudo()
    getters = {'bool': icp.get_bool, 'int': icp.get_int, 'str': icp.get_str}
    values = {}
    for key, kind, default in CHAT_PARAMS:
        values[key] = getters[kind](PARAM + key, default)
        if kind == 'str' and not values[key]:
            values[key] = default
    return values


class AiChat(models.Model):
    _name = 'l10n_id_layes.ai.chat'
    _description = 'Percakapan Kazu AI'
    _order = 'pinned desc, last_message_at desc, id desc'

    user_id = fields.Many2one('res.users', string='Staf', required=True, index=True, ondelete='cascade')
    name = fields.Char(string='Judul', required=True, default='Percakapan baru')
    company_id = fields.Many2one('res.company', string='Klien terakhir', ondelete='set null')
    pinned = fields.Boolean(string='Disematkan')
    active = fields.Boolean(default=True)
    last_message_at = fields.Datetime(string='Pesan terakhir', default=fields.Datetime.now, index=True)
    message_ids = fields.One2many('l10n_id_layes.ai.chat.message', 'chat_id', string='Pesan')

    @api.autovacuum
    def _gc_old_chats(self):
        """Retensi: percakapan yang tidak aktif lebih lama dari chat_retention_days dihapus permanen (juga yang
        diarsipkan). 0 = simpan selamanya."""
        days = chat_settings(self.env)['chat_retention_days']
        if days > 0:
            cutoff = fields.Datetime.now() - timedelta(days=days)
            self.sudo().with_context(active_test=False).search([('last_message_at', '<', cutoff)]).unlink()


class AiChatMessage(models.Model):
    _name = 'l10n_id_layes.ai.chat.message'
    _description = 'Pesan Kazu AI'
    _order = 'id'

    chat_id = fields.Many2one('l10n_id_layes.ai.chat', required=True, index=True, ondelete='cascade')
    role = fields.Selection([('user', 'Staf'), ('assistant', 'Kazu AI')], required=True)
    content = fields.Text(string='Isi')
    context = fields.Json(string='Konteks halaman', help='{client_id, period, route, record} saat pesan dikirim.')
    blocks = fields.Json(string='Kartu', help='Tautan dan kartu dari hasil tool, dirender frontend.')
    tool_calls = fields.Json(string='Jejak tool', help='[{name, args, ok, ms}] tanpa isi hasil.')
    warnings = fields.Json(string='Peringatan', help='Angka di jawaban yang tidak ada di data yang dibaca.')
    provider = fields.Char()
    model = fields.Char()
    input_tokens = fields.Integer()
    output_tokens = fields.Integer()
    duration_ms = fields.Integer()
    feedback = fields.Selection([('up', 'Membantu'), ('down', 'Tidak membantu')])
    feedback_note = fields.Char()
