# PRD & desain: menu Klien (daftar, detail, klien baru)

Status: **disetujui dan dibangun** 2 Des 2026 (K1–K8, §3). Modul 20.0.1.11.0; catatan implementasi di §13.
Modul `l10n_id_layes_consultant` + frontend `../frontend`.
Pembaca: tim Layes (konsultan dan pengembang).

## 1. Masalah

Di aplikasi konsultan, satu company Odoo sama dengan satu klien. Saat ini klien baru **tidak bisa dibuat dari
aplikasi**:

- 4 klien di `layes_fase1` (WM Company, PT Sinar Niaga Abadi, PT Bangun Karya Teknik, CV Kopi Nusantara) dibuat
  pengembang lewat `scripts/seed_clients.py`.
- `prd-input-frontend.md` §2 sengaja menaruh "klien baru (company + CoA)" di konsol admin Odoo.
- Menyiapkan klien di Odoo butuh banyak langkah di layar yang berbeda-beda: buat company, isi NPWP/PKP/KPP, load
  bagan akun `id_layes`, buat jurnal bank, centang company di Allowed Companies setiap staf, lalu isi "Lapor SPT
  dipantau sejak" lewat `PATCH /clients/<id>/filing-since`. Kalau satu langkah terlewat, akibatnya baru terlihat
  belakangan. Contohnya: staf tidak melihat kliennya, atau dashboard menandai masa lama sebagai "terlambat lapor".
- Profil klien tidak lengkap. Keempat klien tidak punya telepon/email, jadi draf pengingat AI selalu jatuh ke
  "pilih kontak sendiri". Juga tidak ada data PIC, bentuk usaha, layanan yang diambil, atau status aktif/berhenti.

Dashboard "Semua klien" yang ada sekarang berisi **status pajak** per masa. Belum ada tempat untuk melihat dan
mengelola **data klien** itu sendiri.

## 2. Tujuan dan bukan tujuan

**Tujuan**

- G1. **Daftar klien**: semua klien yang boleh diakses user, dengan data induknya (NPWP, PKP, KPP, bentuk usaha,
  layanan, penanggung jawab, status). Bisa dicari dan difilter, termasuk klien yang sudah diarsipkan.
- G2. **Detail klien**: profil lengkap yang bisa diubah, yaitu identitas pajak, alamat, kontak PIC, pembukuan,
  rekening bank, layanan, dan staf.
- G3. **Klien baru lewat wizard**: satu alur bertahap yang menyiapkan company siap pakai. Odoo membuat company,
  bagan akun, pajak, jurnal standar dan jurnal per rekening bank. Wizard juga memberi akses staf dan mengisi tanggal
  mulai pembukuan & pemantauan SPT. Semua berjalan dalam **satu transaksi**: berhasil semua atau tidak ada yang
  tersimpan.
- G4. **Arsip**: klien yang berhenti disembunyikan dari dashboard dan pemilih klien, tetapi datanya tetap ada dan
  bisa diaktifkan lagi.
- G5. Data profil langsung dipakai fitur yang sudah ada: kontak PIC untuk draf pengingat, layanan untuk menu
  sidebar, dan NITKU untuk XML Coretax.

**Bukan tujuan (v1)**

- Menghapus company. Odoo menolak menghapus company yang punya jurnal; arsip sudah cukup.
- Membuat **user** staf baru atau mengubah grup hak akses. Itu tetap di konsol Odoo; wizard hanya memilih dari
  staf yang sudah ada.
- Bagan akun selain `id_layes`. Belum ada templat lain.
- Company induk/cabang (`parent_id`) dan projek dalam satu klien (analytic). K1: projek = klien baru.
- Setup payroll per klien. Komponen gaji sekarang global dan memposting ke akun WM Company (lihat §12, O2).
- Mengisi saldo awal di wizard. Saldo awal tetap lewat preset "Saldo awal" atau impor jurnal yang sudah ada. Wizard
  hanya mencatat tanggalnya dan menautkan ke langkah itu.

## 3. Keputusan

| # | Pertanyaan | Keputusan (2 Des 2026) |
|---|---|---|
| K1 | Apa itu "projek baru"? | **Projek = klien baru = 1 company Odoo**, dengan bagan akun, pajak dan jurnal sendiri. |
| K2 | Siapa yang boleh membuat klien dan mengubah profil? | **Accounting Administrator.** Bookkeeper dan Readonly hanya melihat. |
| K3 | Apa yang diisi wizard selain CoA, pajak, jurnal standar? | **Semua**: rekening bank, staf yang menangani, mulai pembukuan & dipantau, data Coretax. |
| K4 | Data tambahan per klien | **Semua**: kontak PIC, bentuk usaha & bidang, layanan yang diambil, status & arsip. |
| K5 (O1) | Klien tanpa layanan "Pajak masa" di dashboard pajak | **Disembunyikan**, dengan filter "Tampilkan semua" di dashboard. |
| K6 (O2) | Layanan Payroll untuk klien baru | **Tidak ditawarkan** di wizard/profil sampai ada setup payroll per klien. WM Company tetap punya layanan Payroll (data awal). |
| K7 (O3) | Manajer melihat semua klien? | **Tidak.** Daftar hanya berisi klien di Allowed Companies user. |
| K8 (O4) | Logo klien | **Masuk v1.** Disimpan di `res.company.logo`; kop PDF (`web.external_layout`) memakainya otomatis. |

## 4. Pengguna dan hak

| Siapa | Daftar & detail | Buat klien, ubah profil, arsip, atur staf & rekening |
|---|---|---|
| Readonly (`account.group_account_readonly`) | ✔ (klien di Allowed Companies-nya) | ✘ |
| Bookkeeper (`account.group_account_user`) | ✔ | ✘ |
| Accounting Administrator (`account.group_account_manager`) | ✔ | ✔ |

**Pengecualian `sudo` (disengaja, sempit).** API sekarang berjalan tanpa `sudo`. Membuat klien melanggar prinsip
itu karena dua batasan Odoo 20 (sudah dicek di source):

- `res.company` create/write hanya untuk `base.group_erp_manager` ("Access Rights"). Accounting Administrator tidak
  punya grup ini.
- `account.chart.template._load` menolak semua user yang bukan `is_system()` ("Only administrators can install
  chart templates").
- Menambah company ke `res.users.company_ids` staf lain juga butuh `group_erp_manager`.

Memberi Accounting Administrator grup Settings terlalu luas, karena dengan grup itu mereka bisa mengubah semua user
dan modul. Jadi API memakai `sudo()` **hanya** di fungsi-fungsi berikut, dan setiap fungsi memeriksa
`group_account_manager` lebih dulu:

| Fungsi | Yang ditulis dengan sudo | Batas |
|---|---|---|
| `_create_client` | `res.company.create`, `try_loading('id_layes')` | Field dari whitelist; templat tetap `id_layes` |
| `_set_staff` | `res.users.company_ids` | Hanya menambah/melepas **company klien ini**; user harus internal & aktif, tidak boleh melepas pembuat sendiri |
| `_archive` / `_restore` | `res.company.active` | Company harus ada di Allowed Companies pemanggil |
| `_write_profile` | field profil `res.company` + partner-nya | Field dari whitelist (§6) |

Setiap pemakaian sudo dicatat ke log server (`Kelola klien: <login> … klien <nama>`). `res.company` tidak punya chatter. `create_uid` company tetap user pemanggil, karena sudo tidak mengganti uid.

## 5. Alur pengguna

### 5.1 Daftar klien `/klien`

Menu utama sidebar: **Semua klien** (dashboard pajak, tetap) + **Kelola klien** (baru, ikon gedung).

- Tabel: Nama · Bentuk · NPWP · PKP · KPP · Layanan (pil) · Penanggung jawab · Status. Klik baris membuka detail.
- Cari nama/NPWP. Filter Segmented: **Aktif** (default) / **Diarsipkan** / Semua.
- Tombol utama **Klien baru** (hanya Accounting Administrator).
- Kolom "Perlu dilengkapi": jumlah kendala profil, misalnya "NPWP kosong", "Tanpa kontak PIC", "Tanpa rekening
  bank", "Dipantau sejak kosong". Data sama dengan detail §5.2.

### 5.2 Detail klien `/klien/:id/profil`

Halaman ini menjadi bagian baru **Profil klien** di menu sidebar klien (kelompok paling bawah, "Klien"). Pemilih
klien di topbar tetap berfungsi seperti biasa.

Kartu-kartu, masing-masing punya mode baca dan tombol **Ubah** yang membuka form di tempat:

1. **Identitas & pajak**: logo (PNG/JPG ≤ 1 MB), nama, bentuk usaha, bidang, KLU, NPWP 16 digit, kode cabang NITKU (default 000000 →
   NITKU 22 digit ditampilkan), PKP + nomor & tanggal pengukuhan, KPP.
2. **Alamat & kontak**: alamat lengkap, telepon/email kantor, daftar **kontak PIC** (nama, jabatan, WhatsApp,
   email, satu ditandai *utama*).
3. **Pembukuan**: mulai pembukuan (tanggal saldo awal), akhir tahun buku, lapor SPT dipantau sejak, tutup buku
   (baca saja, tautan ke dialog tutup buku yang ada).
4. **Rekening bank**: daftar jurnal bank (bank, no. rekening, atas nama, kode jurnal). Rekening bisa ditambah dan
   namanya diubah. Rekening yang sudah punya transaksi tidak bisa dihapus, hanya dinonaktifkan.
5. **Layanan & staf**: layanan yang diambil (§6.3), penanggung jawab, staf yang punya akses.
6. **Status**: Aktif/Diarsipkan, tanggal dibuat, oleh siapa. Tombol **Arsipkan klien** / **Aktifkan lagi**.

Bookkeeper/Readonly melihat semua kartu tanpa tombol Ubah.

### 5.3 Klien baru `/klien/baru` (wizard)

Lima langkah. Tombol Lanjut memvalidasi langkah itu di frontend. Data dikirim ke server sekali, di langkah 5.

| Langkah | Isian | Wajib |
|---|---|---|
| 1. Identitas | Logo, nama, bentuk usaha, bidang, NPWP, kode cabang NITKU, PKP (+ nomor & tanggal pengukuhan), KPP, KLU | Nama, bentuk, PKP |
| 2. Alamat & kontak | Alamat, kota, provinsi, kode pos, telepon, email; kontak PIC (boleh lebih dari satu) | — |
| 3. Pembukuan | Mulai pembukuan (default 1 Jan tahun ini), akhir tahun buku (default 31 Des), dipantau sejak (default masa bulan lalu), rekening bank (0..n) | Mulai pembukuan, dipantau sejak |
| 4. Layanan & staf | Layanan (§6.3), penanggung jawab, staf yang diberi akses (pembuat selalu ikut, tidak bisa dilepas) | Minimal 1 layanan |
| 5. Tinjau & buat | Ringkasan semua isian + daftar yang akan dibuat Odoo ("115 akun, pajak PPN/PPh, 10 jurnal + 2 jurnal bank") | — |

Setelah **Buat klien** berhasil (perkiraan beberapa detik untuk load CoA; diukur di spike S1), pengguna dibawa ke
Ringkasan klien baru. Di sana muncul kartu **Langkah berikutnya** sampai semua langkah selesai atau ditutup:
saldo awal → impor mitra → impor dokumen pertama.

Kalau gagal, semua isian tetap ada di layar dan pesan error menunjuk ke langkah yang bermasalah. Contoh: "Nama
sudah dipakai klien lain" → langkah 1.

**Cek duplikat** di langkah 1: kalau NPWP sudah dipakai klien lain (termasuk yang diarsipkan), muncul peringatan
"NPWP ini sudah dipakai PT X (diarsipkan). Aktifkan lagi?" dengan tautan ke klien itu. Peringatan ini tidak
memblokir, karena satu NPWP bisa punya beberapa cabang (NITKU berbeda).

### 5.4 Arsip

- **Arsipkan**: konfirmasi Overlay yang menyebut akibatnya: hilang dari dashboard, pemilih klien dan notifikasi.
  Data dan laporan tetap ada. Bisa diaktifkan lagi kapan saja.
- Odoo menolak mengarsipkan company yang menjadi **company default** user aktif. API menangkap error ini dan
  menyebut nama user-nya ("Ganti dulu company default Budi di Odoo"). Di v1 API tidak mengubah company default user
  secara otomatis.
- Klien yang diarsipkan hanya terlihat di filter "Diarsipkan" di daftar klien. Halaman detailnya hanya-baca, dengan
  satu tombol **Aktifkan lagi**.

## 6. Data

### 6.1 Field yang sudah ada (dipakai ulang)

| Data | Tempat di Odoo |
|---|---|
| Nama, alamat, telepon, email | `res.company` (didelegasikan ke `partner_id`) |
| NPWP | `res.company.vat`. API memeriksa 15/16 digit sendiri; Odoo tidak punya checksum untuk 16 digit |
| Kode cabang NITKU | `partner_id.additional_identifiers['ID_TKU']`, sudah dibaca `_l10n_id_efaktur_tku_branch()` dan `api_coretax._nitku` |
| PKP, nomor pengukuhan, KPP | `l10n_id_pkp`, `l10n_id_pkp_number`, `l10n_id_kpp` (modul `l10n_id_layes`) |
| Akhir tahun buku | `fiscalyear_last_day`, `fiscalyear_last_month` |
| Mulai pembukuan | `account_opening_date` (bawaan Odoo, tanggal jurnal saldo awal) |
| Dipantau sejak | `l10n_id_layes_filing_since` |
| Status | `res.company.active` |
| Logo | `res.company.logo` (dipakai kop laporan PDF) |
| Staf dengan akses | `res.users.company_ids` |
| Rekening bank | `account.journal` type `bank` + `bank_account_id` (`res.partner.bank` milik partner company) |

### 6.2 Field baru di `res.company` (modul `l10n_id_layes_consultant`)

| Field | Tipe | Isi |
|---|---|---|
| `l10n_id_layes_legal_form` | Selection | `pt`, `cv`, `firma`, `ud`, `koperasi`, `yayasan`, `perorangan`, `lainnya` |
| `l10n_id_layes_business_type` | Selection | `dagang`, `jasa`, `manufaktur`, `konstruksi`, `lainnya` |
| `l10n_id_layes_klu` | Char(5) | Kode KLU (opsional, 5 digit) |
| `l10n_id_pkp_date` | Date | Tanggal pengukuhan PKP (di modul konsultan, agar cukup satu modul yang di-upgrade) |
| `l10n_id_layes_service_ids` | Many2many → `l10n_id_layes.service` | Layanan yang diambil (§6.3) |
| `l10n_id_layes_manager_id` | Many2one `res.users` | Penanggung jawab (staf internal) |

### 6.3 Model baru

**`l10n_id_layes.service`**: daftar layanan tetap, diisi lewat data XML (`noupdate`).

| Kode | Label | Efek di aplikasi |
|---|---|---|
| `bookkeeping` | Pembukuan | Menu Pembukuan (Dokumen, Mitra & produk, Aset) |
| `tax` | Pajak masa | Klien ikut dihitung di dashboard status pajak, menu Pajak, Coretax |
| `payroll` | Payroll | Menu Gaji (tetap butuh `rights.payroll`). Tidak bisa dipilih di UI (K6); hanya WM Company |
| `annual` | SPT Tahunan & laporan | Menu Koreksi fiskal |

Laporan keuangan, neraca saldo dan piutang/hutang selalu tampil. Model dipilih ketimbang Boolean agar layanan
bisa ditambah tanpa migrasi kolom.

**Kontak PIC**: tidak perlu model baru. Pakai `res.partner` anak dari `company.partner_id` (`type='contact'`,
`function` = jabatan, `phone`/`email`), plus satu field baru `l10n_id_layes_pic_primary` (Boolean). Dengan cara ini
`ReminderDialog`/`api_ai` bisa mengambil kontak utama untuk tautan WhatsApp/email tanpa jalur data kedua.

## 7. API (`/layes/api/v1`, json2, pola sama dengan yang ada)

| Method & path | Hak | Isi |
|---|---|---|
| `GET /client-profiles?status=active\|archived\|all&q=` | read | Baris daftar (§5.1) + `issues[]`. Arsip dibaca dengan `active_test=False`, tetap dibatasi ke Allowed Companies |
| `GET /clients/<id>/profile` | read | Profil lengkap (§5.2) termasuk kontak, rekening, layanan, staf, `issues[]` |
| `PATCH /clients/<id>/profile` | manage | Field profil dari whitelist; kontak dikirim sebagai daftar lengkap (create/update/hapus) |
| `POST /clients` | manage | Wizard: semua isian langkah 1–4 → `{id}`. Satu transaksi, lihat §8 |
| `POST /clients/check` | manage | Cek tanpa menyimpan: nama unik, format NPWP, NPWP sudah dipakai (dipanggil saat isian NPWP/nama ditinggalkan) |
| `PUT /clients/<id>/staff` | manage | `{user_ids, manager_id}`; pemanggil selalu dipertahankan |
| `POST /clients/<id>/bank-accounts`, `PATCH …/<journal_id>` | manage | Buat/ubah jurnal bank + rekening |
| `POST /clients/<id>/archive`, `POST /clients/<id>/restore` | manage | Arsip/aktifkan lagi |
| `GET /client-form-options` | manage | Pilihan: bentuk usaha, bidang, layanan, provinsi, staf internal aktif, bank (`res.bank`) |

Perubahan pada endpoint yang ada:

- `GET /me` → `clients[]` mendapat `services: string[]`. Sidebar klien menyaring bagian berdasarkan layanan.
- `GET /clients` (dashboard) → hanya klien aktif yang punya layanan `tax`; `?all=1` untuk semua (K5).
- `_client()` → klien yang diarsipkan memberi 404, kecuali di `/profile` dan `/restore`.

## 8. Proses pembuatan klien (server)

Semua langkah berjalan dalam satu request dan satu transaksi database. Kalau ada error, seluruhnya di-rollback.

1. Validasi body: whitelist field, NPWP 15/16 digit, kode cabang 6 digit, `l10n_id_pkp_date` hanya bila PKP,
   tanggal valid, user staf harus internal & aktif.
2. `sudo` `res.company.create` (nama, negara ID, IDR, alamat, NPWP, PKP/KPP, field §6.2).
3. Tambahkan company ke `company_ids` pemanggil dan staf terpilih (`sudo`).
4. `sudo` `account.chart.template.try_loading('id_layes', company, install_demo=False)`. Ini membuat 115 akun,
   pajak, 10 jurnal, lalu `_post_load_data` menyetel valuasi persediaan.
5. Tulis `account_opening_date`, `fiscalyear_last_*`, `l10n_id_layes_filing_since`.
6. Rekening bank: rekening pertama dipasang ke jurnal bank bawaan templat (MDR1) dan namanya diganti. Rekening
   berikutnya mendapat jurnal bank baru (kode `BNK2`, `BNK3`, …).
7. Kontak PIC sebagai partner anak.
8. Catat ke chatter. Kembalikan `{id}`; frontend memuat ulang `me`.

## 9. Desain (perluasan design system, `frontend/DESIGN.md`)

Tidak ada token baru. Semua memakai token dan komponen yang ada: `Card`, `Field`, `Combobox`/`MultiPick`,
`Segmented`, `Pill`, `Overlay`, `FormError`, `Empty`, `Loading`.

**Komponen baru**

| Komponen | Masalah | Rancangan |
|---|---|---|
| `Stepper` | Belum ada pola form bertahap | Daftar langkah horizontal di atas Card: nomor dalam lingkaran + label. Langkah aktif `accent`, langkah selesai centang `accent-ink`, langkah berikutnya `muted`. `<ol aria-label="Langkah">`, langkah aktif `aria-current="step"`. Langkah selesai bisa diklik untuk kembali |
| `DefinitionCard` | Profil butuh mode baca/ubah per kartu | `Card` + `<dl>` dua kolom (label `muted` `text-2xs`, nilai `ink`). Nilai kosong ditulis "Belum diisi" (miring, `muted`), bukan "-". `action` = tombol Ubah. Mode ubah memakai `Field` biasa + Simpan/Batal di footer kartu |
| `ContactList` | Banyak kontak PIC | Baris per kontak (nama, jabatan, ikon WA/email sebagai tautan), pil "Utama". Mode ubah: baris isian + tombol Hapus, "Tambah kontak" di bawah |

**Aturan**

- Status klien Aktif/Diarsipkan memakai `Pill` (`accent` / `line`), **bukan** warna status pajak. Warna status
  hanya untuk kewajiban pajak (DESIGN.md §Status).
- Kendala profil ("Tanpa kontak PIC") memakai `Pill tone="line"` + ikon info, tidak merah. Ini kekurangan data,
  bukan pelanggaran tenggat.
- NPWP selalu ditampilkan berformat (`09.154.328.7-601.2000` / 16 digit dikelompokkan 4), dan disimpan tanpa tanda
  baca.
- Wizard memakai lebar konten yang sama dengan DocumentForm. Tombol Kembali sekunder di kiri, Lanjut/Buat klien
  utama di kanan.

## 10. Kriteria penerimaan

1. Accounting Administrator membuat "PT Uji Coba" lewat wizard dengan 2 rekening bank dan 1 staf lain. Hasilnya:
   klien muncul di pemilih klien kedua user, punya 115 akun, pajak PPN/PPh, jurnal bank MDR1 (rekening 1) + BNK2,
   dan `filing_since` terisi. Dashboard tidak menandai masa sebelum `filing_since` sebagai terlambat lapor.
2. Faktur pertama dibuat dan diposting di klien itu lewat DocumentForm tanpa langkah lain di Odoo. Pratinjau pajak
   memakai PPN milik klien itu sendiri.
3. Kalau load CoA gagal (disimulasikan di test), company **tidak** tersimpan dan user tidak mendapat company
   setengah jadi.
4. Bookkeeper mendapat 403 di `POST /clients`, `PATCH …/profile`, `PUT …/staff`, `…/archive`; UI tidak menampilkan
   tombol Ubah/Klien baru.
5. `PUT …/staff` tidak bisa melepas company lain dari user, tidak bisa menyentuh user portal/nonaktif, dan tidak
   bisa melepas pemanggil.
6. Mengarsipkan klien menghilangkan klien dari dashboard, pemilih klien dan notifikasi. Restore mengembalikannya
   dengan data utuh.
7. Kontak PIC utama dengan nomor WA dipakai sebagai tujuan di dialog pengingat AI.
8. Klien tanpa layanan `payroll` tidak menampilkan menu Gaji. Klien tanpa layanan `tax` tidak muncul di dashboard
   pajak kecuali filter "Tampilkan semua".
9. Test modul baru (`tests/test_clients.py`) lulus bersama 53 test yang ada; smoke test diperluas.

## 11. Rencana

| Fase | Isi | Perkiraan |
|---|---|---|
| S1 (spike) | `try_loading` dengan `sudo` dari request HTTP Accounting Administrator: durasi, tidak ada commit di tengah (rollback utuh), urutan company_ids vs load. Cek arsip vs `user.company_ids` | ½ hari |
| A | Field & model §6, `api_clients.py` (§7–8), test | 1½ hari |
| B | Daftar `/klien` + detail `/klien/:id/profil` (baca + ubah), `DefinitionCard`, `ContactList` | 1½ hari |
| C | Wizard `/klien/baru`, `Stepper`, kartu "Langkah berikutnya" | 1½ hari |
| D | Layanan → sidebar & dashboard, PIC → pengingat AI, arsip di dashboard/notifikasi, DESIGN.md, deploy (`-u l10n_id_layes l10n_id_layes_consultant`) | 1 hari |

Isi data profil keempat klien demo (bentuk usaha, layanan, PIC fiktif) di `scripts/seed_consultant_v2.py` agar layar
tidak kosong saat demo.

## 12. Pertanyaan terbuka

Tidak ada. O1–O4 dijawab 2 Des 2026, lihat K5–K8 di §3.

## 13. Catatan implementasi (2 Des 2026)

- Kode: `controllers/api_clients.py`, `models/client_profile.py`, `data/service_data.xml`,
  `migrations/20.0.1.11.0/end-migrate.py`, `tests/test_clients.py` (7 test; modul 60 test lulus). Frontend:
  `pages/clients/` (ClientList, ClientWizard, ClientProfile, fields), `components/profile.tsx` (Stepper,
  DefinitionList, EditableCard).
- **Jebakan Odoo 20, sudah ditangani dan diuji.**
  - `res.company.create` dengan negara mendaftarkan *precommit* yang memuat bagan akun tebakan negara ('id'
    generik, 201 akun) saat commit, sehingga `id_layes` tertimpa. Hook ini hanya muncul di luar mode test.
    Company dibuat dengan context `chart_template_load=True`. Test `test_create_survives_commit_hooks`
    meniru perilaku server.
  - Membuat akun kas/bank otomatis membuat jurnal `BNKn`. Context `skip_auto_account_journal_creation`
    mencegahnya.
  - Field Binary menerima `BinaryBytes`, bukan bytes base64.
  - Kode akun bergantung pada company aktif (`with_company`).
  - `__system__` otomatis mendapat setiap company baru, jadi disaring dari daftar staf.
- **Rekening bank.** Templat `id_layes` sudah punya 3 jurnal bank COA Excel (MDR1 Mandiri, MDR2 Mandiri, BNI).
  Rekening dari wizard memakai ulang jurnal itu berurutan, dan jurnal serta akunnya diganti nama sesuai bank
  klien. Rekening keempat dan seterusnya mendapat jurnal `BNKn` dan akun 105xx-00 baru. Jurnal templat yang tidak
  terpakai diarsipkan bersama akunnya, sehingga klien dengan 1 rekening punya 114 akun aktif dari 115.
- **Migrasi layanan.** Skrip migrasi berjalan sebagai `end-`, bukan `post-`, karena modul payroll bukan dependensi
  dan baru termuat sesudahnya. Klien yang punya batch gaji mendapat layanan Payroll. Di data demo itu WM Company
  dan PT Bangun Karya Teknik.
- **Langkah berikutnya** (§5.3) tampil di Profil klien (`?baru=1`), bukan di Ringkasan. Untuk klien baru,
  Ringkasan masih kosong; profil menunjukkan apa yang sudah dibuat.
- Uji UI (playwright, di salinan DB `layes_uitest` yang sudah dihapus) mencakup alur wizard lengkap, peringatan
  NPWP ganda, profil, layanan yang mengubah sidebar dan dashboard, rekening tambahan, arsip/aktifkan, dan mode
  gelap. Waktu buat klien sekitar 5–7 detik.
- Profil keempat klien demo diisi 2 Des 2026 oleh `scripts/seed_client_profiles.py`. Datanya fiktif: email `.test`,
  telepon `0812-0000-xxxx`. Skrip berjalan lewat API dan aman diulang. Backup sebelumnya ada di
  `.backup/layes_fase1-pre-client-profiles.dump`. Status dashboard Jan–Nov 2026 sebelum dan sesudah seed sama
  persis. "Dipantau sejak" WM Company sengaja dibiarkan kosong.
- Belum dikerjakan: perluasan smoke test.
