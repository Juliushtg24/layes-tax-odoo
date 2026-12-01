# API Konsultan Pajak (`l10n_id_layes_consultant`)

JSON API untuk frontend konsultan di `frontend/` (React + Vite). **Satu company Odoo = satu klien.** Klien yang boleh dibuka seorang konsultan = *Allowed Companies* di user Odoo-nya.

## Koneksi

| Hal | Nilai |
|---|---|
| Prefix | `/layes/api/v1` |
| Format | JSON polos (`type='json2'` Odoo 20). GET: parameter di query string. POST/PATCH/DELETE: body JSON dengan `Content-Type: application/json` (wajib, juga untuk DELETE; ini pengganti token CSRF) |
| Login | `POST /web/session/authenticate` (JSON-RPC bawaan): `{"jsonrpc":"2.0","method":"call","params":{"db":"layes_fase1","login":"...","password":"..."}}` → cookie `session_id` |
| Logout | `POST /web/session/destroy` (JSON-RPC, body `{"jsonrpc":"2.0","method":"call","params":{}}`) |
| Hak akses | Tanpa sudo: grup Odoo berlaku. Baca = *Show Accounting Features - Readonly*; koreksi fiskal tulis = *Accounting Administrator*; data gaji = *HR Administrator* |
| Error | Kode status HTTP + body `{"name","message",...}`: 400 parameter salah, 401/403 belum login / tidak berhak, 404 klien atau data tidak ada, 415 bukan JSON, 422 aturan bisnis (mis. akun bersaldo tanpa Kategori Laporan) |

Frontend dan Odoo harus satu origin agar cookie terkirim. Saat pengembangan, proxy Vite meneruskan `/web` dan `/layes` ke `http://localhost:8069`; di produksi, reverse proxy (nginx/Caddy) melakukan hal yang sama.

## Endpoint

`{c}` = `/clients/<client_id>`. Tanggal `YYYY-MM-DD`, masa `YYYY-MM`.

| Method & path | Parameter | Isi |
|---|---|---|
| `GET /me` | | user, `rights` {read, manage, payroll}, daftar klien |
| `GET /clients` | `period` (default bulan lalu) | Dashboard semua klien: NPWP, PKP, lock date, jumlah entri draft, entri terakhir, `obligations` |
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

### Status kewajiban (`obligations[].status`)

Per kewajiban PPN, PPh 21, PPh 23, PPh 4(2) untuk masa yang dipilih:

- **Terutang** (`amount`) = kredit akun hutang pajak selama masa (PPN: keluaran − masukan).
- **Sisa** (`outstanding`) = semua kredit s.d. akhir masa − semua setoran/kompensasi (debit) s.d. hari ini. `arrears` = bagian sisa dari masa sebelumnya.
- `nihil` tidak ada pajak & tidak ada sisa · `lunas` · `belum` · `segera` ≤ 7 hari ke tenggat · `terlambat` lewat tenggat atau ada tunggakan masa lalu.
- Tenggat (PMK 81/2024): setor PPh tgl 15 & lapor tgl 20 bulan berikutnya; PPN setor & lapor akhir bulan berikutnya. Bila jatuh pada Sabtu, Minggu, libur nasional bertanggal tetap (1/1, 1/5, 1/6, 17/8, 25/12) atau **cuti global kalender kerja Odoo** (isi libur berpindah & cuti bersama dari SKB 3 Menteri tiap tahun), tenggat bergeser ke hari kerja berikutnya. Konfirmasi ke konsultan pajak.

## Data demo

`scripts/seed_clients.py` membuat 3 klien (PT Sinar Niaga Abadi, PT Bangun Karya Teknik, CV Kopi Nusantara) dengan bagan akun Layes dan transaksi 2026 sampai hari ini, dengan kondisi berbeda: PPh 23 dan PPN masa Oktober sengaja belum disetor (terlambat), 2 tagihan draft, dan satu klien non-PKP yang sudah lunas. Admin diberi akses ke semua klien. Backup sebelum seed: `.backup/layes_fase1-pre-clients.dump`.

```
docker compose run -T --rm odoo odoo shell -d layes_fase1 --no-http < scripts/seed_clients.py
```

## Uji

```
docker compose exec -T odoo python3 - layes_fase1 <login> <password> < scripts/smoke_test_api.py
```

Login lewat HTTP seperti frontend, memanggil semua endpoint, mengecek neraca seimbang, Neraca Saldo = Buku Besar, ekspor PDF/Excel, CRUD koreksi fiskal, dan penolakan tulis tanpa JSON. Koreksi uji dihapus lagi di akhir; koreksi otomatis tahun 2026 dihitung ulang.
