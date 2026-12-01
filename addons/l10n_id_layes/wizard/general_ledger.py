# -*- coding: utf-8 -*-
from odoo import api, fields, models


class GeneralLedgerWizard(models.TransientModel):
    _name = 'l10n_id_layes.gl.wizard'
    _description = 'Wizard Buku Besar'

    date_from = fields.Date(
        string='Dari Tanggal', required=True,
        default=lambda self: fields.Date.context_today(self).replace(day=1),
    )
    date_to = fields.Date(
        string='Sampai Tanggal', required=True,
        default=lambda self: fields.Date.context_today(self),
    )
    target_move = fields.Selection(
        selection=[('posted', 'Hanya Terposting'), ('all', 'Semua Entri')],
        string='Status Entri', required=True, default='posted',
    )
    journal_ids = fields.Many2many(
        comodel_name='account.journal', string='Jurnal',
        help='Kosongkan untuk semua jurnal.',
    )
    account_ids = fields.Many2many(
        comodel_name='account.account', string='Akun',
        help='Kosongkan untuk semua akun.',
    )

    def _get_line_domain(self, date_from=None, date_to=None):
        self.ensure_one()
        domain = [
            ('company_id', '=', self.env.company.id),
            ('display_type', 'not in', ('line_section', 'line_note')),
        ]
        if self.target_move == 'posted':
            domain.append(('parent_state', '=', 'posted'))
        else:
            domain.append(('parent_state', 'in', ('draft', 'posted')))
        if self.journal_ids:
            domain.append(('journal_id', 'in', self.journal_ids.ids))
        if self.account_ids:
            domain.append(('account_id', 'in', self.account_ids.ids))
        if date_from:
            domain.append(('date', '>=', date_from))
        if date_to:
            domain.append(('date', '<=', date_to))
        return domain

    def _generate_lines(self):
        self.ensure_one()
        Line = self.env['l10n_id_layes.gl.line']
        Line.search([('wizard_id', '=', self.id)]).unlink()

        # Saldo awal per akun (sebelum date_from)
        opening = {}
        for group in self.env['account.move.line']._read_group(
            self._get_line_domain(date_to=fields.Date.subtract(self.date_from, days=1)),
            groupby=['account_id'],
            aggregates=['debit:sum', 'credit:sum'],
        ):
            account, debit, credit = group
            opening[account.id] = (debit or 0.0) - (credit or 0.0)

        move_lines = self.env['account.move.line'].search(
            self._get_line_domain(date_from=self.date_from, date_to=self.date_to),
            order='account_id, date, id',
        )

        vals_list = []
        account_ids = set(move_lines.mapped('account_id').ids) | set(opening)
        sequence = 0
        for account in self.env['account.account'].browse(sorted(
            account_ids,
            key=lambda aid: self.env['account.account'].browse(aid).code or '',
        )):
            saldo = opening.get(account.id, 0.0)
            sequence += 1
            vals_list.append({
                'wizard_id': self.id,
                'sequence': sequence,
                'account_id': account.id,
                'name': 'Saldo Awal',
                'is_opening': True,
                'debit': 0.0,
                'credit': 0.0,
                'balance': saldo,
            })
            for ml in move_lines.filtered(lambda l: l.account_id == account):
                saldo += ml.debit - ml.credit
                sequence += 1
                vals_list.append({
                    'wizard_id': self.id,
                    'sequence': sequence,
                    'account_id': account.id,
                    'date': ml.date,
                    'move_id': ml.move_id.id,
                    'partner_id': ml.partner_id.id,
                    'name': ml.name or ml.move_id.name,
                    'debit': ml.debit,
                    'credit': ml.credit,
                    'balance': saldo,
                })
        return Line.create(vals_list)

    def action_view_screen(self):
        self.ensure_one()
        self._generate_lines()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Buku Besar %s s.d. %s' % (self.date_from, self.date_to),
            'res_model': 'l10n_id_layes.gl.line',
            'view_mode': 'list',
            'domain': [('wizard_id', '=', self.id)],
            'context': {'group_by': 'account_id'},
        }

    def action_print_pdf(self):
        self.ensure_one()
        return self.env.ref('l10n_id_layes.action_report_gl').report_action(self)

    def _get_report_data(self):
        """Data terstruktur untuk template PDF."""
        self.ensure_one()
        lines = self._generate_lines()
        accounts = []
        for account in lines.mapped('account_id').sorted('code'):
            acc_lines = lines.filtered(lambda l: l.account_id == account)
            accounts.append({
                'account': account,
                'lines': acc_lines,
                'total_debit': sum(acc_lines.mapped('debit')),
                'total_credit': sum(acc_lines.mapped('credit')),
                'saldo_akhir': acc_lines[-1].balance if acc_lines else 0.0,
            })
        return accounts


class GeneralLedgerLine(models.TransientModel):
    _name = 'l10n_id_layes.gl.line'
    _description = 'Baris Buku Besar'
    _order = 'sequence'

    wizard_id = fields.Many2one(
        comodel_name='l10n_id_layes.gl.wizard', required=True,
        index=True, ondelete='cascade',
    )
    sequence = fields.Integer()
    account_id = fields.Many2one(comodel_name='account.account', string='Akun')
    date = fields.Date(string='Tanggal')
    move_id = fields.Many2one(comodel_name='account.move', string='Entri Jurnal')
    partner_id = fields.Many2one(comodel_name='res.partner', string='Rekanan')
    name = fields.Char(string='Keterangan')
    is_opening = fields.Boolean(string='Saldo Awal')
    currency_id = fields.Many2one(
        comodel_name='res.currency',
        default=lambda self: self.env.company.currency_id,
    )
    debit = fields.Monetary(string='Debit')
    credit = fields.Monetary(string='Kredit')
    # Running balance: summing it in group rows is meaningless (0 + 222.000 + 0 showed as 222.000)
    balance = fields.Monetary(string='Saldo', aggregator=None)

    def action_open_move(self):
        self.ensure_one()
        if not self.move_id:
            return False
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.move_id.id,
            'view_mode': 'form',
        }
