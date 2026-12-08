# API Konsultan Pajak (`l10n_id_layes_consultant`)

JSON API untuk frontend konsultan di folder `frontend/` di sebelah repo ini (`../frontend`, React + Vite). **Satu company Odoo = satu klien.** Klien yang boleh dibuka seorang konsultan = *Allowed Companies* di user Odoo-nya.

## Koneksi

| Hal | Nilai |
|---|---|
| Prefix | `/layes/api/v1` |
| Format | JSON polos (`type='json2'` Odoo 20). GET: parameter di query string. POST/PATCH/DELETE: body JSON dengan `Content-Type: application/json` (wajib, juga untuk DELETE; ini pengganti token CSRF) |
| Login | `POST /web/session/authenticate` (JSON-RPC bawaan): `{"jsonrpc":"2.0","method":"call","params":{"db":"layes_fase1","login":"...","password":"..."}}` → cookie `session_id` |
| Logout | `POST /web/session/destroy` (JSON-RPC, body `{"jsonrpc":"2.0","method":"call","params":{}}`) |
| Hak akses | Tanpa sudo: grup Odoo berlaku. Baca = *Show Accounting Features - Readonly*; lapor SPT & catatan = *Show Full Accounting Features* (Bookkeeper); koreksi fiskal & tutup buku = *Accounting Administrator*; data gaji = *HR Administrator*; mitra baru = Bookkeeper + *Contact Creation*, produk = Bookkeeper + *Product: Create* (record rule Odoo ikut berlaku, lihat `can_create` / `editable` di respons). `GET /me` → `rights` {read, edit, manage, payroll} |
| Error | Kode status HTTP + body `{"name","message",...}`: 400 parameter salah, 401/403 belum login / tidak berhak, 404 klien atau data tidak ada, 415 bukan JSON, 422 aturan bisnis (mis. akun bersaldo tanpa Kategori Laporan) |

Frontend dan Odoo harus satu origin agar cookie terkirim. Saat pengembangan, proxy Vite meneruskan `/web`, `/layes` dan `/odoo` (tautan "buka di Odoo") ke `http://localhost:8069`; di produksi, reverse proxy (nginx/Caddy) melakukan hal yang sama.

## Endpoint

`{c}` = `/clients/<client_id>`. Tanggal `YYYY-MM-DD`, masa `YYYY-MM`.

| Method & path | Parameter | Isi |
|---|---|---|
| `GET /me` | | user, `rights` {read, edit, manage, payroll}, `ai` (asisten AI aktif di server), `ai_provider` ("Anthropic" / "OpenAI" / null), daftar klien |
| `GET /clients` | `period` (default bulan lalu), `all` | Dashboard semua klien: NPWP, PKP, lock date, jumlah entri draft, entri terakhir, `obligations`. Hanya klien dengan layanan Pajak masa kecuali `all=1`; `hidden` = jumlah yang disaring |
| `GET {c}` | `period`, `year` | Kartu klien + `position` (kas, piutang, hutang hari ini) + `monthly` (pendapatan, biaya, laba per bulan) |
| `GET {c}/tax/ppn` | `year` | Per bulan: keluaran, masukan, lebih bayar masuk (`carry_in`) / dibawa (`carry_out`), kurang bayar (`payable`), status setor |
| `GET {c}/tax/pph21` | `year` | Per bulan: PPh 21 di buku besar; bila boleh lihat gaji: jumlah karyawan, bruto, PPh 21 slip |
| `GET {c}/tax/credits` | `year` | Daftar kredit pajak PPh 22/23/25 + total per jenis |
| `GET {c}/reports/<jenis>` | `date_to`, `target_move` (posted/all) | `neraca`, `laba_rugi`, `modal`, `arus_kas`, `rasio`, `pph_final`, `fiskal`. `columns` + `lines` (`style`: header/category/detail/total/ratio) |
| `GET {c}/reports/<jenis>/export` | sama + `format` (pdf/xlsx) | Unduhan file (pakai sebagai link biasa) |
| `GET {c}/trial-balance` | `date_from`, `date_to`, `target_move` | Neraca Saldo: saldo awal, debit, kredit, saldo akhir per akun |
| `GET {c}/ledger` | `account_id`, `date_from`, `date_to`, `target_move` | Buku Besar satu akun dengan saldo berjalan |
| `GET {c}/accounts` | `internal_group` (mis. `income,expense`) | Bagan akun untuk pilihan di form |
| `GET {c}/fiscal-corrections` | `year` | Koreksi fiskal + total positif/negatif |
| `POST {c}/fiscal-corrections` | body `{year, account_id, kind, amount, name}` | Tambah koreksi manual |
| `PATCH {c}/fiscal-corrections/<id>` | body: field yang diubah | Ubah koreksi manual |
| `DELETE {c}/fiscal-corrections/<id>` | body `{}` | Hapus koreksi manual (koreksi otomatis → 422) |
| `POST {c}/fiscal-corrections/generate` | body `{year}` | Hitung ulang koreksi otomatis; koreksi manual tetap |
| `GET {c}/filings` | `year` | Checklist lapor SPT Masa: per bulan, setiap kewajiban (status setor + `report_status` + `filing`). Non-PKP tanpa PPN |
| `POST {c}/filings` | body `{period, obligation, report_date, bpe_number?, ntpn?, payment_date?, note?, attachment?}` | Tandai SPT Masa sudah dilapor. `attachment` = `{name, mimetype, data}` base64, PDF/PNG/JPG maks. 10 MB. Ganda → 422 |
| `PATCH {c}/filings/<id>` | body: field yang diubah; `attachment: null` hapus bukti | Masa & jenis tidak bisa diubah (400) |
| `DELETE {c}/filings/<id>` | body `{}` | Batalkan tanda lapor + hapus bukti |
| `GET {c}/filings/<id>/attachment` | | Unduh bukti lapor (link biasa) |
| `GET {c}/notes` · `POST {c}/notes` | body `{body, pinned?}` | Catatan tim per klien (disematkan dulu, terbaru dulu) |
| `PATCH {c}/notes/<id>` · `DELETE` | body `{body?, pinned?}` | Isi/hapus hanya penulis atau Accounting Administrator; semat boleh semua penulis catatan |
| `PATCH {c}/lock-dates` | body `{fiscalyear_lock_date?, tax_lock_date?}` (tanggal atau `null`) | Tutup buku. Accounting Administrator; ditulis dengan sudo setelah cek grup (res.company hanya bisa ditulis Settings di Community). Tanggal ≥ hari ini atau masih ada draft s.d. tanggal itu → 422. Hard lock tidak disediakan |
| `PATCH {c}/filing-since` | body `{since: "YYYY-MM" \| null}` | Masa pertama yang lapor SPT-nya dicatat di aplikasi (`filing_since` di data klien). Masa sebelumnya berstatus lapor `luar`. Accounting Administrator, sudo seperti lock date; masa depan → 422 |
| `POST {c}/ai/filing-extract` | body `{period, obligation, attachment {name, mimetype, data}}` | Asisten AI membaca BPE / bukti setor (PDF/PNG/JPG, maks. 10 MB) → `fields` {report_date?, bpe_number?, ntpn?, payment_date?, note?} yang lolos pemeriksaan, `warnings` (jenis SPT, masa, NPWP beda dengan klien, tanggal di masa depan, format NTPN; dihitung di server, bukan oleh model), `document`. Tidak menyimpan. Bookkeeper; 503 bila AI tidak aktif |
| `POST {c}/ai/reminder-draft` | body `{period, channel: whatsapp\|email, instructions?}` | Draf pesan pengingat setor/lapor ke klien. `facts` = kewajiban masa yang belum beres (teks berformat dari buku besar, satu-satunya angka yang boleh dipakai model); `warnings` = jumlah Rp / tanggal di draf yang tidak ada di `facts`; `contact` {email, phone, whatsapp} dari data company. Tidak menyimpan / mengirim; tidak ada yang perlu diingatkan → 422. Bookkeeper; 503 bila AI tidak aktif |
| `GET /ai/history` | `scope` (mine/all), `feature`, `status` (ok/error/limited), `client_id`, `limit` (maks. 100), `offset` | Riwayat permintaan AI terbaru dulu + `usage` {used, limit} milik user + `can_manage`. Bookkeeper melihat miliknya; `scope=all` hanya Accounting Administrator (403) |
| `GET /ai/history/<id>` | | Satu log dengan `result` (isian form / draf pesan asli sebelum diedit staf). Log orang lain → 404 kecuali Accounting Administrator |
| `GET /ai/settings` | | `daily_limit`, semua parameter Kazu AI (`chat_*`, PRD §6.2) dan `openai_key` (terpasang ya/tidak). Accounting Administrator |
| `PATCH /ai/settings` | body `{daily_limit?, chat_enabled?, chat_widget_enabled?, chat_drafts_enabled?, chat_cross_client?, chat_model?, chat_model_escalate?, chat_daily_limit?, chat_max_tool_rounds?, chat_retention_days?}` | Hanya kunci yang dikirim, dikembalikan apa adanya. `daily_limit` (0-10000, 0 = tanpa batas) = batas fitur AI selain Kazu (`ai_daily_limit`, default 30). Accounting Administrator, ditulis dengan sudo |
| `GET /ai/chats` | `q`, `scope` (mine/all), `user_id` (scope=all), `limit` (maks. 200), `offset` | Percakapan Kazu AI, disematkan lalu terbaru dulu. `scope=all` hanya Accounting Administrator (403), dan hanya percakapan yang semua kliennya boleh ia buka |
| `POST /ai/chats` | body `{context?}` | Percakapan baru kosong |
| `GET /ai/chats/<id>` | | Percakapan + `messages[]` (`role`, `content`, `blocks` {links, reports, sources}, `warnings`, `tool_calls`, `feedback`). Milik sendiri; Accounting Administrator boleh membaca milik staf lain |
| `PATCH /ai/chats/<id>` | body `{name?, pinned?}` | Hanya pemilik |
| `DELETE /ai/chats/<id>` | | Diarsipkan; dihapus permanen oleh retensi (`chat_retention_days`) |
| `POST /ai/chats/<id>/messages` | body `{text (1-2000), context {client_id?, period? YYYY-MM, route?, record?}}` | Satu giliran Kazu AI → `{user_message, message, chat, usage}`. Klien di `context` harus boleh dibuka (404). 429 bila `chat_daily_limit` tercapai; 404 bila `chat_enabled` mati; 503 tanpa `OPENAI_API_KEY` |
| `POST /ai/chats/<id>/messages/<mid>/feedback` | body `{feedback: up/down/null, note?}` | Penilaian staf atas satu jawaban |
| `GET {c}/aging` | `kind` (receivable/payable), `date` | Umur piutang/hutang per mitra + dokumen: belum jatuh tempo, 1–30, 31–60, 61–90, > 90 hari. Sisa per tanggal = saldo − pelunasan (partial reconcile) s.d. tanggal itu |
| `GET {c}/aging/export` | sama | Excel |
| `GET {c}/assets` | `year` | Aset: penyusutan komersial (jurnal terposting) vs fiskal (UU PPh Pasal 11, rumus sama dengan koreksi otomatis), nilai buku awal/akhir, selisih |
| `GET {c}/assets/export` | `year` | Excel lampiran daftar penyusutan fiskal |
| `GET {c}/payroll` | `year` | PPh 21 per karyawan dari slip terposting + perhitungan 1721-A1 (bruto, biaya jabatan, iuran pensiun, neto, PTKP, PKP, PPh Pasal 17 setahun, sudah dipotong, selisih). Butuh akses slip gaji (403); modul payroll tidak terpasang → 400. NIK hanya untuk grup HR |
| `GET {c}/payroll/export` | `year` | Excel rekap 1721-A1 |
| `GET {c}/documents` | `state` (draft/posted/all), `type` (out_invoice,in_invoice,...), `q`, `date_from`, `date_to`, `limit` (≤ 200), `offset` | Daftar dokumen terbaru dulu + `counts` draft/posted (filter yang sama kecuali `state`) + `url` ke web client Odoo. Kas & bank juga berisi `cash_in`/`cash_out` (pindah antar kas mengisi keduanya); `generated` = jurnal pembayaran/mutasi bank |
| `POST {c}/documents/{id}/post` · `POST {c}/documents/{id}/draft` | body `{}` | Posting draft / kembalikan ke draft (Bookkeeper, tanpa sudo: tanggal kunci & field wajib Odoo → 422). Dokumen yang sudah ada pembayarannya tidak bisa dikembalikan ke draft dari sini (422). Respons = satu baris dokumen |
| `DELETE {c}/documents/{id}` | body `{}` | Hapus dokumen draft (Bookkeeper). Terposting → 422; aturan hapus Odoo (mis. draft yang pernah diposting) → 422 |
| `GET {c}/form-options` | | Pilihan form: `taxes` aktif klien {id, name, use sale/purchase, amount, kind}, `journals` {id, name, code, type, default_account_id}, `analytic_accounts` (cost center), `countries`, `kode_transaksi` & `document_types` (label Indonesia) |
| `POST {c}/moves/preview` | body = body `POST {c}/moves` (faktur/tagihan/retur saja) | Tanpa menyimpan (`account.move.new`): `totals` {untaxed, tax, total, taxes[{name, amount, base}]} dari `tax_totals` Odoo (`base` = dasar pengenaan per pajak; PPN non-mewah = DPP nilai lain 11/12, akhiran " (on DPP)" dari l10n_id dibuang dari `name`) + `lines` dengan akun, pajak, harga & nama default untuk isian yang tidak dikirim. Readonly boleh |
| `POST {c}/moves` | body `{move_type, journal_id?, partner_id?, invoice_date?, invoice_date_due?, date?, ref?, narration?, kode_transaksi?, reversed_entry_id?, lines, post?}` | Buat dokumen draft (Bookkeeper); `post: true` langsung posting, gagal posting → 422 tanpa menyimpan apa pun. Baris faktur `{product_id?, name?, account_id?, quantity?, price_unit?, discount?, tax_ids?, analytic_account_id?}`: isian yang tidak dikirim diisi default Odoo. Baris jurnal (`move_type: entry`, jurnal wajib; jurnal otomatis Odoo selisih kurs / PPN basis kas / valuasi stok → 400 dan tidak ada di `form-options`) `{account_id, partner_id?, name?, debit, credit, analytic_account_id?}`; tidak seimbang → 422. Setiap id harus milik klien (400); produk persediaan → 422 (stok di Odoo). Pesan chatter "Dibuat dari aplikasi konsultan" |
| `GET {c}/moves/{id}` · `PATCH` | body: field yang diubah; `lines` mengganti semua baris; `post?` | Dokumen + baris untuk form: `totals`, `residual`, `payment_state`, `reversed_entry`, `editable` (draft, bukan jurnal pembayaran/mutasi bank, Bookkeeper), `can_pay`, `generated` |
| `GET {c}/assets/drafts` | | Aset Draft (belum disusutkan) + `can_create`; `GET {c}/assets` hanya memuat aset yang sudah dikonfirmasi |
| `POST {c}/assets` | body `{name, acquisition_date, value, account_asset_id, depreciation_start_date?, salvage_value?, method?, useful_life?, opening_accumulated?, fiscal_group?, account_depreciation_id?, account_expense_id?, analytic_account_id?}` | Aset Draft (Bookkeeper). Onchange model diterapkan: mulai disusutkan default awal bulan berikutnya, akun akumulasi/biaya default dari akun aset (tidak ada default → 400), `fiscal_group` mengisi masa manfaat Pasal 11 (bangunan = garis lurus) |
| `GET {c}/assets/{id}` · `PATCH` · `DELETE` | body: field yang diubah | Aset + `lines` (jadwal: tanggal, jumlah, jurnal), `editable`, `can_dispose`, `can_reset`. PATCH: Draft bebas; berjalan hanya `name` & `fiscal_group` (lainnya 422). DELETE: hanya Draft |
| `POST {c}/assets/{id}/confirm` · `/draft` · `/dispose` | dispose: body `{disposal_date, account_disposal_id?}` | Konfirmasi (jadwal + posting penyusutan bulan yang sudah lewat), kembali ke Draft (hanya sebelum ada jurnal), pelepasan (jurnal sebesar nilai buku; penyusutan terposting setelah tanggal itu → 422) |
| `POST {c}/moves/{id}/assets` | body `{}` | Satu aset Draft per baris tagihan terposting berakun aset tetap (`can_create_asset` di detail dokumen); tidak ada baris tersisa → 422 |
| `GET {c}/employees` · `POST` · `PATCH {c}/employees/{id}` | body `{name, nik?, job_title?, wage?, ptkp?, bpjs?, cost_center_id?, email?}` | Karyawan klien (hak slip gaji; tanpa → 403). NIK 16 angka (BPMP Coretax) |
| `GET {c}/payroll/runs` · `POST` | `year` · body `{period: YYYY-MM}` | Batch gaji setahun + `can_create`. POST: batch + slip semua karyawan (gaji pokok + komponen berulang slip terakhir); masa yang sudah ada → 422. HR Administrator |
| `GET {c}/payroll/runs/{id}` · `DELETE` | | Batch + `slips` (komponen, bruto, BPJS, TER, PPh 21, bersih) + `components`. DELETE hanya Draft |
| `POST {c}/payroll/runs/{id}/compute` · `/post` · `/draft` | body `{}` | Hitung ulang, posting jurnal gaji, kembali ke Draft (jurnal gaji dihapus). compute/post pada batch terposting → 422 |
| `PATCH {c}/payroll/slips/{id}` | body `{lines?: [{component_id, amount}], ptkp_status?, final?}` | Ganti komponen slip lalu hitung ulang slip itu (Draft saja) |
| `GET {c}/imports/template` | `kind` (faktur/tagihan/kas/jurnal) | Templat Excel klien: sheet Data (judul kolom tetap, wajib berlatar hijau), Contoh, Referensi (kode akun, jurnal, nama pajak, cost center klien) dan Petunjuk (termasuk padanan kolom Excel lama) |
| `POST {c}/imports` | body `{kind, file {name, data base64}, commit?}` | .xlsx/.csv maks. 5 MB, maks. 300 dokumen; baris dikelompokkan per "No Dokumen". Tanpa `commit`: periksa saja, `documents[]` {doc, rows, date, partner, lines, total, errors, warnings}. `commit: true`: semua dibuat sebagai DRAFT dalam satu transaksi, hanya bila tidak ada yang gagal (selain itu 422, tidak ada yang tersimpan). Validasi lewat `_move_vals` yang sama dengan form; mitra dicocokkan lewat NPWP (15/16 digit setara) lalu nama; referensi/tanggal sama dengan dokumen yang sudah ada → peringatan "kemungkinan ganda". Bookkeeper |
| `POST {c}/ai/move-extract` | body `{move_type: out_invoice\|in_invoice, attachment}` | Asisten AI membaca PDF/foto faktur atau tagihan → `fields` {partner (dicocokkan server), counterparty {name, npwp}, invoice_date, invoice_date_due, ref (NSFP 17 digit untuk tagihan, selain itu nomor invoice), lines [{name, quantity, price_unit, discount, tax_ids}]} + `warnings` (NPWP klien beda, mitra belum ada, tanggal dokumen di masa depan, jumlah baris ≠ subtotal, total Odoo ≠ total dokumen). PPN dipilih server: pajak PPN klien yang nilainya cocok dengan PPN dokumen. Tidak menyimpan; dicatat di Riwayat AI |
| `POST {c}/moves/{id}/payments` | body `{journal_id (bank/kas), date, amount, memo?}` | Catat pembayaran faktur/tagihan terposting (wizard Register Payment Odoo). Melebihi sisa → 400 (lebih bayar ditangani di Odoo) |
| `GET {c}/partners` · `POST` | `q`, `limit` (≤ 200) · body `{name, vat?, country_id?, document_type?, document_number?, kode_transaksi?, email?, phone?, street?, city?}` | Mitra klien (milik klien atau bersama; tanpa kontak anak, user, company) + `can_create`. Mitra baru milik klien, negara default Indonesia. NPWP disimpan angka saja; Indonesia / tanpa negara harus 15 atau 16 angka (400) |
| `GET {c}/partners/{id}` · `PATCH` | body: field yang diubah | Satu mitra; `editable` = Bookkeeper + hak tulis Odoo atas mitra itu. Mitra bersama boleh diubah (berlaku di semua klien) |
| `GET {c}/products` · `POST` | `q`, `limit` · body `{name, default_code?, type: service\|consu, list_price?, standard_price?, sale_tax_ids?, purchase_tax_ids?}` | Produk/jasa klien + `can_create`; `sale_taxes`/`purchase_taxes` hanya pajak klien ini. Produk baru milik klien, tanpa stok (persediaan dibuat di Odoo) |
| `PATCH {c}/products/{id}` | body: field yang diubah | Hanya produk milik klien yang bukan persediaan (`editable`); produk bersama / persediaan → 422. Pajak dari klien lain atau jenis salah → 400 |
| `GET {c}/efaktur` · `POST {c}/efaktur` | `period`; POST body `{invoice_ids}` | Faktur keluaran ber-PPN masa + kendala per faktur + dokumen XML; POST membuat XML Coretax lewat modul Odoo `l10n_id_efaktur_coretax` (Bookkeeper; validasi Odoo → 422). Lihat [prd-coretax.md](prd-coretax.md) |
| `GET {c}/efaktur/documents/{id}/xml` · `DELETE {c}/efaktur/documents/{id}` | – | Unduh XML e-Faktur / hapus dokumen XML (faktur bisa dibuat ulang) |
| `POST {c}/efaktur/numbers` | `{items: [{id, nsfp}]}` | Catat nomor faktur pajak Coretax (17 angka, null = hapus) pada faktur keluaran; juga dipakai "catat dari berkas Coretax" di rekonsiliasi |
| `GET {c}/retur` · `GET {c}/retur/export` | `period` | Nota retur pembelian ber-PPN Masukan + kendala; XML `InputTaxInvoiceReturn` (Retur Pajak Masukan), 422 bila ada kendala (tagihan asal tanpa nomor faktur 17 angka, NPWP pemasok) |
| `POST {c}/bupot/numbers` | `{items: [{id (baris pajak), number}]}` | Catat nomor bukti potong Coretax pada baris BPPU |
| `GET {c}/bupot` | `period` | Calon bukti potong BPPU (PPh 23/4(2) dari tagihan pembelian) dan BPMP (slip gaji, butuh grup HR) + kendala + KOP per pajak |
| `GET {c}/bupot/export` | `period`, `kind` (bpu/bpmp) | XML impor Coretax `BpuBulk` / `MmPayrollBulk`; 422 bila masih ada kendala |
| `PATCH {c}/taxes/{id}` | `{tax_object_code}` (NN-NNN-NN) | Kode objek pajak Coretax pajak PPh (Accounting Administrator) |
| `GET {c}/ppn-recon` | `period` | PPN buku besar (keluaran/masukan, dari faktur vs jurnal lain) + temuan: jurnal manual, beda masa tanggal faktur, belum XML e-Faktur, tagihan tanpa nomor faktur / pemasok tanpa NPWP, PPN Masukan lewat 3 masa |
| `POST {c}/ppn-recon/coretax` | `{period, side (keluaran/masukan), file{name, data}}` (XLSX/CSV ≤ 5 MB) | Cocokkan daftar faktur Coretax dengan dokumen Odoo masa itu: cocok, PPN berbeda, hanya di Odoo, hanya di Coretax. Berkas tidak disimpan |
| `GET /client-profiles` | `status` (active/archived/all), `q` | Kelola klien ([prd-klien.md](prd-klien.md)): klien di Allowed Companies termasuk yang diarsipkan, profil ringkas + `issues` (data belum lengkap) + `counts` + `can_create` |
| `GET /client-form-options` | | Bentuk usaha, bidang, layanan (`selectable`; payroll tidak bisa dipilih), provinsi, staf (hanya untuk Accounting Administrator), nilai bawaan wizard |
| `POST /clients/check` | `{name?, vat?, exclude_id?}` | `name_taken`, `vat_matches` (klien lain dengan NPWP sama; nama disembunyikan bila tidak boleh dibuka). Accounting Administrator |
| `POST /clients` | profil + `{banks: [{bank_name, account_number, holder_name?}], staff_ids}` | Wizard klien baru, satu transaksi: company (sudo) + bagan akun `id_layes` + profil + rekening + akses staf → `{id}`. Accounting Administrator. Nama unik (422), NPWP 15/16 angka, logo PNG/JPG ≤ 1 MB base64 |
| `GET {c}/profile` · `PATCH` | body: field profil yang diubah (`name, legal_form, business_type, klu, vat, tku_branch, pkp, pkp_number, pkp_date, kpp, street, street2, city, state_id, zip, phone, email, books_start, fiscal_year_end_month/day, filing_since (YYYY-MM), services, manager_id, logo, contacts`) | Profil lengkap (juga untuk klien diarsipkan, hanya-baca). `contacts` dikirim sebagai daftar lengkap; kontak yang tidak ada lagi diarsipkan. Payroll tetap seperti sebelumnya |
| `PUT {c}/staff` | `{user_ids, manager_id?}` | Staf yang boleh membuka klien (hanya company ini yang ditambah/dilepas dari user; pemanggil selalu tetap; company default user tidak bisa dilepas → 422) |
| `POST {c}/bank-accounts` · `PATCH {c}/bank-accounts/{journal_id}` | `{bank_name, account_number, holder_name?}` · `{…, active?}` | Rekening baru memakai ulang jurnal bank templat kosong (MDR1/MDR2/BNI) atau membuat jurnal `BNKn` + akun 105xx-00 (kategori Neraca bank). Nama jurnal & akun = bank + 4 angka terakhir |
| `POST {c}/archive` · `POST {c}/restore` | `{}` | Arsip / aktifkan lagi. Company default user aktif → 422. Klien diarsipkan hilang dari `/me`, dashboard, dan endpoint `{c}` lain (404) |
| `GET {c}/tax-plan` · `PUT` | `period` · `{period, codes, once}` | Pajak yang ditangani klien. `once` = hanya masa itu; selain itu berlaku mulai masa itu. Pajak akhir tahun (PPh 22, 15, 26) dari daftar tetap hanya muncul di masa terakhir tahun buku |
| `GET {c}/company-documents` · `POST` · `DELETE …/{id}` · `GET …/{id}/file` | `{kind, attachment}` (PDF/PNG/JPG ≤ 10 MB) | Akta, NIB, dan dokumen perusahaan lain. Bookkeeper |
| `GET {c}/logins` · `POST` · `PATCH/DELETE …/{id}` | `{kind, name, login?, url?, note?, password?}` | NIK direktur + akun klien tanpa password. Bookkeeper; direktur/PIC terpercaya boleh `GET` |
| `POST {c}/logins/{id}/reveal` | `{}` | Password satu akun; dicatat siapa dan kapan |
| `PATCH {c}/director` | `{name, nik}` | Nama & NIK PIC/direktur (16 angka). Bookkeeper |
| `POST {c}/contacts/{id}/invite` | `{}` | Tautan buat password untuk kontak dengan `vault_access` → `{url, login}`. Accounting Administrator |
| `POST {c}/balance-import/read` | `{file}` | AI membaca neraca saldo dan mengusulkan akun; tidak menyimpan |
| `POST {c}/balance-import` | `{date, lines: [{account_id, debit, credit}]}` | Jurnal draft berisi **selisih** terhadap saldo terposting → `{move_id}` |

Login portal (direktur/PIC klien) hanya bisa memakai `/me`, `{c}/logins` dan `reveal` untuk perusahaannya sendiri; semua
endpoint lain menjawab 403/404. Password dienkripsi dengan `LAYES_VAULT_KEY`: cadangkan kuncinya terpisah dari database dan
jangan diganti, karena password lama tidak bisa dibuka dengan kunci lain.

### Status kewajiban (`obligations[].status`)

Per pajak yang ditangani klien di masa yang dipilih. `manual: true` = setoran dicatat staf (klien mode impor, atau pajak
tanpa akun di bagan akun), nominalnya 0. `pay_only: true` = cukup disetor, tanpa SPT Masa (PPh 25, PPh Final):

- **Terutang** (`amount`) = kredit akun hutang pajak selama masa (PPN: keluaran − masukan).
- **Sisa** (`outstanding`) = semua kredit s.d. akhir masa − semua setoran/kompensasi (debit) s.d. hari ini. `arrears` = bagian sisa dari masa sebelumnya.
- `nihil` tidak ada pajak & tidak ada sisa · `lunas` · `belum` · `segera` ≤ 7 hari ke tenggat · `terlambat` lewat tenggat atau ada tunggakan masa lalu.
- **Lapor** (`report_status`, terpisah dari setor): `dilapor` bila ada data lapor (`filing`) · `belum` (masa belum berakhir atau tenggat lapor masih jauh) · `segera` ≤ 7 hari ke tenggat lapor · `terlambat` lewat tenggat lapor · `luar` masa sebelum `filing_since` klien (lapornya tidak dicatat di aplikasi, jadi tidak dihitung terlambat). SPT nihil/lebih bayar tetap perlu ditandai dilapor.
- **Sisa PPN** (`outstanding`): saldo Hutang PPN Keluaran (22103-00) dikurangi PPN Masukan yang belum dikompensasikan (13604-00, debit s.d. akhir masa − kredit s.d. hari ini) = kurang bayar; `amount` PPN = keluaran − masukan masa itu.
- Tenggat (PMK 81/2024): setor PPh tgl 15 & lapor tgl 20 bulan berikutnya; PPN setor & lapor akhir bulan berikutnya. Bila jatuh pada Sabtu, Minggu, libur nasional bertanggal tetap (1/1, 1/5, 1/6, 17/8, 25/12) atau **cuti global kalender kerja Odoo** (isi libur berpindah & cuti bersama dari SKB 3 Menteri tiap tahun), tenggat bergeser ke hari kerja berikutnya. Konfirmasi ke konsultan pajak.

## Asisten AI (opsional)

`controllers/api_ai.py` memanggil salah satu penyedia, dengan output JSON terstruktur: **Anthropic** bila `ANTHROPIC_API_KEY` diisi (Claude `claude-opus-5-5`, effort `low`, fallback server-side bila model menolak), selain itu **OpenAI** bila `OPENAI_API_KEY` diisi (Responses API, model `OPENAI_MODEL`, default `gpt-5.5`, reasoning `low`, `store=False`). SDK `anthropic` dan `openai` dipasang di image Odoo oleh `Dockerfile` repo ini. Kunci di `.env` (lihat `.env.example`), diteruskan `docker-compose.yml` ke container; lalu `docker compose up -d --build odoo`. Tanpa kunci, `GET /me` → `ai: false`, endpoint AI → 503, dan tombol AI di frontend tidak tampil. Saat ini (Des 2026) dipakai OpenAI sementara.

**Log & batas harian.** Setiap permintaan ke dua endpoint AI dicatat di `l10n_id_layes.ai.log` (staf, klien, fitur, status ok/error/limited, model, token, durasi, ringkasan, hasil). Log ditulis dengan sudo di cursor terpisah supaya tetap tersimpan walau request gagal; user hanya punya hak baca (milik sendiri, atau semua untuk Accounting Administrator). Batas harian dihitung per staf dari permintaan berhasil sejak 00.00 zona waktu user; melewati batas → 429 dan log `limited` (tidak dikirim ke penyedia). Pengecekan dan pemanggilan tidak atomik, jadi permintaan bersamaan di batas terakhir bisa melebihi 1-2.

Prinsip: model hanya membaca dokumen atau merangkai kalimat; angka, tanggal dan perbandingan dihitung di Python (`review_extraction`, `reminder_facts`, `check_draft`, diuji di `tests/test_ai.py` tanpa memanggil API, termasuk bentuk request ke kedua penyedia). Yang dikirim ke penyedia AI: file bukti lapor yang diunggah staf, atau nama klien + kewajiban pajak masa + nama staf (tanpa NPWP).

**Kazu AI (chat, `controllers/api_chat.py`, `docs/prd-asisten-chat.md`).** Selalu OpenAI (`chat_model`, default `gpt-5.4-nano`), Responses API dengan function tools, `store=False`. Tool memanggil method controller yang sama dengan layar dengan `request.params` diganti argumen tool (tanpa sudo, akses klien dicek `_client`), lalu meringkas hasilnya dengan nama field yang tidak bisa tertukar. Hanya baca + tautan (`link_to` menyusun URL dari peta rute server). Aturan pajak hanya dari `data/kazu_rules.md` (`get_rules`); mengubah perhitungan di kode berarti mengubah berkas itu juga. Angka Rupiah di jawaban yang tidak ada di hasil tool → `warnings`. Hasil tool `report` / `aging` juga disimpan sebagai kartu tabel di `blocks.reports` (`{kind, title, as_of, columns[{label, num}], rows[{style, cells}], more, link}`), supaya angka di kartu selalu angka Odoo. Kuota pesan (`chat_daily_limit`, default 150) terpisah dari `ai_daily_limit`; setiap pesan juga satu log `ai.log` fitur `chat` tanpa teks pertanyaan. Percakapan dan pesan di `l10n_id_layes.ai.chat(.message)`, dihapus oleh autovacuum setelah `chat_retention_days` (default 180).

## Data demo

`scripts/seed_clients.py` membuat 3 klien (PT Sinar Niaga Abadi, PT Bangun Karya Teknik, CV Kopi Nusantara) dengan bagan akun Layes dan transaksi 2026 sampai hari ini, dengan kondisi berbeda: PPh 23 dan PPN masa Oktober sengaja belum disetor (terlambat), 2 tagihan draft, dan satu klien non-PKP yang sudah lunas. Admin diberi akses ke semua klien. Backup sebelum seed: `.backup/layes_fase1-pre-clients.dump`.

```
docker compose run -T --rm odoo odoo shell -d layes_fase1 --no-http < scripts/seed_clients.py
docker compose run -T --rm odoo odoo shell -d layes_fase1 --no-http < scripts/seed_consultant_v2.py
```

`scripts/seed_consultant_v2.py` menambah: 5 karyawan + gaji Jan–Nov 2026 (THR Maret) di WM Company dengan setoran PPh 21 tiap bulan kecuali masa terakhir (komponen gaji Layes memakai akun company itu), 3 aset per klien PT Bangun Karya Teknik & PT Sinar Niaga Abadi (satu tanpa kelompok fiskal), SPT Masa Jan–Okt ditandai dilapor untuk 3 klien demo kecuali masa yang memang belum disetor, dan catatan tim. Backup sebelumnya: `.backup/layes_fase1-pre-consultant-v2.dump`.

`scripts/seed_client_profiles.py` (lewat API, boleh diulang) mengisi profil fiktif keempat klien untuk menu Kelola klien: bentuk & bidang usaha, alamat, kontak PIC (`.test`, `0812-0000-xxxx`), nomor pengukuhan PKP, mulai pembukuan, dipantau sejak (kecuali WM Company), penanggung jawab, dan rekening Mandiri di jurnal MDR1. Backup sebelumnya: `.backup/layes_fase1-pre-client-profiles.dump`.

```
docker compose exec -T odoo python3 - layes_fase1 admin admin < scripts/seed_client_profiles.py
```

## Uji

```
docker compose exec -T odoo python3 - layes_fase1 <login> <password> < scripts/smoke_test_api.py
```

Login lewat HTTP seperti frontend, memanggil semua endpoint, mengecek neraca seimbang, Neraca Saldo = Buku Besar, ekspor PDF/Excel, CRUD koreksi fiskal, dan penolakan tulis tanpa JSON. Koreksi uji dihapus lagi di akhir; koreksi otomatis tahun 2026 dihitung ulang.

```
docker compose exec -T odoo python3 - layes_fase1 <login> <password> < scripts/smoke_test_api_v2.py
```

Fitur v2: status & checklist lapor SPT (tambah dengan bukti, unduh, ubah, batal, tolak ganda/non-PKP), catatan, tutup buku (kunci, tolak draft & tanggal hari ini, buka lagi), umur piutang/hutang = posisi hari ini dan = neraca saldo per tanggal lampau, aset (selisih = koreksi fiskal otomatis), PPh 21 per karyawan = rekap bulanan, daftar dokumen (draft = jumlah di kartu klien, filter, cari, halaman). Data uji dikembalikan di akhir.
