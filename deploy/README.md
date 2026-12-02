# Deploy produksi

Satu server Docker, satu domain. Caddy menyajikan frontend konsultan (`../frontend/dist`) dan meneruskan sisanya ke
Odoo, dengan HTTPS otomatis. Odoo tidak lagi membuka port 8069/8072 ke luar dan berjalan dengan `--proxy-mode`,
`--no-database-list` dan `--db-filter` ke satu database. `/web/database/*` diblok di Caddy.

```
internet ──443──> caddy ──┬── /, /klien/*, /riwayat-ai, /assets/*  -> frontend/dist
                          └── selain itu (/web, /layes, /odoo, /websocket, ...) -> odoo:8069
```

## Sekali di awal

1. Server Linux dengan Docker + Compose v2.24 ke atas, `git` dan `rsync`, port 80 dan 443 terbuka, DNS domain (A/AAAA)
   sudah mengarah ke server.
2. User deploy (bukan root) yang masuk grup `docker`, dan satu folder aplikasi miliknya, mis. `/opt/layes`:
   ```bash
   sudo adduser --disabled-password deploy && sudo usermod -aG docker deploy
   sudo mkdir -p /opt/layes && sudo chown deploy: /opt/layes
   ```
   Selanjutnya sebagai user `deploy`:
   ```bash
   cd /opt/layes
   git clone https://github.com/Juliushtg24/layes-tax-odoo.git layes-tax
   mkdir -p frontend/dist backups      # dist/ diisi CI frontend; buat dulu agar tidak dibuat Docker sebagai root
   ```
3. Rahasia produksi, di luar git (repo ini publik; `deploy.sh` menolak server yang mengubah file yang dilacak git):
   - `layes-tax/.env` dari `.env.example`: `DOMAIN`, `ODOO_DB`, `POSTGRES_PASSWORD`, kunci AI bila dipakai.
   - `layes-tax/config/odoo.prod.conf` = salinan `config/odoo.conf` dengan `admin_passwd` baru (master password) dan
     `db_password` = `POSTGRES_PASSWORD`. `deploy.sh` menolak bila `admin_passwd` masih bawaan repo.
   ```bash
   cd layes-tax && cp .env.example .env && cp config/odoo.conf config/odoo.prod.conf && chmod 600 .env config/odoo.prod.conf
   ```
4. Pulihkan database (atau buat baru lalu pasang modul `l10n_id_layes_consultant`):
   ```bash
   docker compose up -d db
   docker compose exec -T db createdb -U odoo layes_fase1
   docker compose exec -T db pg_restore -U odoo -d layes_fase1 --no-owner < cadangan.dump
   ```
   Filestore Odoo (`/var/lib/odoo/filestore/<db>`, berisi lampiran/bukti lapor) ikut disalin bila memindahkan data lama.
5. Atur CI/CD (bagian berikut), lalu jalankan workflow backend dan frontend sekali secara manual
   (Actions -> CI/CD -> Run workflow). Buka `https://DOMAIN` dan login dengan akun Odoo.

## Wajib sebelum dipakai klien

- Ganti password user `admin` (dan semua user demo) di Odoo.
- `admin_passwd` dan `db_password` di `config/odoo.prod.conf`, `POSTGRES_PASSWORD` di `.env` (langkah 3). Volume
  database yang sudah ada tetap memakai password lamanya: `docker compose exec db psql -U odoo -c "ALTER USER odoo PASSWORD '...'"`.
- Jadwalkan cadangan harian `pg_dump -Fc` + filestore ke luar server. Cadangan pra-deploy (`/opt/layes/backups`,
  14 terakhir) hanya untuk rollback, bukan pengganti cadangan harian. Jangan simpan cadangan di repo git.

## CI/CD (GitHub Actions)

| Repo | Pull request / push cabang lain | Push ke `main` |
|---|---|---|
| `layes-tax-odoo` (`.github/workflows/ci-cd.yml`) | cek sintaks Python/XML; pasang modul di database baru, `scripts/ci_bootstrap.py` (company Indonesia + bagan akun Layes), jalankan semua tes modul (~10 menit) | tes lulus -> SSH ke server, jalankan `deploy/deploy.sh` |
| `layes-konsultan-frontend` (`.github/workflows/ci-cd.yml`) | `npm ci`, typecheck + build | build lulus -> `rsync` `dist/` ke `/opt/layes/frontend/dist` |

`deploy.sh` per commit: checkout commit itu -> build image -> **hanya bila folder `addons/<modul>` berubah**: cadangan
`pg_dump`, stop Odoo, `-u <modul yang berubah>` -> start -> cek `/web/health`. Upgrade atau health check gagal = kode
kembali ke commit sebelumnya dan Odoo dijalankan lagi; path cadangan dicetak di log. Riwayat: `layes-tax/.deploy/history.log`.

**Urutan rilis:** fitur yang butuh endpoint baru -> merge backend dulu, tunggu deploy-nya hijau, baru merge frontend.

### Pengaturan di GitHub (kedua repo)

1. Kunci SSH khusus deploy (di komputer sendiri), pasang kunci publiknya di server:
   ```bash
   ssh-keygen -t ed25519 -N "" -C "github-deploy" -f layes_deploy
   ssh-copy-id -i layes_deploy.pub deploy@SERVER      # atau tambahkan ke /home/deploy/.ssh/authorized_keys
   ssh-keyscan -p 22 SERVER                            # keluaran ini = SSH_KNOWN_HOSTS
   ```
2. Settings -> Environments -> **New environment** `production`. Opsional: *Required reviewers* (deploy menunggu
   persetujuan) dan *Deployment branches* = `main`.
3. Di environment `production`:

   | Jenis | Nama | Isi |
   |---|---|---|
   | Secret | `SSH_PRIVATE_KEY` | isi file `layes_deploy` (kunci privat) |
   | Secret | `SSH_KNOWN_HOSTS` | keluaran `ssh-keyscan` |
   | Variable | `DEPLOY_HOST` | IP / nama host server |
   | Variable | `DEPLOY_USER` | `deploy` |
   | Variable | `DEPLOY_PATH` | `/opt/layes` |
   | Variable | `DEPLOY_PORT` | opsional, default `22` |
   | Variable | `APP_URL` | opsional, `https://DOMAIN`, untuk cek dari luar setelah deploy |
   | Variable | `VITE_ODOO_DB` | repo frontend saja: nama database (= `ODOO_DB`) |

   Hapus file kunci privat dari komputer setelah disimpan di GitHub.

### Rollback dan deploy manual

Actions -> CI/CD -> **Run workflow**, isi `ref` dengan commit/tag lama (kosong = `main`). Tes tidak diulang. Backend:
`upgrade_modules` memaksa upgrade modul tertentu (mis. `l10n_id_layes` setelah perubahan bagan akun).
Rollback kode tidak membalik migrasi database: bila perlu, pulihkan cadangan pra-deploy:
```bash
cd /opt/layes/layes-tax
C="docker compose -f docker-compose.yml -f docker-compose.prod.yml"
$C stop odoo
$C exec -T db dropdb -U odoo layes_fase1 && $C exec -T db createdb -U odoo layes_fase1
$C exec -T db pg_restore -U odoo -d layes_fase1 --no-owner < ../backups/<file>.dump
$C up -d odoo
```

Deploy manual tanpa GitHub (di server): `bash deploy/deploy.sh $(git rev-parse origin/main) "$PWD"` setelah `git fetch`.

## Catatan

- `workers = 0` (mode thread, cocok untuk beberapa staf). Untuk lebih banyak user: set `workers` > 0 di
  `config/odoo.prod.conf` dan teruskan `/websocket` ke port `odoo:8072` di `Caddyfile`.
- Volume `caddy-data` menyimpan sertifikat HTTPS. Jangan dihapus: Let's Encrypt membatasi jumlah penerbitan.
- Uji tanpa domain: `DOMAIN=:80` di `.env` (HTTP saja, untuk jaringan lokal).
