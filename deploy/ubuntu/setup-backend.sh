#!/usr/bin/env bash
# Nexvra HRMS - API-only backend server setup (Ubuntu 22.04/24.04, x86_64 or ARM, e.g. Oracle
# Cloud Always Free). The Next.js frontend is hosted separately (Vercel) and proxies /api/* here.
#
#   sudo BACKEND_DOMAIN=api.example.com \
#        FRONTEND_ORIGINS=https://nexvra-hrms.vercel.app \
#        LETSENCRYPT_EMAIL=admin@example.com \
#        bash deploy/ubuntu/setup-backend.sh
#
# Optional: REPO_URL (default: the public GitHub repo), BRANCH (main), SKIP_CERT=1 (DNS not ready).
# Safe to re-run: existing secrets, database and env file are kept; code is updated and migrated.
# Secrets are generated HERE and stored only in /etc/nexvra-hrms/backend.env (root:nexvra 640).
# PostgreSQL listens on localhost only; the firewall opens 22, 80 and 443 only.
set -euo pipefail

: "${BACKEND_DOMAIN:?set BACKEND_DOMAIN, e.g. api.your-company.com}"
: "${FRONTEND_ORIGINS:?set FRONTEND_ORIGINS, e.g. https://nexvra-hrms.vercel.app (comma-separated)}"
: "${LETSENCRYPT_EMAIL:?set LETSENCRYPT_EMAIL for certificate expiry notices}"
REPO_URL="${REPO_URL:-https://github.com/vishak239/Nexvra--Hrms.git}"
BRANCH="${BRANCH:-main}"
APP=/opt/nexvra-hrms
ENV_FILE=/etc/nexvra-hrms/backend.env
FRONTEND_URL="${FRONTEND_ORIGINS%%,*}"

[ "$(id -u)" -eq 0 ] || { echo "Run with sudo." >&2; exit 1; }
log() { printf '\n==> %s\n' "$*"; }

log "Packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
if ! apt-cache show postgresql-16 >/dev/null 2>&1; then
  # Ubuntu 22.04: PostgreSQL 16 comes from the official PGDG repository.
  apt-get install -yq curl ca-certificates gnupg lsb-release
  install -d /usr/share/postgresql-common/pgdg
  curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc
  echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt $(lsb_release -cs)-pgdg main" \
    > /etc/apt/sources.list.d/pgdg.list
  apt-get update -q
fi
apt-get install -yq postgresql-16 nginx python3-venv python3-pip python3-dev build-essential git \
  certbot curl zip unzip
systemctl enable --now postgresql nginx
# Timers (nightly backup at 02:30) and log timestamps follow the company time zone.
timedatectl set-timezone "${SERVER_TIMEZONE:-Asia/Kolkata}"

# Small instances (1 GB RAM): add swap so pip installs and migrations do not run out of memory.
if [ "$(awk '/MemTotal/ {print $2}' /proc/meminfo)" -lt 2000000 ] && ! swapon --show | grep -q .; then
  log "Adding 2 GB swap"
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

log "PostgreSQL stays private (localhost only)"
PG_CONF=$(sudo -u postgres psql -tAc "SHOW config_file")
sed -i "s/^#\?listen_addresses.*/listen_addresses = 'localhost'/" "$PG_CONF"
systemctl restart postgresql

log "Firewall: 22, 80, 443 only"
if [ -f /etc/iptables/rules.v4 ]; then
  # Oracle Cloud images ship iptables rules that reject everything except SSH; ufw conflicts with them.
  for port in 80 443; do
    iptables -C INPUT -p tcp -m state --state NEW --dport "$port" -j ACCEPT 2>/dev/null \
      || iptables -I INPUT 6 -p tcp -m state --state NEW --dport "$port" -j ACCEPT
  done
  command -v netfilter-persistent >/dev/null && netfilter-persistent save || iptables-save > /etc/iptables/rules.v4
else
  apt-get install -yq ufw
  ufw allow OpenSSH && ufw allow 'Nginx Full' && ufw --force enable
fi

log "System user and private folders"
id nexvra >/dev/null 2>&1 || useradd --system --no-create-home --home-dir "$APP" --shell /usr/sbin/nologin nexvra
install -d -o nexvra -g nexvra -m 755 "$APP"
install -d -o nexvra -g nexvra -m 700 /var/lib/nexvra-hrms /var/lib/nexvra-hrms/private_media /var/backups/nexvra-hrms
install -d -o nexvra -g nexvra -m 750 /var/log/nexvra-hrms
install -d -o root -g nexvra -m 750 /etc/nexvra-hrms
install -d /var/www/certbot

log "Code ($REPO_URL, $BRANCH)"
if [ -d "$APP/.git" ]; then
  sudo -u nexvra git -C "$APP" fetch --quiet origin "$BRANCH"
  sudo -u nexvra git -C "$APP" checkout --quiet "$BRANCH"
  sudo -u nexvra git -C "$APP" reset --quiet --hard "origin/$BRANCH"
else
  # $APP exists (empty, owned by nexvra); git clones into an empty directory.
  sudo -u nexvra git clone --quiet --branch "$BRANCH" "$REPO_URL" "$APP"
fi

log "Database and secrets"
if [ ! -f "$ENV_FILE" ]; then
  DB_PASSWORD=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
  SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(64))")
  if sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='nexvra'" | grep -q 1; then
    sudo -u postgres psql -qc "ALTER ROLE nexvra LOGIN PASSWORD '$DB_PASSWORD';"
  else
    sudo -u postgres psql -qc "CREATE ROLE nexvra LOGIN PASSWORD '$DB_PASSWORD';"
  fi
  sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='nexvra_hrms'" | grep -q 1 \
    || sudo -u postgres createdb -O nexvra nexvra_hrms
  MEM_KB=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
  WORKERS=$(( MEM_KB < 2000000 ? 2 : 3 ))
  umask 027
  cat > "$ENV_FILE" <<EOF
# Generated by deploy/ubuntu/setup-backend.sh on $(date -u +%F). Never commit this file.
DJANGO_ENV=production
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=$SECRET_KEY
DJANGO_ALLOWED_HOSTS=$BACKEND_DOMAIN
DJANGO_CSRF_TRUSTED_ORIGINS=$FRONTEND_ORIGINS
FRONTEND_URL=$FRONTEND_URL
DATABASE_URL=postgres://nexvra:$DB_PASSWORD@127.0.0.1:5432/nexvra_hrms
TIME_ZONE=Asia/Kolkata
PRIVATE_MEDIA_ROOT=/var/lib/nexvra-hrms/private_media
BACKUP_DIR=/var/backups/nexvra-hrms
BACKUP_RETENTION_DAYS=14
TRUST_X_FORWARDED_FOR=True
SECURE_SSL_REDIRECT=True
SECURE_HSTS_SECONDS=31536000
LOG_LEVEL=INFO
LOG_FILE=/var/log/nexvra-hrms/backend.log
DJANGO_ADMIN_ENABLED=False
GUNICORN_WORKERS=$WORKERS
# Email: fill in and restart nexvra-backend (docs/deployment.md#smtp-email). Until then,
# password-reset / set-password emails are written to the log instead of being sent.
# EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
# EMAIL_HOST=
# EMAIL_PORT=587
# EMAIL_HOST_USER=
# EMAIL_HOST_PASSWORD=
# EMAIL_USE_TLS=True
# DEFAULT_FROM_EMAIL=
EOF
  chown root:nexvra "$ENV_FILE"; chmod 640 "$ENV_FILE"
  unset DB_PASSWORD SECRET_KEY
  echo "Created $ENV_FILE (secrets generated on this server)."
else
  echo "Keeping existing $ENV_FILE."
fi

log "Python environment, migrations, deploy checks"
cd "$APP/backend"
[ -x .venv/bin/python ] || sudo -u nexvra python3 -m venv .venv
sudo -u nexvra PIP_NO_CACHE_DIR=1 .venv/bin/pip install --quiet --upgrade pip
sudo -u nexvra PIP_NO_CACHE_DIR=1 .venv/bin/pip install --quiet -r requirements.txt
run_manage() { sudo -u nexvra bash -c "set -a; . '$ENV_FILE'; set +a; cd '$APP/backend'; .venv/bin/python manage.py $*"; }
run_manage migrate --noinput
run_manage check --deploy --fail-level ERROR

log "systemd: backend, attendance rules (every 2 min), nightly verified backup"
cp "$APP"/deploy/systemd/nexvra-backend.service "$APP"/deploy/systemd/nexvra-reconcile.{service,timer} \
   "$APP"/deploy/systemd/nexvra-backup.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now nexvra-backend nexvra-reconcile.timer nexvra-backup.timer
systemctl restart nexvra-backend

log "nginx + HTTPS for $BACKEND_DOMAIN"
rm -f /etc/nginx/sites-enabled/default
if [ ! -f "/etc/letsencrypt/live/$BACKEND_DOMAIN/fullchain.pem" ]; then
  # Temporary HTTP-only site so Let's Encrypt can reach the challenge folder.
  cat > /etc/nginx/sites-available/nexvra-acme <<EOF
server { listen 80 default_server; listen [::]:80 default_server; server_name $BACKEND_DOMAIN;
  location /.well-known/acme-challenge/ { root /var/www/certbot; } location / { return 404; } }
EOF
  ln -sf /etc/nginx/sites-available/nexvra-acme /etc/nginx/sites-enabled/nexvra-acme
  nginx -t && systemctl reload nginx
  if [ "${SKIP_CERT:-0}" = "1" ]; then
    echo "SKIP_CERT=1: point DNS at this server, then re-run this script to get the certificate."; exit 0
  fi
  certbot certonly --webroot -w /var/www/certbot -d "$BACKEND_DOMAIN" \
    --email "$LETSENCRYPT_EMAIL" --agree-tos --no-eff-email --non-interactive \
    --deploy-hook "systemctl reload nginx"
  rm -f /etc/nginx/sites-enabled/nexvra-acme
fi
sed "s/api.example.com/$BACKEND_DOMAIN/g" "$APP/deploy/nginx/nexvra-hrms-api.conf.template" \
  > /etc/nginx/sites-available/nexvra-hrms-api
ln -sf /etc/nginx/sites-available/nexvra-hrms-api /etc/nginx/sites-enabled/nexvra-hrms-api
nginx -t && systemctl reload nginx

log "Health"
for _ in $(seq 1 20); do
  curl -fsS "https://$BACKEND_DOMAIN/api/health/" && break || sleep 3
done
echo
systemctl --no-pager list-timers 'nexvra-*'
cat <<EOF

Done. Next steps (docs/deployment-vercel.md):
  - Restore the existing data (do NOT start with an empty database):
      sudo systemctl stop nexvra-backend
      sudo -u nexvra bash -c "set -a; . $ENV_FILE; set +a; cd $APP/backend; .venv/bin/python manage.py restore_hrms <backup-folder> --yes && .venv/bin/python manage.py migrate"
      sudo systemctl start nexvra-backend
  - Run a backup now and confirm it is OK:  sudo systemctl start nexvra-backup; tail -1 /var/backups/nexvra-hrms/backup.log
  - Set BACKEND_URL=https://$BACKEND_DOMAIN in the Vercel project and redeploy.
EOF
