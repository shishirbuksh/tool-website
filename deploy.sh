#!/usr/bin/env bash
# ============================================================
# deploy.sh — Production deploy engine for StoryBrain AI
#
# First time:  sudo bash deploy.sh --setup
# Every time:  sudo bash deploy.sh
# ============================================================
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_NAME="${APP_NAME:-storybrain-ai}"
APP_USER="${APP_USER:-storybrainai}"
APP_GROUP="${APP_GROUP:-storybrainai}"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
# Use /var/backups (persistent across reboots) instead of /tmp
BACKUP_DIR="/var/backups/${APP_NAME}_backup_${TIMESTAMP}"

PY="$APP_DIR/venv/bin/python"
PIP="$APP_DIR/venv/bin/pip"
DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-config.settings.production}"
export DJANGO_SETTINGS_MODULE

# Root running git in a storybrainai-owned repo triggers "detected dubious
# ownership" unless the path is explicitly trusted.
git config --global --add safe.directory "$APP_DIR" 2>/dev/null || true

MODE="deploy"
FORCE_RESTART=0
FORCE_RELOAD=0
NO_PULL=0
ENV_BEFORE=""
CONF_BEFORE=""
NEED_RESTART=0
# Set when a legacy APP_VERSION line is stripped from .env: systemd baked the
# old value into the running master, and only a restart clears it.
LEGACY_ENV_VERSION=0
# Version/SHA that was live before this deploy, restored on rollback so the
# reported version can never point at code that was rolled back.
VERSION_BEFORE=""
GIT_BEFORE=""

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
log_info()  { echo -e "${GREEN}[INFO]${NC}  $1"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }

# Run a command as the app user with a deterministic production environment.
# Never pip/collectstatic as root: root-owned files break later deploys and the
# service user cannot write them.
run_as_app() {
    if ! id "$APP_USER" >/dev/null 2>&1; then
        log_error "User '$APP_USER' does not exist. Create it (CloudPanel does this) or set APP_USER."
        return 1
    fi
    local envs=(
        "DJANGO_SETTINGS_MODULE=$DJANGO_SETTINGS_MODULE"
        "PYTHONUNBUFFERED=1"
        "PYTHONDONTWRITEBYTECODE=1"
        "U2NET_HOME=$APP_DIR/.u2net"
    )
    if [ "$(id -un)" = "$APP_USER" ]; then
        env "${envs[@]}" "$@"
    else
        sudo -u "$APP_USER" -H env "${envs[@]}" "$@"
    fi
}

# ─── Helpers ──────────────────────────────────────────────

ensure_system_deps() {
    local missing=""
    for cmd in python3 pip3 curl; do
        command -v "$cmd" >/dev/null 2>&1 || missing="$missing $cmd"
    done
    # npm (Node.js) is required for the frontend build step below.
    if ! command -v npm >/dev/null 2>&1; then
        missing="$missing npm(nodejs)"
    fi
    if [ -n "$missing" ]; then
        log_info "Installing missing system deps: $missing"
        sudo apt-get update -qq
        sudo apt-get install -y -qq python3 python3-pip python3-venv libgomp1 libglib2.0-0 curl sqlite3
        # Ubuntu distro nodejs is too old (12/16) — esbuild needs >=18. Use NodeSource 20 LTS.
        if ! command -v node >/dev/null 2>&1 || [ "$(node -p 'process.versions.node.split(\".\")[0]' 2>/dev/null || echo 0)" -lt 18 ]; then
            log_info "Installing Node.js 20 LTS via NodeSource..."
            curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
            sudo apt-get install -y -qq nodejs
        fi
        if ! command -v node >/dev/null 2>&1; then
            log_error "Node.js install failed — frontend compress will be skipped"
        else
            log_info "Node $(node --version) ready"
        fi
    else
        # Just to be safe, ensure these libraries exist for OpenCV/onnxruntime
        sudo apt-get install -y -qq libgomp1 libglib2.0-0 >/dev/null 2>&1 || true
    fi

    # Low-RAM VPS protection: ensure at least 1-2GB swap exists so Linux kernel doesn't OOM kill workers
    if [ -f /proc/meminfo ]; then
        local mem_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)
        local swap_kb=$(awk '/SwapTotal/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)
        if [ "$mem_kb" -gt 0 ] && [ "$mem_kb" -le 1572864 ] && [ "$swap_kb" -lt 524288 ]; then
            if [ ! -f /swapfile ] && command -v swapon >/dev/null 2>&1; then
                log_info "Detected low RAM (${mem_kb}kB) and insufficient swap (${swap_kb}kB). Creating 2GB swapfile..."
                sudo fallocate -l 2G /swapfile 2>/dev/null || sudo dd if=/dev/zero of=/swapfile bs=1M count=2048 2>/dev/null || true
                if [ -f /swapfile ]; then
                    sudo chmod 600 /swapfile
                    sudo mkswap /swapfile >/dev/null 2>&1 || true
                    sudo swapon /swapfile >/dev/null 2>&1 || true
                    if ! grep -q '/swapfile' /etc/fstab 2>/dev/null; then
                        echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null 2>&1 || true
                    fi
                    log_info "2GB swapfile activated successfully."
                fi
            fi
        fi
    fi

    # Firewall: gunicorn binds 127.0.0.1 — deny direct 8090, allow web only.
    if command -v ufw >/dev/null 2>&1; then
        sudo ufw deny 8090/tcp >/dev/null 2>&1 || true
        sudo ufw allow 80/tcp >/dev/null 2>&1 || true
        sudo ufw allow 443/tcp >/dev/null 2>&1 || true
    fi
}

fix_service_paths() {
    local svc="$APP_DIR/storybrain-ai.service"
    local tmp_svc
    tmp_svc="$(mktemp /tmp/${APP_NAME}.service.XXXXXX)"
    if [ -f "$svc" ]; then
        sed "s|{{APP_DIR}}|$APP_DIR|g" "$svc" > "$tmp_svc"
        echo "$tmp_svc"
    else
        rm -f "$tmp_svc"
        echo ""
    fi
}

# Pinned heavy ML deps — keep in sync with requirements.txt comments.
HEAVY_REMBG="rembg[cpu]==2.0.89"
HEAVY_CV2="opencv-python-headless==4.10.0.84"
HEAVY_PROPHET="prophet==1.1.7"

install_python() {
    log_info "Installing Python core dependencies (as $APP_USER)..."
    run_as_app "$PIP" install -q --no-cache-dir -r "$APP_DIR/requirements.txt"

    # Check total system memory to avoid OOM killer on low-RAM VPS (<= 1.5GB)
    local total_mem_kb=0
    if [ -f /proc/meminfo ]; then
        total_mem_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)
    fi
    local total_mem_mb=$((total_mem_kb / 1024))
    local allow_heavy="${INSTALL_HEAVY_ML:-false}"

    if [ "$total_mem_mb" -gt 0 ] && [ "$total_mem_mb" -le 1536 ] && [ "$allow_heavy" != "true" ]; then
        log_warn "VPS has <= 1.5GB RAM (${total_mem_mb}MB detected). Skipping heavy ML deps (rembg, opencv, prophet) to protect 1GB VPS from OOM crashes."
        log_warn "Background remover / watermark remover / crypto prophet will run in fallback mode."
        log_warn "To force install (if 2GB+ swap is enabled), deploy with: INSTALL_HEAVY_ML=true sudo bash deploy.sh"
    else
        # Install heavy optional dependencies (pinned for reproducibility)
        if ! run_as_app "$PY" -c "import rembg" 2>/dev/null; then
            log_info "Installing heavy optional dependency: $HEAVY_REMBG"
            run_as_app "$PIP" install -q --no-cache-dir "$HEAVY_REMBG" || log_warn "rembg install failed — falling back to pure Python"
        fi

        # Install opencv for watermark remover
        if ! run_as_app "$PY" -c "import cv2" 2>/dev/null; then
            log_info "Installing OpenCV ($HEAVY_CV2)..."
            run_as_app "$PIP" install -q --no-cache-dir "$HEAVY_CV2" || log_warn "OpenCV install failed — falling back to pure Python"
        fi

        # Install prophet for crypto forecasting (optional, CPU-heavy)
        if ! run_as_app "$PY" -c "import prophet" 2>/dev/null; then
            log_info "Installing heavy optional dependency: $HEAVY_PROPHET"
            run_as_app "$PIP" install -q --no-cache-dir "$HEAVY_PROPHET" || log_warn "prophet install failed — crypto endpoints will use missing-deps path"
        fi

        # Pre-download rembg models using curl to avoid ONNX RAM spike
        if run_as_app "$PY" -c "import rembg" 2>/dev/null; then
            log_info "Pre-downloading rembg models via curl to save RAM..."
            run_as_app mkdir -p "$APP_DIR/.u2net"
            if [ ! -f "$APP_DIR/.u2net/u2net.onnx" ]; then
                run_as_app curl -L -s -o "$APP_DIR/.u2net/u2net.onnx" "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx" || true
            fi
            if [ ! -f "$APP_DIR/.u2net/u2netp.onnx" ]; then
                run_as_app curl -L -s -o "$APP_DIR/.u2net/u2netp.onnx" "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx" || true
            fi
        fi
    fi
}

build_rust() {
    log_info "Rust extension replaced by pure Python MLP (skipped)"
}

build_frontend() {
    log_info "Frontend build skipped (Tailwind is pre-compiled and tracked in Git to save VPS memory)"
    # Clean up stale compressed files so Caddy doesn't serve old CSS/JS
    rm -f "$APP_DIR"/static/css/*.gz "$APP_DIR"/static/css/*.br
    rm -f "$APP_DIR"/static/js/*.gz "$APP_DIR"/static/js/*.br
    rm -f "$APP_DIR"/static/*.gz "$APP_DIR"/static/*.br
    # Regenerate precompressed .gz/.br so Caddy precompressed works (else on-the-fly CPU)
    if command -v node >/dev/null 2>&1 && [ -f "$APP_DIR/scripts/compress.js" ]; then
        node "$APP_DIR/scripts/compress.js" || log_warn "compress.js failed — Caddy will compress on the fly"
    else
        log_warn "node/compress.js missing — skipped precompression (Caddy will compress on the fly)"
    fi
}

backup_current() {
    if [ ! -d "$APP_DIR/.git" ]; then
        log_warn "No .git found — skipping backup (fresh clone)"
        return
    fi
    log_info "Backing up current version..."
    mkdir -p "$BACKUP_DIR"
    # Exclude var/ (SQLite WAL -wal/-shm + analytics.db) — live DB
    # files must not be rsynced mid-write; they are recreated/warmed on boot.
    # Also exclude .u2net (1GB+ models) to avoid backup bloat.
    rsync -a --exclude='node_modules' --exclude='venv' --exclude='.git' \
             --exclude='rust_predictor/target' --exclude='__pycache__' \
             --exclude='*.pyc' --exclude='.pytest_cache' --exclude='.ruff_cache' \
             --exclude='var/' --exclude='.u2net/' \
             "$APP_DIR/" "$BACKUP_DIR/"
    # Backup SQLite separately (consistent snapshot)
    if [ -f "$APP_DIR/var/data/analytics.db" ]; then
        if command -v sqlite3 >/dev/null 2>&1; then
            sqlite3 "$APP_DIR/var/data/analytics.db" ".backup '$BACKUP_DIR/analytics.db.bak'" 2>/dev/null || log_warn "sqlite backup failed — rollback will keep current DB"
        else
            log_warn "sqlite3 missing — skipping analytics.db snapshot (code/DB may skew on rollback); install sqlite3"
        fi
    fi
    touch "$BACKUP_DIR/.backup_complete"
    # var/ is excluded from the snapshot above, so remember the pre-deploy SHA
    # here and restore it explicitly if we roll back.
    VERSION_BEFORE="$(cat "$APP_DIR/var/APP_VERSION" 2>/dev/null || true)"
    GIT_BEFORE="$(git -C "$APP_DIR" rev-parse HEAD 2>/dev/null || true)"
}

pull_latest() {
    if [ "$NO_PULL" = "1" ]; then
        log_info "--no-pull: skipping git fetch/reset"
        return
    fi
    if [ ! -d "$APP_DIR/.git" ]; then
        log_warn "No .git found — skipping git pull"
        return
    fi
    # Guard: `reset --hard` below would discard uncommitted static/ work.
    # On production VPS, build artifacts (hashed CSS, .br, .gz) are generated by
    # compress.js, so ALLOW_DIRTY_STATIC defaults to 1. Set ALLOW_DIRTY_STATIC=0 to enforce.
    if [ -n "$(git -C "$APP_DIR" status --porcelain -- static/ 2>/dev/null)" ] && [ "${ALLOW_DIRTY_STATIC:-1}" = "0" ]; then
        log_error "Refusing to pull: static/ has uncommitted changes (would be lost by reset --hard)"
        git -C "$APP_DIR" status --porcelain -- static/ | head -n 20 || true
        log_info "Commit/stash them or re-run with ALLOW_DIRTY_STATIC=1"
        exit 1
    fi
    log_info "Pulling latest from GitHub..."
    git -C "$APP_DIR" fetch origin
    git -C "$APP_DIR" reset --hard origin/main
    log_info "Updated to $(git -C "$APP_DIR" log -1 --format='%h %s')"
}

# ─── Reload vs restart detection ──────────────────────────
# A HUP reload keeps the master process, so systemd never re-reads
# EnvironmentFile (.env). Only a full restart picks up .env/gunicorn changes.
env_fingerprint() {
    # Ignore APP_VERSION: it changes every deploy and must not force a restart.
    if [ -f "$APP_DIR/.env" ]; then
        { grep -v '^APP_VERSION=' "$APP_DIR/.env" || true; } | sha256sum | awk '{print $1}'
    else
        echo "none"
    fi
}

conf_fingerprint() {
    sha256sum "$APP_DIR/gunicorn_conf.py" 2>/dev/null | awk '{print $1}' || true
}

capture_pre_deploy_state() {
    ENV_BEFORE="$(env_fingerprint)"
    CONF_BEFORE="$(conf_fingerprint)"
}

compute_restart_need() {
    NEED_RESTART=0
    if [ "$FORCE_RELOAD" = "1" ]; then
        NEED_RESTART=0
        return 0
    fi
    [ "$ENV_BEFORE" != "$(env_fingerprint)" ] && NEED_RESTART=1
    [ "$CONF_BEFORE" != "$(conf_fingerprint)" ] && NEED_RESTART=1
    [ "$LEGACY_ENV_VERSION" = "1" ] && NEED_RESTART=1
    [ "$FORCE_RESTART" = "1" ] && NEED_RESTART=1
    return 0
}

apply_service_change() {
    if [ "$NEED_RESTART" = "1" ]; then
        log_info "Environment/gunicorn config changed — full restart (re-reads .env)"
        sudo systemctl restart "$APP_NAME"
    else
        log_info "Code-only deploy — graceful reload (HUP)"
        sudo systemctl reload-or-restart "$APP_NAME"
    fi
}

restart_service() {
    if command -v systemctl >/dev/null 2>&1 && [ -f "/etc/systemd/system/$APP_NAME.service" ]; then
        log_info "Updating systemd unit (if changed)..."
        local fixed=$(fix_service_paths)
        if [ -n "$fixed" ]; then
            # Only rewrite when content actually differs (avoids needless daemon-reload).
            if ! cmp -s "$fixed" "/etc/systemd/system/$APP_NAME.service"; then
                sudo cp "$fixed" "/etc/systemd/system/$APP_NAME.service"
                sudo systemctl daemon-reload
                # cgroup limits/ExecStart changes only apply on a full restart.
                NEED_RESTART=1
            fi
            rm -f "$fixed"
        fi
        apply_service_change
        log_info "Service updated."
        # Optional Caddy path (kept for non-CloudPanel hosts; no-op elsewhere).
        if [ -f "$APP_DIR/Caddyfile" ] && command -v caddy >/dev/null 2>&1; then
            local caddy_domain="${CADDY_DOMAIN:-storybrainai.com}"
            local caddy_static="${CADDY_STATIC_ROOT:-$APP_DIR/static}"
            local tmp_caddy
            tmp_caddy="$(mktemp /tmp/Caddyfile.XXXXXX)"
            sed -e "s|{\$CADDY_STATIC_ROOT:/opt/storybrain-ai/static}|$caddy_static|g" \
                -e "s|{\$CADDY_DOMAIN:storybrainai.com}|$caddy_domain|g" \
                "$APP_DIR/Caddyfile" > "$tmp_caddy"
            if caddy validate --config "$tmp_caddy" --adapter caddyfile 2>/dev/null; then
                if [ -d /etc/caddy ]; then
                    sudo cp "$tmp_caddy" /etc/caddy/Caddyfile
                fi
                sudo systemctl enable caddy 2>/dev/null || true
                sudo systemctl reload caddy 2>/dev/null || log_warn "Caddy reload skipped"
            else
                log_error "Caddyfile validation failed — NOT reloading Caddy"
            fi
            rm -f "$tmp_caddy"
        fi
    else
        log_info "No systemd service found — starting gunicorn directly..."
        pkill -f "gunicorn.*$APP_NAME" 2>/dev/null || true
        cd "$APP_DIR"
        nohup "$APP_DIR/venv/bin/gunicorn" config.wsgi:application -c "$APP_DIR/gunicorn_conf.py" > /tmp/${APP_NAME}.log 2>&1 &
        log_info "Gunicorn started (PID: $!). Log: /tmp/${APP_NAME}.log"
    fi
}

# Django release steps: fail the deploy (and roll back) on any problem.
django_release_steps() {
    log_info "Django deploy checks (settings=$DJANGO_SETTINGS_MODULE)..."
    run_as_app "$PY" "$APP_DIR/manage.py" check --deploy
    log_info "Applying migrations..."
    run_as_app "$PY" "$APP_DIR/manage.py" migrate --noinput
    log_info "Collecting static files..."
    run_as_app "$PY" "$APP_DIR/manage.py" collectstatic --noinput --clear
    log_info "Django checks, migrations and collectstatic complete."
}

health_check() {
    # Gunicorn binds $HOST:$PORT (default 127.0.0.1:8090, Nginx-only). Dial 127.0.0.1
    # when HOST is a wildcard (0.0.0.0/::) since wildcards aren't dialable.
    local host="${HOST:-127.0.0.1}"
    local port="${PORT:-8090}"
    local dial_host="$host"
    if [ "$dial_host" = "0.0.0.0" ] || [ "$dial_host" = "::" ]; then
        dial_host="127.0.0.1"
    fi
    local retries=30
    log_info "Health check on $dial_host:$port (HOST=$host PORT=$port)..."
    for i in $(seq 1 $retries); do
        if curl -sf --max-time 5 "http://$dial_host:$port/healthz" >/dev/null 2>&1; then
            # Require 3 consecutive healthy hits incl. readyz before declaring success.
            local ok=0
            for j in 1 2 3; do
                if curl -sf --max-time 5 "http://$dial_host:$port/readyz" >/dev/null 2>&1; then
                    ok=$((ok+1))
                fi
                sleep 1
            done
            if [ "$ok" -eq 3 ]; then
                # Confirm the deployed version is actually serving. A graceful
                # reload swaps workers over a second or two, so poll instead of
                # failing the whole deploy on the first hit (which would roll
                # back a perfectly good deploy).
                served=""
                for _ in $(seq 1 30); do
                    served="$(curl -sf --max-time 5 "http://$dial_host:$port/versionz" 2>/dev/null | python3 -c "import json,sys; print(json.load(sys.stdin).get('version',''))" 2>/dev/null || true)"
                    if [ -z "${APP_VERSION:-}" ]; then
                        break
                    fi
                    if [ -n "$served" ] && [ "$served" = "$APP_VERSION" ]; then
                        break
                    fi
                    sleep 1
                done
                if [ -n "${APP_VERSION:-}" ] && [ "$served" != "$APP_VERSION" ]; then
                    log_error "Version mismatch: served=${served:-<none>} expected=$APP_VERSION (stale workers?)"
                    log_error "Recent service log:"
                    journalctl -u "$APP_NAME" -n 15 --no-pager 2>/dev/null | sed 's/^/    /' || true
                    return 1
                fi
                if ! curl -sf --max-time 5 "http://$dial_host:$port/" >/dev/null 2>&1; then
                    log_error "Homepage / failed on $dial_host:$port"
                    return 1
                fi
                log_info "Application is healthy! ✓ (healthz + 3x readyz + / ${served})"
                # Via the real proxy (Nginx/CloudPanel): verifies the vhost and
                # proxy headers, not just gunicorn. Non-fatal if no local vhost.
                local proxy_host="${CADDY_DOMAIN:-www.storybrainai.com}"
                if curl -sf --max-time 3 -H "Host: $proxy_host" "http://127.0.0.1/healthz" >/dev/null 2>&1; then
                    log_info "Proxy path healthy ✓ (via 127.0.0.1 Host=$proxy_host)"
                else
                    log_warn "Direct gunicorn healthy but proxy path not reachable (Host=$proxy_host) — check Nginx"
                fi
                return 0
            fi
        fi
        sleep 2
    done
    log_error "Health check failed after $retries attempts"
    log_info "Check: journalctl -u $APP_NAME -n 50 --no-pager"
    return 1
}

setup_venv() {
    # The venv must be owned by the app user: root-owned site-packages break
    # `sudo -u storybrainai pip install` on the next deploy.
    if id "$APP_USER" >/dev/null 2>&1; then
        chown "$APP_USER:$APP_GROUP" "$APP_DIR" 2>/dev/null || true
        if [ -d "$APP_DIR/venv" ] && [ "$(stat -c %U "$APP_DIR/venv" 2>/dev/null)" != "$APP_USER" ]; then
            chown -R "$APP_USER:$APP_GROUP" "$APP_DIR/venv" 2>/dev/null || true
        fi
        # rembg downloads models as the app user; a root-owned dir would fail silently.
        if [ -d "$APP_DIR/.u2net" ] && [ "$(stat -c %U "$APP_DIR/.u2net" 2>/dev/null)" != "$APP_USER" ]; then
            chown -R "$APP_USER:$APP_GROUP" "$APP_DIR/.u2net" 2>/dev/null || true
        fi
    fi
    if [ ! -d "$APP_DIR/venv" ]; then
        log_info "Creating Python virtual environment (as $APP_USER)..."
        run_as_app python3 -m venv "$APP_DIR/venv"
    fi
    # Ensure modern pip (fixes old CVEs) without reinstalling world.
    run_as_app "$PIP" install -q --upgrade pip 2>/dev/null || true
}

setup_env_file() {
    if [ ! -f "$APP_DIR/.env" ]; then
        if [ -f "$APP_DIR/.env.example" ]; then
            cp "$APP_DIR/.env.example" "$APP_DIR/.env"
            SECRET="$(python3 -c "import secrets; print(secrets.token_urlsafe(48))" 2>/dev/null || echo "change-me")"
            if command -v python3 >/dev/null 2>&1 && [ "$SECRET" != "change-me" ]; then
                # SECRET is urlsafe (no / or |), safe for sed with | delimiter.
                sed -i "s|^SECRET_KEY=.*|SECRET_KEY=$SECRET|" "$APP_DIR/.env"
            else
                log_error "Failed to generate SECRET_KEY — refusing to write change-me silently"
            fi
            log_warn ".env created — edit it: nano $APP_DIR/.env"
            log_warn "  Set: ALLOWED_HOSTS=www.storybrainai.com,storybrainai.com"
            log_warn "  Set: CORS_ORIGINS=https://www.storybrainai.com,https://storybrainai.com"
            log_warn "  Set: ENV=prod on production hosts"
        fi
    fi
    # Ensure SECRET_KEY exists even if .env predates the SECRET_KEY key:
    # append a generated value when missing or empty.
    if [ -f "$APP_DIR/.env" ]; then
        if ! grep -q "^SECRET_KEY=.\+" "$APP_DIR/.env" 2>/dev/null; then
            SECRET="$(python3 -c "import secrets; print(secrets.token_urlsafe(48))" 2>/dev/null || echo "change-me")"
            if [ "$SECRET" = "change-me" ]; then
                log_error "SECRET generation failed — aborting (refuse change-me)"
                exit 1
            fi
            # Remove any empty/stale SECRET_KEY line, then append the new one.
            sed -i "/^SECRET_KEY=.*/d" "$APP_DIR/.env"
            echo "SECRET_KEY=$SECRET" >> "$APP_DIR/.env"
            log_warn "SECRET_KEY was missing — generated and appended to .env"
            unset SECRET
        fi
    fi
    # .env holds secrets — restrict to owner read/write.
    if [ -f "$APP_DIR/.env" ]; then
        chmod 600 "$APP_DIR/.env" || true
    fi
    # SECURITY (minimal): never `cat`/echo .env, never run with `set -x` while
    # secrets are in env. Sourcing exports everything; drop secrets right after
    # so only HOST/PORT/etc stay exported for health_check. Systemd reads the
    # file directly via EnvironmentFile, so unsetting here is safe.
    __xtrace_off=0; case $- in *x*) set +x; __xtrace_off=1;; esac
    set -a; source "$APP_DIR/.env"; set +a
    unset SECRET SECRET_KEY REDIS_URL || true
    # Re-export just what deploy needs (HOST/PORT/CADDY_DOMAIN) stays; secrets gone.
    if [ "$__xtrace_off" = "1" ]; then set -x; fi
    unset __xtrace_off
}

setup_systemd() {
    log_info "Installing systemd service..."
    local fixed=$(fix_service_paths)
    if [ -z "$fixed" ]; then
        log_error "storybrain-ai.service not found"
        exit 1
    fi
    sudo cp "$fixed" /etc/systemd/system/$APP_NAME.service
    sudo systemctl daemon-reload
    sudo systemctl enable "$APP_NAME"
    sudo systemctl start "$APP_NAME"
    log_info "systemd service installed and started."
    rm -f "$fixed"
}

setup_permissions() {
    log_info "Ensuring required directories exist..."
    mkdir -p "$APP_DIR/var/data" "$APP_DIR/var/static_collected" "$APP_DIR/var/media" "$APP_DIR/.u2net"
    # Static must stay world-readable for Nginx (UMask 022 in unit ensures 644/755).
    chmod 755 "$APP_DIR" "$APP_DIR/static" 2>/dev/null || true
    # CloudPanel creates a default placeholder index.html on site creation.
    # Remove it so Nginx never serves it directly instead of proxying to Django.
    if [ -f "$APP_DIR/index.html" ]; then
        rm -f "$APP_DIR/index.html"
    fi

    if id "$APP_USER" >/dev/null 2>&1; then
        log_info "Fixing ownership ($APP_USER:$APP_GROUP)..."
        # Own the writable/content tree only. Do NOT walk venv or .u2net on every
        # deploy (slow, and can disturb exec bits on the 1GB+ model dir).
        chown -R "$APP_USER:$APP_GROUP" \
            "$APP_DIR/var" "$APP_DIR/static" "$APP_DIR/templates" \
            "$APP_DIR/apps" "$APP_DIR/scripts" 2>/dev/null || true
        [ -d "$APP_DIR/data" ] && chown -R "$APP_USER:$APP_GROUP" "$APP_DIR/data" 2>/dev/null || true
        chown "$APP_USER:$APP_GROUP" \
            "$APP_DIR" "$APP_DIR/.env" "$APP_DIR/gunicorn_conf.py" "$APP_DIR/deploy.sh" 2>/dev/null || true

        # Fix venv/.u2net ownership only when wrong — preserves modes.
        [ "$(stat -c %U "$APP_DIR/venv" 2>/dev/null)" = "$APP_USER" ] || \
            chown -R "$APP_USER:$APP_GROUP" "$APP_DIR/venv" 2>/dev/null || true
        [ "$(stat -c %U "$APP_DIR/.u2net" 2>/dev/null)" = "$APP_USER" ] || \
            chown -R "$APP_USER:$APP_GROUP" "$APP_DIR/.u2net" 2>/dev/null || true

        chmod 600 "$APP_DIR/.env" 2>/dev/null || true
        chmod 755 "$APP_DIR/static" 2>/dev/null || true
        find "$APP_DIR/static" -type d -exec chmod 755 {} + 2>/dev/null || true
        find "$APP_DIR/static" -type f -exec chmod 644 {} + 2>/dev/null || true
        # Allow the web server user (www-data under CloudPanel/Nginx) to read static.
        if id "www-data" >/dev/null 2>&1 && command -v setfacl >/dev/null 2>&1; then
            setfacl -m u:www-data:rX -R "$APP_DIR/static" 2>/dev/null || true
        fi
    fi
}




write_version_file() {
    # The version lives outside .env: systemd only re-reads EnvironmentFile on a
    # full restart, so a HUP reload would otherwise report a stale SHA. A file is
    # read fresh by every new worker.
    APP_VERSION="$(git -C "$APP_DIR" rev-parse --short HEAD 2>/dev/null || date +%s)"
    mkdir -p "$APP_DIR/var"
    printf '%s\n' "$APP_VERSION" > "$APP_DIR/var/APP_VERSION"
    chown "$APP_USER:$APP_GROUP" "$APP_DIR/var/APP_VERSION" 2>/dev/null || true
    # Remove any legacy APP_VERSION from .env: an exported value would win over
    # the file in settings and defeat the reload-safe version reporting.
    if [ -f "$APP_DIR/.env" ] && grep -q '^APP_VERSION=' "$APP_DIR/.env" 2>/dev/null; then
        sed -i '/^APP_VERSION=/d' "$APP_DIR/.env"
        # systemd copied that value into the running master's environment at
        # start time and never re-reads .env on reload, so schedule one restart
        # to clear it (harmless afterwards: the file is authoritative).
        LEGACY_ENV_VERSION=1
        log_warn "Removed legacy APP_VERSION from .env - a full restart is required to clear it"
    fi
    export APP_VERSION
    log_info "Deployed version: $APP_VERSION"
}

cleanup_backup() {
    if [ -d "$BACKUP_DIR" ] && [ -f "$BACKUP_DIR/.backup_complete" ]; then
        log_warn "Deploy failed — rolling back to snapshot..."
        rsync -a --delete --exclude='venv' --exclude='node_modules' --exclude='.git' --exclude='var/' --exclude='.u2net/' --exclude='rust_predictor/target' --exclude='__pycache__' --exclude='*.pyc' --exclude='.pytest_cache' --exclude='.ruff_cache' "$BACKUP_DIR/" "$APP_DIR/"
        # Restore consistent SQLite snapshot taken before pull (code+DB stay in sync).
        if [ -f "$BACKUP_DIR/analytics.db.bak" ]; then
            mkdir -p "$APP_DIR/var/data"
            cp "$BACKUP_DIR/analytics.db.bak" "$APP_DIR/var/data/analytics.db" 2>/dev/null || true
            rm -f "$APP_DIR/var/data/analytics.db-wal" "$APP_DIR/var/data/analytics.db-shm" 2>/dev/null || true
        fi
        # Put the repo back on the snapshot commit; rsync above excluded .git, so
        # without this the tree would claim to be the failed deploy's SHA.
        if [ -n "${GIT_BEFORE:-}" ]; then
            git -C "$APP_DIR" reset --hard "$GIT_BEFORE" >/dev/null 2>&1 || \
                log_warn "Could not reset git to $GIT_BEFORE - next deploy will re-sync"
        fi
        # var/ is excluded from the snapshot: restore the pre-deploy SHA so the
        # rolled-back code and the reported version stay in sync.
        if [ -n "${VERSION_BEFORE:-}" ]; then
            mkdir -p "$APP_DIR/var"
            printf '%s\n' "$VERSION_BEFORE" > "$APP_DIR/var/APP_VERSION"
            chown "$APP_USER:$APP_GROUP" "$APP_DIR/var/APP_VERSION" 2>/dev/null || true
        fi
        setup_permissions
        log_info "Rollback files restored and permissions fixed — restarting service..."
        if command -v systemctl >/dev/null 2>&1 && [ -f "/etc/systemd/system/$APP_NAME.service" ]; then
            sudo systemctl daemon-reload 2>/dev/null || true
            sudo systemctl restart "$APP_NAME" 2>/dev/null || true
        fi
        log_info "Rollback complete."
    elif [ -d "$BACKUP_DIR" ]; then
        log_warn "Backup was incomplete at failure time — skipping delete-rollback to avoid data loss."
    fi
}

purge_old_backups() {
    # Keep only the last 7 days of backups to avoid filling disk
    find /var/backups -maxdepth 1 -name "${APP_NAME}_backup_*" -mtime +7 -exec rm -rf {} + 2>/dev/null || true
}
# ─── Main ──────────────────────────────────────────────────

while [ $# -gt 0 ]; do
    case "$1" in
        --setup)   MODE=setup ;;
        --restart) FORCE_RESTART=1 ;;
        --reload)  FORCE_RELOAD=1 ;;
        --no-pull) NO_PULL=1 ;;
        -h|--help)
            echo "Usage: $0 [--setup|--restart|--reload|--no-pull]"
            exit 0 ;;
        *)
            log_error "Unknown option: $1"
            echo "Usage: $0 [--setup|--restart|--reload|--no-pull]"
            exit 2 ;;
    esac
    shift
done

cd "$APP_DIR"

if [ "$MODE" = "setup" ]; then
    log_info "=== First-time setup ==="
    ensure_system_deps
    setup_venv
    setup_env_file
    install_python
    build_rust
    build_frontend
    write_version_file
    setup_permissions
    django_release_steps
    setup_systemd
    health_check
    log_info "=== Setup complete! ==="
    exit 0
fi

log_info "=== Deploying $APP_NAME ==="

trap cleanup_backup ERR

ensure_system_deps
setup_venv
setup_env_file
capture_pre_deploy_state
backup_current   # <-- backup BEFORE pulling so we can rollback to known-good
pull_latest
install_python
build_rust
build_frontend
write_version_file
setup_permissions
django_release_steps
compute_restart_need
restart_service
health_check

rm -rf "$BACKUP_DIR" 2>/dev/null || true
purge_old_backups
log_info "=== Deployment successful! ==="
