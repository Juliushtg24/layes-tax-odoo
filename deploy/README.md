# Deploy (staging & produksi)

Satu server Docker, satu domain. Caddy menyajikan frontend konsultan (`../frontend/dist`) dan meneruskan sisanya ke
Odoo, dengan HTTPS otomatis. Odoo tidak lagi membuka port 8069/8072 ke luar dan berjalan dengan `--proxy-mode`,
`--no-database-list` dan `--db-filter` ke satu database. `/web/database/*` diblok di Caddy.

```
internet ──443──> caddy ──┬── /, /klien/*, /riwayat-ai, /assets/*  -> frontend/dist
                          └── selain itu (/web, /layes, /odoo, /websocket, ...) -> odoo:8069
```

## Sekali di awal (per server: staging, produksi)

1. VPS Ubuntu 24.04 (mis. Hostinger VPS KVM 2: 2 vCPU, 8 GB RAM) dengan kunci SSH admin. DNS domain hanya berisi
   record **A** (dan AAAA bila ada) ke IP VPS itu; hapus record lain untuk nama yang sama (mis. CDN web hosting),
   kalau tidak sertifikat HTTPS gagal terbit.
2. Jalankan `deploy/server-setup.sh` sebagai root (lewat `sudo`) (Docker, firewall ufw 22/80/443, swap 4 GB, pembaruan keamanan
   otomatis, user `deploy`, `/opt/layes`, clone repo, `.env` dan `config/odoo.prod.conf` dengan password acak):
   ```bash
   ssh admin@IP "sudo DEPLOY_PUBKEY='$(cat ~/.ssh/layes_github_deploy.pub)' bash -s -- staging.layesconsultant.com staging"      < deploy/server-setup.sh
   ```
   Argumen kedua `staging` = header `X-Robots-Tag: noindex` (tidak diindeks mesin pencari); untuk produksi `production`.
3. Rahasia server ada di luar git (repo ini publik; `deploy.sh` menolak server yang mengubah file yang dilacak git):
   `layes-tax/.env` (`DOMAIN`, `ODOO_DB`, `POSTGRES_PASSWORD`, kunci AI) dan `layes-tax/config/odoo.prod.conf`
   (`admin_passwd` = master password, `db_password` = `POSTGRES_PASSWORD`). Kunci AI diisi sendiri di `.env` bila dipakai.
   `LAYES_VAULT_KEY` mengenkripsi password akun klien: cadangkan terpisah dari database dan jangan diganti. Server yang dibuat
   sebelum kunci ini ada: `echo "LAYES_VAULT_KEY=$(openssl rand -hex 32)" >> .env`, lalu deploy ulang.
4. Pulihkan database (atau buat baru lalu pasang modul `l10n_id_layes_consultant`):
   ```bash
   cd /opt/layes/layes-tax
   docker compose up -d db
   docker compose exec -T db createdb -U odoo layes_fase1
   docker compose exec -T db pg_restore -U odoo -d layes_fase1 --no-owner < cadangan.dump
   ```
   Filestore Odoo (`/var/lib/odoo/filestore/<db>`, berisi lampiran/bukti lapor) ikut disalin bila memindahkan data lama.
5. Atur CI/CD (bagian berikut), lalu jalankan workflow backend dan frontend sekali secara manual
   (Actions -> CI/CD -> Run workflow). Buka `https://DOMAIN` dan login dengan akun Odoo.

## Wajib sebelum dipakai klien

- Ganti password user `admin` (dan semua user demo) di Odoo.
- Password database dan master password sudah acak bila server disiapkan dengan `server-setup.sh`. Volume database
  yang dibuat sebelum `.env` diisi tetap memakai password lamanya: `docker compose exec db psql -U odoo -c "ALTER USER odoo PASSWORD '...'"`.
- Jadwalkan cadangan harian `pg_dump -Fc` + filestore ke luar server. Cadangan pra-deploy (`/opt/layes/backups`,
  14 terakhir) hanya untuk rollback, bukan pengganti cadangan harian. Jangan simpan cadangan di repo git.

## CI/CD (GitHub Actions)

| Repo | Pull request / push cabang lain | Push ke `main` | Manual (Run workflow) |
|---|---|---|---|
| `layes-tax-odoo` (`.github/workflows/ci-cd.yml`) | cek sintaks Python/XML; pasang modul di database baru, `scripts/ci_bootstrap.py` (company Indonesia + bagan akun Layes), jalankan semua tes modul (~10 menit) | tes lulus -> **staging**: SSH ke server, `deploy/deploy.sh` | staging atau **production**, commit/tag mana pun |
| `layes-konsultan-frontend` (`.github/workflows/ci-cd.yml`) | `npm ci`, typecheck + build | build lulus -> **staging**: build dengan `VITE_ODOO_DB` environment itu, `rsync` `dist/` ke `/opt/layes/frontend/dist` | staging atau **production** |

Alur rilis: merge ke `main` -> otomatis ke staging -> cek di staging -> Run workflow, environment `production`, `ref` =
commit yang sudah dicek.

`deploy.sh` per commit: checkout commit itu -> build image -> **hanya bila folder `addons/<modul>` berubah**: cadangan
`pg_dump`, stop Odoo, `-u <modul yang berubah>` -> start -> cek `/web/health`. Upgrade atau health check gagal = kode
kembali ke commit sebelumnya dan Odoo dijalankan lagi; path cadangan dicetak di log. Riwayat: `layes-tax/.deploy/history.log`.

**Urutan rilis:** fitur yang butuh endpoint baru -> merge backend dulu, tunggu deploy-nya hijau, baru merge frontend.

### Pengaturan di GitHub (kedua repo, per environment)

Settings -> Environments: buat `staging` dan (nanti) `production`. Untuk `production` disarankan *Required reviewers*
(deploy menunggu persetujuan) dan *Deployment branches and tags* = `main`. Isi tiap environment:

| Jenis | Nama | Isi |
|---|---|---|
| Secret | `SSH_PRIVATE_KEY` | kunci privat deploy (`~/.ssh/layes_github_deploy`); kunci publiknya ada di `authorized_keys` user `deploy` |
| Secret | `SSH_KNOWN_HOSTS` | keluaran `ssh-keyscan IP` |
| Variable | `DEPLOY_HOST` | IP VPS |
| Variable | `DEPLOY_USER` | `deploy` |
| Variable | `DEPLOY_PATH` | `/opt/layes` |
| Variable | `DEPLOY_PORT` | opsional, default `22` |
| Variable | `APP_URL` | `https://staging.layesconsultant.com` (cek dari luar setelah deploy) |
| Variable | `VITE_ODOO_DB` | repo frontend saja: nama database (= `ODOO_DB`) |

Dengan `gh` (dari folder repo masing-masing):
```bash
gh api -X PUT repos/{owner}/{repo}/environments/staging
gh secret set SSH_PRIVATE_KEY --env staging < ~/.ssh/layes_github_deploy
ssh-keyscan IP | gh secret set SSH_KNOWN_HOSTS --env staging
gh variable set DEPLOY_HOST --env staging --body IP     # dst. untuk variabel lain
```

### Rollback dan deploy manual

Actions -> CI/CD -> **Run workflow**, pilih environment, isi `ref` dengan commit/tag (kosong = `main`). Tes tidak diulang. Backend:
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
