# PRD & desain: semua penginputan pindah ke frontend konsultan

Status: disetujui 2 Des 2026 (K1–K4 diputuskan, §11). Fase 0 (20.0.1.7.0), fase 1 (20.0.1.8.0), fase 2 (20.0.1.9.0) dan fase 3 (20.0.1.10.0) dibangun 2 Des 2026. Modul `l10n_id_layes_consultant` + frontend `../frontend`.
Pembaca: tim Layes (konsultan dan pengembang).

## 1. Masalah

Frontend konsultan sekarang dipakai untuk **melihat** (dashboard, laporan, pajak) dan untuk **data kerja konsultan**
(lapor SPT, catatan, koreksi fiskal, tutup buku, posting/draft). Semua **isi dokumen akuntansi** masih diketik di
backend Odoo. `frontend/DESIGN.md` menulisnya sendiri: "Isi dokumen akuntansi tetap diubah di Odoo lewat tautan
Odoo ↗".

Akibatnya staf bolak-balik di antara dua aplikasi yang tampilan, istilah dan cara pilih kliennya berbeda (company
switcher Odoo dan sidebar klien di aplikasi). Layar e-Faktur/e-Bupot juga menemukan kendala data (NPWP mitra, NIK
karyawan), tetapi perbaikannya harus dilempar ke Odoo (`/odoo/res.partner/…`, `/odoo/hr.employee/…`).

Volume entri di `layes_fase1` (4 klien demo) menunjukkan mana yang paling sering diketik:

| Jenis | Model Odoo | Jumlah | Catatan |
|---|---|---|---|
| Kas & bank | `account.move` entry di jurnal KAS / MDR1 | 580 | Voucher kas masuk/keluar |
| Pembayaran | `account.payment` | 351 | Pelunasan faktur/tagihan |
| Faktur penjualan | `account.move` out_invoice | 232 | 132 di antaranya dari Sales Order (hanya WM Company) |
| Tagihan pembelian | `account.move` in_invoice | 166 | Termasuk PPh 23 dipotong, sumber aset tetap |
| Jurnal umum | `account.move` entry di MISC/STJ | 149 | Penyesuaian, akrual |
| Penjualan/pembelian/stok | `sale.order` 98, `purchase.order` 34, `stock.picking` 144 | | **Hanya WM Company** |
| Gaji | `l10n_id_layes.payslip(.run)` | 55 / 11 | |
| Master | mitra 53, produk 13, karyawan 5, aset 9 | | |

## 2. Tujuan dan bukan tujuan

**Tujuan**

- G1. Staf membuat, mengubah (selama draft), memposting dan menghapus draft **semua dokumen akuntansi harian**
  dari frontend: faktur, tagihan, retur, pembayaran, kas/bank, jurnal umum.
- G2. Staf mengelola **data induk** yang dibutuhkan dokumen dari frontend: mitra (NPWP, NIK, PKP), produk/jasa,
  karyawan (PTKP, NIK, BPJS), aset tetap. Tautan "Odoo ↗" untuk memperbaiki kendala Coretax diganti form di tempat.
- G3. Proses bulanan yang sekarang berupa tombol di Odoo dijalankan dari frontend: aset (konfirmasi, lepas,
  buat dari tagihan) dan gaji (buat batch, hitung, posting).
- G4. Entri massal: impor Excel per jenis transaksi dengan uji coba (dry run) sebelum disimpan.
- G5. **Logika akuntansi tetap satu, yaitu milik Odoo.** Pajak, total, akun default dan validasi dihitung Odoo,
  bukan disalin ke TypeScript.

**Bukan tujuan (v1)**

- Menyembunyikan atau mematikan backend Odoo. Odoo tetap jadi **konsol admin**: klien baru (company + CoA), pengguna
  dan hak akses, master pajak, jurnal, kategori laporan. Ini jarang dilakukan dan dikerjakan pengembang/admin.
- Sales Order, Purchase Order, persediaan, perakitan (K1: tetap di Odoo).
- Multi mata uang (semua klien IDR).
- Portal untuk klien (K2: hanya staf Layes).

## 3. Pengguna dan hak

Tidak ada hak baru. Grup Odoo yang sudah ada berlaku, tanpa `sudo` (sama seperti API sekarang).

| Siapa | Bisa |
|---|---|
| Readonly | melihat form dalam mode baca |
| Bookkeeper (`group_account_user`) | + buat/ubah/hapus draft, posting, pembayaran, kas/bank, mitra, produk |
| Accounting Administrator | + aset (konfirmasi, lepas), saldo awal, impor massal |
| HR Administrator | + karyawan, batch gaji |

`GET /me` → `rights` sudah punya `read / edit / manage / payroll`. Itu cukup untuk menampilkan atau menyembunyikan aksi.

**Temuan fase 0:** ACL bawaan Odoo tidak memberi Bookkeeper maupun Accounting Administrator hak membuat mitra atau
produk, sedangkan record rule `res.partner` menolak Bookkeeper mengubah mitra. Staf yang mengelola data induk perlu
grup Odoo tambahan **Contact Creation** (mitra) dan **Product: Create** (produk), diatur admin di konsol Odoo (K4). API
tetap tanpa sudo; respons memberi `can_create` / `editable` agar frontend tidak menebak.

## 4. Opsi arsitektur

| | A. Endpoint per dokumen, logika di Odoo ✅ | B. ORM generik dari SPA | C. Sematkan form Odoo (iframe) |
|---|---|---|---|
| Cara | Endpoint `json2` per jenis dokumen (pola yang sama dengan `api_*.py`); SPA mengirim nilai form, Odoo membuat record lewat ORM dan menghitung pajak/total | SPA memanggil `/json/2/<model>/<method>` / `call_kw` langsung dengan nama field Odoo | Halaman Odoo di dalam frame aplikasi |
| Logika pajak & total | Odoo (lewat `preview`, lihat §5) | Odoo, tetapi SPA harus meniru urutan onchange | Odoo |
| Keterikatan | API kecil, stabil, bahasa domain ("tagihan", "kas keluar") | SPA terikat ke nama field dan perilaku internal Odoo 20; upgrade Odoo bisa merusak frontend | Penuh ke UI Odoo |
| Hak akses | ACL + record rule Odoo, cek klien di `_client()` yang sudah ada | ACL Odoo, tetapi semua model terbuka ke browser | ACL Odoo |
| UX | Sesuai `DESIGN.md` | Sesuai `DESIGN.md` | Dua gaya dalam satu layar, company switcher Odoo tetap ada |
| Biaya | Paling besar di backend, tetapi polanya sudah ada | Backend kecil, frontend paling rumit | Paling kecil |
| Memenuhi "sepenuhnya di frontend" | Ya | Ya | Tidak |

**Rekomendasi: A.** Pola ini sudah dipakai untuk koreksi fiskal, lapor SPT dan e-Faktur, sudah teruji dan
terdokumentasi di `api-konsultan.md`. B menghemat backend, tetapi memindahkan kerumitan onchange Odoo ke browser.
C murah, tetapi tidak menyelesaikan masalahnya.

Pelengkap A (bukan pengganti): **impor Excel** (G4) dan **AI membaca faktur/tagihan PDF jadi draft** (perluasan
`api_ai` yang sudah membaca BPE). Keduanya membuat draft lewat endpoint yang sama, jadi validasinya juga sama.

## 5. Desain tingkat tinggi

```
React (frontend)                                   Odoo 20 (l10n_id_layes_consultant, json2, auth user, tanpa sudo)
 ├─ Form dokumen ─ POST {c}/moves/preview {vals} ──► env['account.move'].new(vals) → total, baris pajak, peringatan (tidak menulis)
 │               POST {c}/moves {vals, post?} ───► create (+ action_post); 422 bila lock date / aturan Odoo menolak
 │               GET|PATCH|DELETE {c}/moves/{id} ► hanya draft yang bisa diubah/dihapus
 ├─ Pembayaran ── POST {c}/moves/{id}/payments ──► wizard account.payment.register
 ├─ Data induk ── GET|POST|PATCH {c}/partners | products | employees   (GET dengan ?q= untuk combobox)
 ├─ Aset ──────── POST {c}/assets, POST {c}/assets/{id}/confirm|draft|dispose, POST {c}/moves/{id}/assets
 ├─ Gaji ──────── POST {c}/payroll/runs, …/{id}/generate|compute|post|draft, PATCH baris slip
 ├─ Pilihan form ─ GET {c}/form-options?kind= ────► jurnal, pajak, termin, cost center, akun default
 └─ Impor ─────── POST {c}/imports {kind, file, commit:false|true} ► laporan baris valid/ditolak; commit membuat draft
```

Prinsip:

- **Preview tanpa menulis.** Total, PPN, PPh dipotong dan akun/pajak/harga default dihitung oleh
  `account.move.new()` lalu dibuang. Angka diambil dari `tax_totals`, **bukan** `amount_*` (lihat hasil spike S1 di §9).
- **Simpan sebagai draft dulu.** Draft tidak masuk laporan maupun pajak (aturan yang sudah berlaku). "Simpan &
  posting" hanya jalan pintas.
- **Odoo yang menolak, bukan frontend.** Lock date, jurnal yang salah dan pajak yang tidak cocok dikembalikan
  sebagai 422 dengan pesan Odoo apa adanya. Frontend hanya memvalidasi bentuk (wajib isi, angka, tanggal).

## 6. Cakupan per fase

| Fase | Isi | Ukuran | Selesai bila |
|---|---|---|---|
| **0. Fondasi** ✅ | Spike S1 (preview), `Field` / `MoneyInput` / drawer data induk (§7), `form-options`, mitra & produk (list/cari/buat/ubah), hapus draft | M | Kendala Coretax "NPWP mitra kosong" diperbaiki tanpa membuka Odoo. **Selesai 2 Des 2026** |
| **1. Dokumen harian** ✅ | `Combobox`, `LineItemsEditor`, `JournalLinesEditor`, `DocumentForm`, penjaga perubahan (§7; dibangun bersama pemakai pertamanya). Faktur & retur penjualan, tagihan & retur pembelian (dengan PPh 23), pembayaran, kas masuk/keluar, jurnal umum | L | Satu bulan entri klien demo non-persediaan bisa dibuat ulang hanya dari frontend, dan laporan/pajak sama persis. **Dibangun 2 Des 2026**; uji entri ulang satu bulan penuh belum dilakukan |
| **2. Proses bulanan** ✅ | Aset (buat dari tagihan, konfirmasi, lepas), karyawan, batch gaji, saldo awal klien baru | M | Masa berikutnya (aset + gaji) dijalankan tanpa Odoo. **Dibangun 2 Des 2026**; saldo awal = preset jurnal umum (tanpa model baru); aset berjalan boleh ganti nama & kelompok fiskal |
| **3. Massal** ✅ | Impor Excel per jenis (dry run → commit), AI baca PDF faktur/tagihan → draft | M | Satu file Excel bulanan klien masuk sebagai draft dengan laporan baris ditolak. **Dibangun 2 Des 2026**: 4 templat (faktur, tagihan, kas, jurnal/saldo awal) dengan judul kolom semirip Excel lama; panduan konversi di sheet Petunjuk templat; simpan semua-atau-tidak-sama-sekali |
| ~~4. Opsional~~ | Sales/Purchase Order, persediaan: tidak dikerjakan (K1) | — | — |

Setelah fase 1, tautan "Odoo ↗" di Dokumen dan Coretax diganti tautan ke form di aplikasi.

## 7. Design system: pola baru (ekstensi `DESIGN.md`)

Tidak perlu token baru. Galat memakai `--late-*`, draft memakai `Pill accent`, isian dari AI memakai `accent-soft`
dengan pill "diisi AI" (aturan yang sudah ada).

| Komponen | Masalah | Rancangan |
|---|---|---|
| `Field` | `.field` + `.label` sudah ada, tetapi pesan galat/petunjuk ditulis manual tiap form | Pembungkus label + petunjuk + galat (`aria-invalid`, `aria-describedby`); tanda wajib isi berupa teks "wajib", bukan bintang saja |
| `MoneyInput` | Angka Rupiah diketik bebas | Tampil `1.250.000` (id-ID), disimpan angka; tempel "Rp 1.250.000,00" tetap terbaca; `.num` rata kanan |
| `DateInput` | | `<input type="date">` bawaan; default = hari ini di dalam masa aktif, peringatan bila di luar masa topbar |
| `Combobox` | `<select>` tidak cukup untuk ratusan mitra/akun/produk | Pola ARIA combobox, pencarian ke `?q=` (debounce), opsi "+ Mitra baru" membuka drawer form mitra lalu langsung terpilih |
| `LineItemsEditor` | Baris faktur/tagihan | Tabel isian: produk/keterangan, akun, qty, harga, diskon, pajak (bisa lebih dari satu), cost center, subtotal. Enter = baris baru, Tab berpindah sel, baris kosong terakhir diabaikan. Muat di 1366px: cost center & diskon di baris lipat |
| `JournalLinesEditor` | Kas/bank & jurnal umum | Debit/kredit per baris + strip "Selisih Rp X" berwarna `--late` sampai seimbang; "Posting" nonaktif dengan alasan tertulis selama belum seimbang |
| `DocumentForm` (halaman) | Form berbaris terlalu besar untuk `Overlay` | Rute penuh `/c/:id/dokumen/baru?jenis=…` dan `/c/:id/dokumen/:moveId`. Header: jenis, nomor, `Pill` status. Isi: form + editor baris. Kaki lengket: total dari preview (DPP, PPN, PPh dipotong, total), aksi **Simpan draft** (utama) / Simpan & posting / Batal. Dokumen terposting tampil baca saja + "Kembalikan ke draft" (endpoint yang sudah ada) |
| Drawer data induk | Mitra, produk, karyawan, aset | `Overlay variant="drawer"` dengan `Field`; dibuka dari combobox atau dari daftar kendala Coretax |
| Penjaga perubahan | Kehilangan isian saat pindah klien/masa | Konfirmasi saat meninggalkan form yang berubah (router blocker + `beforeunload`) |

Aksesibilitas: semua editor bisa dipakai penuh dengan keyboard, galat diumumkan (`role="alert"` di ringkasan galat atas
form, fokus pindah ke sana saat simpan gagal), target sentuh ≥ 32px pada tabel padat.

## 8. Aturan data

- Klien = company. Setiap endpoint memakai `_client()` yang sudah ada; record dari company lain → 404.
- Hanya draft yang bisa diubah/dihapus. Dokumen terposting harus dikembalikan ke draft dulu (hak sama seperti sekarang).
- Faktur dengan produk persediaan **tanpa** Sales Order tidak menggerakkan stok. Karena K1 = tetap di Odoo, frontend
  menolak produk bertipe persediaan (pesan + tautan Odoo) dan hanya menerima jasa/barang non-stok.
- Tombol simpan nonaktif selama permintaan berjalan, untuk mencegah dokumen ganda. Server tidak punya kunci
  idempotensi di v1.
- Jejak audit memakai bawaan Odoo (`create_uid`, chatter). Setiap dokumen yang dibuat dari aplikasi diberi pesan
  chatter "Dibuat dari aplikasi konsultan" agar pemakaian bisa diukur (§10).

## 9. Risiko dan spike

| Risiko | Dampak | Mitigasi |
|---|---|---|
| S1: `account.move.new()` tidak menghitung sama dengan dokumen tersimpan | Angka preview beda dengan angka tersimpan | **Selesai 2 Des 2026, lolos** (lihat di bawah tabel) |
| Konfigurasi pajak/jurnal tiap klien tidak seragam | Form kosong / akun salah | `form-options` hanya menampilkan pajak & jurnal milik klien; cek konfigurasi tiap klien (lihat `scripts/fix_default_accounts.py`) |
| Cakupan membengkak (meniru Odoo penuh) | Fase 1 tidak selesai | Cakupan per jenis dokumen dibatasi ke field yang dipakai di Excel lama (`desain-sistem-akuntansi-odoo.md` §F1–F8); sisanya tetap lewat konsol Odoo |
| WM Company memakai alur SO → pengiriman → faktur | Faktur langsung merusak kartu stok | Aturan persediaan di §8 (K1) |

**Hasil spike S1** (2 Des 2026, `layes_fase1`, 101 dokumen terposting berpajak dari 4 klien: faktur, tagihan dengan
PPh 23, retur; tiap dokumen dibangun ulang dengan dan tanpa akun eksplisit, semua di-rollback):

- `new(vals).tax_totals`: DPP, pajak (PPh dipotong bernilai negatif) dan total **cocok 202/202**.
- `new(vals).amount_*` dan `line_ids` bernilai 0/kosong pada record baru, jadi tidak dipakai. Baris jurnal (piutang,
  hutang, akun pajak) baru terlihat setelah disimpan sebagai draft.
- Baris berisi produk saja: akun dan harga default sama dengan dokumen asli. Pajak yang dipilih adalah salinan pajak
  milik klien itu sendiri (produk dipakai bersama dan membawa PPN dari keempat company). Catatan uji:
  `tax_ids` record baru berisi `NewId`, jadi perbandingannya harus memakai `._origin`.
- Cadangan (`create` di savepoint lalu rollback, ±0,5 detik, maks 1,3 detik) juga cocok, kecuali baris HPP faktur
  persediaan WM Company yang baru dibuat saat posting. Itu di luar cakupan (K1).

## 10. Ukuran keberhasilan

- Setelah fase 1, ≥ 90% dokumen baru tiap bulan dibuat dari aplikasi (dihitung dari pesan chatter di §8).
- Nol tautan "Odoo ↗" yang dibutuhkan untuk pekerjaan harian di Dokumen dan Coretax.
- Laporan dan pajak masa uji (entri ulang satu bulan klien demo) sama sampai rupiah dengan data aslinya.

## 11. Keputusan (2 Des 2026)

| # | Pertanyaan | Keputusan |
|---|---|---|
| K1 | Sales/Purchase Order & persediaan (hanya WM Company) ikut pindah? | **Belum pindah.** Tetap di Odoo sampai fase 1–3 terbukti. Alurnya paling rumit (pengiriman, AVCO, HPP) dan hanya satu klien yang memakai |
| K2 | Siapa yang menginput: hanya staf Layes, atau staf klien juga? | **Hanya staf Layes.** Staf klien butuh model hak dan UX yang lain (portal) |
| K3 | Format impor Excel: tabel Excel lama (`Software Akuntansi Excel Versi 2.0.xlsm`) atau templat baru yang sederhana? | **Templat baru** per jenis (satu sheet, kolom tetap) + panduan konversi dari Excel lama |
| K4 | Backend Odoo tetap dibuka untuk staf? | **Ya**, sebagai konsol admin. Setelah fase 2, menu entri dokumen di Odoo bisa disembunyikan untuk grup Bookkeeper |

## 12. Persiapan sebelum mulai

1. ~~Putuskan K1–K4.~~ Selesai 2 Des 2026.
2. ~~Spike S1 (preview lewat `new()`).~~ Lolos 2 Des 2026 (§9).
3. Kumpulkan contoh dokumen nyata per klien: faktur PPN, tagihan dengan PPh 23, voucher kas, jurnal penyesuaian. Ini
   menentukan field wajib di form.
4. Periksa konfigurasi pajak, jurnal dan akun default keempat klien. Form bergantung pada konfigurasi itu.
5. Perluas `scripts/smoke_test_api_v2.py` dengan alur buat → preview → posting → laporan untuk setiap jenis dokumen.
6. Bangun komponen §7 lebih dulu (fase 0) dan catat di `frontend/DESIGN.md` saat jadi, bukan sebelumnya.
