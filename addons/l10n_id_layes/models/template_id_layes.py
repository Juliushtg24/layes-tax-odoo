# -*- coding: utf-8 -*-
from odoo import Command, models
from odoo.addons.account.models.chart_template import template


class AccountChartTemplate(models.AbstractModel):
    _inherit = 'account.chart.template'

    # Akun ada di data/template/account.account-id_layes.csv (COA Excel, sudah dibersihkan).

    @template('id_layes')
    def _get_id_layes_template_data(self):
        # Odoo 20 only accepts: name, country, code_digits, parent, sequence, visible.
        return {
            'name': 'Indonesia - Layes (COA Excel)',
            'country': 'id',
            'code_digits': 8,
        }

    @template('id_layes', 'res.company')
    def _get_id_layes_res_company(self):
        return {
            self.env.company.id: {
                'account_fiscal_country_id': 'base.id',
                'currency_id': 'base.IDR',
                'anglo_saxon_accounting': True,
                'account_storno': True,
                'bank_account_code_prefix': '105',
                'cash_account_code_prefix': '101',
                'transfer_account_code_prefix': '109',
                'receivable_account_id': 'id_layes_11000_00',
                'payable_account_id': 'id_layes_20000_00',
                'income_account_id': 'id_layes_40010_00',
                'expense_account_id': 'id_layes_69000_00',
                'transfer_account_id': 'id_layes_10900_00',
                'account_journal_suspense_account_id': 'id_layes_10901_00',
                'default_cash_difference_income_account_id': 'id_layes_70000_00',
                'default_cash_difference_expense_account_id': 'id_layes_75090_00',
                'account_journal_early_pay_discount_loss_account_id': 'id_layes_69050_00',
                'account_journal_early_pay_discount_gain_account_id': 'id_layes_70000_00',
                'income_currency_exchange_account_id': 'id_layes_75020_00',
                'expense_currency_exchange_account_id': 'id_layes_75020_00',
                # Excel memposting diskon penjualan ke akun tersendiri. Odoo memakai field "expense" untuk
                # dokumen penjualan (account_move._get_discount_allocation_account).
                'account_discount_expense_allocation_id': 'id_layes_40020_00',
                'account_sale_tax_id': 'id_layes_tax_ppn_out',
                'account_purchase_tax_id': 'id_layes_tax_ppn_in',
            },
        }

    @template('id_layes', 'account.journal')
    def _get_id_layes_account_journal(self):
        # Satu jurnal per akun kas/bank di COA Excel, agar Odoo tidak membuat akun bank sendiri.
        return {
            'bank': {'name': 'Cash in Bank Mandiri - IDR', 'code': 'MDR1', 'default_account_id': 'id_layes_10515_00'},
            'bank_mandiri_2': {'name': 'Cash on Bank Mandiri IDR', 'type': 'bank', 'code': 'MDR2',
                               'default_account_id': 'id_layes_10517_00', 'show_on_dashboard': True},
            'bank_bni': {'name': 'Cash in Bank BNI - IDR', 'type': 'bank', 'code': 'BNI',
                         'default_account_id': 'id_layes_10520_00', 'show_on_dashboard': True},
            'cash': {'name': 'Kas', 'type': 'cash', 'code': 'KAS',
                     'default_account_id': 'id_layes_10100_00', 'show_on_dashboard': True},
        }

    @template('id_layes', 'account.tax.group')
    def _get_id_layes_account_tax_group(self):
        # Key PPN sama dengan l10n_id: l10n_id_efaktur_coretax mengenali PPN lewat xmlid ini.
        return {
            'l10n_id_tax_group_non_luxury_goods': {'name': 'PPN 12% (Non-Mewah)', 'sequence': 10},
            'l10n_id_tax_group_luxury_goods': {'name': 'PPN 12% (Mewah)', 'sequence': 11},
            'id_layes_tax_group_pph': {'name': 'PPh (Potong/Pungut)', 'sequence': 20},
        }

    @template('id_layes', 'account.tax')
    def _get_id_layes_account_tax(self):
        def _repartition(account_key):
            return [
                Command.create({'repartition_type': 'base', 'factor_percent': 100}),
                Command.create({'repartition_type': 'tax', 'factor_percent': 100, 'account_id': account_key}),
            ]

        def _tax(name, amount, use, group, tax_type, account_key, **extra):
            return {
                'name': name, 'amount_type': 'percent', 'amount': amount, 'type_tax_use': use,
                'tax_group_id': group, 'l10n_id_tax_type': tax_type,
                'invoice_repartition_line_ids': _repartition(account_key),
                'refund_repartition_line_ids': _repartition(account_key),
                **extra,
            }

        ppn, ppn_lux, pph = ('l10n_id_tax_group_non_luxury_goods',
                             'l10n_id_tax_group_luxury_goods', 'id_layes_tax_group_pph')
        return {
            # PPN 12% x DPP Nilai Lain 11/12 = 11% efektif (PMK 131/2024), sama seperti l10n_id
            'id_layes_tax_ppn_out': _tax('PPN Keluaran 12% (Non-Mewah)', 11.0, 'sale', ppn, 'ppn_out',
                                         'id_layes_22103_00', description='12%', invoice_label='12%'),
            'id_layes_tax_ppn_out_lux': _tax('PPN Keluaran 12% (Mewah)', 12.0, 'sale', ppn_lux, 'ppn_out',
                                             'id_layes_22103_00', description='12%', invoice_label='12%'),
            'id_layes_tax_ppn_in': _tax('PPN Masukan 12% (Non-Mewah)', 11.0, 'purchase', ppn, 'ppn_in',
                                        'id_layes_13604_00', description='12%', invoice_label='12%'),
            'id_layes_tax_ppn_in_lux': _tax('PPN Masukan 12% (Mewah)', 12.0, 'purchase', ppn_lux, 'ppn_in',
                                            'id_layes_13604_00', description='12%', invoice_label='12%'),
            # PPh dipotong pelanggan atas penjualan jasa -> kredit pajak (Uang Muka Pajak PPh 23)
            'id_layes_tax_pph23_sale': _tax('PPh 23 Dipotong Pelanggan (2%)', -2.0, 'sale', pph, 'pph23',
                                            'id_layes_13602_00'),
            # PPh yang kita potong dari pemasok -> hutang pajak
            'id_layes_tax_pph21': _tax('PPh 21 (5%)', -5.0, 'purchase', pph, 'pph21', 'id_layes_22000_00'),
            'id_layes_tax_pph22': _tax('PPh 22 (1,5%)', -1.5, 'purchase', pph, 'pph22', 'id_layes_22106_00'),
            'id_layes_tax_pph23': _tax('PPh 23 Jasa (2%)', -2.0, 'purchase', pph, 'pph23', 'id_layes_22101_00'),
            'id_layes_tax_pph4_2': _tax('PPh Pasal 4(2) Sewa (10%)', -10.0, 'purchase', pph, 'pph4_2',
                                        'id_layes_22105_00'),
            'id_layes_tax_pph26': _tax('PPh 26 (20%)', -20.0, 'purchase', pph, 'pph26', 'id_layes_22107_00'),
        }
