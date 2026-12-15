#!/bin/bash
#
# Agora Webhooks Server - install / update script (Ubuntu 24.04)
#
# Safe to re-run. Existing .env, venv, nginx site and database are kept;
# systemd units are only rewritten when their content changes (old copy backed up).
#
#   ./deploy.sh            install or update
#   ./deploy.sh --force    also regenerate .env and the nginx site (old copies backed up)
#
# Run from the git checkout, as the user the service should run as (not root).

set -euo pipefail

FORCE=false
[ "${1:-}" = "--force" ] && FORCE=true

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
print_status()  { echo -e "${GREEN}[INFO]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[WARNING]${NC} $1"; }
print_error()   { echo -e "${RED}[ERROR]${NC} $1"; }

if [[ $EUID -eq 0 ]]; then
    print_error "Run this as the service user, not root (sudo is used where needed)"
    exit 1
fi

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_PORT="${APP_PORT:-8080}"
SERVICE_USER="$USER"
STAMP="$(date +%Y%m%d%H%M%S)"
NGINX_SITE=/etc/nginx/sites-available/agora-webhooks

# Things created during this run, removed again if the script fails part-way.
CREATED_FILES=()
rollback() {
    local rc=$?
    print_error "Deployment failed (exit $rc). Removing files created by this run..."
    for f in "${CREATED_FILES[@]:-}"; do
        [ -n "$f" ] && sudo rm -f "$f" && print_status "  removed $f"
    done
    sudo systemctl daemon-reload || true
    print_error "Existing configuration, venv and database were not touched."
    exit $rc
}
trap rollback ERR

# Install a root-owned file only if it changed; back up the previous version.
install_file() {  # $1 = temp file, $2 = destination
    if sudo test -f "$2"; then
        if sudo cmp -s "$1" "$2"; then
            print_status "$2 unchanged"
            return 0
        fi
        sudo cp "$2" "$2.bak.$STAMP"
        print_status "Updated $2 (previous copy: $2.bak.$STAMP)"
    else
        CREATED_FILES+=("$2")
        print_status "Created $2"
    fi
    sudo install -m 644 "$1" "$2"
}

print_status "Using application directory: $APP_DIR (port $APP_PORT)"
cd "$APP_DIR"

# --- System packages (install only; no full upgrade) ---------------------------
PKGS=(python3.12 python3.12-venv python3-pip sqlite3 nginx certbot python3-certbot-nginx ufw curl)
MISSING=()
for p in "${PKGS[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || MISSING+=("$p"); done
if [ ${#MISSING[@]} -gt 0 ]; then
    print_status "Installing packages: ${MISSING[*]}"
    sudo apt-get update
    sudo apt-get install -y "${MISSING[@]}"
fi

# --- Python environment (kept if present) ---------------------------------------
if [ ! -x venv/bin/python ]; then
    print_status "Creating virtual environment..."
    python3.12 -m venv venv
fi
print_status "Installing Python dependencies..."
venv/bin/pip install --quiet --upgrade pip
venv/bin/pip install --quiet -r requirements.txt

# --- .env (never overwritten unless --force) -------------------------------------
if [ -f .env ] && [ "$FORCE" = false ]; then
    print_status ".env exists, keeping it"
else
    [ -f .env ] && cp .env ".env.bak.$STAMP" && print_status "Backed up .env to .env.bak.$STAMP"
    cat > .env <<EOF
# Database
DATABASE_URL=sqlite:///./agora_webhooks.db

# Server (nginx terminates TLS and proxies to this port)
HOST=127.0.0.1
PORT=${APP_PORT}

# Agora NCS signature verification (secret from Agora Console > Notifications)
# NCS_SECRET applies to all App IDs; NCS_SECRETS=appid1:secret1,appid2:secret2 for per-App-ID secrets.
NCS_SECRET=
NCS_SECRETS=
NCS_REQUIRE_SIGNATURE=false

# Optional dashboard / API login (HTTP Basic auth). Empty = public dashboard.
DASHBOARD_USERNAME=
DASHBOARD_PASSWORD=

# Origins allowed to call the API cross-origin (comma-separated; * = any)
CORS_ORIGINS=*

# Logging
LOG_LEVEL=INFO
LOG_FILE=agora_webhooks.log
EOF
    chmod 600 .env
    print_status "Created .env (public dashboard, no webhook signature check; see comments in .env to enable)"
fi

# --- systemd units ----------------------------------------------------------------
TMP="$(mktemp -d)"
cat > "$TMP/agora-webhooks.service" <<EOF
[Unit]
Description=Agora Webhooks Server
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
WorkingDirectory=${APP_DIR}
Environment=PATH=${APP_DIR}/venv/bin
Environment=PYTHONUNBUFFERED=1
ExecStart=${APP_DIR}/venv/bin/python main.py
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal
# Hardening: the app only needs to write inside its own directory
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=${APP_DIR}
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes

[Install]
WantedBy=multi-user.target
EOF

cat > "$TMP/agora-webhooks-monitor.service" <<EOF
[Unit]
Description=Agora Webhooks Service Monitor
After=network.target agora-webhooks.service

[Service]
Type=simple
User=${SERVICE_USER}
WorkingDirectory=${APP_DIR}
Environment=HEALTH_URL=http://127.0.0.1:${APP_PORT}/health
ExecStart=${APP_DIR}/monitor_service.sh
Restart=always
RestartSec=30
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

cat > "$TMP/agora-webhooks-backup.service" <<EOF
[Unit]
Description=Agora Webhooks SQLite backup

[Service]
Type=oneshot
User=${SERVICE_USER}
WorkingDirectory=${APP_DIR}
ExecStart=${APP_DIR}/scripts/backup_db.sh
Nice=10
IOSchedulingClass=idle
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=${APP_DIR} -${HOME}/backups
EOF

cat > "$TMP/agora-webhooks-backup.timer" <<EOF
[Unit]
Description=Nightly Agora Webhooks SQLite backup

[Timer]
OnCalendar=*-*-* 03:15:00
RandomizedDelaySec=10m
Persistent=true

[Install]
WantedBy=timers.target
EOF

[ "${ENABLE_BACKUPS:-0}" = "1" ] && mkdir -p "$HOME/backups/agora-webhooks"
for unit in agora-webhooks.service agora-webhooks-monitor.service agora-webhooks-backup.service agora-webhooks-backup.timer; do
    install_file "$TMP/$unit" "/etc/systemd/system/$unit"
done
sudo systemctl daemon-reload

# --- Firewall ------------------------------------------------------------------------
sudo ufw allow ssh >/dev/null
sudo ufw allow 80/tcp >/dev/null
sudo ufw allow 443/tcp >/dev/null
sudo ufw --force enable >/dev/null

# --- nginx (never overwritten unless --force: the live site may proxy other apps) -------
NGINX_CREATED=false
if sudo test -f "$NGINX_SITE" && [ "$FORCE" = false ]; then
    print_status "$NGINX_SITE exists, keeping it (make sure it proxies to 127.0.0.1:${APP_PORT})"
else
    read -r -p "Domain name for nginx/certbot (e.g. example.com): " DOMAIN_NAME
    DOMAIN_NAME="${DOMAIN_NAME:-your-domain.com}"
    sudo mkdir -p /var/www/html/.well-known/acme-challenge
    cat > "$TMP/nginx-site" <<EOF
server {
    listen 80;
    server_name ${DOMAIN_NAME};

    location /.well-known/acme-challenge/ {
        root /var/www/html;
    }

    location / {
        proxy_pass http://127.0.0.1:${APP_PORT};
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
}
EOF
    install_file "$TMP/nginx-site" "$NGINX_SITE"
    if [ ! -e /etc/nginx/sites-enabled/agora-webhooks ]; then
        sudo ln -s "$NGINX_SITE" /etc/nginx/sites-enabled/agora-webhooks
        CREATED_FILES+=("/etc/nginx/sites-enabled/agora-webhooks")
    fi
    NGINX_CREATED=true
fi
sudo nginx -t
sudo systemctl reload nginx || sudo systemctl start nginx

if [ "$NGINX_CREATED" = true ]; then
    read -r -p "Run certbot for ${DOMAIN_NAME} now? (y/N): " RUN_CERTBOT
    if [[ "${RUN_CERTBOT:-n}" =~ ^[Yy]$ ]]; then
        sudo certbot --nginx -d "${DOMAIN_NAME}" || print_warning "certbot failed; run it later: sudo certbot --nginx -d ${DOMAIN_NAME}"
        sudo systemctl enable --now certbot.timer
    fi
fi
rm -rf "$TMP"

# --- Start / restart ---------------------------------------------------------------------
venv/bin/python -c "from database import create_tables; create_tables()"
chmod +x monitor_service.sh scripts/backup_db.sh start_service.sh
sudo systemctl enable agora-webhooks agora-webhooks-monitor >/dev/null
if [ "${ENABLE_BACKUPS:-0}" = "1" ]; then
    sudo systemctl enable --now agora-webhooks-backup.timer >/dev/null
    print_status "Nightly backup timer enabled"
else
    sudo systemctl disable --now agora-webhooks-backup.timer >/dev/null 2>&1 || true
    print_status "Nightly backups are off (set ENABLE_BACKUPS=1 to turn them on)"
fi
sudo systemctl restart agora-webhooks
sudo systemctl restart agora-webhooks-monitor

trap - ERR
sleep 3
if curl -fsS "http://127.0.0.1:${APP_PORT}/health" >/dev/null; then
    print_status "Service is up and healthy on 127.0.0.1:${APP_PORT}"
else
    print_error "Service did not pass the health check"
    sudo systemctl status agora-webhooks --no-pager -l || true
    exit 1
fi

print_status "Done. Agora Console webhook URL: https://<your-domain>/{app_id}/webhooks"
grep -q '^NCS_SECRET=.\+' .env || grep -q '^NCS_SECRETS=.\+' .env || \
    print_status "Webhook signature check is off (no NCS secret in .env): any sender is accepted"
