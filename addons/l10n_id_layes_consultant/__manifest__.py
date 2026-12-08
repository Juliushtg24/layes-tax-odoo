# -*- coding: utf-8 -*-
{
    'name': 'Indonesia - Akuntansi Layes: API Konsultan',
    'version': '20.0.1.13.0',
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
* Pajak yang ditangani per klien per masa, akun & login klien (password terenkripsi), dokumen perusahaan
* Koreksi fiskal, tutup buku (lock date), catatan tim per klien
* Coretax: XML e-Faktur (modul bawaan l10n_id_efaktur_coretax), XML e-Bupot BPPU & BPMP, XML retur pajak masukan,
  nomor faktur & bukti potong Coretax, rekonsiliasi PPN
* Data induk dari frontend: mitra, produk/jasa, pilihan form; hapus dokumen draft
* Dokumen dari frontend: faktur, tagihan, retur, jurnal kas/bank & umum (pratinjau pajak Odoo), pembayaran
* Proses bulanan dari frontend: aset tetap (buat dari tagihan, konfirmasi, lepas), karyawan, batch gaji
* Impor Excel (faktur, tagihan, kas, jurnal/saldo awal): templat per klien, periksa dulu, simpan sebagai draft
* Asisten AI (Anthropic atau OpenAI, opsional): baca bukti lapor SPT untuk mengisi form, draf pesan pengingat ke klien. Butuh paket
  python `anthropic`/`openai` (Dockerfile) dan ANTHROPIC_API_KEY atau OPENAI_API_KEY; tanpa itu fitur AI mati.
  Setiap permintaan dicatat (l10n_id_layes.ai.log) dengan batas harian per staf; riwayat di GET /ai/history.
* Kazu AI: chatbot akuntan untuk staf (OpenAI, function tools di atas endpoint yang sama, hanya baca + tautan),
  percakapan tersimpan, bisa dimatikan lewat GET/PATCH /ai/settings. Lihat docs/prd-asisten-chat.md.

Lihat docs/api-konsultan.md.
    """,
    'author': 'Layes',
    'license': 'LGPL-3',
    # resource: hari libur untuk menggeser tenggat pajak; auth_signup: tautan masuk direktur/PIC klien
    'depends': ['l10n_id_layes', 'resource', 'auth_signup'],
    'data': ['security/ir.access.csv', 'data/service_data.xml'],
    'installable': True,
    'application': False,
}
