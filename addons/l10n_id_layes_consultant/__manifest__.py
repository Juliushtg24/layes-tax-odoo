# -*- coding: utf-8 -*-
{
    'name': 'Indonesia - Akuntansi Layes: API Konsultan',
    'version': '20.0.1.1.0',
    'category': 'Accounting/Localizations',
    'countries': ['id'],
    'summary': 'JSON API untuk frontend konsultan pajak multi-klien (satu company = satu klien)',
    'description': """
API Konsultan Pajak
===================
Controller JSON (type="json2", login session Odoo) untuk aplikasi React konsultan (folder frontend/):

* Daftar klien yang boleh diakses konsultan + status setor dan lapor kewajiban pajak masa
  (PPN, PPh 21, PPh 23, PPh 4(2))
* Checklist lapor SPT Masa (tanggal lapor, nomor BPE, NTPN, bukti lapor)
* Ringkasan klien, Rekap PPN (lebih bayar dibawa), Rekap PPh 21, PPh 21 per karyawan + 1721-A1, Kredit Pajak
* Laporan keuangan (layar/PDF/Excel), Neraca Saldo, Buku Besar, umur piutang & hutang, daftar aset & penyusutan
  komersial vs fiskal, daftar dokumen draft & terbaru
* Koreksi fiskal, tutup buku (lock date), catatan tim per klien

Lihat docs/api-konsultan.md.
    """,
    'author': 'Layes',
    'license': 'LGPL-3',
    'depends': ['l10n_id_layes', 'resource'],  # resource: hari libur untuk menggeser tenggat pajak
    'data': ['security/ir.access.csv'],
    'installable': True,
    'application': False,
}
