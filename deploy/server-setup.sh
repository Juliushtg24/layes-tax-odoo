#!/usr/bin/env bash
# Siapkan VPS baru (Ubuntu 22.04/24.04) untuk Layes: Docker, firewall, swap, user deploy, folder aplikasi, rahasia
# produksi acak. Aman dijalankan ulang: yang sudah ada tidak ditimpa.
# Sebagai root (atau user dengan sudo), dari komputer sendiri:
#   ssh admin@IP "sudo DEPLOY_PUBKEY='ssh-ed25519 AAAA... github-deploy' bash -s -- staging.layesconsultant.com staging" \
#     < deploy/server-setup.sh
# Argumen: <domain> [staging|production]. DEPLOY_PUBKEY = kunci publik yang dipakai GitHub Actions untuk SSH.
#
# Seluruh isi ada di dalam main(): bash membaca fungsi utuh sebelum menjalankannya. Tanpa itu, saat skrip dikirim
# lewat stdin (bash -s), perintah yang membaca stdin (docker, apt) menelan sisa skrip dan bash berhenti diam-diam.
set -euo pipefail

main() {
  local DOMAIN="${1:?pakai: server-setup.sh <domain> [staging|production]}"
  local STAGE="${2:-production}"
  local DEPLOY_USER="${DEPLOY_USER:-deploy}"
  local APP_DIR="${APP_DIR:-/opt/layes}"
  local REPO="${REPO:-https://github.com/Juliushtg24/layes-tax-odoo.git}"
  # Odoo di container (image odoo:20) berjalan sebagai uid 100 / gid 101 dan harus bisa membaca konfigurasinya.
  local ODOO_GID=101
  [ "$(id -u)" = 0 ] || { echo "jalankan sebagai root" >&2; exit 1; }
  export DEBIAN_FRONTEND=noninteractive

  log "Paket dasar & pembaruan keamanan otomatis"
  apt-get update -q
  apt-get install -yq ca-certificates curl git rsync ufw unattended-upgrades fail2ban openssl
  dpkg-reconfigure -fnoninteractive unattended-upgrades

  if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
    log "Pasang Docker Engine + Compose (repo resmi Docker)"
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    . /etc/os-release
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
      > /etc/apt/sources.list.d/docker.list
    apt-get update -q
    apt-get install -yq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  fi
  systemctl enable --now docker
  docker compose version

  if ! swapon --show | grep -q .; then
    log "Swap 4 GB (cadangan memori saat upgrade modul Odoo)"
    fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
    grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi

  log "Firewall: hanya SSH, HTTP, HTTPS (Postgres & Odoo tidak dibuka ke luar)"
  ufw allow OpenSSH >/dev/null
  ufw allow 80/tcp >/dev/null
  ufw allow 443/tcp >/dev/null
  ufw allow 443/udp >/dev/null
  ufw --force enable >/dev/null
  ufw status | sed 's/^/   /'

  log "User $DEPLOY_USER (grup docker) + kunci SSH GitHub Actions"
  id "$DEPLOY_USER" >/dev/null 2>&1 || adduser --disabled-password --gecos "" "$DEPLOY_USER"
  usermod -aG docker "$DEPLOY_USER"
  local HOME_DIR
  HOME_DIR="$(getent passwd "$DEPLOY_USER" | cut -d: -f6)"
  install -d -m 700 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$HOME_DIR/.ssh"
  touch "$HOME_DIR/.ssh/authorized_keys"
  if [ -n "${DEPLOY_PUBKEY:-}" ] && ! grep -qF "$DEPLOY_PUBKEY" "$HOME_DIR/.ssh/authorized_keys"; then
    echo "$DEPLOY_PUBKEY" >> "$HOME_DIR/.ssh/authorized_keys"
  fi
  chown "$DEPLOY_USER:" "$HOME_DIR/.ssh/authorized_keys" && chmod 600 "$HOME_DIR/.ssh/authorized_keys"

  log "Folder aplikasi $APP_DIR"
  install -d -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_DIR" "$APP_DIR/frontend" "$APP_DIR/frontend/dist" "$APP_DIR/backups"
  [ -d "$APP_DIR/layes-tax/.git" ] || sudo -u "$DEPLOY_USER" -H git clone -q "$REPO" "$APP_DIR/layes-tax"

  cd "$APP_DIR/layes-tax"
  if [ ! -f .env ]; then
    log "Rahasia baru: .env dan config/odoo.prod.conf (password acak)"
    local PGPASS MASTER ROBOTS
    PGPASS="$(openssl rand -hex 24)"; MASTER="$(openssl rand -hex 24)"
    # Dikutip: deploy.sh mem-source .env dengan bash
    ROBOTS='""'; [ "$STAGE" = staging ] && ROBOTS='"noindex, nofollow"'
    cp .env.example .env
    set_kv .env DOMAIN "$DOMAIN" "="
    set_kv .env ODOO_DB "${ODOO_DB:-layes_fase1}" "="
    set_kv .env POSTGRES_PASSWORD "$PGPASS" "="
    set_kv .env ROBOTS_TAG "$ROBOTS" "="
    set_kv .env LAYES_VAULT_KEY "$(openssl rand -hex 32)" "="
    cp config/odoo.conf config/odoo.prod.conf
    set_kv config/odoo.prod.conf admin_passwd "$MASTER" " = "
    set_kv config/odoo.prod.conf db_password "$PGPASS" " = "
    chown "$DEPLOY_USER:" .env && chmod 600 .env
    echo "   master password Odoo ada di $APP_DIR/layes-tax/config/odoo.prod.conf (admin_passwd)"
  else
    echo "   .env sudah ada, tidak diubah"
  fi
  # Pemilik deploy, grup = gid odoo di container. Grup 101 di host Ubuntu (systemd-journal) tanpa anggota, jadi
  # hanya deploy dan container yang bisa membaca.
  chown "$DEPLOY_USER:$ODOO_GID" config/odoo.prod.conf && chmod 640 config/odoo.prod.conf

  log "Selesai. Berikutnya: pulihkan database, lalu deploy pertama dari GitHub Actions (deploy/README.md)."
}

log() { printf '\n==> %s\n' "$*"; }

# Ganti baris "kunci<pemisah>nilai", atau tambahkan bila .env.example di commit yang di-clone belum punya kuncinya.
set_kv() { # file kunci nilai pemisah
  if grep -q "^$2\s*$4" "$1"; then sed -i "s|^$2\s*$4.*|$2$4$3|" "$1"; else echo "$2$4$3" >> "$1"; fi
}

main "$@" < /dev/null
