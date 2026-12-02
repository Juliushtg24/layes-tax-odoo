# Deploy produksi

Satu server Docker, satu domain. Caddy menyajikan frontend konsultan (`../frontend/dist`) dan meneruskan sisanya ke
Odoo, dengan HTTPS otomatis. Odoo tidak lagi membuka port 8069/8072 ke luar dan berjalan dengan `--proxy-mode`,
`--no-database-list` dan `--db-filter` ke satu database. `/web/database/*` diblok di Caddy.

```
internet ──443──> caddy ──┬── /, /klien/*, /riwayat-ai, /assets/*  -> frontend/dist
                          └── selain itu (/web, /layes, /odoo, /websocket, ...) -> odoo:8069
```

## Sekali di awal

1. Server dengan Docker + Compose v2.24 ke atas, port 80 dan 443 terbuka, DNS domain (A/AAAA) sudah mengarah ke server.
2. Clone kedua repo berdampingan:
   ```bash
   git clone https://github.com/Juliushtg24/layes-tax-odoo.git layes-tax
   git clone https://github.com/Juliushtg24/layes-konsultan-frontend.git frontend
   ```
3. `layes-tax/.env` dari `.env.example`: isi `DOMAIN`, `ODOO_DB`, kunci AI bila dipakai.
   `frontend/.env` dari `.env.example`: `VITE_ODOO_DB` = nama database yang sama.
4. Build frontend (Node 20+):
   ```bash
   cd frontend && npm ci && npm run build
   ```
5. Pulihkan database (atau buat baru lalu pasang modul `l10n_id_layes_consultant`):
   ```bash
   cd layes-tax
   docker compose up -d db
   docker compose exec -T db createdb -U odoo layes_fase1
   docker compose exec -T db pg_restore -U odoo -d layes_fase1 --no-owner < cadangan.dump
   ```
   Filestore Odoo (`/var/lib/odoo/filestore/<db>`, berisi lampiran/bukti lapor) ikut disalin bila memindahkan data lama.
6. Jalankan:
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
   ```
   Buka `https://DOMAIN` dan login dengan akun Odoo.

## Wajib sebelum dipakai klien

- Ganti password user `admin` (dan semua user demo) di Odoo.
- Ganti `admin_passwd` di `config/odoo.conf` (master password).
- Ganti password Postgres (`POSTGRES_PASSWORD` di compose + `db_password` di `config/odoo.conf`). Postgres tidak
  terbuka ke luar, tapi jangan pakai `odoo/odoo`.
- Jadwalkan cadangan harian `pg_dump -Fc` + filestore ke luar server. Jangan simpan cadangan di repo git.

## Update

```bash
cd frontend && git pull && npm ci && npm run build        # Caddy langsung menyajikan dist/ yang baru
cd ../layes-tax && git pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm odoo odoo -d layes_fase1 \
  -u l10n_id_layes_consultant --stop-after-init
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

## Catatan

- `workers = 0` (mode thread, cocok untuk beberapa staf). Untuk lebih banyak user: set `workers` > 0 di
  `config/odoo.conf` dan teruskan `/websocket` ke port `odoo:8072` di `Caddyfile`.
- Volume `caddy-data` menyimpan sertifikat HTTPS. Jangan dihapus: Let's Encrypt membatasi jumlah penerbitan.
- Uji tanpa domain: `DOMAIN=:80` di `.env` (HTTP saja, untuk jaringan lokal).
