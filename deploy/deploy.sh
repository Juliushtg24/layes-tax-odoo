#!/usr/bin/env bash
# Deploy satu commit backend (Odoo + addons Layes) ke server. Dijalankan oleh GitHub Actions lewat SSH:
#   ssh server bash -s -- <commit-sha> <folder-repo-layes-tax> < deploy/deploy.sh
# Bisa juga manual di server: bash deploy/deploy.sh <commit-sha> "$PWD"
#
# Langkah: cek prasyarat -> checkout commit -> build image -> bila ada modul yang berubah: cadangan pg_dump, stop Odoo,
# upgrade modul (-u) -> jalankan -> health check /web/health. Gagal setelah checkout = kode dikembalikan ke commit
# sebelumnya dan Odoo dijalankan lagi. Database tidak dipulihkan otomatis: path cadangan dicetak di log.
#
# Variabel opsional (di .env server atau environment):
#   UPGRADE_MODULES   daftar modul dipisah koma, menggantikan deteksi otomatis (mis. "l10n_id_layes_consultant")
#   BACKUP_DIR        folder cadangan database (default: <repo>/../backups)
#   KEEP_BACKUPS      jumlah cadangan pra-deploy yang disimpan (default 14)
#
# Seluruh isi ada di dalam main() yang dipanggil dengan stdin dari /dev/null: bash membaca fungsi utuh sebelum
# menjalankannya. Tanpa itu, saat skrip dikirim lewat stdin (bash -s), perintah docker yang membaca stdin menelan
# sisa skrip dan bash berhenti diam-diam dengan status sukses. -E: trap ERR (rollback) tetap berlaku di dalam fungsi.
set -Eeuo pipefail

main() {
  SHA="${1:?pakai: deploy.sh <commit-sha> <folder-repo>}"
  APP_DIR="${2:?pakai: deploy.sh <commit-sha> <folder-repo>}"
  cd "$APP_DIR"

  # ---------------------------------------------------------------- prasyarat
  [ -f .env ] || die ".env belum ada di $APP_DIR (salin dari .env.example, lihat deploy/README.md)"
  set -a; . ./.env; set +a
  ODOO_DB="${ODOO_DB:-layes_fase1}"
  BACKUP_DIR="${BACKUP_DIR:-$(dirname "$APP_DIR")/backups}"
  KEEP_BACKUPS="${KEEP_BACKUPS:-14}"
  [ -n "${DOMAIN:-}" ] || die "DOMAIN kosong di .env"
  local conf=config/odoo.prod.conf
  [ -f "$conf" ] || die "$conf belum ada (salinan odoo.conf dengan password produksi, lihat deploy/README.md)"
  # Odoo di container berjalan sebagai uid 100 / gid 101 (image odoo:20) dan harus bisa membaca konfigurasinya.
  if [ "$(stat -c %g "$conf")" != 101 ] || [ $(( 0$(stat -c %a "$conf") & 040 )) -eq 0 ]; then
    die "$conf tidak terbaca Odoo di container. Perbaiki: sudo chown $(id -un):101 $conf && sudo chmod 640 $conf"
  fi
  if grep -Eq '^\s*admin_passwd\s*=\s*admin_layes_2026\s*$' "$conf"; then
    die "$conf masih memakai admin_passwd bawaan repo (publik). Ganti dulu."
  fi
  git diff --quiet && git diff --cached --quiet \
    || die "ada perubahan lokal pada file yang dilacak git di server; pindahkan ke .env / $conf: $(git status --short --untracked-files=no | tr '\n' ' ')"

  COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
  PREV="$(git rev-parse HEAD)"

  # ---------------------------------------------------------------- kode
  log "Checkout $SHA (sebelumnya ${PREV:0:12})"
  git fetch --quiet origin
  git cat-file -e "${SHA}^{commit}" 2>/dev/null || die "commit $SHA tidak ada di origin"
  git checkout --quiet --detach "$SHA"
  trap 'rollback "perintah gagal di baris $LINENO"' ERR

  # Modul yang diupgrade: folder addons/<modul> yang berubah sejak commit yang sedang jalan.
  if [ -n "${UPGRADE_MODULES:-}" ]; then
    MODULES="$UPGRADE_MODULES"
  else
    MODULES="$(git diff --name-only "$PREV" "$SHA" -- addons/ | cut -d/ -f2 | sort -u \
      | while read -r m; do if [ -f "addons/$m/__manifest__.py" ]; then echo "$m"; fi; done | paste -sd, -)"
  fi
  log "Modul yang diupgrade: ${MODULES:-(tidak ada)}"

  log "Build image Odoo"
  "${COMPOSE[@]}" build --pull odoo

  if [ -n "$MODULES" ]; then
    mkdir -p "$BACKUP_DIR"
    BACKUP_FILE="$BACKUP_DIR/${ODOO_DB}-$(date +%Y%m%d-%H%M%S)-pre-${SHA:0:12}.dump"
    log "Cadangan database -> $BACKUP_FILE"
    "${COMPOSE[@]}" up -d db
    "${COMPOSE[@]}" exec -T db pg_dump -U odoo -Fc "$ODOO_DB" > "$BACKUP_FILE"
    [ -s "$BACKUP_FILE" ] || rollback "cadangan database kosong"

    log "Stop Odoo, upgrade modul"
    "${COMPOSE[@]}" stop odoo
    "${COMPOSE[@]}" run --rm -T odoo odoo -d "$ODOO_DB" -u "$MODULES" --stop-after-init --no-http \
      || rollback "upgrade modul gagal (Odoo membatalkan transaksinya; data tidak berubah)"
  fi

  log "Jalankan layanan"
  "${COMPOSE[@]}" up -d --remove-orphans
  # Kode controller ada di volume addons: restart supaya Python memuat ulang meski container tidak dibuat ulang.
  "${COMPOSE[@]}" restart odoo

  log "Health check"
  local i
  for i in $(seq 1 30); do
    if "${COMPOSE[@]}" exec -T odoo python3 -c \
        "import urllib.request; urllib.request.urlopen('http://localhost:8069/web/health', timeout=5)" 2>/dev/null; then
      trap - ERR
      log "Sehat setelah $((i * 4)) detik"
      mkdir -p .deploy
      printf '%s %s %s modules=%s backup=%s\n' "$(date -Is)" "$SHA" "$PREV" "${MODULES:-}" "${BACKUP_FILE:-}" \
        >> .deploy/history.log
      # Simpan KEEP_BACKUPS cadangan pra-deploy terbaru; image Odoo lama dibuang.
      { ls -1t "$BACKUP_DIR"/*-pre-*.dump 2>/dev/null || true; } | tail -n +"$((KEEP_BACKUPS + 1))" | xargs -r rm -f
      docker image prune -f >/dev/null || true
      log "Deploy ${SHA:0:12} selesai"
      exit 0
    fi
    sleep 4
  done
  rollback "Odoo tidak sehat 2 menit setelah start"
}

log() { printf '\n==> %s\n' "$*"; }
die() { printf '\nGAGAL: %s\n' "$*" >&2; exit 1; }

rollback() {
  trap - ERR
  printf '\nGAGAL: %s. Kode dikembalikan ke %s.\n' "$1" "${PREV:0:12}" >&2
  git checkout --quiet --detach "$PREV"
  "${COMPOSE[@]}" up -d --build --remove-orphans || true
  if [ -n "${BACKUP_FILE:-}" ]; then printf 'Cadangan database sebelum deploy: %s\n' "$BACKUP_FILE" >&2; fi
  exit 1
}

main "$@" < /dev/null
