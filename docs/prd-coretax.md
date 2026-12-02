# PRD & desain: e-Faktur Coretax, e-Bupot, Rekonsiliasi PPN

Status: dibangun 2 Des 2026 (v1: 20.0.1.5.0; retur & nomor Coretax: 20.0.1.6.0). Modul `l10n_id_layes_consultant` + frontend konsultan (tab
**Pajak & lapor SPT**). Pembaca: tim Layes (konsultan dan pengembang).

## 1. Masalah

Setiap bulan, untuk setiap klien PKP, staf konsultan:

1. membuat faktur pajak keluaran di Coretax (e-Faktur),
2. membuat bukti potong PPh 23 / 4(2) (BPPU) dan PPh 21 pegawai tetap (BPMP) di Coretax (e-Bupot),
3. memastikan PPN di buku besar sama dengan faktur yang ada di Coretax sebelum lapor SPT Masa PPN.

Saat ini ketiganya dikerjakan manual: data diketik ulang dari Odoo ke Coretax atau ke Excel konverter DJP, dan
selisih baru ketahuan saat lapor. Data yang dibutuhkan sebenarnya sudah ada di Odoo.

## 2. Tujuan dan bukan tujuan

**Tujuan**

- G1. Dari frontend, staf melihat faktur keluaran satu masa, apa yang belum lengkap per faktur, lalu mengunduh XML
  e-Faktur siap impor Coretax.
- G2. Dari frontend, staf mengunduh XML BPPU (PPh 23, PPh 4(2)) dan BPMP (PPh 21 bulanan pegawai tetap) satu masa,
  siap impor Coretax, dengan daftar data yang belum lengkap.
- G3. Staf melihat rekonsiliasi PPN satu masa: buku besar vs faktur, temuan yang perlu diperbaiki, dan (bila
  mengunggah daftar faktur dari Coretax) faktur yang cocok, selisih, hanya di Odoo, hanya di Coretax.

- G4 (20.0.1.6.0). XML Retur Pajak Masukan dari nota retur pembelian; catat nomor faktur pajak (NSFP) dan nomor
  bukti potong dari Coretax, manual atau dari berkas Coretax yang diunggah di rekonsiliasi.

**Bukan tujuan**

- Mengunggah langsung ke Coretax atau menandatangani (Coretax tidak punya API publik untuk wajib pajak; impor XML
  dan tanda tangan elektronik tetap di portal).
- Retur pajak keluaran (dibuat pembeli di Coretax), uang muka (Coretax tidak menerima lewat impor XML), PPh 26,
  BP21 (bukan pegawai), BPA1 tahunan, pembetulan bukti potong, nomor bukti potong BPMP.

## 3. Pengguna dan hak

| Siapa | Bisa |
|---|---|
| Readonly (Show Accounting Features - Readonly) | melihat ketiga layar |
| Bookkeeper (group_account_user) | + membuat/menghapus dokumen XML e-Faktur, mengunduh XML BPPU, mengunggah data Coretax untuk rekonsiliasi |
| Accounting Administrator | + mengisi kode objek pajak (KOP) di pajak PPh |
| HR Officer (hr.group_hr_user) + akses slip gaji | + BPMP (memuat NIK pegawai) |

## 4. Riset (ringkas)

| Topik | Temuan | Sumber / keyakinan |
|---|---|---|
| e-Faktur | Odoo 20 sudah punya `l10n_id_efaktur_coretax` (auto-install, terpasang): `account.move.download_efaktur()` memvalidasi faktur, membuat `l10n_id_efaktur_coretax.document` + lampiran XML Coretax. `RefDesc` di XML = nomor faktur Odoo. | Kode Odoo di container, pasti |
| BPPU (PPh 23/4(2)) | `BpuBulk > TIN, ListOfBpu > Bpu`: TaxPeriodMonth, TaxPeriodYear, CounterpartTin (16), IDPlaceOfBusinessActivityOfIncomeRecipient (22), TaxCertificate (N/A…), TaxObjectCode (NN-NNN-NN), TaxBase, Rate (%), Document (CommercialInvoice, PaymentProof, TaxInvoice, …), DocumentNumber, DocumentDate, IDPlaceOfBusinessActivity (22), GovTreasurerOpt (N/A), SP2DNumber (nil), WithholdingDate | XSD turunan dari contoh resmi DJP `bppu.xml` (repo Tristan-tech-ai/nadi) + 2 implementasi lain dengan urutan sama; tautan DJP asli sudah 404. Sedang |
| BPMP (PPh 21 pegawai tetap) | `MmPayrollBulk > TIN, ListOfMmPayroll > MmPayroll`: TaxPeriodMonth, TaxPeriodYear, CounterpartOpt (Resident/Foreign), CounterpartPassport (nil), CounterpartTin (NIK), StatusTaxExemption (TK/0…K/3), Position, TaxCertificate (N/A), TaxObjectCode (21-100-01), Gross, Rate (TER %), IDPlaceOfBusinessActivity, WithholdingDate. Desember / masa terakhir (Pasal 17) tidak memakai BPMP. | Catatan dari templat resmi "BPMP Excel to XML v.3" + modul Odoo open-synergy, saling cocok. Sedang-tinggi |
| Kode objek pajak PPh 23/4(2) | Tidak bisa dipastikan dari sumber publik (daftar berubah sejak Coretax). | Diisi staf dari dropdown Coretax, tidak di-hardcode |
| Ekspor daftar faktur dari Coretax | Tidak ada format ekspor resmi yang terdokumentasi; yang beredar ekstensi pihak ketiga (XLSX) dengan kolom Nomor Faktur, Referensi, DPP, PPN. | Rekonsiliasi membaca kolom berdasarkan judul, toleran |
| NPWP 16 digit | Coretax memakai NPWP 16 digit; NPWP lama 15 digit = "0" + 15 digit. 2 dari 4 klien demo masih 15 digit; hanya 4 mitra punya NPWP. | Data `layes_fase1` |

Keputusan: XML dibuat persis mengikuti urutan elemen di atas, dan setiap rilis pertama per klien **diuji impor di
Coretax** (lihat §10). Bila Coretax menolak, perbaikan cukup di satu fungsi pembuat XML.

## 5. Desain tingkat tinggi

```
React (tab Pajak & lapor SPT)                Odoo 20 (l10n_id_layes_consultant, json2, auth user, tanpa sudo)
 ├─ e-Faktur ── GET  /efaktur?period ──────► daftar out_invoice PPN masa + kendala per faktur
 │            POST /efaktur {invoice_ids} ─► account.move.download_efaktur()  (modul bawaan Odoo)
 │            GET  /efaktur/documents/{id}/xml, DELETE /efaktur/documents/{id}
 ├─ e-Bupot ── GET  /bupot?period ─────────► baris pajak PPh 23/4(2) tagihan pembelian + slip gaji masa
 │            GET  /bupot/export?kind=bpu|bpmp ► XML BpuBulk / MmPayrollBulk (lxml)
 │            PATCH /taxes/{id} {tax_object_code}
 └─ Rekon PPN ─ GET  /ppn-recon?period ──────► buku besar akun PPN vs faktur, temuan
              POST /ppn-recon/coretax {side, file} ► cocokkan baris file Coretax dengan faktur Odoo (tidak disimpan)
```

Tidak ada antrean, cache atau layanan baru: semua dihitung saat diminta dari data satu klien satu masa (puluhan
sampai ratusan dokumen).

## 6. Model data

| Perubahan | Alasan |
|---|---|
| `account.tax.l10n_id_tax_object_code` (Char, pola `NN-NNN-NN`) | KOP per pajak PPh; satu pajak = satu objek (mis. "PPh 23 Jasa 2%"). Diisi sekali per klien. |
| `account.move.l10n_id_layes_nsfp` (17 angka) | NSFP faktur keluaran dari Coretax: status "di Coretax" + kunci pencocokan rekonsiliasi |
| `account.move.line.l10n_id_layes_bupot_number` | Nomor bukti potong Coretax per baris pajak BPPU |
| Tidak ada model bukti potong | Ekspor stateless per masa; Coretax yang menyimpan nomor bukti potong. Ditinjau ulang bila perlu pembetulan (§11). |
| e-Faktur memakai model Odoo `l10n_id_efaktur_coretax.document` | Sudah menandai faktur mana yang sudah masuk XML, mencegah faktur ganda. |

NPWP: fungsi `_npwp16(vat)` (ambil angka; 15 digit → "0" + 15; 16 digit tetap; selain itu kosong = kendala).
NITKU = NPWP16 + `_l10n_id_efaktur_tku_branch()` (identifier `ID_TKU` partner, default `000000`).

## 7. API

Semua di bawah `/layes/api/v1/clients/{id}`; error mengikuti konvensi (400/403/404/422 `{name, message}`).

### 7.1 e-Faktur

- `GET /efaktur?period=YYYY-MM` →
  `{pkp, company_issues[], counts{total, ready, generated}, invoices[{id, name, date, partner, npwp, kode_transaksi, dpp, ppn, document{id,name}|null, issues[]}], documents[{id, name, count, created}]}`
  Faktur = `out_invoice` terposting bertanggal di masa dengan baris pajak PPN Keluaran.
  Kendala per faktur (subset pemeriksaan Odoo, supaya terlihat sebelum klik): NPWP/NIK pembeli kosong atau bukan 16
  digit, negara pembeli kosong, kode transaksi kosong, info tambahan kode 07/08 kosong. Kendala perusahaan: klien
  bukan PKP, NPWP klien bukan 16 digit.
- `POST /efaktur {invoice_ids}` → buat dokumen + XML lewat `download_efaktur()`; validasi lengkap Odoo → 422 dengan
  pesan Odoo. Respons `{document}`.
- `GET /efaktur/documents/{id}/xml` → berkas XML (attachment).
- `DELETE /efaktur/documents/{id}` → hapus dokumen (faktur bisa dibuatkan XML lagi, mis. setelah diperbaiki).

### 7.2 e-Bupot

- `GET /bupot?period=YYYY-MM` →
  `{withholder{npwp, nitku, issues[]}, bpu{rows[], totals, issues_count}, bpmp{access, available, rows[], excluded_final, issues_count}, taxes[{id, name, type, rate, code}]}`
  - BPPU: satu baris per baris pajak PPh 23 / PPh 4(2) pada `in_invoice` terposting bertanggal di masa.
    TaxBase = `tax_base_amount`, Rate = |tarif pajak|, Document = `CommercialInvoice`, DocumentNumber = referensi
    tagihan pemasok (atau nomor Odoo), DocumentDate = tanggal tagihan, WithholdingDate = tanggal jurnal.
    Kendala: NPWP pemasok kosong/bukan 16 digit, KOP pajak kosong.
  - BPMP: slip gaji terposting masa itu, bukan masa terakhir (`final`). Gross = bruto PPh 21, Rate = tarif TER,
    TaxObjectCode 21-100-01, Position = jabatan karyawan. Kendala: NIK bukan 16 digit, jabatan kosong.
- `GET /bupot/export?period&kind=bpu|bpmp` → XML. **Ditolak (422) bila masih ada kendala**: bukti potong yang
  diimpor sebagian lebih berbahaya daripada tidak diimpor.
- `PATCH /taxes/{id} {tax_object_code}` → Accounting Administrator; pajak harus milik klien.

### 7.3 Rekonsiliasi PPN

- `GET /ppn-recon?period=YYYY-MM` →
  `{keluaran{ledger, documents, difference}, masukan{…}, findings[{kind, severity, move{id,name,url}, message, amount}]}`
  - `ledger` = saldo baris pajak PPN (tax_line) masa; `documents` = bagian dari faktur/tagihan.
  - Temuan: jurnal manual ke pajak PPN (bukan faktur), faktur keluaran belum dibuatkan XML e-Faktur, tagihan
    ber-PPN Masukan tanpa nomor faktur pemasok (`ref`), pemasok tanpa NPWP (PPN Masukan tidak bisa dikreditkan).
- `POST /ppn-recon/coretax {period, side: keluaran|masukan, file{name, data}}` (XLSX/CSV ≤ 5 MB, tidak disimpan) →
  `{columns{…}, matched[], mismatched[], only_odoo[], only_coretax[], totals}`.
  Kolom dikenali dari judul (tidak peka huruf besar/kecil): nomor faktur, referensi, NPWP, tanggal, DPP / harga
  jual, PPN (bukan PPnBM). Pencocokan: keluaran → Referensi = nomor faktur Odoo, lalu NPWP + DPP; masukan → nomor
  faktur = referensi tagihan (angka saja), lalu NPWP + PPN. Selisih bila beda > Rp1.

## 8. Frontend

Tab **Pajak & lapor SPT** mendapat tiga sub-tab baru: **e-Faktur**, **e-Bupot**, **Rekon PPN**, memakai masa
aktif di header.

- e-Faktur: ringkasan (siap / ada kendala / sudah XML), tabel faktur dengan kendala tertulis jelas + tautan Odoo
  untuk memperbaiki mitra, pilih faktur siap → **Buat XML**, daftar dokumen XML (unduh, hapus).
- e-Bupot: identitas pemotong, tabel BPPU dan BPMP dengan kendala, tombol **Unduh XML** (nonaktif selama ada
  kendala), isian KOP per pajak untuk Accounting Administrator.
- Rekon PPN: kartu Keluaran/Masukan (buku besar vs dokumen, selisih), daftar temuan, unggah berkas Coretax →
  tabel hasil pencocokan.

## 9. Non-fungsional

- Volume: ≤ 500 dokumen per klien per masa; semua query `_read_group`/`search` terfilter company + tanggal.
- Keamanan: tanpa sudo; ACL & record rule Odoo berlaku; NIK hanya untuk grup HR; berkas unggahan tidak disimpan;
  tulisan hanya JSON (proteksi CSRF yang ada).
- Akurasi: angka pajak dibulatkan 2 desimal di XML; tidak ada pembulatan ulang di frontend.

## 10. Rencana uji

- Unit test Odoo: `_npwp16`, XML BPPU & BPMP (urutan elemen, nilai), endpoint e-Faktur (kendala, buat, unduh,
  hapus), ekspor ditolak saat ada kendala, rekonsiliasi (temuan jurnal manual, pencocokan CSV).
- Uji UI (puppeteer) alur ketiga layar.
- **Manual wajib sebelum dipakai klien**: impor satu XML e-Faktur, BPPU, BPMP ke Coretax (akun uji / klien nyata
  dengan data kecil) dan catat hasilnya di dokumen ini.

### 10.1 Hasil uji skema (2 Des 2026)

XML buatan sistem divalidasi terhadap XSD turunan dari contoh resmi DJP (repo Tristan-tech-ai/nadi, bukan terbitan
DJP), di transaksi yang di-rollback:

| Berkas | Skema | Hasil |
|---|---|---|
| e-Faktur (modul Odoo), 1 faktur jasa Rp3.000.000, PPN 12% × DPP 11/12 = Rp330.000 | `TaxInvoice.xsd` | Valid |
| BPPU, 1 bukti potong PPh 23 2% | `BpuBulk.xsd` | Valid (TaxPeriodYear ≥ 2024) |
| BPMP | (tidak ada XSD) | Diuji urutan elemen di unit test |
| Retur Pajak Masukan, 2 baris (retur 4 dari 10 + 1 jasa), DPP lain 11/12 | `InputTaxInvoiceReturn.xsd` | Valid |

### 10.2 Checklist uji impor Coretax (dikerjakan staf dengan akun Coretax klien)

Pakai klien dengan data kecil dan masa yang belum dilaporkan. Faktur/bupot hasil impor berstatus **draft** di
Coretax sampai ditandatangani, jadi bisa dihapus bila salah.

1. Lengkapi data: NPWP 16 digit klien, pembeli/pemasok (NPWP + negara), kode transaksi faktur, KOP pajak PPh,
   NIK + jabatan karyawan.
2. e-Faktur: tab e-Faktur → pilih 1 faktur → Buat XML → unduh. Coretax › e-Faktur › Pajak Keluaran › Impor Data →
   unggah → cek Monitoring Impor. Catat: diterima / pesan error.
3. BPPU: tab e-Bupot → XML BPPU. Coretax › e-Bupot › BPPU › Impor Data. Catat hasilnya.
4. BPMP: tab e-Bupot → XML BPMP. Coretax › e-Bupot › BPMP › Impor Data. Catat hasilnya.
5. Retur: tab e-Faktur → bagian Retur pajak masukan → XML retur. Coretax › e-Faktur › Pajak Masukan › Retur ›
   Impor Data. Catat hasilnya.
6. Hapus draft uji di Coretax bila tidak dipakai. Isi tabel di bawah, lalu kirim pesan error (bila ada) ke pengembang:
   perbaikan ada di `_bpu_xml` / `_bpmp_xml` (controllers/api_coretax.py).

| Tanggal | Klien | Berkas | Hasil Coretax | Catatan |
|---|---|---|---|---|
| | | e-Faktur | | |
| | | BPPU | | |
| | | BPMP | | |
| | | Retur PM | | |

## 11. Trade-off dan yang ditinjau ulang

| Keputusan | Trade-off | Tinjau ulang bila |
|---|---|---|
| Pakai modul e-Faktur bawaan Odoo | Bergantung pada format Odoo; tetapi Odoo S.A. memeliharanya mengikuti DJP | Odoo terlambat mengikuti perubahan format |
| XML BPPU/BPMP buatan sendiri | Format dari sumber sekunder (tautan DJP 404) | Impor Coretax pertama gagal → cocokkan dengan templat DJP terbaru |
| Ekspor stateless, tanpa nomor bukti potong | Tidak bisa melacak pembetulan | Klien sering membetulkan bukti potong |
| Rekonsiliasi dengan unggahan berkas, dicocokkan per judul kolom | Format ekspor Coretax tidak resmi | DJP menerbitkan format ekspor / API |
| KOP diisi manual per pajak | Sekali kerja per klien | Ada daftar KOP resmi yang stabil → isi otomatis |
| Ekspor bupot ditolak bila ada kendala | Staf harus melengkapi semua dulu | Staf butuh ekspor parsial dengan sadar |
