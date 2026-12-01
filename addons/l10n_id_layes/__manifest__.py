# -*- coding: utf-8 -*-
{
    'name': 'Indonesia - Akuntansi Layes',
    'version': '20.0.2.0.0',
    'category': 'Accounting/Localizations/Account Charts',
    'countries': ['id'],
    'summary': 'Akuntansi Indonesia ala "Software Akuntansi Excel 2.0": COA, PPN 12%, PPh, laporan',
    'description': """
Lokalisasi Akuntansi Indonesia (Layes) - Fase 1
================================================
Lihat docs/desain-sistem-akuntansi-odoo.md.

* Bagan Akun dari COA Excel + Kategori Laporan (Kategori 1/2)
* PPN 12% (DPP Nilai Lain 11/12 & barang mewah), PPh 21/22/23/26/4(2), PPh 23 dipotong pelanggan
* Neraca & Laba Rugi per bulan (Jan s.d. bulan berjalan, total tahun, tahun lalu), Buku Besar
* Neraca Saldo, Kartu & Aging Piutang/Hutang, Rekap PPN (pivot)
* Cetak Voucher Kas/Bank (CBRV/CBPV) & Kwitansi dengan terbilang
* e-Faktur memakai modul bawaan l10n_id_efaktur_coretax
    """,
    'author': 'Layes',
    'website': 'https://www.example.com',
    'license': 'LGPL-3',
    'depends': [
        'account',
        'l10n_id_efaktur_coretax',  # e-Faktur Coretax bawaan (menggantikan ekspor CSV lama)
    ],
    'data': [
        'security/ir.access.csv',
        'data/report_category_data.xml',
        'views/report_category_views.xml',
        'views/res_config_settings_views.xml',
        'views/res_partner_views.xml',
        'views/account_tax_views.xml',
        'views/report_pivot_actions.xml',
        'wizard/general_ledger_views.xml',
        'wizard/financial_report_views.xml',
        'report/report_templates.xml',
        'report/cash_voucher_templates.xml',
    ],
    'demo': [],
    'installable': True,
    'application': False,
    'auto_install': False,
}
