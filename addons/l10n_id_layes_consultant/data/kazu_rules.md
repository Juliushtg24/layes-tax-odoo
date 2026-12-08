# Aturan aplikasi untuk Kazu AI (tool get_rules)
#
# Satu bagian per "## <topik>". Hanya aturan yang dipakai kode aplikasi, dicocokkan dengan kode pada 8 Desember 2026.
# Mengubah perhitungan di kode berarti mengubah bagian di sini juga. Aturan pajak bisa berubah: konfirmasi ke konsultan
# pajak sebelum mengubahnya.

## tenggat
Sumber: OBLIGATIONS di controllers/api.py (PMK 81/2024).
- Semua tenggat jatuh di bulan setelah masa pajak, kecuali SPT Tahunan.
- PPN: setor dan lapor paling lambat akhir bulan berikutnya.
- PPh 21, PPh 23, PPh 4(2), PPh 22, PPh 15, PPh 26: setor tanggal 15, lapor SPT Masa tanggal 20 bulan berikutnya.
- PPh 25 dan PPh Final UMKM: setor tanggal 15; tidak ada SPT Masa terpisah (setoran ber-NTPN dianggap sudah lapor).
- SPT Tahunan: badan 4 bulan setelah akhir tahun buku, orang pribadi 3 bulan.
- Tenggat yang jatuh di Sabtu, Minggu, libur nasional atau cuti bersama bergeser ke hari kerja berikutnya. Libur yang
  tanggalnya berubah dan cuti bersama diisi tiap tahun di Odoo.
- Status "segera" = tenggat setor tinggal 7 hari atau kurang.

## status-setor
Sumber: _obligations di controllers/api.py.
- Klien yang dijurnal di aplikasi: status dihitung dari saldo akun hutang pajak di buku besar.
- Klien yang datanya diimpor: status mengikuti catatan staf; nominalnya tidak diketahui (bukan Rp 0).
- Status setor: terlambat (lewat tenggat atau ada tunggakan masa sebelumnya), segera (tenggat 7 hari atau kurang),
  belum (masih ada sisa, tenggat belum dekat), lunas, nihil (tidak ada pajak terutang). Terlambat, segera dan belum
  sama-sama berarti belum disetor.
- Masa sebelum tanggal "lapor SPT dipantau sejak" milik klien tidak dihitung terlambat lapor.

## ppn
Sumber: controllers/api.py, rekon PPN.
- Sisa PPN yang harus disetor = PPN Keluaran dikurangi PPN Masukan yang belum dikompensasikan, bukan saldo bruto akun
  PPN Keluaran.
- PPN hanya muncul untuk klien PKP.
- Rekon PPN menandai PPN Masukan yang fakturnya lewat 3 masa: tidak bisa dikreditkan.
- Nomor faktur pajak Coretax 17 digit.

## pph21
Sumber: l10n_id_layes_payroll/models/payroll.py.
- PPh 21 bulanan memakai tarif efektif rata-rata (TER, PP 58/2023). Di masa terakhir tahun (atau masa terakhir
  karyawan) dihitung ulang setahun dengan tarif Pasal 17, dikurangi PPh 21 yang sudah dipotong.
- Kategori TER: A = TK/0, TK/1, K/0; B = TK/2, TK/3, K/1, K/2; C = K/3.
- PTKP setahun (PMK 101/2016): TK/0 Rp 54.000.000, TK/1 Rp 58.500.000, TK/2 Rp 63.000.000, TK/3 Rp 67.500.000,
  K/0 Rp 58.500.000, K/1 Rp 63.000.000, K/2 Rp 67.500.000, K/3 Rp 72.000.000.
- Tarif Pasal 17 ayat (1) huruf a: 5% sampai Rp 60 juta, 15% sampai Rp 250 juta, 25% sampai Rp 500 juta, 30% sampai
  Rp 5 miliar, 35% di atasnya.
- Desember atau masa terakhir karyawan memakai bukti potong A1, bukan BPMP.

## pph-badan
Sumber: l10n_id_layes/wizard/financial_report.py (laporan Koreksi Fiskal & PPh Badan).
- Tarif PPh badan 22% (Pasal 17 ayat (1) huruf b).
- Fasilitas Pasal 31E: omzet sampai Rp 50 miliar mendapat pengurangan 50% tarif atas bagian penghasilan kena pajak
  yang sebanding dengan omzet Rp 4,8 miliar.
- PPh Final UMKM 0,5% dari omzet bulanan (PP 55/2022).
- Koreksi fiskal otomatis membandingkan penyusutan komersial yang sudah diposting dengan penyusutan fiskal setahun
  penuh: selisihnya menyesatkan sebelum penyusutan tahun itu selesai diposting.

## spt-tahunan
Sumber: controllers/api.py.
- PPh 22, PPh 15, PPh 26 dan SPT Tahunan muncul di masa terakhir tahun buku.
- SPT Tahunan yang belum dilapor tetap tampil di masa berikutnya.

## coretax
Sumber: frontend/CLAUDE.md, docs/prd-coretax.md.
- Belum ada catatan bahwa XML e-Faktur / e-Bupot dari aplikasi berhasil diimpor ke Coretax; jangan mengatakan ke
  klien bahwa fitur ini sudah pasti berfungsi.
- NPWP di Coretax 16 digit. e-Bupot mengubah NPWP lama 15 digit menjadi "0" + 15 digit; e-Faktur menolaknya, jadi
  data mitra harus diperbaiki.
- BPPU (PPh 23 dan 4(2)) dibuat dari tagihan pembelian yang sudah diposting; BPMP (PPh 21 bulanan) dari slip gaji
  yang sudah diposting.
