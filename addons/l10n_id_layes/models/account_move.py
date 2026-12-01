# -*- coding: utf-8 -*-
from num2words import num2words

from odoo import models


class AccountMove(models.Model):
    _inherit = 'account.move'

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
