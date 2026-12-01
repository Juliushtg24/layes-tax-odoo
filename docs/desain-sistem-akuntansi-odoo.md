# Desain Sistem: Akuntansi Layes di Odoo 20

**Sumber analisis:** `docs/Software Akuntansi Excel Versi 2.0.xlsm`
**Platform target:** Odoo 20 Community (Docker `odoo:20`) + modul kustom `l10n_id_layes`
**Tanggal:** 1 Desember 2026
**Status:** Draf untuk review

---

## 1. Ringkasan

File Excel "Software Akuntansi Excel Versi 2.0" adalah sistem akuntansi lengkap untuk perusahaan dagang + perakitan dengan beberapa cost center (cabang/gudang). Di balik 106 sheet-nya, arsitekturnya sederhana:

1. **Input** di tabel transaksi per modul (Penjualan, Pembelian, Kas Masuk/Keluar, Jurnal Umum, Persediaan, Assembly, Aset Tetap, Gaji).
2. **Power Query** (39 query) memecah setiap transaksi menjadi baris Debit/Kredit dengan aturan akun yang tetap.
3. Semua baris digabung ke satu tabel buku besar **`AppendJurnalTRX`**.
4. **Pivot dan SUMIF** di atas buku besar itu menghasilkan semua laporan.

Pola ini sama dengan cara kerja Odoo: dokumen bisnis (invoice, pembayaran, pergerakan stok) otomatis membentuk jurnal (`account.move`) dengan aturan akun dari konfigurasi. Jadi sistem ini **dibangun di atas modul standar Odoo, bukan ditulis ulang dari nol.** Pekerjaan kustom difokuskan pada empat area yang tidak tersedia di Odoo Community:

| Area | Alasan kustom |
|---|---|
| Laporan keuangan (Neraca, Laba Rugi, Neraca Saldo, Buku Besar, Arus Kas, Rasio, aging piutang/hutang) | `account_reports` hanya ada di Enterprise |
| Aset tetap & penyusutan | `account_asset` hanya ada di Enterprise |
| Penggajian & PPh 21 | `hr_payroll` hanya ada di Enterprise |
| Laporan pajak Indonesia (Hutang PPN, PPh Final, koreksi fiskal) | Tidak ada di modul inti mana pun |

Rekomendasi utama:
- Bangun bertahap dalam **4 fase**, dimulai dari buku besar + penjualan/pembelian + kas/bank (Fase 1).
- Gunakan **data contoh di Excel itu sendiri sebagai kunci jawaban**: 2.855 baris jurnal, sudah seimbang, 2022–2024. Sistem dinyatakan lulus kalau Neraca Saldo per akun per bulan di Odoo sama dengan di Excel.

---

## 2. Analisis File Excel

### 2.1 Inventaris modul

| Kelompok | Sheet | Fungsi |
|---|---|---|
| Pengaturan | Dashboard, Cover, UserGuide | Nama perusahaan, tanggal periode buku, menu navigasi |
| Master data | COA, Customer, Vendor, Product, Emlployee, Lokasi | Bagan akun (113 baris), mitra, produk (Merchandise / Assembly / Raw Material / Services), karyawan, cost center |
| Saldo awal | SA_Hutang, SA_Piutang, SA_Persediaan, SA_Bank, kolom Saldo Awal di COA | Saldo pembukaan per akun, per mitra, per barang |
| Transaksi | Penjualan, Pembelian, Kas Masuk, Kas Keluar, Jurnal Umum | Input harian |
| Persediaan | Transfer AG, Adjustment, Assembly, AssemblyEntry, BillOfMaterial, COGS Calculation, JurnalCOGS | Transfer antar cost center, stock opname, perakitan, rekalkulasi HPP |
| Aset tetap | FA Register, FA Jurnal | Daftar aset, metode Garis Lurus / Saldo Menurun, jurnal penyusutan bulanan |
| Penggajian | p1–p9, Gaji, Bonus, THR, T_* (8 tunjangan), Pot_* (7 potongan), PotPPh21, Slip Gaji, sheet tersembunyi 1–12 | Komponen gaji bulanan, PPh 21 per bulan, slip gaji, jurnal gaji |
| Pajak | Hutang PPN, Hutang PPh Final, P251–P257 | Rekap PPN bulanan dengan Lebih Bayar dibawa ke bulan berikutnya, PPh Final 0,5% dari omzet, SPT Tahunan 1771 + koreksi fiskal + daftar kredit PPh 22/23/25 |
| Laporan | Neraca, RugiLaba, Trial Balance, Buku Besar, Laporan Modal, Laporan Arus Kas, Ratio, KartuPiutang, Kartu Hutang, KartuStok (all) | Laporan bulanan Jan–Des + total tahun + tahun lalu |
| Analitik | B1–B11 (pivot + slicer + chart) | LR per cost center, stok per cost center/barang, dashboard penjualan & pembelian, aging piutang/hutang, kas & bank |
| Dokumen cetak | Invoice, Surat Jalan, Kwitansi, CBRV, CBPV | Faktur, surat jalan, kwitansi dengan terbilang, voucher penerimaan/pengeluaran kas-bank |

### 2.2 Aturan posting (diekstrak dari kode Power Query)

Ini adalah inti logika akuntansi Excel. Tabel ini menjadi spesifikasi konfigurasi akun di Odoo.

| Transaksi Excel | Debit | Kredit | Catatan |
|---|---|---|---|
| **Penjualan** (barang) | Piutang Usaha (Total Tagihan); Diskon Penjualan (Diskon); HPP (Std Cost) | Penjualan (Total); Hutang PPN (PPN); Inventory (Std Cost) | Juga posting PPh 23 dipotong pelanggan → Dr Uang Muka Pajak PPh 23 |
| **Penjualan Jasa** | Piutang Usaha; Uang Muka Pajak PPh 23 | Pendapatan Jasa; Hutang PPN | Tanpa HPP |
| **Retur Penjualan** | (kebalikan penjualan) | | Diisi dengan nilai negatif |
| **Sample / Extra** | HPP; Piutang Usaha | Sample; Inventory | Barang keluar tanpa pendapatan |
| **Pembelian** (barang) | Inventory (Total); Hutang PPN (PPN) | Hutang Usaha (Total Tagihan); Hutang PPh 23 | PPN masukan **dinettokan** di akun Hutang PPN |
| **Pembelian Biaya** | Akun biaya pilihan (`COA Expenses`); Hutang PPN | Hutang Usaha; Hutang PPh 23 | Pembelian non-persediaan |
| **Kas Masuk** | Akun kas/bank | Akun yang dipilih di kolom "Kode Transaksi" | Kolom "Kode Transaksi" sebenarnya adalah akun lawan |
| **Kas Keluar** | Akun yang dipilih | Akun kas/bank | Termasuk pembayaran hutang, setoran PPN, pembelian aset |
| **Jurnal Umum** | bebas | bebas | Ada validasi "Jurnal Tidak Balance" |
| **Adjustment** (stok) | Inventory | Inventory Adjustment | Qty in/out × unit cost |
| **Transfer AG** | Inventory (cost center tujuan) | Inventory (cost center asal) | Hanya memindahkan saldo antar cost center |
| **Assembly** | Inventory (barang jadi) | Inventory (bahan baku); Factory Overhead | Berdasarkan Bill of Material |
| **Jurnal COGS** | HPP / Inventory | Inventory / HPP | Koreksi periodik dari standard cost ke biaya rata-rata |
| **Penyusutan** | Beban Penyusutan | Akumulasi Penyusutan | Bulanan dari FA Register |
| **Jurnal Gaji** | Salary, Bonus&THR, Food&transport, Medical, … | Hutang PPh 21; Accrued Gaji | Akhir bulan |
| **Saldo Awal** | per akun / per mitra / per barang | | Dari sheet SA_* dan kolom Saldo Awal COA |

Status `HOLD` di Penjualan/Pembelian mengecualikan baris dari posting. Di Odoo ini sama dengan dokumen berstatus **Draft**.

### 2.3 Volume data contoh

- 2.855 baris jurnal, periode 1 Jan 2022 – 31 Des 2024, **total Debit = Kredit = Rp 4.683.547.020**.
- 3 cost center di data jurnal (JKT Sunter, JKT Cengkareng, SBY Gubeng). Master Lokasi berisi cost center lain (LPP Cikarang, KRW Karawang).
- Komposisi: Penjualan 2.682 baris (±447 transaksi × 6 baris), Pembelian 81, Assembly 24, Gaji 12, lainnya < 10 per jenis.

### 2.4 Kelemahan Excel yang harus diperbaiki, bukan ditiru

| # | Masalah | Dampak | Penanganan di Odoo |
|---|---|---|---|
| 1 | Jurnal menautkan akun lewat **nama**, bukan kode (`COA Transaksi = "Hutang PPN"`) | Ganti nama akun → jurnal putus. Sudah ada ketidakcocokan huruf: query memakai "Uang Muka Pajak - Pph 23", COA memakai "PPh 23" | Relasi `account_id` (ID internal), nama bebas diubah |
| 2 | **Kode akun ganda**: `12501-00` (2 akun), `22101-00` (Hutang PPh 23 *dan* Hutang PPN), `50100-01`, `69060-00` | Laporan per kode salah jumlah | Odoo menolak kode ganda per perusahaan; dibersihkan saat migrasi (§6.3) |
| 3 | 8 akun berbeda bernama "Diskon Penjualan" (40020-01 s.d. 40030-04), padahal kategorinya Penjualan Makanan / Tax / Servise | Sisa template lama, membingungkan | Ditinjau bersama akuntan, diberi nama yang benar atau diarsipkan |
| 4 | PPN Masukan dan Keluaran dinettokan di **satu akun** "Hutang PPN"; tidak ada akun PPN Masukan | Tidak bisa merekonsiliasi PPN masukan per faktur, menyulitkan SPT Masa PPN | Akun terpisah PPN Masukan (aset) dan PPN Keluaran (kewajiban) + jurnal kompensasi bulanan |
| 5 | HPP diposting dengan **standard cost**, lalu dikoreksi manual lewat "Jurnal COGS" | Laba bulanan tidak akurat sampai koreksi dijalankan | Valuasi persediaan otomatis Odoo (AVCO), lihat §5.4 |
| 6 | PPh 21 memakai metode lama (tabel PTKP PMK 101/2016, tarif progresif bulanan) | Sejak 1 Jan 2024 berlaku **TER** (PP 58/2023, PMK 168/2023) | Modul penggajian memakai TER untuk Jan–Nov + perhitungan tahunan Pasal 17 di Desember |
| 7 | Tarif PPN diketik bebas per baris (`PPn%`) | Salah ketik tidak tertangkap | Pajak sebagai master data (`account.tax`), dipilih dari daftar |
| 8 | Tidak ada kunci periode, jejak audit, atau hak akses | Data periode lalu bisa berubah diam-diam | Lock date, chatter/audit log, grup akses Odoo |
| 9 | Satu pengguna, refresh Power Query lambat (file 3,4 MB, cache pivot 860 KB) | Tidak bisa dipakai bersamaan oleh beberapa staf | Odoo multi-user berbasis web |
| 10 | Nomor dokumen diketik manual (INV100004, LBM10001, CBPV10003) | Bisa ganda atau loncat | Penomoran otomatis per jurnal (`ir.sequence`) |

---

## 3. Kebutuhan

### 3.1 Kebutuhan fungsional

**F1 – Buku besar & COA**
- Bagan akun mengikuti COA Excel (± 110 akun setelah dibersihkan), dengan pengelompokan **Kategori 1** (mis. "1. Aktiva Lancar") dan **Kategori 2** (mis. "1.2 Bank") untuk penyusunan laporan.
- Jurnal umum manual dengan validasi seimbang.
- Saldo awal per akun, per pelanggan/pemasok (per invoice), dan per barang (qty + nilai).

**F2 – Penjualan**
- Transaksi: Penjualan, Retur Penjualan, Penjualan Jasa, Sample/Extra.
- Field: tanggal, jatuh tempo, cost center, salesman, pelanggan, barang, qty, harga, diskon (Rp), PPN, PPh 23 dipotong pelanggan.
- Cetak: Invoice, Surat Jalan, Kwitansi dengan terbilang.

**F3 – Pembelian**
- Transaksi: Pembelian (barang persediaan), Retur Pembelian, Pembelian Biaya (dengan akun biaya pilihan).
- PPN Masukan, PPh 23 dipotong.

**F4 – Kas & Bank**
- Voucher Kas Masuk dan Kas Keluar dengan akun lawan bebas, cost center, salesman, referensi.
- Pelunasan piutang/hutang terhubung ke invoice (agar aging benar).
- Cetak CBRV (Cash Bank Receipt Voucher) dan CBPV (Cash Bank Payment Voucher).

**F5 – Persediaan**
- Kartu stok per barang per cost center (saldo awal, pembelian, penjualan, sample, adjustment, assembly, saldo akhir; qty & nilai).
- Transfer barang antar cost center, stock opname / adjustment.
- Perakitan berdasarkan Bill of Material, dengan biaya overhead.

**F6 – Aset tetap**
- Register aset: tanggal perolehan, mulai susut, harga, metode (Garis Lurus / Saldo Menurun), masa manfaat, nilai residu.
- Jurnal penyusutan bulanan otomatis.

**F7 – Penggajian**
- Data karyawan (lokasi, divisi, jabatan, L/P, status PTKP TK/0–K/3, NPWP).
- Komponen bulanan: Gaji, Bonus, THR, 8 tunjangan, 7 potongan (PPh 21, pinjaman, kasbon, lain-lain).
- PPh 21 bulanan, slip gaji, jurnal gaji.

**F8 – Pajak**
- Rekap Hutang PPN bulanan (Masukan, Keluaran, Lebih/Kurang Bayar, dibawa ke bulan berikutnya, jatuh tempo).
- PPh Final 0,5% dari omzet bulanan (jika perusahaan memakai skema UMKM).
- Daftar kredit pajak PPh 22/23/25.
- Neraca & Laba Rugi komersial vs fiskal (koreksi fiskal) sebagai lampiran SPT 1771.
- e-Faktur Coretax.

**F9 – Laporan**
- Neraca dan Laba Rugi per bulan (Jan–Des) + total tahun berjalan + tahun lalu.
- Neraca Saldo per bulan, Buku Besar per akun, Laporan Perubahan Modal, Arus Kas (metode tidak langsung), Rasio Keuangan (likuiditas, leverage, dst.).
- Laba Rugi per cost center.
- Kartu & aging piutang, kartu & aging hutang.
- Dashboard penjualan dan pembelian (tren harian, per pelanggan/pemasok, per produk).
- Ekspor PDF dan Excel.

### 3.2 Kebutuhan non-fungsional

| Aspek | Target | Dasar |
|---|---|---|
| Pengguna bersamaan | 5–15 | Ukuran tim akuntansi UKM; Excel hanya 1 |
| Volume | ±1.000 jurnal/tahun pada data contoh; desain untuk 100× (±100 ribu baris jurnal/tahun) | Data contoh 2.855 baris / 3 tahun |
| Waktu laporan | Neraca/LR 1 tahun < 3 detik | Query `_read_group` di PostgreSQL |
| Ketersediaan | Jam kerja; RPO 24 jam, RTO 4 jam | Backup harian |
| Audit | Setiap perubahan dokumen terposting tercatat; periode dapat dikunci | Kebutuhan audit eksternal |
| Bahasa | Antarmuka & laporan Bahasa Indonesia; format Rp, tanggal dd/mm/yyyy | Pengguna lokal |

### 3.3 Batasan

- **Odoo 20 Community**, bukan Enterprise. Modul yang tidak tersedia: `account_reports`, `account_asset`, `hr_payroll`, `account_budget`.
- Sudah berjalan di Docker (`odoo:20` + `postgres:16`). Modul `l10n_id_layes` sudah terpasang dan lulus uji di Odoo 20.
- Odoo otomatis memasang `l10n_id` + `l10n_id_efaktur_coretax` untuk perusahaan Indonesia.
- Regulasi pajak berubah cukup sering. Setiap angka tarif di dokumen ini **wajib dikonfirmasi konsultan pajak** sebelum go-live (§9).

---

## 4. Desain Tingkat Tinggi

### 4.1 Pemetaan modul Excel → Odoo

| Excel | Odoo 20 Community | Kustomisasi |
|---|---|---|
| COA, Kategori 1/2 | `account` (account.account) + template di `l10n_id_layes` | COA Excel menggantikan COA 6 digit yang sekarang; field kategori laporan |
| Customer, Vendor | `res.partner` | Field NPWP/NIK/PKP sudah ada di `l10n_id_layes` |
| Product (Item Type) | `product.template` + kategori produk | Merchandise/Raw Material = barang stok, Assembly = barang dengan BoM, Services = jasa |
| Emlployee | `hr.employee` | Field PTKP, NPWP, WNI/WNA |
| Lokasi / Cost Center | `stock.warehouse` + `account.analytic.account` (rencana analitik "Cost Center") | Satu cost center = satu gudang + satu akun analitik |
| Salesman | `user_id` di Sales Order / Invoice | — |
| Penjualan, Retur | `sale` + `account.move` (out_invoice / out_refund) | Pajak PPh 23 sisi penjualan |
| Sample / Extra | `stock.picking` dengan tipe operasi "Sample" | Valuasi ke akun Sample (62020-00) |
| Pembelian, Retur, Pembelian Biaya | `purchase` + `account.move` (in_invoice / in_refund) | — |
| Kas Masuk / Kas Keluar | **Model baru** `layes.cash.voucher` → `account.move` di jurnal kas/bank | Cetak CBRV/CBPV |
| Jurnal Umum | `account.move` (entry) | — |
| Transfer AG, Adjustment | `stock` (transfer antar gudang, inventory adjustment) | — |
| Assembly, BillOfMaterial | `mrp` + `mrp_account` | Overhead ke Factory Overhead (perlu spike, §8) |
| JurnalCOGS | Valuasi persediaan otomatis `stock_account` | Tidak perlu lagi |
| FA Register, FA Jurnal | **Modul baru** `layes_fixed_asset` | Seluruhnya kustom |
| Payroll (p1–p9, Gaji, …) | `hr` + **modul baru** `layes_payroll_id` | Seluruhnya kustom |
| Hutang PPN, PPh Final, P251–P257 | **Modul baru** `layes_tax_id` | Seluruhnya kustom |
| e-Faktur | `l10n_id_efaktur_coretax` (bawaan) | Tidak perlu modul sendiri |
| Neraca, RugiLaba, TB, Buku Besar, Modal, Arus Kas, Ratio | **Modul baru** `layes_accounting_reports` | Dikembangkan dari wizard yang sudah ada |
| B1–B11 (pivot & chart) | Pivot/graph view + `spreadsheet_dashboard_account` | Hanya konfigurasi |
| Invoice, Surat Jalan, Kwitansi | QWeb report | Kwitansi + terbilang (`num2words` mendukung `id`, sudah diuji) |

### 4.2 Diagram komponen

```
                         ┌───────────────────────────────┐
                         │        Browser (staf)          │
                         └───────────────┬───────────────┘
                                         │ HTTPS
                         ┌───────────────▼───────────────┐
                         │   Reverse proxy (nginx/Caddy)  │
                         └───────────────┬───────────────┘
                                         │
┌────────────────────────────────────────▼────────────────────────────────────────┐
│                              Odoo 20 Community                                   │
│                                                                                  │
│  ┌─────────────── Modul inti Odoo ───────────────┐  ┌──── Modul kustom ────────┐ │
│  │ sale  purchase  stock  stock_account  mrp     │  │ l10n_id_layes            │ │
│  │ mrp_account  account  analytic  hr            │  │   COA, pajak, NPWP/PKP   │ │
│  │ l10n_id  l10n_id_efaktur_coretax              │  │ layes_cash_voucher       │ │
│  │ spreadsheet_dashboard_account                 │  │ layes_accounting_reports │ │
│  └───────────────────────┬───────────────────────┘  │ layes_fixed_asset        │ │
│                          │                          │ layes_payroll_id         │ │
│                          │                          │ layes_tax_id             │ │
│                          │                          └────────────┬─────────────┘ │
│                          ▼                                       ▼               │
│            ┌────────────────────────────────────────────────────────────┐        │
│            │  account.move / account.move.line  (= AppendJurnalTRX)      │        │
│            │  + analytic_distribution (= Cost Center)                    │        │
│            └────────────────────────────────────────────────────────────┘        │
└────────────────────────────────────────┬────────────────────────────────────────┘
                                         │
                         ┌───────────────▼───────────────┐
                         │   PostgreSQL 16 + filestore    │──► backup harian (off-site)
                         └───────────────────────────────┘
```

### 4.3 Alur data: dari dokumen ke laporan

```
 Excel                                   Odoo
 ─────                                   ────
 Baris di tabel Penjualan        ──►     Sales Order ─► Delivery ─► Invoice (Posted)
 Power Query "(Sales)",                   │
 "(PPN)", "(Piutang)", "(COGS)" ──►       ▼ otomatis saat Posting
                                         account.move.line:
                                           Dr Piutang Usaha     (receivable partner)
                                           Dr Diskon Penjualan  (discount allocation)
                                           Cr Penjualan         (akun pendapatan produk)
                                           Cr PPN Keluaran      (repartition pajak)
                                           Dr HPP / Cr Inventory (valuasi stok)
 AppendJurnalTRX                 ──►     tabel account_move_line
 Pivot / SUMIF                   ──►     _read_group(account, bulan, analytic) di layes_accounting_reports
 Status HOLD                     ──►     state = draft (tidak masuk laporan "Hanya Terposting")
```

---

## 5. Desain Rinci

### 5.1 Bagan akun & struktur laporan

**Keputusan: COA Excel menggantikan COA 6 digit yang sekarang ada di `l10n_id_layes`.** Pengguna sudah mengenal kode dan nama akun Excel, dan semua laporan Excel tersusun atas Kategori 1/Kategori 2. COA saat ini (52 akun) dibuat tanpa acuan Excel.

- Format kode dipertahankan, mis. `10100-00`. Odoo 20 mengizinkan tanda hubung (`ACCOUNT_CODE_REGEX = ^[A-Za-z0-9.-]+$`, sudah diverifikasi).
- Pemetaan `account_type` per Kategori 2:

| Kategori 2 Excel | `account_type` Odoo |
|---|---|
| 1.1 Kas, 1.2 Bank | `asset_cash` |
| 1.3 Piutang Usaha Pihak Ketiga | `asset_receivable` (Piutang Usaha), `asset_current` (lainnya) |
| 1.4 Persediaan | `asset_current` |
| 1.5 Beban Dibayar Dimuka | `asset_prepayments` (sewa, pembelian), `asset_current` (uang muka pajak) |
| 2.0–2.2 Aset Tetap, 2.3 Akumulasi Penyusutan | `asset_fixed` |
| 2.4–2.6 | `asset_non_current` |
| 3.1 Hutang Usaha | `liability_payable` |
| 3.2–3.4 | `liability_current` |
| 3.5 | `liability_non_current` |
| 4.1–4.3 | `equity` |
| 4.4 Laba Ditahan | `equity` + satu akun `equity_unaffected` untuk laba tahun berjalan |
| 5.x Pendapatan | `income` |
| 6.x HPP | `expense_direct_cost` |
| 7.x Biaya Operasional | `expense` (7.5 → `expense_depreciation`) |
| 8.1 Pendapatan Lain | `income_other` |
| 8.2 Biaya Lain, 9.x PPh Badan | `expense` |

**Struktur laporan.** Excel menyusun Neraca/LR dengan `SUMIF` pada Kategori 2. Pilihan implementasinya:

| Opsi | Kelebihan | Kekurangan |
|---|---|---|
| A. `account.group` (grup berdasarkan rentang kode) | Fitur bawaan Odoo | Kategori Excel **tidak konsisten dengan rentang kode**: Hutang Bank (21500) dan Hutang Pajak (22000) sama-sama bernomor "3.3"; HPP Lippo/Karawang memakai kode yang sama |
| **B. Model baru `layes.report.category` (pohon Kategori 1 → 2), many2one di `account.account`** ✅ | Sama persis dengan cara Excel bekerja; akuntan bisa memindahkan akun antar kategori tanpa developer | Satu model + satu field tambahan |

**Rekomendasi: Opsi B.** Kategori disimpan sebagai data, dan laporan menjumlahkan saldo per kategori.

### 5.2 Cost center

Di Excel, "Cost Center" berperan ganda: sebagai **dimensi laporan laba rugi** (B1 – LR per Cost Center) dan sebagai **lokasi gudang** (Transfer AG memindahkan stok antar cost center).

Desain:
- Satu rencana analitik **"Cost Center"**, satu akun analitik per cost center.
- Satu `stock.warehouse` per cost center yang menyimpan stok, dengan field baru `layes_analytic_account_id`.
- **Model distribusi analitik** (`account.analytic.distribution.model`) mengisi cost center otomatis berdasarkan gudang/jurnal/pengguna. Pengguna tetap bisa mengubahnya per baris.
- Baris jurnal valuasi stok (HPP, adjustment) diberi analitik dari gudang asal pergerakan → hook kecil di `stock.move`.
- Field **cost center wajib** pada akun pendapatan & biaya (aturan *applicability* analitik "mandatory"), agar LR per cost center selalu lengkap.

Transfer antar gudang dalam satu perusahaan **tidak membuat jurnal** di Odoo. Ini berbeda dengan Excel (Dr Inventory tujuan / Cr Inventory asal), tapi totalnya sama. Saldo persediaan per cost center diambil dari valuasi stok per gudang, bukan dari buku besar.

### 5.3 Pajak

Tarif berikut mengikuti regulasi yang berlaku per Desember 2026 menurut pemahaman kami, **dan harus dikonfirmasi konsultan pajak**:

| Pajak | Sisi | Tarif / perlakuan | Akun |
|---|---|---|---|
| PPN Keluaran | Penjualan | 12% × DPP Nilai Lain (11/12 dari harga jual) untuk barang/jasa non-mewah (PMK 131/2024) → efektif 11% | Hutang PPN Keluaran (baru) |
| PPN Keluaran barang mewah | Penjualan | 12% × harga jual | sama |
| PPN Masukan | Pembelian | mengikuti faktur pemasok | **PPN Masukan (akun baru, aset)** |
| PPh 23 dipotong pemasok | Pembelian | −2% jasa (sudah ada di modul) | Hutang PPh 23 |
| PPh 23 dipotong pelanggan | Penjualan | −2% (**baru**) | Uang Muka Pajak PPh 23 (13602-00) |
| PPh 4(2), 21, 22, 26 | Pembelian | sudah ada di modul | Hutang PPh masing-masing |
| PPh Final UMKM | Omzet bulanan | 0,5% (PP 55/2022), hanya jika memenuhi syarat & batas waktu | Hutang PPh Final (baru) |

- **Kompensasi PPN bulanan**: wizard di `layes_tax_id` membuat jurnal akhir bulan Dr PPN Keluaran / Cr PPN Masukan / Cr (Dr) Hutang (Lebih Bayar) PPN, mengikuti logika sheet "Hutang PPN" (Lebih Bayar dibawa ke bulan berikutnya).
- **Diskon penjualan** diposting ke akun Diskon Penjualan memakai pengaturan bawaan Odoo `account_discount_income_allocation_id` (sudah diverifikasi ada di Odoo 20), sama seperti Excel.
- **e-Faktur**: gunakan `l10n_id_efaktur_coretax` bawaan Odoo yang menghasilkan XML Coretax. Ekspor CSV kustom dan field `l10n_id_layes_kode_transaksi` di `l10n_id_layes` **dihapus**, karena sekarang menduplikasi fitur bawaan (dua field "Kode Transaksi" muncul di form invoice).

### 5.4 Persediaan & HPP

| Pilihan | Perilaku | Cocok dengan Excel? |
|---|---|---|
| Standard cost + koreksi periodik | Sama dengan Excel saat ini | Ya, tapi mewarisi kelemahan #5 |
| **AVCO, valuasi otomatis** ✅ | HPP = rata-rata bergerak saat barang keluar; tanpa jurnal koreksi | Hasil akhir tahun sama dengan setelah "Jurnal COGS" |
| FIFO | Lapisan biaya | Tidak dipakai Excel |

**Rekomendasi: AVCO.** Excel sudah menghitung "Avg Cost" di Kartu Stok dan mengoreksi HPP ke rata-rata, jadi AVCO adalah hasil akhir yang sama tanpa langkah manual.

Catatan: log Odoo 20 menunjukkan cron *"Account: Inventory Valuation Closing"*, yang berarti mekanisme valuasi berubah dibanding versi lama (ada penutupan valuasi periodik). Pilihan perpetual vs periodik di Odoo 20 **perlu spike 1–2 hari** sebelum Fase 2 (§8).

**Sample/Extra**: tipe operasi stok "Sample" dengan lokasi tujuan virtual yang akun valuasinya = Sample (62020-00). Tidak membuat invoice.

**Assembly**: `mrp` dengan BoM, satu *manufacturing order* per perakitan. Biaya bahan dari BoM, overhead dari biaya *work center* atau biaya tambahan per unit. Pengkreditan overhead ke akun Factory Overhead (50500-00) perlu dibuktikan di spike.

### 5.5 Voucher Kas/Bank (model baru)

Excel memakai satu tabel sederhana: tanggal, akun kas/bank, akun lawan, jumlah, mitra, cost center. `account.payment` di Odoo hanya untuk pelunasan mitra, jadi untuk penerimaan/pengeluaran lain-lain dibuat model ringan:

```
layes.cash.voucher                         layes.cash.voucher.line
─────────────────────                      ─────────────────────────
name          (CBRV/2026/0001, sequence)   voucher_id       → layes.cash.voucher
voucher_type  receipt | payment            account_id       → account.account (akun lawan)
date                                       partner_id       → res.partner
journal_id    → account.journal (cash/bank) name           (keterangan)
partner_id    → res.partner                amount
salesman_id   → res.users                  analytic_distribution (cost center)
reference                                  move_line_id     → account.move.line (opsional:
cheque_no                                                    invoice yang dilunasi)
state         draft | posted | cancel
move_id       → account.move
amount_total  (compute)
amount_text   (terbilang, compute)
```

- **Post**: membuat `account.move` di jurnal kas/bank (Dr kas, Cr akun lawan untuk penerimaan; sebaliknya untuk pengeluaran).
- Jika baris memilih invoice (`move_line_id`), baris jurnalnya **direkonsiliasi** dengan piutang/hutang invoice tersebut, sehingga kartu piutang/hutang dan aging tetap benar. Ini kebutuhan yang tidak terpenuhi di Excel (piutang hanya berkurang lewat SUMIF nama pelanggan).
- Cetak: CBRV, CBPV, Kwitansi (QWeb).

### 5.6 Aset tetap (modul baru `layes_fixed_asset`)

```
layes.asset.category                   layes.asset                          layes.asset.depreciation.line
────────────────────                   ───────────                          ─────────────────────────────
name (Kendaraan, Bangunan, …)          name, category_id                    asset_id
account_asset_id        (15300-00)     acquisition_date                     date (akhir bulan)
account_depreciation_id (16300-00)     depreciation_start_date              amount
account_expense_id      (64040-00)     acquisition_value                    accumulated
method: linear | degressive            salvage_value                        book_value
useful_life_years                      method, useful_life_years, rate      move_id → account.move
fiscal_group (kelompok harta pajak)    analytic_distribution (cost center)  state: draft | posted
                                       state: draft | running | closed | sold
                                       line_ids
```

- Metode **Garis Lurus** dan **Saldo Menurun** (sesuai pilihan di FA Register). Tarif = 1 / masa manfaat (Excel: `100/G5/100`). Saldo Menurun memakai 2× tarif garis lurus.
- **Cron bulanan** memposting baris penyusutan yang jatuh tempo (sama dengan FA Jurnal).
- Penjualan/pelepasan aset → jurnal laba/rugi pelepasan ke `75025-00 PL of Disposal FA`.
- `fiscal_group` menyimpan kelompok harta fiskal untuk koreksi fiskal (§5.8).
- Pembuatan aset dari baris invoice pembelian yang memakai akun aset tetap (tombol "Buat Aset").

### 5.7 Penggajian (modul baru `layes_payroll_id`)

Excel menyimpan setiap komponen sebagai sheet terpisah (Gaji, Bonus, THR, T_Transaport, …) dengan kolom Jan–Des. Di Odoo dinormalisasi:

```
hr.employee (+ layes_ptkp_status, layes_npwp, layes_is_foreigner, layes_ter_category)

layes.payroll.component                layes.payslip                       layes.payslip.line
───────────────────────                ─────────────                       ──────────────────
code (GAJI, BONUS, THR, T_TRANSPORT,   employee_id                         payslip_id
      T_MAKAN, T_PENGOBATAN, T_PAJAK,  period (bulan)                      component_id
      POT_PINJAMAN, POT_KASBON, …)     line_ids                            amount
type: earning | deduction              gross, pph21, net (compute)
taxable (bool)                         state: draft | done
account_id (Salary 60010-00, …)        batch_id → layes.payslip.batch (1 batch = 1 bulan)
```

- **PPh 21** dihitung dengan TER (Tarif Efektif Rata-rata) kategori A/B/C sesuai status PTKP untuk Jan–Nov, dan perhitungan tahunan Pasal 17 dikurangi PPh yang sudah dipotong di Desember atau bulan terakhir bekerja. Tabel TER & PTKP disimpan sebagai **data yang bisa diperbarui**, bukan hard-code, karena peraturannya berubah.
- **Batch bulanan** → satu jurnal: Dr akun biaya per komponen, Cr Hutang PPh 21 (22000-00), Cr Accrued Gaji (22501-00). Ini sama dengan sheet `p2`.
- Cetak slip gaji (QWeb), rekap PPh 21 bulanan (sheet `p1`), dan data untuk bukti potong.
- **Celah dari Excel:** tidak ada BPJS Kesehatan & Ketenagakerjaan. Keduanya wajib secara hukum dan disarankan ditambahkan sebagai komponen di fase ini.

### 5.8 Laporan pajak (modul baru `layes_tax_id`)

| Laporan | Sumber Excel | Implementasi |
|---|---|---|
| Hutang PPN bulanan + Lebih/Kurang Bayar | Hutang PPN | `_read_group` saldo akun PPN per bulan, Lebih Bayar dibawa ke bulan berikutnya, wizard jurnal kompensasi |
| PPh Final 0,5% | Hutang PPh Final | Omzet (akun 5.1 + 5.2) per bulan × tarif yang bisa dikonfigurasi, jatuh tempo tgl 15 bulan berikutnya |
| Daftar kredit PPh 22/23/25 | P255–P257 | Model `layes.tax.credit` (tgl bukti potong, nomor, DPP, jumlah), diisi otomatis dari baris pajak PPh 23 di invoice penjualan |
| Koreksi fiskal | P254, Trial Balance (kolom Fiscal) | Model `layes.fiscal.correction` (akun, tahun, positif/negatif, keterangan) → Neraca & LR komersial vs fiskal |
| SPT 1771 | P251–P253 | **Di luar cakupan sistem**: pelaporan SPT sekarang lewat Coretax. Sistem menyediakan angka lampiran (LR fiskal, daftar kredit pajak, daftar penyusutan) sebagai ekspor Excel |

### 5.9 Laporan keuangan (modul baru `layes_accounting_reports`)

Modul `l10n_id_layes` sekarang sudah punya wizard Neraca/Laba Rugi dan Buku Besar, tetapi strukturnya di-hard-code berdasarkan prefiks kode (`'11'`, `'12'`, …). Desain baru:

- **Mesin laporan tunggal**: input = periode, kolom (per bulan / total tahun / tahun lalu), filter cost center, status entri. Output = baris per kategori (`layes.report.category`) dan per akun, dengan drill-down ke baris jurnal.
- Satu query `_read_group` per laporan: `groupby=['account_id', 'date:month']` (+ analitik untuk per cost center), lalu digabung di Python. Untuk 100 ribu baris/tahun ini tetap di bawah 1 detik di PostgreSQL.
- Laporan: Neraca, Laba Rugi, Neraca Saldo, Buku Besar, Laporan Perubahan Modal, Arus Kas (tidak langsung, dari perubahan saldo kategori seperti di Excel), Rasio Keuangan, LR per Cost Center.
- Output: tampilan di layar (list view), PDF (QWeb), Excel (`xlsxwriter`, sudah dipakai modul).
- Kartu Piutang/Hutang + aging: Odoo 20 Community **tidak** punya Partner Ledger maupun Aged Receivable/Payable (sudah dicek di image `odoo:20`), jadi dibuat di modul ini. Aging dihitung dari `amount_residual` baris piutang/hutang yang belum lunas, dengan bucket per bulan seperti B9/B10 dan bucket umur (0–30, 31–60, 61–90, > 90 hari).
- **Dihapus**: `report/financial_reports.xml` di `l10n_id_layes` mendefinisikan record `account.report` yang hanya bisa ditampilkan oleh `account_reports` (Enterprise), jadi di Community tidak pernah terlihat.

### 5.10 Dashboard (B1–B11)

Tidak perlu kode. Pivot dan graph view bawaan di atas `account.move.line`, `sale.report`, `purchase.report`, dan `stock.quant`/valuasi, disimpan sebagai *favorites* atau sebagai spreadsheet di `spreadsheet_dashboard_account`:

| Excel | Odoo |
|---|---|
| B1 LR per Cost Center | Pivot `account.move.line`: baris = kategori/akun, kolom = cost center |
| B2–B4 Inventory per cost center / barang | Pivot valuasi stok per gudang/produk |
| B5 Dashboard Pembelian, B7 Dashboard Penjualan | Graph `purchase.report` / `sale.report` per hari/mitra/produk |
| B9 Piutang per invoice + aging, B10 Hutang | Laporan aging kustom di `layes_accounting_reports` (§5.9) |
| B11 Kas dan Bank | Pivot saldo akun kas/bank |

### 5.11 Hak akses

| Grup | Hak |
|---|---|
| Staf Penjualan | Buat/edit SO dan invoice draft, lihat pelanggan |
| Staf Pembelian | Buat/edit PO dan tagihan draft |
| Kasir | Voucher kas/bank draft |
| Akuntan | Posting semua dokumen, jurnal umum, aset, laporan |
| Manajer Keuangan | Lock date, kompensasi PPN, koreksi fiskal, penggajian |
| HR/Payroll | Data karyawan, slip gaji (data gaji tidak terlihat oleh grup lain) |

---

## 6. Migrasi dari Excel

### 6.1 Urutan impor

```
1. Cost center  → akun analitik + gudang
2. COA (dibersihkan, §6.3) → template l10n_id_layes
3. Pelanggan, pemasok, produk, karyawan → impor CSV bawaan Odoo
4. Saldo awal:
   a. Akun non-mitra  → satu jurnal pembukaan per cost center
   b. Piutang (SA_Piutang) & Hutang (SA_Hutang) → invoice/tagihan pembukaan per dokumen
      (agar aging dan pelunasan bekerja), lawan akun "Opening Balance"
   c. Persediaan (SA_Persediaan) → inventory adjustment per gudang dengan unit cost
   d. Aset tetap → layes.asset dengan akumulasi penyusutan s.d. tanggal pembukaan
5. Verifikasi: Neraca Saldo pembukaan Odoo = kolom Saldo Awal Excel
```

### 6.2 Skrip

Skrip `odoo shell` di folder `scripts/` (pola yang sudah dipakai proyek ini). Skrip membaca `.xlsm` langsung dengan `openpyxl` dari tabel bernama (`TableCOA`, `TabMasterCustomer19`, `TableSaldoAwalPiutang`, …). Setiap skrip idempoten: dicocokkan lewat kode, bukan nama.

### 6.3 Pembersihan COA (perlu keputusan akuntan)

| Masalah | Usulan |
|---|---|
| `12501-00` dipakai 2 akun (Persediaan AAAAA, BBBBB) | `12501-00`, `12502-00` |
| `22101-00` dipakai Hutang PPh 23 dan Hutang PPN | Hutang PPh 23 `22101-00`; Hutang PPN Keluaran `22103-00` |
| `50100-01` dipakai HPP Lippo dan HPP Karawang | Satu akun HPP; pemisahan Lippo/Karawang lewat cost center |
| `69060-00` dipakai Licences dan Biaya Manajemen | `69060-00`, `69070-00` |
| 8 akun "Diskon Penjualan" (40020-xx, 40030-xx) | Ditinjau: kemungkinan sisa template restoran (Cash/KK/Tax/Servise per outlet) |
| Belum ada PPN Masukan, Hutang PPh Final, Opening Balance | Tambah `13604-00 PPN Masukan`, `22104-00 Hutang PPh Final`, `39999-00 Opening Balance` |
| Akun per mitra (Piutang Kepada PT ABC, Hutang Kepada PT XYZ) | Tidak perlu di Odoo, karena piutang/hutang sudah per mitra. Diarsipkan setelah saldo dipindah |

---

## 7. Keandalan & Operasional

| Aspek | Desain |
|---|---|
| **Kapasitas** | Data contoh ±1.000 jurnal/tahun. Satu server 2 vCPU / 4 GB RAM cukup sampai ±100 ribu baris/tahun dan 15 pengguna. Ubah `workers = 0` di `odoo.conf` menjadi `workers = 3` + `max_cron_threads = 1` untuk produksi |
| **Backup** | `pg_dump` harian + arsip filestore (`odoo-web-data-20`), disimpan off-site, retensi 30 hari. Uji restore tiap bulan |
| **Keamanan** | Ganti `admin_passwd` dan password DB default (`odoo/odoo`) sebelum produksi; `list_db = False`; HTTPS lewat reverse proxy; Postgres tidak di-expose ke host |
| **Kunci periode** | Lock date per bulan setelah tutup buku; pajak dikunci setelah lapor |
| **Monitoring** | Health check `/web/health`, alert disk & backup gagal, log error Odoo |
| **Upgrade** | Odoo rilis versi mayor tiap tahun. Modul kustom diuji ulang terhadap image baru sebelum upgrade (seperti upgrade 19 → 20 yang sudah dilakukan) |

---

## 8. Rencana Fase

Ukuran: S = beberapa hari, M = 1–2 minggu, L = 3+ minggu (satu developer Odoo).

| Fase | Isi | Ukuran | Selesai jika |
|---|---|---|---|
| **0. Fondasi** *(sudah)* | Odoo 20 + Docker, `l10n_id_layes` lulus uji | — | ✅ |
| **1. Buku besar & siklus inti** | COA Excel + kategori laporan; cost center; pajak (PPN 12%/DPP nilai lain, PPh 23 dua sisi); penjualan & pembelian; voucher kas/bank + CBRV/CBPV + kwitansi; migrasi saldo awal; Neraca, LR bulanan, Neraca Saldo, Buku Besar; kartu & aging piutang/hutang; Hutang PPN; hapus ekspor e-Faktur kustom | L | Neraca Saldo per akun per bulan sama dengan Excel untuk data contoh 2022 |
| **Spike** (sebelum Fase 2) | Valuasi stok Odoo 20 (perpetual vs periodik, posting HPP), overhead MRP ke Factory Overhead, analitik di baris valuasi | S | Keputusan tertulis |
| **2. Persediaan & perakitan** | Gudang per cost center, AVCO, kartu stok, transfer, adjustment, sample, MRP/BoM | M | Kartu stok dan saldo Inventory sama dengan Excel |
| **3. Aset & laporan lengkap** | `layes_fixed_asset`; Laporan Modal, Arus Kas, Rasio, LR per Cost Center; dashboard B1–B11 | M | Semua laporan Excel punya padanan |
| **4. Penggajian & pajak tahunan** | `layes_payroll_id` (TER, BPJS, slip, jurnal); PPh Final; kredit pajak; koreksi fiskal + ekspor lampiran SPT | L | PPh 21 sesuai kalkulator resmi DJP untuk kasus uji |

### Status Fase 1 (1 Desember 2026)

Dikerjakan dengan prinsip "perubahan terkecil yang lengkap". Bedanya dengan rencana di atas:

| Rencana | Yang dibangun | Alasan |
|---|---|---|
| Modul terpisah `layes_accounting_reports`, `layes_tax_id`, `layes_cash_voucher` | Semua di `l10n_id_layes` | Mengikuti struktur yang sudah ada; bisa dipecah nanti bila modul tumbuh |
| Model `layes.cash.voucher` (D7) | Jurnal biasa di jurnal Kas/Bank + Register Payment; cetak **Voucher Kas/Bank (CBRV/CBPV)** dan **Kwitansi** dari entri tersebut | Fitur bawaan sudah mencatat & merekonsiliasi; yang kurang hanya cetakannya |
| Laporan kustom Neraca Saldo, kartu & aging piutang/hutang, Hutang PPN | Menu pivot Journal Items dengan baris/kolom default (Neraca Saldo, Kartu Piutang/Hutang, Aging Piutang/Hutang, Rekap PPN) | Pivot bawaan sudah bisa per bulan, per mitra, dan diekspor ke Excel |
| Skrip migrasi dari Excel | Tidak dibuat | Data nyata di Excel hanya 2 cost center + 1 saldo awal bank; diisi lewat UI |
| Wizard kompensasi PPN | Belum | Dilakukan lewat jurnal umum bulanan |

Yang dikode: COA Excel (112 akun, `data/template/account.account-id_layes.csv`) + 54 Kategori Laporan, pajak PPN 12% / PPh, Neraca & Laba Rugi per bulan berbasis kategori (menolak jalan bila ada akun bersaldo tanpa kategori), cetak voucher & kwitansi, dependensi `l10n_id_efaktur_coretax`. Ekspor e-Faktur CSV, field Kode Transaksi/Nomor Faktur kustom, dan definisi `account.report` dihapus. Diuji oleh `scripts/smoke_test_flow.py`.

### Status Fase 2 (1 Desember 2026)

Hasil spike: Odoo 20 punya dua mode valuasi, *Periodic (at closing)* dan *Perpetual (at invoicing)*; `stock.valuation.layer` dan `stock.scrap` sudah tidak ada. Dipilih **Perpetual + AVCO** karena sama dengan aturan posting Excel. Seluruh Fase 2 berupa konfigurasi di template (`_post_load_data`), tanpa model baru:

| Excel | Odoo 20 |
|---|---|
| Pembelian → Dr Inventory | Tagihan barang stok langsung ke `12500-00` |
| Penjualan → Dr HPP / Cr Inventory (std cost, dikoreksi "Jurnal COGS") | HPP diposting saat invoice dengan biaya rata-rata (AVCO); kategori *Goods*: biaya = `50100-00`. Cost center ikut ke baris HPP. "Jurnal COGS" tidak diperlukan lagi |
| Adjustment → Inventory Adjustment | Lokasi *Inventory adjustment* berakun `50200-00` |
| Sample / Extra → Sample | Scrap ke lokasi **Sample** berakun `62020-00` |
| Transfer AG | Transfer antar gudang (satu gudang per cost center); tanpa jurnal |
| Assembly + overhead → Factory Overhead | MRP + BoM; *Extra cost* per unit di Manufacturing Order dikreditkan ke `50500-00` (akun lokasi *Production*) |
| Kartu Stok | Laporan bawaan Inventory: Stock, Moves History, Moves Analysis, Valuation |
| SA_Persediaan (saldo awal stok) | *Receipt* dari lokasi **Saldo Awal Persediaan** (akun `35100-00`) → Dr Inventory / Cr ekuitas. Jangan pakai stock opname (mengkredit akun laba rugi) atau lokasi transit (nilainya 0) |
| Kas Masuk / Kas Keluar | *Register Payment* & pembayaran memposting **langsung ke akun kas/bank** jurnalnya. Community tidak punya rekonsiliasi bank, jadi akun Outstanding tidak dipakai |

Diuji oleh `scripts/smoke_test_fase2.py` (termasuk saldo `12500-00` = nilai persediaan). DB yang sudah memakai COA ini diperbarui dengan `-u l10n_id_layes` lalu `scripts/reload_chart.py`.

### Status Fase 3 (1 Desember 2026)

Tetap di `l10n_id_layes` (bukan modul `layes_fixed_asset` terpisah):

| Excel | Odoo 20 |
|---|---|
| FA Register | *Accounting → Aset Tetap* (`l10n_id_layes.asset`): Garis Lurus `(harga − residu) / masa / 12`; Saldo Menurun `2 / masa × nilai buku awal tahun / 12`, sisa nilai buku di bulan terakhir. Akun akumulasi & biaya terisi otomatis dari akun aset (15200/15300/15400/15000). Cost center ikut ke biaya penyusutan |
| Akumulasi Penyusutan Awal (kolom K) | Field yang sama; bulan-bulan yang tercakup tidak diposting ulang (migrasi) |
| FA Jurnal | Cron harian memposting penyusutan yang jatuh tempo (akhir bulan): Dr biaya / Cr akumulasi. Konfirmasi aset langsung menyusulkan bulan yang sudah lewat |
| (tidak ada di Excel) | Pelepasan/penjualan: Dr Akumulasi, Dr `75025-00` (nilai buku), Cr Aset. Hasil jual diinvoice ke `75025-00` |
| Laporan Modal, Laporan Arus Kas, Ratio | Jenis laporan baru di wizard *Laporan Keuangan* (kolom bulanan, total tahun, tahun lalu; layar/PDF/Excel). Arus kas metode tidak langsung dari mutasi Kategori Laporan; saldo akhir = Kas + Bank di Neraca |
| B1–B11 Dashboard | *Reporting → Dashboard*: pivot/grafik bawaan dengan pengelompokan default. B1 LR per cost center (item analitik, rencana analitik bawaan), B2/B3 mutasi stok per jenis operasi, B4 qty & nilai persediaan per gudang, B5/B6 pembelian (Journal Items tagihan), B7/B8 penjualan (Invoice Analysis), B9/B10 piutang/hutang per invoice + umur, B11 kas & bank masuk/keluar |
| (input manual FA Register) | Tombol **Buat Aset** di tagihan pembelian terposting: satu aset Draft per baris akun 15000/15200/15300/15400 (Tanah tidak disusutkan) |
| (tidak ada di Excel) | **Kelompok Harta** fiskal di aset; saat Draft mengisi masa manfaat UU PPh Pasal 11 (bangunan: garis lurus). Dipakai koreksi fiskal di Fase 4 |

Diuji oleh `scripts/smoke_test_fase3.py`.

### Status Fase 4 (1 Desember 2026)

Penggajian dibuat sebagai modul terpisah **`l10n_id_layes_payroll`** (butuh `hr`; data gaji hanya untuk grup *HR Administrator*). Pajak tahunan tetap di `l10n_id_layes`. Pertanyaan terbuka #1 dan #4 (§9) belum dijawab, jadi dipakai rekomendasi dokumen ini: penggajian di dalam sistem, laporan PPh Final tersedia, tapi PPh Badan dihitung dengan tarif umum.

| Excel | Odoo 20 |
|---|---|
| Emlployee (Status TK/K) | Karyawan → tab Payroll: **Status PTKP** (TK/0–K/3, saran otomatis dari status kawin & jumlah anak), Peserta BPJS, Cost Center. Gaji pokok = *Wage* bawaan |
| Sheet Gaji, Bonus, THR, T_*, Pot_* | **Komponen Gaji** (penghasilan/potongan, akun, objek PPh, dasar upah BPJS, berulang). Awal: Gaji, Lembur, Bonus, THR, Tunjangan Transport/Makan/Pengobatan/Pajak, Potongan Pinjaman/Kasbon |
| Sheet 1–12 (PPh 21 per bulan) | **Batch Gaji** per bulan → slip per karyawan (Buat Slip: Gaji dari Wage + komponen berulang dari slip terakhir). PPh 21 **TER** A/B/C (PP 58/2023, tabel 44/40/41 lapisan sebagai data) Jan–Nov; **Desember / masa terakhir**: Pasal 17 setahun − PPh yang sudah dipotong (biaya jabatan 5% maks 500 rb/bln, iuran JHT+JP pegawai, PTKP) |
| (tidak ada) | **BPJS**: Kesehatan 4%+1% (upah maks 12 jt), JHT 3,7%+2%, JP 2%+1% (batas upah di Setting), JKK (tarif di Setting), JKM 0,3%. Premi JKK, JKM, Kesehatan perusahaan masuk bruto PPh 21 |
| p2 Jurnal Gaji | Posting batch → satu jurnal: Dr biaya per komponen & `60070-00` BPJS Perusahaan (dengan cost center) / Cr potongan (`11200-00` Piutang Karyawan), `22503-00` Hutang BPJS, `22000-00` Hutang PPh 21, `22501-00` Accrued Gaji |
| Slip Gaji, p1 | Cetak **Slip Gaji** (PDF); **Rekap PPh 21** (pivot bruto & PPh 21 per bulan) |
| Hutang PPh Final | Jenis laporan **PPh Final UMKM**: omzet 5.1 + 5.2 per bulan × 0,5% |
| P254, kolom Fiscal Trial Balance | **Koreksi Fiskal** (Akuntansi → Koreksi Fiskal; positif/negatif per akun per tahun). Tombol *Hitung Koreksi Otomatis*: selisih penyusutan komersial vs fiskal per aset (Kelompok Harta, mulai bulan perolehan, tanpa residu) + selisih nilai buku pelepasan + akun non-fiskal (`70010` bunga, `70020` pajak jasa giro, `69020` sumbangan, `75040` sanksi pajak) |
| P251–P253 (SPT 1771) | Jenis laporan **Koreksi Fiskal & PPh Badan**: laba komersial → neto fiskal → PKP → PPh terutang 22% dengan fasilitas Pasal 31E → kredit pajak → **PPh 29**. Kolom tahun ini & tahun lalu; layar/PDF/Excel sebagai angka lampiran SPT |
| P255–P257 | **Daftar Kredit Pajak (PPh 22/23/25)**: debit akun Uang Muka Pajak; no. bukti potong di label jurnal |

COA ditambah 3 akun: `11200-00` Piutang Karyawan, `22503-00` Hutang BPJS, `60070-00` BPJS Perusahaan. Untuk DB yang sudah ada: `-u l10n_id_layes`, lalu `scripts/reload_chart.py` (sekarang `force_create=True` agar akun baru ikut dibuat), lalu `-i l10n_id_layes_payroll`.

Belum dicakup: tunjangan pajak *gross-up* otomatis, pegawai tidak tetap / bukan pegawai (TER harian, PPh 21 final pesangon), tarif lebih tinggi tanpa NPWP, kompensasi kerugian fiskal, ekspor bukti potong format Coretax. Kriteria "sesuai kalkulator resmi DJP" diuji dengan kasus hitung manual dari aturan (bukan dari kalkulator DJP), dan **wajib dicek konsultan pajak**.

Diuji oleh `scripts/smoke_test_fase4.py`.

### Strategi pengujian

1. **Kunci jawaban dari Excel**: impor transaksi data contoh Excel ke Odoo, lalu bandingkan Neraca Saldo per akun per bulan dengan sheet Trial Balance Excel. Selisih harus 0, kecuali selisih yang memang disengaja (HPP AVCO vs standard cost sebelum koreksi), yang didokumentasikan.
2. **Unit test Odoo** (`TransactionCase`) untuk perhitungan PPh 21 TER, penyusutan, kompensasi PPN, dan aturan posting voucher.
3. **Smoke test** end-to-end yang sudah ada (`scripts/smoke_test_flow.py`) diperluas per fase (`smoke_test_fase2/3/4.py`). Keempatnya tetap lulus di DB yang sudah berisi data contoh.
4. **Data contoh** (`scripts/seed_demo.py`): master Excel (2 cost center, 11 vendor, 7 customer, 13 barang, 2 BoM) + transaksi Jan–Nov 2026 bertanggal historis (freezegun): saldo awal per 31-12-2025, setoran modal, pembelian & penjualan tiap bulan dengan cost center, Transfer AG, sample, stock opname, 4 perakitan, 3 aset dari tombol "Buat Aset", gaji + PPh 21, setor PPh 23, kompensasi PPN bulanan, pelunasan sebagian. Sekali jalan (dilewati jika sudah ada), di-commit.

---

## 9. Trade-off & Keputusan Terbuka

| # | Keputusan | Rekomendasi | Alternatif & konsekuensinya |
|---|---|---|---|
| D1 | Basis platform | **Modul standar Odoo + modul kustom tipis** | Membangun ulang tabel Excel sebagai model kustom: lebih mirip Excel, tapi kehilangan integrasi stok, penjualan, e-Faktur, dan upgrade Odoo |
| D2 | Community vs Enterprise | **Community + 4 modul kustom** | Enterprise: laporan, aset, payroll Indonesia (jika ada) siap pakai, tapi biaya lisensi per pengguna per bulan. Layak dihitung ulang jika tim > 10 pengguna atau payroll terlalu rumit |
| D3 | COA | **COA Excel (dibersihkan)** | COA 6 digit yang sudah ada: tidak perlu migrasi kode, tapi pengguna harus belajar kode baru |
| D4 | Struktur laporan | **Model kategori kustom** | `account.group`: bawaan, tapi tidak cocok dengan penomoran kategori Excel |
| D5 | Valuasi persediaan | **AVCO** (setelah spike) | Standard cost: sama dengan Excel, tetap butuh koreksi HPP |
| D6 | e-Faktur | **`l10n_id_efaktur_coretax` bawaan** | Ekspor CSV sendiri: tidak sesuai format Coretax, duplikasi field |
| D7 | Kas masuk/keluar | **Model voucher ringan** | Hanya jurnal manual di jurnal bank: tanpa kode tambahan, tapi tidak ada CBRV/CBPV dan staf kasir butuh akses jurnal |
| D8 | PPh Final UMKM | Konfigurasi on/off per perusahaan | Bergantung status & batas waktu fasilitas wajib pajak |

**Pertanyaan untuk pemilik proses:**
1. Apakah perusahaan memakai PPh Final 0,5% (UMKM) atau tarif umum? Sheet Excel mendukung keduanya.
2. Cost center mana yang aktif: JKT Sunter, JKT Cengkareng, SBY Gubeng (di data jurnal) atau LPP Cikarang, KRW Karawang (di master Lokasi)?
3. Akun-akun "Penjualan Cash/KK Lippo/Karawang" dan "Penerimaan Tax/Servise": masih dipakai, atau sisa template?
4. Apakah penggajian harus di sistem ini, atau tetap di aplikasi payroll terpisah dan hanya jurnalnya yang diimpor? Yang kedua memotong Fase 4 secara signifikan.
5. Apakah ada kebutuhan multi-perusahaan (Excel hanya satu perusahaan)?

---

## 10. Yang Perlu Ditinjau Ulang Saat Sistem Tumbuh

- **> 10 pengguna atau > 3 perusahaan**: bandingkan total biaya pemeliharaan modul kustom (terutama payroll & laporan) dengan lisensi Enterprise.
- **> 1 juta baris jurnal**: tambahkan tabel ringkasan saldo bulanan (materialized) untuk laporan multi-tahun.
- **Integrasi bank** (mutasi otomatis): Community tidak punya sinkronisasi bank, perlu impor CSV/OFX kustom atau penyedia pihak ketiga.
- **Perubahan regulasi** (tarif PPN, TER PPh 21, format Coretax): tabel tarif disimpan sebagai data agar pembaruan tidak butuh rilis kode.
- **Upgrade Odoo 21**: anggarkan waktu uji setiap tahun. Upgrade 19 → 20 menemukan 9 perubahan API yang memengaruhi modul ini.

---

## Lampiran A – Asumsi

1. Data contoh di Excel (PT ABC, 2022–2024) adalah data dummy dari pembuat template, tetapi alur transaksinya mewakili kebutuhan nyata.
2. Perusahaan berstatus PKP (memungut PPN), karena modul `l10n_id_layes` diset `l10n_id_pkp = True` secara default.
3. Satu mata uang (IDR). COA Excel menyebut "PL Forex" tetapi tidak ada transaksi valas di data contoh.
4. Semua tarif pajak di §5.3 dan §5.7 adalah pemahaman per Desember 2026 dan belum diverifikasi konsultan pajak.
5. Perhitungan HPP di Excel (Std Cost di master produk, rata-rata di Kartu Stok) diasumsikan bertujuan ke biaya rata-rata.
