# -*- coding: utf-8 -*-
{
    'name': 'Indonesia - Penggajian Layes',
    'version': '20.0.1.0.0',
    'category': 'Human Resources',
    'countries': ['id'],
    'summary': 'Penggajian ala "Software Akuntansi Excel 2.0": PPh 21 TER, BPJS, slip gaji, jurnal gaji',
    'description': """
Penggajian (Fase 4, lihat docs/desain-sistem-akuntansi-odoo.md)
================================================================
* Komponen gaji (penghasilan & potongan) dengan akun dari COA Excel (sheet p2)
* Batch gaji bulanan -> slip per karyawan -> satu jurnal gaji (Dr biaya per cost center / Cr Hutang PPh 21,
  Hutang BPJS, Accrued Gaji)
* PPh 21 TER kategori A/B/C (PP 58/2023) Jan-Nov, Pasal 17 setahun di masa pajak terakhir (PMK 168/2023)
* BPJS Kesehatan, JHT, JP, JKK, JKM
* Slip gaji (PDF), rekap PPh 21 bulanan (sheet p1)

Data gaji hanya terlihat oleh grup HR Administrator.
    """,
    'author': 'Layes',
    'license': 'LGPL-3',
    'depends': ['hr', 'l10n_id_layes'],
    'data': [
        'security/ir.access.csv',
        'data/l10n_id_layes.pph21.ter.csv',
        'views/payroll_views.xml',
        'report/payslip_report.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': False,
}
