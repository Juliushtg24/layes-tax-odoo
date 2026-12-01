# -*- coding: utf-8 -*-
{
    'name': 'Indonesia - Akuntansi Layes: API Konsultan',
    'version': '20.0.1.0.0',
    'category': 'Accounting/Localizations',
    'countries': ['id'],
    'summary': 'JSON API untuk frontend konsultan pajak multi-klien (satu company = satu klien)',
    'description': """
API Konsultan Pajak
===================
Controller JSON (type="json2", login session Odoo) untuk aplikasi React di folder frontend/:

* Daftar klien yang boleh diakses konsultan + status kewajiban pajak masa (PPN, PPh 21, PPh 23, PPh 4(2))
* Ringkasan klien, Rekap PPN (lebih bayar dibawa), Rekap PPh 21, Daftar Kredit Pajak
* Laporan keuangan dari wizard l10n_id_layes (layar/PDF/Excel), Neraca Saldo, Buku Besar
* Koreksi fiskal: lihat, tambah, ubah, hapus, hitung otomatis

Lihat docs/api-konsultan.md.
    """,
    'author': 'Layes',
    'license': 'LGPL-3',
    'depends': ['l10n_id_layes', 'resource'],  # resource: hari libur untuk menggeser tenggat pajak
    'data': [],
    'installable': True,
    'application': False,
}
