# -*- coding: utf-8 -*-
from dateutil.relativedelta import relativedelta
from num2words import num2words

from odoo import api, fields, models

from .asset import DEFAULT_ACCOUNTS


class AccountMove(models.Model):
    _inherit = 'account.move'

    l10n_id_can_create_asset = fields.Boolean(compute='_compute_l10n_id_can_create_asset')

    def _l10n_id_terbilang(self, amount):
        """Terbilang untuk voucher & kwitansi, mis. 'Satu juta dua ratus ribu rupiah'."""
        return num2words(int(round(amount)), lang='id').capitalize() + ' rupiah'

    def _l10n_id_cash_lines(self):
        """Baris kas/bank sebuah entri. Register Payment memposting ke akun Outstanding, bukan akun bank."""
        self.ensure_one()
        cash_accounts = (
            self.journal_id.default_account_id
            | self.journal_id.inbound_payment_method_line_ids.payment_account_id
            | self.journal_id.outbound_payment_method_line_ids.payment_account_id
        )
        # Odoo 20 finds the default outstanding accounts by chart-template xmlid, like account_payment.py does
        chart = self.env['account.chart.template'].with_company(self.company_id)
        for xmlid in ('account_journal_payment_debit_account_id', 'account_journal_payment_credit_account_id'):
            cash_accounts |= chart.ref(xmlid, raise_if_not_found=False) or self.env['account.account']
        return self.line_ids.filtered(lambda l: l.account_id in cash_accounts)

    # ------------------------------------------------------------------
    # Buat Aset dari tagihan pembelian
    # ------------------------------------------------------------------
    def _l10n_id_asset_candidate_lines(self):
        """Baris tagihan terposting ke akun aset yang disusutkan dan belum punya aset."""
        lines = self.filtered(lambda m: m.move_type == 'in_invoice' and m.state == 'posted').invoice_line_ids
        done = self.env['l10n_id_layes.asset'].search([('invoice_line_id', 'in', lines.ids)]).invoice_line_id
        return lines.filtered(lambda l: l.account_id.code in DEFAULT_ACCOUNTS and l.balance > 0) - done

    @api.depends('state', 'move_type', 'invoice_line_ids.account_id')
    def _compute_l10n_id_can_create_asset(self):
        for move in self:
            move.l10n_id_can_create_asset = bool(move._l10n_id_asset_candidate_lines())

    def action_l10n_id_create_assets(self):
        """Satu aset Draft per baris tagihan; masa manfaat & metode dilengkapi lalu Konfirmasi."""
        Asset = self.env['l10n_id_layes.asset']
        assets = Asset.create([{
            'name': line.name or line.product_id.display_name,
            'company_id': line.company_id.id,
            'invoice_line_id': line.id,
            'acquisition_date': line.move_id.invoice_date,
            'depreciation_start_date': line.move_id.invoice_date + relativedelta(months=1, day=1),
            'value': line.balance,
            'account_asset_id': line.account_id.id,
            'analytic_distribution': line.analytic_distribution,
            **Asset._default_accounts(line.account_id),
        } for line in self._l10n_id_asset_candidate_lines()])
        return {
            'type': 'ir.actions.act_window', 'name': 'Aset Tetap', 'res_model': 'l10n_id_layes.asset',
            'view_mode': 'list,form', 'domain': [('id', 'in', assets.ids)],
        }
