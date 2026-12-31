#!/usr/bin/env bash
# ============================================================
# FAIPCO Portal — Automated installer for Ubuntu Server (22.04 / 24.04)
#
# Prefer the verified launcher from a trusted release (see docs/deployment.md).
# Legacy stream (no independent bootstrap verification):
#   curl -fsSL https://raw.githubusercontent.com/milad-mma/faipco-portal/main/install.sh | sudo bash
#
# Or locally (when the repository is already cloned):
#   sudo bash install.sh
#
# This script auto-detects whether it's a FRESH install or an UPDATE of an
# existing installation (by checking if backend/.env already exists at the
# install path). The updater preserves connection secrets but updates deployment
# metadata, dependencies, services and schema. Verify a matching database/storage
# backup before updating. There is no automatic database downgrade.
#
# Optional arguments:
#   --domain example.com          Public portal domain
#   --ssl                         Obtain and renew a certificate on this VPS for --domain
#   --admin-username admin        Initial admin username (default: admin) — only used on fresh installs
#   --admin-password '...'        Admin password (default: admin) — only used on fresh installs
#   --install-dir /var/www/html   Install path (default: /var/www/html)
#   --repo <git-url>              Repository URL
#   --branch main                 Branch to use
#   --reverse-proxy-ip <IP>        IP of your external SSL reverse proxy — if given,
#                                  restricts ports 80/443 (via UFW) so only that IP can
#                                  reach this server directly. IMPORTANT: use the IP that
#                                  THIS server actually sees as the connection source —
#                                  if your proxy is on a separate private network (common
#                                  2-tier setup), that's the proxy's LOCAL/private IP, not
#                                  its public internet-facing IP (this server never sees
#                                  the public IP directly in that case). Without this,
#                                  anyone who finds this server's own IP can forge
#                                  X-Forwarded-For headers and bypass IP-based restrictions
#                                  (like the IP allowlist / anti-VPN feature) — confirmed
#                                  by a live pentest. Strongly recommended if you have an
#                                  external reverse proxy.
#
# Backup/restore is handled entirely from the Admin panel (پشتیبان‌گیری) —
# there is no command-line restore option anymore. This installer only sets
# up/updates the running application.
#
# The full install log is always saved to /var/log/faipco-install.log —
# check that file for troubleshooting if anything goes wrong.
# ============================================================
set -euo pipefail
# FAIPCO_TARGET_CONTEXT_V1
# FAIPCO_PREBUILD_V1
INSTALL_ARGS=("$@")
INSTALL_MODE=auto
MODE_EXPLICIT=false
CONFIG_REQUEST=false
FULL_RUN=false
RECORD_OK=true

# ---------- Defaults ----------
REPO_URL="${FAIPCO_REPO_URL:-https://github.com/milad-mma/faipco-portal.git}"
REPO_BRANCH="${FAIPCO_BRANCH:-main}"
BRANCH_EXPLICIT="${FAIPCO_BRANCH:-}"
INSTALL_DIR="${FAIPCO_INSTALL_DIR:-/var/www/html}"
# Update channel — "tag": deploy the latest Git tag (release) only; commits
# pushed after the tag are NOT installed until the next tag.  "branch": deploy
# the tip of REPO_BRANCH (every push).  Sticky: read from backend/.env
# (UPDATE_CHANNEL=...) when not given explicitly, default "tag".
UPDATE_CHANNEL="${FAIPCO_UPDATE_CHANNEL:-}"
DOMAIN="${FAIPCO_DOMAIN:-}"
DIRECT_SSL=false
SSL_STATE=/etc/faipco/direct-ssl-domain
ACME_ROOT=/var/www/faipco-acme
ADMIN_USERNAME="${FAIPCO_ADMIN_USERNAME:-admin}"
ADMIN_PASSWORD="${FAIPCO_ADMIN_PASSWORD:-admin}"
REVERSE_PROXY_IP="${FAIPCO_REVERSE_PROXY_IP:-}"
DB_NAME="faipco_portal"
DB_USER="faipco_user"
BACKEND_PORT=8000
LOG_FILE="/var/log/faipco-install.log"
IS_UPDATE="false"
FRONTEND_STAGED_DIST=""
BUILD_SOURCE=""
STAGED_BUILD=""
PREVIOUS_HEAD=""
DEPLOY_PHASE=selection

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; CYAN='\033[0;36m'; NC='\033[0m'
log()   { echo -e "${GREEN}[FAIPCO]${NC} $1"; }
# Report only observed operations. Never copy subprocess output into a result.
R_SWITCH=skipped R_SYSTEM=skipped R_PYTHON=skipped R_NODE=skipped R_BUILD=skipped R_DB=skipped
R_RESTART=skipped R_READY=na R_TOTAL=na R_WARN=none R_KIND=installed R_STARTED=none
report_warning() {
  if [[ "$R_WARN" == none ]]; then R_WARN="$1"
  elif [[ ",$R_WARN," != *",$1,"* ]]; then R_WARN+=",$1"; fi
}
warn()  {
  case "$1" in
    *RENEWAL_FAILED*) report_warning tls ;;
    "API route"*) report_warning routes ;;
    "APK "*) report_warning apk ;;
    *"temporary build"*|"Temporary cleanup"*) report_warning cleanup ;;
    *branding*) report_warning branding ;;
    *broadcast*) report_warning broadcast ;;
    *"verified installation"*|*"Fast-path"*) report_warning evidence ;;
    "Ports "*|"Save the reverse"*|"future updates"*) report_warning proxy ;;
    "No --reverse"*|"If you have"*|"  sudo bash"*|"Otherwise,"*|"(like the"*) report_warning firewall ;;
    *) report_warning installer ;;
  esac
  echo -e "${YELLOW}[WARN]${NC} $1"; }
err()   { echo -e "${RED}[ERROR]${NC} $1" >&2; }
stage() { echo -e "\n${CYAN}=== $1 ===${NC}"; }

# Shared, read-only selector used by the panel and the installer. Optional
# fourth argument validates a previously selected release by its own name.
resolve_target() {
  local channel="$1" remote="$2" branch="$3" pinned_ref="${4:-}" ref lines sha repo release
  local installed_sha="${5:-}" installed_tag=""
  if [[ "$channel" == tag ]]; then
    repo="${remote#https://github.com/}"; repo="${repo#git@github.com:}"; repo="${repo%.git}"
    [[ "$repo" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { err "Stable channel requires a GitHub repository"; return 1; }
    local api="https://api.github.com/repos/${repo}/releases/latest"
    if [[ -n "$pinned_ref" ]]; then
      [[ "$pinned_ref" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || return 1
      api="https://api.github.com/repos/${repo}/releases/tags/${pinned_ref}"
    fi
    release="$(curl -fsSL --connect-timeout 5 --max-time 15 "$api")" || { err "Stable release unavailable"; return 1; }
    ref="$(python3 -c 'import json,sys
r=json.load(sys.stdin)
if r.get("draft") is not False or r.get("prerelease") is not False or not r.get("published_at"):
    sys.exit(1)
print(r["tag_name"])' <<<"$release")" || return 1
    [[ "$ref" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && ( -z "$pinned_ref" || "$ref" == "$pinned_ref" ) ]] || return 1
    lines="$(GIT_TERMINAL_PROMPT=0 timeout 20 git ls-remote --exit-code "$remote" "refs/tags/$ref" "refs/tags/$ref^{}")" || return 1
    sha="$(awk -v t="refs/tags/$ref" '$2==t {base=$1} $2==t"^{}" {peeled=$1} END {print peeled ? peeled : base}' <<<"$lines")"
  elif [[ "$channel" == branch ]]; then
    ref="$branch"
    git check-ref-format "refs/heads/$ref" || return 1
    local patterns=("refs/heads/$ref")
    if [[ -n "$installed_sha" ]]; then
      [[ "$installed_sha" =~ ^[0-9a-f]{40}$ ]] || return 1
      patterns+=('refs/tags/*')
    fi
    lines="$(GIT_TERMINAL_PROMPT=0 timeout 20 git ls-remote --exit-code "$remote" "${patterns[@]}")" || return 1
    if [[ -n "$installed_sha" ]]; then
      # Lightweight tags point to the commit directly; annotated tags expose a peeled ref.
      # Sort numeric versions without the optional v prefix, retaining the actual tag name.
      installed_tag="$(awk -v sha="$installed_sha" '$1 == sha && $2 ~ /^refs\/tags\// {
        tag = substr($2, 11); sub(/\^\{\}$/, "", tag)
        if (tag ~ /^v?[0-9]+(\.[0-9]+)+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$/) {
          key = tag; sub(/^v/, "", key); sub(/\+.*/, "", key)
          core = key; sub(/-.*/, "", core)
          print core, (key == core), key, tag
        }
      }' <<<"$lines" | LC_ALL=C sort -k1,1V -k2,2n -k3,3V -k4,4 | tail -1 | awk '{print $4}')"
    fi
    sha="$(awk -v t="refs/heads/$ref" '$2==t {print $1}' <<<"$lines")"
  else
    return 1
  fi
  [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || return 1
  printf '%s %s%s\n' "$ref" "$sha" "${installed_tag:+ $installed_tag}"
}

if [[ "${1:-}" == --resolve-update ]]; then
  [[ $# == 4 || $# == 5 ]] || exit 2
  resolve_target "$2" "$3" "$4" "" "${5:-}"
  exit
fi

PANEL_RUN=""
PIN_CHANNEL=""
PIN_REF=""
PIN_SHA=""
if [[ "${1:-}" == --panel-target ]]; then
  # The sudoers grant passes exactly one validated tuple. Never parse these
  # values as installer options, repository URLs, paths or shell fragments.
  [[ ( $# == 4 || $# == 6 ) && "$2" =~ ^(tag|branch)$ && "$3" =~ ^[a-zA-Z0-9][a-zA-Z0-9._/-]*$ && "$4" =~ ^[0-9a-f]{40}$ ]] || exit 2
  PIN_CHANNEL="$2"; PIN_REF="$3"; PIN_SHA="$4"
  INSTALL_DIR="$(cd "$(dirname "$0")" && pwd)"
  if [[ $# == 6 ]]; then
    [[ "$5" =~ ^(check|auto|repair|force)$ && "$6" =~ ^[0-9a-f]{32}$ ]] || exit 2
    INSTALL_MODE="$5"
    PANEL_RUN="$6"
    MODE_EXPLICIT=true
    if [[ "$INSTALL_MODE" == check || "$INSTALL_MODE" == repair ]]; then
      [[ "$PIN_REF" == local ]] || exit 2
    fi
  fi
  shift "$#"
fi

# ---------- Parse arguments ----------
while [[ $# -gt 0 ]]; do
  case "$1" in
    --auto|--check|--repair|--force)
      [[ "$MODE_EXPLICIT" == false ]] || { err "Select only one installer mode"; exit 2; }
      INSTALL_MODE="${1#--}"; MODE_EXPLICIT=true; shift; continue ;;
    --install-dir) INSTALL_DIR="$2"; shift 2; continue ;;
    *) CONFIG_REQUEST=true ;;
  esac
  case "$1" in
    --ssl) DIRECT_SSL=true; shift ;;
    --domain) DOMAIN="$2"; shift 2 ;;
    --admin-username) ADMIN_USERNAME="$2"; shift 2 ;;
    --admin-password) ADMIN_PASSWORD="$2"; shift 2 ;;
    --repo) REPO_URL="$2"; shift 2 ;;
    --branch) REPO_BRANCH="$2"; BRANCH_EXPLICIT="$2"; shift 2 ;;
    --reverse-proxy-ip) REVERSE_PROXY_IP="$2"; shift 2 ;;
    *) err "Unknown argument: $1"; exit 1 ;;
  esac
done

if [[ "$CONFIG_REQUEST" == true && ( "$INSTALL_MODE" == check || "$INSTALL_MODE" == repair ) ]]; then
  err "Local check/repair cannot change the source or installation settings"; exit 2
fi
if [[ "$INSTALL_MODE" == force ]]; then FULL_RUN=true; fi

require_root() {
  if [[ $EUID -ne 0 ]]; then
    err "This script must be run as root or with sudo. Example: sudo bash install.sh"
    exit 1
  fi
}

# ---------- Log everything to a file (for troubleshooting) ----------
setup_logging() {
  touch "$LOG_FILE"
  if [[ -n "$PANEL_RUN" ]]; then
    printf '\n[FAIPCO-RUN] begin %s %s %s\n' "$PANEL_RUN" "$INSTALL_MODE" "$PIN_SHA" >> "$LOG_FILE"
  else
    printf '\n[FAIPCO-RUN] start\n' >> "$LOG_FILE" || :
  fi
  exec > >(tee -a "$LOG_FILE") 2>&1
}

# Linux uptime in centiseconds. No subprocess, network or wall-clock adjustments.
# Only constant identifiers are logged, never command lines or credentials.
TIMING_STEP="" TIMING_PART="" TIMING_SCOPE=full
TIMING_DETAIL="" TIMING_DETAIL_START=""
TIMING_START="" TIMING_STEP_START="" TIMING_PART_START="" TIMING_NOW=""
timing_read() {
  local uptime_value unused
  TIMING_NOW=""
  if IFS=' ' read -r uptime_value unused 2>/dev/null < /proc/uptime &&
      [[ "$uptime_value" =~ ^[0-9]{1,14}\.[0-9]{2}$ ]]; then
    TIMING_NOW=$((10#${uptime_value/./}))
  fi
}

timing_emit() {
  local elapsed=unavailable delta
  if [[ -n "$2" && -n "$TIMING_NOW" ]] && (( TIMING_NOW >= $2 )); then
    delta=$(( TIMING_NOW - $2 ))
    printf -v elapsed '%d.%02d' "$((delta / 100))" "$((delta % 100))"
  fi
  case "$1" in
    total*) R_TOTAL="$elapsed" ;;
    *detail=restart_to_api_ready) if [[ "$3" == ok ]]; then R_READY="$elapsed"; fi ;;
  esac
  printf '[FAIPCO-TIME] %s status=%s seconds=%s\n' "$1" "$3" "$elapsed" || :
}

timing() {
  local action="$1" label="${2:-}" result="${3:-ok}"
  timing_read
  if [[ "$action" == start ]]; then
    TIMING_START="$TIMING_NOW"
    if [[ -v 'FAIPCO_TARGET_CONTEXT[3]' ]]; then
      if [[ "${FAIPCO_TARGET_CONTEXT[5]:-}" =~ ^[0-9]{1,16}$ ]]; then
        TIMING_START="${FAIPCO_TARGET_CONTEXT[5]}"
        if [[ "${FAIPCO_TARGET_CONTEXT[6]:-}" =~ ^[0-9]{1,16}$ ]]; then
          timing_emit step=handoff "${FAIPCO_TARGET_CONTEXT[6]}" ok
        fi
      else
        TIMING_SCOPE=target_only
      fi
      label=target_setup
    else
      label=bootstrap
    fi
  fi
  if [[ -n "$TIMING_DETAIL" ]]; then
    timing_emit "step=$TIMING_STEP part=$TIMING_PART detail=$TIMING_DETAIL" "$TIMING_DETAIL_START" "$result"
    TIMING_DETAIL=""
  fi
  if [[ "$action" == detail ]]; then
    TIMING_DETAIL="$label"
    TIMING_DETAIL_START="$TIMING_NOW"
    return 0
  fi
  if [[ -n "$TIMING_PART" ]]; then
    timing_emit "step=$TIMING_STEP part=$TIMING_PART" "$TIMING_PART_START" "$result"
    TIMING_PART=""
  fi
  if [[ "$action" == part ]]; then
    TIMING_PART="$label"
    TIMING_PART_START="$TIMING_NOW"
    return 0
  fi
  if [[ -n "$TIMING_STEP" ]]; then
    timing_emit "step=$TIMING_STEP" "$TIMING_STEP_START" "$result"
  fi
  TIMING_STEP="$label"
  TIMING_STEP_START="$TIMING_NOW"
  if [[ "$action" == finish ]]; then
    timing_emit "total scope=$TIMING_SCOPE" "$TIMING_START" "$result"
  fi
}

# If any command fails, report exactly which line — instead of failing silently
on_error() {
  local exit_code=$1 line_no=$2
  trap - EXIT
  set +e
  local failed_part="${TIMING_DETAIL:-${TIMING_PART:-${TIMING_STEP:-unknown}}}"
  timing finish "" failed
  printf '[FAIPCO-DEPLOY] failed_phase=%s head=%s target=%s\n' "$DEPLOY_PHASE" \
    "$(git -C "$INSTALL_DIR" rev-parse --verify HEAD 2>/dev/null || echo unknown)" "${TARGET_SHA:-unknown}"
  if [[ -n "$BUILD_SOURCE" && "$BUILD_SOURCE" == "$INSTALL_DIR/frontend/releases/.faipco-build/.source."* ]]; then
    rm -rf -- "$BUILD_SOURCE"
  fi
  err "Install failed at line ${line_no} (exit code: ${exit_code})."
  err "For full details: cat ${LOG_FILE}"
  # Never leave an uncommitted staging build mistaken for a live release.
  if [[ -n "$FRONTEND_STAGED_DIST" && ( "$FRONTEND_STAGED_DIST" == "$INSTALL_DIR/frontend/releases/.faipco-build/.staging."* || "$FRONTEND_STAGED_DIST" == "$INSTALL_DIR/frontend/releases/.staging."* ) ]]; then
    rm -rf -- "$FRONTEND_STAGED_DIST" || true
  fi
  # مستقیم در لاگ (نه از طریق tee): وقتی از پنل (systemd-run) اجرا می‌شود، با تمام شدن اسکریپت systemd فرآیند tee را
  # هم می‌بندد و ممکن است آخرین خطوط هرگز در لاگ نوشته نشوند؛ پنل با همین پیام شکست را تشخیص می‌دهد
  report_run failed "$failed_part" "$exit_code" || :
  printf '\n[FAIPCO-RESULT] Install failed at line %s (exit code: %s). phase=%s\n' "$line_no" "$exit_code" "$DEPLOY_PHASE" >> "$LOG_FILE" 2>/dev/null || true
  panel_end
  sleep 1
  exit "$exit_code"
}
# Installed inside main after acquiring the lock. EXIT also covers set -e
# failures inside functions and sourced target installers.

# Per-device planning floors in MiB. No writes or automatic reclamation.
check_install_space() {
  local phase="$1" path dev mib stats blocks unit free total available needed i
  local -A budget=() names=()
  local -a paths=("$INSTALL_DIR/frontend/releases" "$INSTALL_DIR/backend" / "${TMPDIR:-/tmp}" "${npm_config_cache:-${HOME:-/root}/.npm}")
  local -a sizes=(768 256 256 128 256)
  if [[ "$phase" == before ]]; then
    if [[ ! -f /swapfile ]] && ! swapon --noheadings --show | grep -q . &&
       (( $(awk '/MemTotal/ {print $2}' /proc/meminfo) < 2097152 )); then
      sizes[2]=2304
    fi
  else
    sizes=(64 64 128 64 0)
  fi
  for i in "${!paths[@]}"; do
    mib=${sizes[i]}
    if (( ! mib )); then continue; fi
    path=${paths[i]}
    while [[ ! -e "$path" ]]; do path=$(dirname -- "$path"); done
    dev=$(stat -Lc %d -- "$path") || return 1
    budget[$dev]=$(( ${budget[$dev]:-0} + mib ))
    names[$dev]="$path"
  done
  for dev in "${!budget[@]}"; do
    path=${names[$dev]}
    stats=$(stat -f -Lc '%a %S %d %c' -- "$path") || return 1
    read -r blocks unit free total <<<"$stats"
    available=$(( blocks * unit / 1048576 ))
    needed=${budget[$dev]}
    log "disk_check=$phase device=$dev available_mib=$available minimum_mib=$needed free_inodes=$free"
    if (( available < needed || (total > 0 && free == 0) )); then
      err "Insufficient disk space or inodes on device $dev ($path). No assets will be purged."
      return 1
    fi
  done
}

ensure_swap() {
  # روی سرورهای کم‌حافظه (مثلاً ۱ گیگابایت RAM)، نصب وابستگی‌ها (npm install،
  # ساخت فرانت‌اند با Vite، pip install) می‌تواند به‌قدری حافظه مصرف کند که
  # OOM Killer فرآیند نصب را بی‌دلیل از وسط بکشد. اگر سرور Swap فعال ندارد،
  # یک فایل Swap ۲ گیگابایتی می‌سازیم تا این ریسک را از بین ببریم.
  if swapon --show | grep -q .; then
    log "Swap از قبل فعال است — رد می‌شویم."
    return
  fi

  local mem_total_kb
  mem_total_kb="$(awk '/MemTotal/ {print $2}' /proc/meminfo)"
  if [[ "$mem_total_kb" -ge 2097152 ]]; then
    log "RAM سیستم کافی است (بیش از ۲ گیگابایت) — نیازی به Swap نیست."
    return
  fi

  log "RAM محدود شناسایی شد و Swap فعال نیست — در حال ساخت یک فایل Swap ۲ گیگابایتی..."
  if [[ ! -f /swapfile ]]; then
    fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
    chmod 600 /swapfile
    mkswap /swapfile >/dev/null
  fi
  swapon /swapfile 2>/dev/null || true
  if ! grep -q '^/swapfile' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
  log "Swap فعال شد."
}

PREREQUISITES=(sudo curl git build-essential software-properties-common
  python3 python3-venv python3-pip python3-dev libpq-dev unixodbc unixodbc-dev
  freetds-dev freetds-bin nginx ufw openssl ca-certificates unzip smbclient)

packages_ready() {
  local result
  result="$(dpkg-query -W -f='${db:Status-Status}\n' "${PREREQUISITES[@]}" 2>/dev/null)" || return 1
  [[ "$(grep -cx installed <<<"$result")" == "${#PREREQUISITES[@]}" ]]
}

install_prerequisites() {
  if [[ "$FULL_RUN" == false && -n "$PREVIOUS_HEAD" ]] && packages_ready; then
    R_SYSTEM=reused
    log "dependencies=system action=reuse"
    return 0
  fi
  R_SYSTEM=attempted
  log "Updating package lists and installing prerequisites..."
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${PREREQUISITES[@]}"
  R_SYSTEM=apt
  # smbclient: برای قابلیت «بکاپ خودکار به سرور SMB راه‌دور» — بدون نیاز
  # به mount/دسترسی root، فقط آپلود مستقیم فایل.
}

# اتوماسیون اداری (docs/office-automation.md): پوشه‌ی خصوصی فایل‌ها بیرون از پوشه‌ی برنامه.
OA_STORAGE_DIR_DEFAULT="/var/lib/faipco/oa-files"

verify_private_storage() {
  log "Checking private storage as www-data"
  (cd "$INSTALL_DIR/backend" && sudo -u www-data .venv/bin/python - <<'PYSTORE'
from pathlib import Path
from tempfile import TemporaryDirectory
from app.core.config import get_settings

settings = get_settings()
for root in (Path(settings.STORAGE_DIR), Path(settings.OA_STORAGE_DIR) / "objects"):
    if not root.is_absolute() or root.is_symlink():
        raise RuntimeError(f"Invalid storage path: {root}")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root, prefix=".install-check-") as folder:
        src = Path(folder) / "check"
        src.write_bytes(b"faipco")
        dst = src.with_name("linked")
        dst.hardlink_to(src)
        if dst.read_bytes() != b"faipco":
            raise RuntimeError(f"Storage check failed: {root}")
    print(f"Storage writable OK: {root}")
PYSTORE
  )
}

setup_office_automation_files() {
  log "Private portal file storage..."
  install -d -m 700 -o www-data -g www-data /var/lib/faipco/storage
  mkdir -p "${OA_STORAGE_DIR_DEFAULT}"/{tmp,objects,quarantine} /var/lib/faipco/backups
  chown -R www-data:www-data "$(dirname "${OA_STORAGE_DIR_DEFAULT}")"
  chmod 700 "$(dirname "${OA_STORAGE_DIR_DEFAULT}")" "${OA_STORAGE_DIR_DEFAULT}" /var/lib/faipco/backups

  # ClamAV دیگر خودکار نصب نمی‌شود (اسکن اختیاری؛ دانلود بانک از ایران مسدود است): نصب/دریافت بانک/روشن/خاموش از پنل
  # «اتوماسیون اداری ← تنظیمات ← اسکنر» با scripts/clamav.sh (قانون sudoers پایین‌تر).
}

install_nodejs() {
  local major setup_script
  major="$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || true)"
  if [[ "$major" == 24 ]] && npm --version >/dev/null 2>&1; then
    log "Using Node.js $(node -v) and npm $(npm --version)"
    return
  fi
  if [[ "$major" =~ ^[0-9]+$ ]] && (( major > 24 )); then
    err "This release builds with Node.js 24 LTS. Select Node 24 in the installer's PATH; system Node $(node -v) was left in place."
    return 1
  fi

  log "Installing Node.js 24 LTS and npm from NodeSource..."
  setup_script="$(mktemp)"
  if ! curl -fsSL --retry 3 https://deb.nodesource.com/setup_24.x -o "$setup_script" ||
     ! bash "$setup_script"; then
    rm -f "$setup_script"
    err "Could not configure the NodeSource 24.x repository."
    return 1
  fi
  rm -f "$setup_script"
  DEBIAN_FRONTEND=noninteractive apt-get install -y 'nodejs=24.*'
  hash -r
  # An older /usr/local/bin/node may shadow the newly installed package.
  if [[ "$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || true)" != 24 ]] ||
     ! npm --version >/dev/null 2>&1; then
    export PATH="/usr/bin:$PATH"
    hash -r
  fi
  if [[ "$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || true)" != 24 ]] ||
     ! npm --version >/dev/null 2>&1; then
    err "Node.js 24 and npm are required before continuing the installation."
    return 1
  fi
  log "Using Node.js $(node -v) and npm $(npm --version)"
}

install_postgresql() {
  if command -v psql >/dev/null 2>&1; then
    log "PostgreSQL is already installed: $(psql --version)"
  else
    log "Installing PostgreSQL..."
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq postgresql postgresql-contrib
  fi
  systemctl enable postgresql >/dev/null 2>&1 || true
  systemctl start postgresql
}

setup_database() {
  log "Setting up PostgreSQL role and database..."

  # The existing DATABASE_URL may point to another host or use an escaped
  # password. Updates must never reset a PostgreSQL role from a parsed URL.
  if [[ -f "$INSTALL_DIR/backend/.env" ]]; then
    log "Existing database configuration retained."
    return
  fi
  DB_PASSWORD="$(openssl rand -hex 16)"

  local role_exists db_exists
  role_exists="$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='${DB_USER}'")"
  db_exists="$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='${DB_NAME}'")"

  if [[ "$db_exists" == "1" ]] && [[ "$(sudo -u postgres psql -d "$DB_NAME" -tAc "SELECT to_regclass('public.alembic_version') IS NOT NULL")" == "t" ]]; then
    err "Existing portal database without backend/.env. Restore its configuration before continuing."
    return 1
  fi
  if [[ "$role_exists" == "1" ]]; then
    sudo -u postgres psql -c "ALTER ROLE ${DB_USER} WITH PASSWORD '${DB_PASSWORD}';" >/dev/null
  else
    sudo -u postgres psql -c "CREATE ROLE ${DB_USER} WITH LOGIN PASSWORD '${DB_PASSWORD}';" >/dev/null
  fi

  if [[ "$db_exists" != "1" ]]; then
    sudo -u postgres psql -c "CREATE DATABASE ${DB_NAME} OWNER ${DB_USER};" >/dev/null
  fi

  # نکته حیاتی: مالکیت خودِ دیتابیس با CREATE DATABASE ... OWNER تنظیم
  # می‌شود، ولی Schema "public" داخلش از روی Template کپی می‌شود و معمولاً
  # همچنان مالکش کاربر postgres می‌ماند، نه ${DB_USER} — یعنی بدون این خط،
  # ${DB_USER} نمی‌تواند حتی روی همین Schema عملیات‌های ساده‌ای مثل COMMENT
  # (که در بازیابی کامل بکاپ لازم می‌شود) انجام بدهد. این خط Idempotent است
  # (روی یک نصب موجود هم بی‌خطر دوباره اجرا می‌شود).
  sudo -u postgres psql -d "${DB_NAME}" -c "ALTER SCHEMA public OWNER TO ${DB_USER};" >/dev/null
}

fetch_source() {
  mkdir -p "$INSTALL_DIR"
  if ! git config --global --get-all safe.directory | grep -Fxq -- "$INSTALL_DIR"; then
    git config --global --add safe.directory "$INSTALL_DIR"
  fi
  if [[ ! -d "$INSTALL_DIR/.git" ]]; then
    if [[ -n "$(find "$INSTALL_DIR" -mindepth 1 -maxdepth 1 ! -name index.nginx-debian.html -print -quit)" ]]; then
      err "Install directory contains files but has no Git checkout; use an empty directory for a fresh install."
      return 1
    fi
    git init -q "$INSTALL_DIR"
    git -C "$INSTALL_DIR" remote add origin "$REPO_URL"
  fi
  checkout_channel_target
  log "Working tree at: ${INSTALL_DIR} ($(git -C "$INSTALL_DIR" describe --tags --always 2>/dev/null))"
}

resolve_update_channel() {
  # explicit env var > existing backend/.env > default "tag"
  if [[ -z "$UPDATE_CHANNEL" && -f "$INSTALL_DIR/backend/.env" ]]; then
    UPDATE_CHANNEL="$(sed -n 's/^UPDATE_CHANNEL=//p' "$INSTALL_DIR/backend/.env" | head -1 | tr -d '"'"'"'' | tr -d '[:space:]')"
  fi
  case "$UPDATE_CHANNEL" in
    tag|branch) ;;
    "") UPDATE_CHANNEL="tag" ;;
    *) warn "Unknown UPDATE_CHANNEL '${UPDATE_CHANNEL}' — falling back to 'tag'"; UPDATE_CHANNEL="tag" ;;
  esac
}

checkout_channel_target() {
  local remote_ref head fetched
  if [[ "$UPDATE_CHANNEL" == tag ]]; then
    remote_ref="refs/tags/$TARGET_REF"
  else
    remote_ref="refs/heads/$TARGET_REF"
  fi
  local depth_args=()
  if [[ "$(git -C "$INSTALL_DIR" rev-parse --is-shallow-repository)" == true ]]; then
    depth_args=(--unshallow)
  fi
  local refspec="$remote_ref"
  if [[ "$UPDATE_CHANNEL" == tag ]]; then refspec="$remote_ref:$remote_ref"; fi
  git -C "$INSTALL_DIR" fetch --tags "${depth_args[@]}" origin "$refspec"
  fetched="$(git -C "$INSTALL_DIR" rev-parse 'FETCH_HEAD^{commit}')"
  if [[ "$UPDATE_CHANNEL" == tag ]]; then
    [[ "$fetched" == "$TARGET_SHA" ]] || { err "Published tag moved"; return 1; }
  else
    git -C "$INSTALL_DIR" merge-base --is-ancestor "$TARGET_SHA" "$fetched" || { err "Pinned commit left branch"; return 1; }
  fi
  head="$(git -C "$INSTALL_DIR" rev-parse --verify HEAD 2>/dev/null || true)"
  if [[ -n "$head" ]] && ! git -C "$INSTALL_DIR" merge-base --is-ancestor "$head" "$TARGET_SHA"; then
    err "Target is older than or diverges from installed HEAD; stopping."
    return 1
  fi
  if git -C "$INSTALL_DIR" cat-file -e "$TARGET_SHA:backend/.env" 2>/dev/null; then
    err "The target release tracks the private backend/.env; update stopped."
    return 1
  fi
  prepare_target_installer
  log "Deploying approved ${UPDATE_CHANNEL}: ${TARGET_REF} (${TARGET_SHA})"
  log "previous_head=${head:-empty} installer_object=$(git -C "$INSTALL_DIR" rev-parse "$TARGET_SHA:install.sh")"
  if [[ "$DEFER_CHECKOUT" == true && -n "$head" && -s "$INSTALL_DIR/backend/.env" ]] &&
     grep -q '^VAPID_PUBLIC_KEY=' "$INSTALL_DIR/backend/.env"; then
    PREVIOUS_HEAD="$head"
    log "Keeping existing checkout through the isolated build"
  else
    DEPLOY_PHASE=checkout
    git -C "$INSTALL_DIR" checkout --detach --force "$TARGET_SHA"
  fi

}

setup_backend() {
  log "Creating virtual environment and installing backend dependencies..."
  cd "$INSTALL_DIR/backend"
  if [[ ! -d .venv ]]; then
    python3 -m venv .venv
  fi
  # shellcheck disable=SC1091
  source .venv/bin/activate
  local probe=1
  if [[ -n "$PREVIOUS_HEAD" ]]; then
    probe=0
    install_state python || probe=$?
    if [[ "$FULL_RUN" == false ]] && (( probe == 0 )) && python_dependencies_ok; then
      R_PYTHON=reused
      log "dependencies=python action=reuse"
      deactivate
      return 0
    fi
  fi
  R_PYTHON=attempted
  if (( probe == 3 )); then
    log "Python environment changed; restore pinned packages and recheck"
    python -m pip install --force-reinstall -r requirements.txt
  else
    if [[ "$FULL_RUN" == true || -z "$PREVIOUS_HEAD" ]]; then
      python -m pip install --upgrade pip
    fi
    python -m pip install -r requirements.txt
  fi
  python_dependencies_ok || { err "Python dependency verification failed"; return 1; }
  deactivate
  R_PYTHON=pip
  if (( probe == 3 )); then R_PYTHON=reinstalled; fi
  log "Backend dependencies installed"
}

generate_env() {
  # نسخه واقعی از تگ Git — نه دستی تایپ‌شده، همیشه دقیقاً همان چیزی که این
  # اجرا واقعاً از GitHub Checkout کرده. اگر هیچ تگی نبود (چک‌اوت خیلی
  # قدیمی یا یک Commit ساده)، به هش کوتاه Commit برمی‌گردد.
  local app_version
  app_version="$TARGET_REF"
  if [[ "$UPDATE_CHANNEL" == branch ]]; then
    app_version="$(git -C "$INSTALL_DIR" describe --tags --abbrev=0 --match 'v[0-9]*' --match '[0-9]*' "$TARGET_SHA" 2>/dev/null || true)"
    app_version="${app_version:-untagged}"
  fi

  if [[ -f "$INSTALL_DIR/backend/.env" ]]; then
    log "Existing .env found — keeping current settings (secrets, DB password, VAPID keys unchanged)."
    PENDING_APP_VERSION="$app_version"
    # Repair legacy concatenation before config validation reads this file.
    sed -E -i 's/^(MCP_VERSION_ENABLED=(true|false))APP_VERSION=[^[:space:]]+$/\1/I; /^UPDATE_BRANCH=/d' "$INSTALL_DIR/backend/.env"
    if [[ -s "$INSTALL_DIR/backend/.env" && -n "$(tail -c 1 "$INSTALL_DIR/backend/.env")" ]]; then
      printf '\n' >> "$INSTALL_DIR/backend/.env"
    fi
    printf 'UPDATE_BRANCH=%s\n' "$REPO_BRANCH" >> "$INSTALL_DIR/backend/.env"
    # کانال آپدیت هم چسبنده است — مقدار مؤثر همین اجرا ذخیره می‌شود تا
    # آپدیت‌های بعدی از پنل همان را ادامه دهند.
    if grep -q "^UPDATE_CHANNEL=" "$INSTALL_DIR/backend/.env"; then
      sed -i "s/^UPDATE_CHANNEL=.*/UPDATE_CHANNEL=${UPDATE_CHANNEL}/" "$INSTALL_DIR/backend/.env"
    else
      echo "UPDATE_CHANNEL=${UPDATE_CHANNEL}" >> "$INSTALL_DIR/backend/.env"
    fi
    # حیاتی: --reverse-proxy-ip باید «چسبنده» باشد. اگر این اجرا صریحاً این
    # پرچم را نگرفته باشد (مثلاً یک آپدیت خودکار از پنل، یا صرفاً یادتان
    # رفته دوباره بدهیدش)، باید مقدار قبلی را از همین .env بخوانیم و به
    # configure_firewall() بدهیم — وگرنه بدون این، فایروال به‌طور خاموش به
    # حالت «باز برای همه اینترنت» برمی‌گردد و محدودیتی که از یک تست نفوذ
    # زنده اضافه شده بود، دوباره باز می‌شود.
    if [[ -n "$REVERSE_PROXY_IP" ]]; then
      if grep -q "^REVERSE_PROXY_IP=" "$INSTALL_DIR/backend/.env"; then
        sed -i "s/^REVERSE_PROXY_IP=.*/REVERSE_PROXY_IP=${REVERSE_PROXY_IP}/" "$INSTALL_DIR/backend/.env"
      else
        echo "REVERSE_PROXY_IP=${REVERSE_PROXY_IP}" >> "$INSTALL_DIR/backend/.env"
      fi
    elif grep -q "^REVERSE_PROXY_IP=" "$INSTALL_DIR/backend/.env"; then
      REVERSE_PROXY_IP="$(grep '^REVERSE_PROXY_IP=' "$INSTALL_DIR/backend/.env" | cut -d= -f2-)"
      if [[ -n "$REVERSE_PROXY_IP" ]]; then
        log "Using previously-configured reverse proxy IP for firewall: ${REVERSE_PROXY_IP}"
      fi
    fi
    if grep -q "^VAPID_PUBLIC_KEY=" "$INSTALL_DIR/backend/.env"; then
      VAPID_PUBLIC_KEY="$(grep '^VAPID_PUBLIC_KEY=' "$INSTALL_DIR/backend/.env" | cut -d= -f2-)"
    else
      # نصب قدیمی‌تر که هنوز VAPID نداشت — فقط همین کلیدهای جدید را اضافه می‌کنیم
      log "Adding missing VAPID keys for Web Push to the existing .env..."
      local vapid_keys
      vapid_keys="$(cd "$INSTALL_DIR" && "$INSTALL_DIR/backend/.venv/bin/python" -m scripts.generate_vapid_keys)"
      VAPID_PUBLIC_KEY="$(echo "$vapid_keys" | sed -n '1p')"
      VAPID_PRIVATE_KEY="$(echo "$vapid_keys" | sed -n '2p')"
      {
        echo "VAPID_PUBLIC_KEY=${VAPID_PUBLIC_KEY}"
        echo "VAPID_PRIVATE_KEY=${VAPID_PRIVATE_KEY}"
        echo "VAPID_CLAIMS_EMAIL=admin@${DOMAIN:-example.com}"
      } >> "$INSTALL_DIR/backend/.env"
    fi
    if [[ "$DIRECT_SSL" == true ]]; then
      sed -i '/^FRONTEND_URL=/d' "$INSTALL_DIR/backend/.env"
      printf 'FRONTEND_URL=https://%s\n' "$DOMAIN" >> "$INSTALL_DIR/backend/.env"
    fi
    return
  fi

  log "Generating .env file with unique security keys (fresh install)..."
  local secret_key fernet_key
  secret_key="$(openssl rand -hex 32)"
  fernet_key="$("$INSTALL_DIR/backend/.venv/bin/python" -c \
    "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")"

  local vapid_keys
  vapid_keys="$(cd "$INSTALL_DIR" && "$INSTALL_DIR/backend/.venv/bin/python" -m scripts.generate_vapid_keys)"
  VAPID_PUBLIC_KEY="$(echo "$vapid_keys" | sed -n '1p')"
  VAPID_PRIVATE_KEY="$(echo "$vapid_keys" | sed -n '2p')"

  # چون فرانت‌اند همیشه با مسیرهای نسبی (/api/v1/...) به بک‌اند وصل می‌شود و
  # هر دو از همین Nginx سرو می‌شوند، همیشه Same-Origin است؛ CORS محدودکننده
  # واقعی ایجاد نمی‌کند. برای جلوگیری از قطعی غیرمنتظره، همه Origin مجازند.
  local cors_origin="*"

  cat > "$INSTALL_DIR/backend/.env" <<EOF
APP_NAME=FAIPCO Portal
APP_VERSION=${app_version}
APP_COMMIT=${TARGET_SHA}
UPDATE_BRANCH=${REPO_BRANCH}
UPDATE_CHANNEL=${UPDATE_CHANNEL}
REVERSE_PROXY_IP=${REVERSE_PROXY_IP}
APP_ENV=production
DEBUG=false
DATABASE_URL=postgresql+asyncpg://${DB_USER}:${DB_PASSWORD}@localhost:5432/${DB_NAME}
SECRET_KEY=${secret_key}
ACCESS_TOKEN_EXPIRE_MINUTES=60
REFRESH_TOKEN_EXPIRE_DAYS=30
DB_CREDENTIALS_ENCRYPTION_KEY=${fernet_key}
CORS_ORIGINS=["${cors_origin}"]
FRONTEND_URL=https://${DOMAIN:-localhost}
SYNC_ENABLED=true
SYNC_INTERVAL_MINUTES=30
VAPID_PUBLIC_KEY=${VAPID_PUBLIC_KEY}
VAPID_PRIVATE_KEY=${VAPID_PRIVATE_KEY}
VAPID_CLAIMS_EMAIL=admin@${DOMAIN:-example.com}
EOF
  chmod 600 "$INSTALL_DIR/backend/.env"
  log ".env file created"
}

commit_release_metadata() {
  [[ "$IS_UPDATE" == true ]] || return 0
  # Replace both fields in a single rename on the same filesystem.
  local env_file="$INSTALL_DIR/backend/.env" tmp
  tmp="$(mktemp "$INSTALL_DIR/backend/.env.release.XXXXXXXX")"
  if ! (
    sed -E '/^APP_VERSION=/d; /^APP_COMMIT=/d' "$env_file" > "$tmp" &&
    printf '\nAPP_VERSION=%s\nAPP_COMMIT=%s\n' "$PENDING_APP_VERSION" "$TARGET_SHA" >> "$tmp" &&
    chown --reference="$env_file" "$tmp" && chmod --reference="$env_file" "$tmp" &&
    mv -fT "$tmp" "$env_file"
  ); then
    rm -f -- "$tmp"
    return 1
  fi
}

preflight_checks() {
  # Stage-0 safety net for restructuring work: verifies that the set of API
  # routes matches the committed snapshot BEFORE touching the running service.
  # Warning-only — an update must never be blocked by a check script itself.
  if [ -f "$INSTALL_DIR/backend/tests/api_snapshot.py" ]; then
    if (cd "$INSTALL_DIR/backend" && python3 tests/api_snapshot.py); then
      log "API route snapshot check passed"
    else
      warn "API route snapshot check reported differences (see above). Continuing — review before relying on this build."
    fi
  fi
}

run_migrations() {
  log "Checking schema and applying migrations..."
  cd "$INSTALL_DIR/backend"
  # shellcheck disable=SC1091
  source .venv/bin/activate
  timing part schema_before
  local before after
  before="$(python ../scripts/verify_release.py before)" || {
    local rc=$?
    printf '%s\n' "$before"
    return "$rc"
  }
  printf '%s\n' "$before"
  DEPLOY_PHASE=migration
  timing part alembic
  R_DB=attempted
  alembic upgrade head
  timing part schema_after
  after="$(python ../scripts/verify_release.py after)" || {
    local rc=$?
    printf '%s\n' "$after"
    return "$rc"
  }
  printf '%s\n' "$after"
  R_DB=verified
  if [[ "$before" == *schema_before=* && "$after" == *schema_after=* ]]; then
    if [[ "${before##*schema_before=}" == "${after##*schema_after=}" ]]; then
      R_DB=unchanged
    else
      R_DB=upgraded
    fi
  fi
  timing part apk
  python ../scripts/verify_release.py apk || { timing part "" warning; warn "APK evidence unavailable; verify the Android release separately."; }
  deactivate
}

own_frontend_shell() {
  # Only the shell and runtime-generated branding need the service owner.
  # Never recursively chown immutable assets shared with earlier releases.
  local dir="$1" entry
  chown www-data:www-data "$dir"
  for entry in "$dir"/* "$dir"/.[!.]* "$dir"/..?*; do
    [[ -e "$entry" && "$entry" != "$dir/assets" ]] || continue
    chown -Rh www-data:www-data "$entry"
  done
}

# Run the helper from the approved object, even before checkout on the first update.
installer_safety() {
  local interpreter=python3
  if [[ "$1" == credentials ]]; then
    interpreter="$INSTALL_DIR/backend/.venv/bin/python"
    [[ -x "$interpreter" ]] || { err "Existing backend environment unavailable"; return 1; }
  fi
  local operation="$1"
  shift
  git -C "$INSTALL_DIR" cat-file blob "$TARGET_SHA:scripts/installer_safety.py" |
    "$interpreter" -I -B - "$operation" "$INSTALL_DIR" "$@"
}

guard_credentials() {
  if [[ -e "$INSTALL_DIR/backend/.env" || -L "$INSTALL_DIR/backend/.env" ]]; then
    [[ -s "$INSTALL_DIR/backend/.env" ]] && installer_safety credentials ||
      { err "Cannot verify stored credentials. Check original .env and database; no automatic recovery."; return 1; }
  elif [[ -e "$INSTALL_DIR/frontend/dist/version.json" || -n "$PREVIOUS_HEAD" || -n "$PIN_SHA" ]]; then
    err "Existing deployment has no backend/.env; refusing to generate replacement keys."
    return 1
  fi
}

mark_build() {
  installer_safety mark "$1" "$$" || warn "Cannot mark temporary build; automatic cleanup will skip it."
}

build_frontend() {
  timing part stage_source
  log "Installing frontend dependencies..."
  DEPLOY_PHASE=frontend_build
  mkdir -p "$INSTALL_DIR/frontend/releases"
  installer_safety prepare
  timing part temporary_cleanup
  installer_safety prune || { timing part "" warning; warn "Temporary cleanup skipped; unable to verify ownership or lock."; }
  timing part prepare_source
  local source="$INSTALL_DIR"
  if [[ -n "$PREVIOUS_HEAD" ]]; then
    BUILD_SOURCE="$(mktemp -d "$INSTALL_DIR/frontend/releases/.faipco-build/.source.XXXXXXXX")"
    mark_build "$BUILD_SOURCE"
    git -C "$INSTALL_DIR" archive "$TARGET_SHA" frontend scripts/activate_frontend_release.py |
      tar -x -C "$BUILD_SOURCE"
    source="$BUILD_SOURCE"
  fi
  cd "$source/frontend"
  cat > .env <<EOF
VITE_API_BASE_URL=/api/v1
VITE_VAPID_PUBLIC_KEY=${VAPID_PUBLIC_KEY}
EOF
  timing part npm_ci
  if [[ "$FULL_RUN" == false && -n "$BUILD_SOURCE" ]] &&
     install_state restore-node && npm ls --depth=0 --include=dev >/dev/null 2>&1; then
    R_NODE=cached
    log "dependencies=node action=reuse_verified_cache"
  else
    R_NODE=attempted
    log "dependencies=node action=clean_install"
    npm ci --include=dev --no-fund --no-audit
    R_NODE=clean
    install_state save-node || log "Node snapshot unavailable; next build will use npm ci"
  fi

  # A partial npm/Vite build must NEVER overwrite Nginx's live dist/.
  # Build to a private staging directory; activation is performed only after
  # migrations, services, Nginx and security configuration all succeed.
  FRONTEND_STAGED_DIST="$(mktemp -d "$INSTALL_DIR/frontend/releases/.faipco-build/.staging.XXXXXXXX")"
  mark_build "$FRONTEND_STAGED_DIST"
  log "Building frontend to staging (live app stays untouched)..."
  R_BUILD=attempted
  timing part vite_pwa
  if ! npm run build -- --outDir "$FRONTEND_STAGED_DIST" --no-emptyOutDir; then
    rm -rf -- "$FRONTEND_STAGED_DIST"
    FRONTEND_STAGED_DIST=""
    err "Frontend staging build failed; previous release is still live."
    return 1
  fi
  timing part validate_assets
  STAGED_BUILD="$(cd "$source/scripts" && python3 -c 'from pathlib import Path; import sys
from activate_frontend_release import validate, check_assets
stage = Path(sys.argv[1])
build = validate(stage)
check_assets(stage, Path(sys.argv[2]))
print(build)' "$FRONTEND_STAGED_DIST" "$INSTALL_DIR/frontend/dist")"
  R_BUILD=validated
  log "validated_build=$STAGED_BUILD"
  cd "$INSTALL_DIR"
  if [[ -n "$BUILD_SOURCE" ]]; then
    rm -rf -- "$BUILD_SOURCE"
    BUILD_SOURCE=""
  fi
  # Do NOT switch here: keep the current site intact through the remaining steps.
}

verify_checkout() {
  local head
  head="$(git -C "$INSTALL_DIR" rev-parse --verify HEAD)"
  log "checkout_head=$head"
  [[ "$head" == "$TARGET_SHA" ]] || { err "Unexpected checkout"; return 1; }
}

# Verify actual JSON; redirects, an HTML fallback and a non-ok body are not ready.
health_json() {
  curl -fsS --noproxy '*' --connect-timeout 2 --max-time 4 "$@" |
    python3 -c 'import json,sys
try:
    body=json.load(sys.stdin)
    sys.exit(not (isinstance(body,dict) and body.get("status")=="ok"))
except (ValueError,TypeError):
    sys.exit(1)'
}

check_services() {
  local service
  for service in faipco-backend nginx; do
    systemctl is-active --quiet "$service" || { err "Inactive service: $service"; return 1; }
  done
}

proxy_check() {
  local origin=http://127.0.0.1
  local options=()
  if [[ "$DIRECT_SSL" == true ]]; then
    origin="https://$DOMAIN"
    options=(--resolve "$DOMAIN:443:127.0.0.1")
  fi
  health_json "${options[@]}" "$origin/api/health" || { err "Nginx API health check failed"; return 1; }
  if [[ "$1" == after ]]; then
    curl -fsS --noproxy '*' --max-time 8 "${options[@]}" "$origin/sw.js" |
      cmp -s - "$INSTALL_DIR/frontend/dist/sw.js" ||
      { err "Served service worker differs from active release"; return 1; }
  fi
}

verify_active_release() {
  verify_checkout || return 1
  curl -fsS --noproxy '*' --max-time 8 "http://127.0.0.1:${BACKEND_PORT}/api/v1/system/version" |
    python3 -c 'import json,sys
d=json.load(sys.stdin)
if d.get("running_commit") != sys.argv[1] or d.get("commit") != sys.argv[1]:
    sys.exit("Active deployment differs from target")
print("[FAIPCO-DEPLOY] running_commit=" + sys.argv[1] + " active_commit=" + sys.argv[1])' "$TARGET_SHA" || return 1
  local url=http://127.0.0.1/version.json
  local options=()
  if [[ "$DIRECT_SSL" == true ]]; then
    url="https://$DOMAIN/version.json"
    options=(--resolve "$DOMAIN:443:127.0.0.1")
  fi
  curl -fsS --noproxy '*' --max-time 8 "${options[@]}" "$url" |
    python3 -c 'import json,sys
if json.load(sys.stdin).get("build") != sys.argv[1]:
    sys.exit("Nginx build differs from validated frontend")
print("[FAIPCO-DEPLOY] served_build=" + sys.argv[1])' "$STAGED_BUILD"
}

publish_frontend_release() {
  # A build must never be published if the restarted FastAPI application is
  # still unavailable. Validate health before touching the live dist symlink.
  timing part health
  local healthy="false"
  local attempt
  for attempt in {1..20}; do
    if health_json "http://127.0.0.1:${BACKEND_PORT}/api/health" 2>/dev/null; then
      healthy="true"
      break
    fi
    sleep 1
  done
  if [[ -n "${RESTART_RETURN:-}" ]]; then
    timing_read
    local ready_status=ok
    [[ "$healthy" == true ]] || ready_status=failed
    timing_emit "step=activation part=health detail=restart_to_api_ready" "$RESTART_RETURN" "$ready_status"
  fi
  if [[ "$healthy" != "true" ]]; then
    err "Backend did not become healthy; previous frontend release stays active."
    return 1
  fi
  if [[ -z "$FRONTEND_STAGED_DIST" || ! -d "$FRONTEND_STAGED_DIST" ]]; then
    err "Frontend staging directory is missing; refusing to publish."
    return 1
  fi
  timing part services_before
  check_services
  proxy_check before
  curl -fsS --noproxy '*' --max-time 8 "http://127.0.0.1:${BACKEND_PORT}/api/v1/system/version" |
    python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("running_commit") != sys.argv[1])' "$TARGET_SHA" ||
    { err "Running backend commit does not match approved target"; return 1; }
  python3 -c 'import json,sys; json.dump(dict(version=sys.argv[1],commit=sys.argv[2]),sys.stdout)'     "$(sed -n 's/^APP_VERSION=//p' "$INSTALL_DIR/backend/.env")" "$TARGET_SHA" > "$FRONTEND_STAGED_DIST/deployment.json"
  chmod 644 "$FRONTEND_STAGED_DIST/deployment.json"
  verify_checkout
  timing part activate_assets
  # The existing atomic activation contract requires a direct child of releases.
  local ready="$INSTALL_DIR/frontend/releases/${FRONTEND_STAGED_DIST##*/}"
  mv -Tn -- "$FRONTEND_STAGED_DIST" "$ready"
  [[ ! -e "$FRONTEND_STAGED_DIST" && -d "$ready" && ! -L "$ready" ]] || return 1
  FRONTEND_STAGED_DIST="$ready"
  own_frontend_shell "$FRONTEND_STAGED_DIST"
  R_SWITCH=attempted
  log "Validating frontend and activating complete release..."
  "$INSTALL_DIR/backend/.venv/bin/python" \
    "$INSTALL_DIR/scripts/activate_frontend_release.py" "$INSTALL_DIR" "$FRONTEND_STAGED_DIST"
  R_SWITCH=activated
  FRONTEND_STAGED_DIST=""
  # The backend edits index.html and assetlinks.json later from its www-data
  # account. The activation script may have copied files as root.
  own_frontend_shell "$(readlink -f "$INSTALL_DIR/frontend/dist")"

  timing part branding
  # Brand settings + Android TWA fingerprints are written into the new live
  # release after switching; backend startup earlier saw the previous release.
  (cd "$INSTALL_DIR/backend" && .venv/bin/python - <<'PYPOST'
import asyncio
from app.main import sync_index_html_branding
asyncio.run(sync_index_html_branding())
PYPOST
  ) || { RECORD_OK=false; timing part "" warning; warn "Could not reapply live branding / Android assetlinks after release"; }

  timing part verify_release
  DEPLOY_PHASE=verification
  verify_active_release
  timing part services_after
  check_services
  proxy_check after
  installer_safety credentials
  log "Services, API, database credentials and served worker verified"
  timing part release_event
  # PostgreSQL NOTIFY broadcasts between all uvicorn workers, including 2+
  # processes. On reconnect, a client can also read the published version.
  (cd "$INSTALL_DIR" && "$INSTALL_DIR/backend/.venv/bin/python" \
    scripts/publish_release_event.py) || { RECORD_OK=false; timing part "" warning; warn "Release is live but the realtime broadcast failed; resume/reconnect remains available"; }
}

configure_systemd() {
  timing detail unit_file
  log "Creating systemd service for the backend..."
  cat > /etc/systemd/system/faipco-backend.service <<EOF
[Unit]
Description=FAIPCO Portal Backend (FastAPI)
After=network.target postgresql.service

[Service]
Type=simple
User=www-data
Group=www-data
WorkingDirectory=${INSTALL_DIR}/backend
Environment="PATH=${INSTALL_DIR}/backend/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ExecStart=${INSTALL_DIR}/backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port ${BACKEND_PORT} --workers 2
Restart=always
RestartSec=5
# /var/lib/faipco (بکاپ، فایل‌های اتوماسیون، سقف آپلود) را systemd پیش از هر اجرا با مالک www-data می‌سازد
StateDirectory=faipco
StateDirectoryMode=0700

[Install]
WantedBy=multi-user.target
EOF

  # Published releases have their own permissions; leave their shared files intact.
  timing detail ownership
  find "$INSTALL_DIR" -path "$INSTALL_DIR/frontend/releases" -prune -o \
    -exec chown -h www-data:www-data {} +
  timing detail storage
  verify_private_storage

  # اجازه محدود و دقیق (فقط همین دو دستور ثابت، بدون رمز) به www-data
  # می‌دهیم — نه برای stop/start مستقیم، بلکه برای اجرای یک اسکریپت خاص
  # داخل یک Scope کاملاً جدا و مستقل از systemd (systemd-run). این حیاتی
  # است: اگر آن اسکریپت مستقیم زیرمجموعه‌ی خودِ faipco-backend.service اجرا
  # می‌شد (حتی با setsid)، وقتی خودش دستور «متوقف‌کردن faipco-backend» را
  # صادر می‌کرد (یا install.sh در پایان کارش سرویس را Restart می‌کرد)،
  # systemd کل Cgroup آن سرویس — از جمله خودِ همین اسکریپت را هم می‌کشت
  # (چون setsid فقط از Session/Process Group جدا می‌کند، نه از Cgroup) —
  # دقیقاً همان چیزی که باعث شد اولین تلاش Restore درست بعد از خط «در حال
  # توقف سرویس» بی‌صدا متوقف شود. با systemd-run، اسکریپت در یک Scope
  # کاملاً جدا (و به‌عنوان root) اجرا می‌شود که از این Cgroup Kill در امان
  # است. قانون دومِ faipco-update دقیقاً همین نیاز را برای «آپدیت از پنل»
  # (پنل → اجرای install.sh واقعی، معادل sudo bash install.sh دستی) برطرف
  # می‌کند — این قابلیت آگاهانه همان قدرت کامل SSH+sudo را از راه دور
  # می‌دهد، فقط پشت همان مجوز Admin کامل که برای Backup/Restore هم لازم است.
  #
  # نکته --setenv=HOME=/root در قانون دوم: برخلاف یک نشست تعاملی sudo
  # (که PAM خودش HOME=/root را تنظیم می‌کند)، Scope موقت systemd-run این
  # متغیر محیطی را به‌طور پیش‌فرض ندارد — و چون install.sh از
  # «git config --global --add safe.directory» استفاده می‌کند (که باید
  # ~/.gitconfig را پیدا کند)، بدون HOME با خطای "$HOME not set"
  # متوقف می‌شود.
  timing detail sudoers
  cat > /etc/sudoers.d/faipco-backend-restart <<EOF
www-data ALL=(root) NOPASSWD: /usr/bin/systemd-run --unit=faipco-restore --collect /bin/sh /tmp/faipco-restore-run.sh
www-data ALL=(root) NOPASSWD: /usr/bin/systemd-run --unit=faipco-update --collect --setenv=HOME=/root /bin/bash ${INSTALL_DIR}/install.sh --panel-target *
www-data ALL=(root) NOPASSWD: /usr/bin/systemd-run --unit=faipco-check --collect --setenv=HOME=/root /bin/bash ${INSTALL_DIR}/scripts/check.sh --log
www-data ALL=(root) NOPASSWD: /usr/bin/systemd-run --unit=faipco-clamav --collect /bin/bash ${INSTALL_DIR}/scripts/clamav.sh install
www-data ALL=(root) NOPASSWD: /usr/bin/systemd-run --unit=faipco-clamav --collect /bin/bash ${INSTALL_DIR}/scripts/clamav.sh update-db
www-data ALL=(root) NOPASSWD: /usr/bin/systemd-run --unit=faipco-clamav --collect /bin/bash ${INSTALL_DIR}/scripts/clamav.sh start
www-data ALL=(root) NOPASSWD: /usr/bin/systemd-run --unit=faipco-clamav --collect /bin/bash ${INSTALL_DIR}/scripts/clamav.sh stop
www-data ALL=(root) NOPASSWD: /usr/bin/systemd-run --unit=faipco-upload-limit --collect /bin/bash ${INSTALL_DIR}/scripts/nginx-upload-limit.sh apply
EOF
  chmod 440 /etc/sudoers.d/faipco-backend-restart
  visudo -c -f /etc/sudoers.d/faipco-backend-restart >/dev/null || {
    timing detail "" warning
    report_warning sudoers
    err "sudoers rule for faipco-backend-restart failed validation — removing it (in-panel restore/update won't work; you'll need to restore/update manually via SSH)."
    rm -f /etc/sudoers.d/faipco-backend-restart
  }

  timing detail daemon_reload
  systemctl daemon-reload
  timing detail enable
  systemctl enable faipco-backend >/dev/null
  # Scope the drain to the outgoing systemd invocation only. A failed
  # marker never prevents a normal restart. Never interrupt a delivery.
  local invocation marker="" result=0
  invocation="$(systemctl show faipco-backend -p InvocationID --value 2>/dev/null || :)"
  if [[ "$invocation" =~ ^[0-9a-f]{32}$ && "$invocation" != 00000000000000000000000000000000 ]]; then
    if mkdir -m 755 "/run/faipco-drain-$invocation" 2>/dev/null; then
      marker="/run/faipco-drain-$invocation"
      log "Outgoing service notified of installer restart"
    else
      log "Drain signal unavailable; preserving normal graceful restart"
    fi
  fi
  timing detail restart
  R_RESTART=attempted
  systemctl restart faipco-backend || result=$?
  timing_read
  RESTART_RETURN="$TIMING_NOW"
  if [[ -n "$marker" ]]; then rmdir "$marker" || :; fi
  if (( result )); then return "$result"; fi
  R_RESTART=done
  timing detail ""
  service_intervals
}

service_intervals() {
  # Keep a single systemd restart transaction. Times use the manager's
  # monotonic clock, never mix these microseconds with /proc/uptime.
  local key value a=0 b=0 c=0 d=0
  while IFS='=' read -r key value; do
    [[ "$value" =~ ^[0-9]{1,17}$ ]] || continue
    case "$key" in
      ActiveExitTimestampMonotonic) a=$value ;;
      InactiveEnterTimestampMonotonic) b=$value ;;
      InactiveExitTimestampMonotonic) c=$value ;;
      ActiveEnterTimestampMonotonic) d=$value ;;
    esac
  done < <(systemctl show faipco-backend -p ActiveExitTimestampMonotonic -p InactiveEnterTimestampMonotonic -p InactiveExitTimestampMonotonic -p ActiveEnterTimestampMonotonic 2>/dev/null || :)
  if (( a > 0 && b >= a && c >= b && d >= c )); then
    printf '[FAIPCO-TIME] step=7_services part=systemd detail=stop status=ok seconds=%d.%06d\n' "$(((b-a)/1000000))" "$(((b-a)%1000000))"
  else
    log "Stop duration unavailable (first start or missing systemd timestamps)"
  fi
  if (( c > 0 && d >= c )); then
    printf '[FAIPCO-TIME] step=7_services part=systemd detail=start status=ok seconds=%d.%06d\n' "$(((d-c)/1000000))" "$(((d-c)%1000000))"
  else
    log "Start duration unavailable (missing systemd timestamps)"
  fi
}

resolve_ssl_mode() {
  if [[ -f "$SSL_STATE" ]]; then
    DIRECT_SSL=true
    if [[ -z "$DOMAIN" ]]; then DOMAIN="$(cat "$SSL_STATE")"; fi
  fi
  [[ "$DIRECT_SSL" == true ]] || return 0
  DOMAIN="${DOMAIN,,}"
  local label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
  if [[ ${#DOMAIN} -gt 253 || ! "$DOMAIN" =~ ^($label\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$ ]]; then
    err "--ssl requires --domain with a public DNS name (example: portal.example.com)."
    return 1
  fi
  if [[ -n "$REVERSE_PROXY_IP" ]] || { [[ -f "$INSTALL_DIR/backend/.env" ]] &&
      grep -Eq '^REVERSE_PROXY_IP=.+$' "$INSTALL_DIR/backend/.env"; }; then
    err "Direct SSL conflicts with REVERSE_PROXY_IP. For a migration, review the existing proxy and firewall configuration first."
    return 1
  fi
}

ssl_http_server() {
  local fallback="$1"
  cat <<EOF
server {
    listen 80;
    $(if [[ -e /proc/net/if_inet6 ]]; then echo 'listen [::]:80;'; fi)
    server_name $DOMAIN;
    location ^~ /.well-known/acme-challenge/ {
        root $ACME_ROOT;
        try_files \$uri =404;
    }
    location / { $fallback }
}
EOF
}

request_ssl_certificate() (
  set -e
  # Keep the live portal in place while a new domain proves ownership.
  local challenge=/etc/nginx/conf.d/faipco-acme-bootstrap.conf
  if [[ ! -s "$cert_dir/fullchain.pem" || ! -s "$cert_dir/privkey.pem" ]]; then
    trap 'rm -f -- "$challenge"; if nginx -t; then systemctl reload nginx; fi' EXIT
    ssl_http_server 'return 503;' > "$challenge"
    nginx -t
    systemctl reload nginx
  fi
  /usr/bin/certbot certonly --webroot -w "$ACME_ROOT" -d "$DOMAIN" \
    --cert-name "faipco-$DOMAIN" --agree-tos --non-interactive \
    --register-unsafely-without-email --keep-until-expiring || return 1
  [[ -s "$cert_dir/fullchain.pem" && -s "$cert_dir/privkey.pem" ]]
)

verify_current_tls() {
  # Only an already configured, unchanged direct HTTPS site qualifies.
  [[ -s "$INSTALL_DIR/backend/.env" && -s "$SSL_STATE" &&
     "$(cat "$SSL_STATE")" == "$DOMAIN" &&
     -s "$cert_dir/fullchain.pem" && -s "$cert_dir/privkey.pem" ]] || return 1
  python3 - "$DOMAIN" "$cert_dir" <<'PYTLS'
import socket
import ssl
import sys
from pathlib import Path

domain, folder = sys.argv[1], Path(sys.argv[2])
chain = folder / "fullchain.pem"
try:
    # Nginx must also be able to reload with the current on-disk key.
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(chain, folder / "privkey.pem", password=lambda: b"")
    pem = chain.read_text(encoding="ascii").split("-----END CERTIFICATE-----", 1)[0]
    leaf = ssl.PEM_cert_to_DER_cert(pem + "-----END CERTIFICATE-----")
    client = ssl.create_default_context()
    with socket.create_connection(("127.0.0.1", 443), timeout=5) as raw:
        with client.wrap_socket(raw, server_hostname=domain) as conn:
            if leaf != conn.getpeercert(binary_form=True):
                sys.exit("TLS certificate on disk differs from the active certificate")
            print("[FAIPCO-DEPLOY] tls_current_verified expires=" + conn.getpeercert()["notAfter"])
except (OSError, ValueError, KeyError) as exc:
    sys.exit("TLS verification failed: " + type(exc).__name__)
PYTLS
}

ensure_ssl_certificate() {
  if [[ -s "$cert_dir/fullchain.pem" && -s "$cert_dir/privkey.pem" &&
        -s "$INSTALL_DIR/backend/.env" && -s "$SSL_STATE" && "$(cat "$SSL_STATE")" == "$DOMAIN" ]]; then
    if ! request_ssl_certificate; then
      verify_current_tls || { err "Renewal failed; current HTTPS could not be verified"; return 1; }
      warn "[FAIPCO-TLS] RENEWAL_FAILED: continuing with verified existing certificate. Check certbot.timer and renew before expiry."
    fi
  else
    request_ssl_certificate
  fi
}

prepare_direct_ssl() {
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq certbot
  install -d -m 755 "$ACME_ROOT/.well-known/acme-challenge"
  ufw allow 80/tcp
  ufw allow 443/tcp
  local cert_dir="/etc/letsencrypt/live/faipco-$DOMAIN"
  ensure_ssl_certificate
  install -d -m 755 /etc/letsencrypt/renewal-hooks/deploy
  cat > /etc/letsencrypt/renewal-hooks/deploy/faipco-reload-nginx <<'HOOK'
#!/bin/sh
set -eu
case "$RENEWED_LINEAGE" in
    /etc/letsencrypt/live/faipco-*) /usr/sbin/nginx -t && /usr/bin/systemctl reload nginx ;;
esac
HOOK
  chmod 755 /etc/letsencrypt/renewal-hooks/deploy/faipco-reload-nginx
  systemctl enable --now certbot.timer
}

configure_nginx() {
  log "Configuring Nginx..."
  # حالت پیش‌فرض پشت پراکسی و حالت HTTPS مستقیم، مسیرهای مشترک برنامه را دارند.
  # قوانین Cache-Control اینجا حیاتی‌اند برای این‌که بعد از هر Update، کاربرانی
  # که پنل را باز نگه داشته‌اند، نسخه جدید را (بدون خروج از حساب) ببینند:
  #   - sw.js / manifest.json / index.html: هرگز Cache نشوند (no-cache یعنی
  #     همیشه با سرور Revalidate شوند) — چون همین‌ها هستند که باید فوراً
  #     نسخه جدید را معرفی کنند.
  #   - فایل‌های داخل assets/ (خروجی Vite با نام Hash‌دار مثل index-a1b2c3.js):
  #     برای همیشه Cache می‌شوند، چون هر Build جدید نام‌فایل جدیدی تولید
  #     می‌کند — نیازی به Revalidate نیست و کاربر همیشه خودکار فایل جدید
  #     را می‌گیرد (چون index.html تازه، به نام جدید اشاره می‌کند).
  # نگاشت استاندارد Nginx برای پشتیبانی WebSocket: فقط وقتی درخواست واقعاً
  # Upgrade باشد (مثل اتصال presence-ws)، هدر Connection را به "upgrade"
  # تنظیم می‌کند؛ برای بقیه درخواست‌های HTTP معمولی دست‌نخورده می‌ماند. این
  # باید در سطح http{} تعریف شود (نه داخل server{})، پس در conf.d جداگانه است.
  mkdir -p /etc/nginx/conf.d
  cat > /etc/nginx/conf.d/faipco-websocket-map.conf <<'EOF'
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

# لاگ دسترسی با «مدت پاسخ» (rt= ثانیه؛ urt= سهم بک‌اند) و کد پیگیری (rid=) — برای پیدا کردن درخواست‌های کند:
#   sudo grep -E 'rt=([3-9]|[1-9][0-9])\.' /var/log/nginx/access.log
log_format faipco_timed '$remote_addr - $remote_user [$time_local] "$request" $status $body_bytes_sent '
                        '"$http_referer" "$http_user_agent" rid=$upstream_http_x_request_id '
                        'urt=$upstream_response_time rt=$request_time';
EOF

  # این دو رشته را یک‌بار این‌جا تعریف می‌کنیم و پایین‌تر (هم سطح server هم
  # هر ۴ Location ای که خودشان add_header دارند — Nginx بین این دو Level
  # ارث‌بری نمی‌کند) استفاده می‌کنیم، تا مجبور نباشیم این رشته طولانی را
  # ۵ بار جدا بنویسیم.
  #
  # CSP: فقط منابعی که این پروژه واقعاً استفاده می‌کند مجازند — همه چیز
  # هم‌مبدأ است (فونت وزیرمتن هم دیگر با @fontsource در زمان Build بسته‌بندی
  # می‌شود، نه از یک CDN بیرونی)، پس نیازی به هیچ دامنه خارجی نیست. blob:
  # برای عکس پرسنلی (که با createObjectURL از یک Blob ساخته می‌شود، نه
  # data: یا یک URL معمولی)، 'unsafe-inline' برای style-src چون MUI
  # (کتابخانه رابط کاربری) با Emotion یک CSS-in-JS است و در زمان اجرا تگ
  # <style> تزریق می‌کند — بدون این، کل ظاهر برنامه می‌شکند. manifest-src و
  # worker-src صریحاً تعریف شده‌اند (نه فقط تکیه بر Fallback خودکارشان به
  # default-src/script-src) تا مطمئن باشیم ثبت Service Worker و بارگذاری
  # manifest.json (هر دو حیاتی برای نصب PWA روی اندروید) هرگز به‌خاطر یک
  # رفتار غیرمنتظره Fallback در نسخه‌های قدیمی‌تر مرورگر بلاک نشوند.
  csp_header="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' blob:; object-src 'self' blob:; frame-src 'self' blob:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self';"
  # Service Worker آیکون اعلان را به‌صورت data: می‌دهد (تا بدون شبکه هم لوگو، نه زنگوله‌ی پیش‌فرض، نمایش داده شود)؛
  # CSP خودِ sw.js باید data: را برای تصویر مجاز کند. فقط روی همین فایل (صفحه‌ها بدون تغییر).
  sw_csp_header="$(printf '%s' "$csp_header" | sed "s/img-src 'self' blob:;/img-src 'self' blob: data:;/")"

  # Permissions-Policy: این پروژه فقط از Geolocation استفاده می‌کند (حضور
  # GPS) — همه قابلیت‌های دیگر (دوربین، میکروفون، USB، پرداخت و...) که
  # اصلاً لازم ندارد، صریحاً بسته می‌شوند؛ حتی اگر یک روز یک اسکریپت مخرب
  # از یک راه دیگر وارد صفحه شود، نمی‌تواند این‌ها را درخواست کند.
  permissions_policy_header="geolocation=(self), camera=(), microphone=(), usb=(), payment=(), magnetometer=(), gyroscope=(), accelerometer=()"

  # سقف آپلود: مقدار ثبت‌شده در پنل (اگر هست) وگرنه ۲۵ مگابایت؛ فایل موجود دست نمی‌خورد
  if [[ ! -f /etc/nginx/faipco-upload-limit.conf ]]; then
    local upload_mb="25"
    if [[ -f /var/lib/faipco/upload-limit-mb ]] && grep -qE '^[0-9]+$' /var/lib/faipco/upload-limit-mb; then
      upload_mb="$(cat /var/lib/faipco/upload-limit-mb)"
    fi
    printf '# مدیریت‌شده از پنل پرتال (تنظیمات سامانه ← سقف آپلود سرور) — دستی تغییر ندهید\nclient_max_body_size %sm;\n' "$upload_mb" > /etc/nginx/faipco-upload-limit.conf
  fi

  local listen='listen 80 default_server;' server_name=_ forwarded_for='$proxy_add_x_forwarded_for'
  local site=/etc/nginx/sites-available/faipco-portal
  local candidate previous
  candidate="$(mktemp "${site}.new.XXXXXX")"
  previous="$(mktemp "${site}.previous.XXXXXX")"
  if [[ -f "$site" ]]; then cp -p "$site" "$previous"; fi
  if [[ "$DIRECT_SSL" == true ]]; then
    ssl_http_server "return 301 https://$DOMAIN\$request_uri;" > "$candidate"
    listen="listen 443 ssl;"
    if [[ -e /proc/net/if_inet6 ]]; then listen+=" listen [::]:443 ssl;"; fi
    listen+=" ssl_certificate /etc/letsencrypt/live/faipco-$DOMAIN/fullchain.pem;"
    listen+=" ssl_certificate_key /etc/letsencrypt/live/faipco-$DOMAIN/privkey.pem;"
    listen+=" ssl_protocols TLSv1.2 TLSv1.3;"
    server_name="$DOMAIN"
    forwarded_for='$remote_addr'
  fi
  cat >> "$candidate" <<EOF
server {
    $listen
    server_name $server_name;

    # نسخه دقیق Nginx را توی هدر Server مخفی می‌کند — کمک کوچکی به Attacker
    # که نداند دقیقاً کدام نسخه/آسیب‌پذیری‌های شناخته‌شده را امتحان کند.
    server_tokens off;

    # لاگ دسترسی با مدت پاسخ هر درخواست (قالب faipco_timed در conf.d/faipco-websocket-map.conf)
    access_log /var/log/nginx/access.log faipco_timed;

    # هدرهای امنیتی پایه — برای همه پاسخ‌ها (چه فایل‌های فرانت‌اند، چه API).
    # Strict-Transport-Security این‌جا (روی HTTP ساده) اثری روی همین لایه
    # ندارد، ولی چون این هدر از طریق پروکسی خارجی (که HTTPS واقعی را ترمینال
    # می‌کند) به مرورگر می‌رسد، همچنان مؤثر است — مگر پروکسی خارجی هدرها را
    # صریحاً حذف کند.
    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "DENY" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;
    add_header Content-Security-Policy "${csp_header}" always;
    add_header Permissions-Policy "${permissions_policy_header}" always;

    # سقف آپلود (پیش‌فرض Nginx فقط ۱ مگابایت است): از پنل «تنظیمات سامانه ← سقف آپلود سرور» تعیین و با
    # scripts/nginx-upload-limit.sh در این فایل نوشته می‌شود؛ آپدیت مقدار تعیین‌شده را حفظ می‌کند.
    include /etc/nginx/faipco-upload-limit.conf;

    # فشرده‌سازی: nginx.conf پیش‌فرض دبیان فقط text/html را فشرده می‌کند؛ باندل JS/CSS
    # و پاسخ‌های JSON گزارش‌ها (جدول‌های ماهانه، فهرست‌ها) بدون فشرده‌سازی چند برابر حجم دارند.
    gzip on;
    gzip_comp_level 5;
    gzip_min_length 1024;
    gzip_proxied any;
    gzip_vary on;
    gzip_types text/plain text/css application/javascript application/json application/manifest+json image/svg+xml;

    root ${INSTALL_DIR}/frontend/dist;
    index index.html;

    location = /.well-known/oauth-authorization-server {
        proxy_pass http://127.0.0.1:${BACKEND_PORT}/api/v1/mcp/oauth/authorization-metadata;
    }
    location = /.well-known/oauth-protected-resource/api/v1/mcp/diagnostics {
        proxy_pass http://127.0.0.1:${BACKEND_PORT}/api/v1/mcp/oauth/resource-metadata;
    }

    location /api/ {
        proxy_pass http://127.0.0.1:${BACKEND_PORT}/api/;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For ${forwarded_for};
        proxy_set_header X-Forwarded-Proto \$scheme;

        # پشتیبانی از WebSocket (مثلاً /api/v1/attendance/presence-ws) — بدون
        # این خطوط، Nginx فقط HTTP معمولی رد می‌کند و Handshake وب‌ساکت
        # شکست می‌خورد. این‌ها فقط وقتی درخواست واقعاً Upgrade باشد فعال
        # می‌شوند، پس درخواست‌های HTTP معمولی تحت تأثیر قرار نمی‌گیرند.
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
        proxy_read_timeout 600s;
    }

    # بازیابی بکاپ: فایل ZIP بکاپ (دیتابیس + فایل‌های آپلودی) از سقف آپلود عمومی بزرگ‌تر است — فقط همین مسیر بدون سقف
    # حجم و بدون buffer (مستقیم به بک‌اند که تکه‌تکه روی دیسک می‌نویسد)؛ مجوز backup.restore در بک‌اند چک می‌شود.
    location = /api/v1/backup/restore {
        client_max_body_size 0;
        proxy_request_buffering off;
        proxy_pass http://127.0.0.1:${BACKEND_PORT}/api/v1/backup/restore;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For ${forwarded_for};
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }

    location = /sw.js {
        default_type application/javascript;
        add_header Cache-Control "no-cache, must-revalidate";
        # نکته مهم Nginx: add_header داخل یک location، هدرهای سطح server را
        # به‌طور کامل نادیده می‌گیرد (نه فقط Override، بلکه کاملاً حذف) —
        # پس این ۴ هدر امنیتی باید در هر Location ای که خودش add_header
        # دارد، دوباره تکرار شوند؛ وگرنه (همان‌طور که یک تست نفوذ زنده نشان
        # داد) کاملاً از پاسخ حذف می‌شوند.
        add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "DENY" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Content-Security-Policy "${sw_csp_header}" always;
        add_header Permissions-Policy "${permissions_policy_header}" always;
        try_files \$uri =404;
    }

    location = /manifest.json {
        # ⚠️ دیگر یک فایل ثابت نیست — به Endpoint پویای Backend هدایت می‌شود
        # (GET /api/v1/system/manifest.json)، تا نام/آیکون اپ از پنل «تنظیمات
        # سامانه» واقعاً روی Manifest واقعی PWA هم اثر بگذارد. باقی این بخش
        # (Header های امنیتی، Cache-Control) دقیقاً همان چیزی است که قبلاً
        # روی نسخه فایل ثابت اعمال می‌شد.
        proxy_pass http://127.0.0.1:${BACKEND_PORT}/api/v1/system/manifest.json;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For ${forwarded_for};
        proxy_set_header X-Forwarded-Proto \$scheme;
        add_header Cache-Control "no-cache, must-revalidate";
        add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "DENY" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Content-Security-Policy "${csp_header}" always;
        add_header Permissions-Policy "${permissions_policy_header}" always;
    }

    location = /.well-known/assetlinks.json {
        # برای تأیید مالکیت دامنه توسط اپلیکیشن اندروید بسته‌بندی‌شده با
        # TWA (Trusted Web Activity) — بدون این، اندروید نمی‌تواند تشخیص
        # بدهد این اپ و این دامنه واقعاً مال یک صاحب هستند، و TWA در حالت
        # Fallback (با نوار آدرس مرورگر، نه تمام‌صفحه واقعی) اجرا می‌شود.
        default_type application/json;
        add_header Cache-Control "no-cache, must-revalidate";
        try_files \$uri =404;
    }

    location /assets/ {
        add_header Cache-Control "public, max-age=31536000, immutable";
        add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "DENY" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Content-Security-Policy "${csp_header}" always;
        add_header Permissions-Policy "${permissions_policy_header}" always;
        try_files \$uri =404;
    }

    location / {
        add_header Cache-Control "no-cache, must-revalidate";
        add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "DENY" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Content-Security-Policy "${csp_header}" always;
        add_header Permissions-Policy "${permissions_policy_header}" always;
        try_files \$uri \$uri/ @index_html_dynamic;
    }

    # ⚠️ رفع «FAIPCO Portal» ثابت در تب مرورگر قبل از اجرای کامل React:
    # به‌جای سرو مستقیم فایل ثابت frontend/dist/index.html، این Fallback
    # (وقتی مسیر درخواستی هیچ فایل استاتیکی نبود — یعنی همه مسیرهای واقعی
    # اپ مثل /notices، /employees، یا خودِ / ریشه) به Backend هدایت
    # می‌شود، که همان فایل را می‌خواند و فقط تگ <title> را با عنوان واقعی
    # از «تنظیمات سامانه» جایگزین می‌کند — بقیه فایل دقیقاً همان خروجی
    # Build اصلی است.
    location @index_html_dynamic {
        # ⚠️ رفع خطای واقعی Nginx («proxy_pass cannot have URI part ... inside
        # named location»): در یک Named Location (@...)، Nginx نمی‌تواند
        # تشخیص دهد چه بخشی از URI اصلی باید با مسیر داده‌شده در proxy_pass
        # جایگزین شود (بر خلاف location های معمولی/exact-match مثل
        # =/manifest.json که این مشکل را ندارند) — پس اینجا اول با rewrite
        # مسیر داخلی را صریحاً به مسیر ثابت Backend تغییر می‌دهیم، بعد
        # proxy_pass را بدون هیچ بخش مسیری (فقط scheme+host+port) صدا
        # می‌زنیم؛ یعنی همیشه دقیقاً همان مسیر Backend هدف می‌رود، صرف‌نظر
        # از این‌که کاربر اصلاً کدام مسیر SPA را درخواست کرده بود.
        rewrite ^ /api/v1/system/index.html break;
        proxy_pass http://127.0.0.1:${BACKEND_PORT};
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For ${forwarded_for};
        proxy_set_header X-Forwarded-Proto \$scheme;
        add_header Cache-Control "no-cache, must-revalidate";
        add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "DENY" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Content-Security-Policy "${csp_header}" always;
        add_header Permissions-Policy "${permissions_policy_header}" always;
    }
}
EOF

  local default_target previous_enabled=false
  default_target="$(readlink /etc/nginx/sites-enabled/default || true)"
  if [[ -L /etc/nginx/sites-enabled/faipco-portal ]]; then previous_enabled=true; fi
  chmod 644 "$candidate"
  mv -f "$candidate" "$site"
  ln -sf "$site" /etc/nginx/sites-enabled/faipco-portal
  rm -f /etc/nginx/sites-enabled/default
  if ! nginx -t || ! systemctl reload nginx; then
    if [[ -s "$previous" ]]; then mv -f "$previous" "$site"; else rm -f "$previous" "$site"; fi
    if [[ "$previous_enabled" == false ]]; then rm -f /etc/nginx/sites-enabled/faipco-portal; fi
    if [[ -n "$default_target" ]]; then ln -sf "$default_target" /etc/nginx/sites-enabled/default; fi
    err "Nginx could not activate the portal configuration; previous site configuration restored."
    return 1
  fi
  rm -f "$previous"
  if [[ "$DIRECT_SSL" == true ]]; then
    install -d -m 755 /etc/faipco
    local state_tmp
    state_tmp="$(mktemp "${SSL_STATE}.XXXXXX")"
    printf '%s\n' "$DOMAIN" > "$state_tmp"
    mv -f "$state_tmp" "$SSL_STATE"
  fi
}

track_initial_admin() {
  # Remember an interrupted first install independently of backend/.env.
  # Keep only the login in root-owned state; retry uses the supplied password.
  local path_id
  path_id="$(realpath "$INSTALL_DIR" | sha256sum | cut -d' ' -f1)"
  INITIAL_ADMIN_STATE="/etc/faipco/bootstrap/${path_id}.pending"
  if [[ ! -f "$INSTALL_DIR/backend/.env" ]]; then
    install -d -m 700 /etc/faipco/bootstrap
    if [[ ! -f "$INITIAL_ADMIN_STATE" ]]; then
      local tmp
      tmp="$(mktemp /etc/faipco/bootstrap/.pending.XXXXXXXX)"
      printf '%s\n' "$ADMIN_USERNAME" > "$tmp"
      mv "$tmp" "$INITIAL_ADMIN_STATE"
    fi
  fi
  if [[ -f "$INITIAL_ADMIN_STATE" ]]; then
    ADMIN_USERNAME="$(cat "$INITIAL_ADMIN_STATE")"
  fi
}

seed_and_create_admin() {
  log "Seeding permissions and system roles (safe to repeat — only adds what's missing)..."
  cd "$INSTALL_DIR"
  # shellcheck disable=SC1091
  source backend/.venv/bin/activate
  python -m scripts.seed_permissions

  if [[ "$IS_UPDATE" == "true" && ! -f "$INITIAL_ADMIN_STATE" ]]; then
    log "Existing installation — skipping admin creation (your current admin account and password are untouched)."
  else
    log "Creating the initial admin user..."
    python -m scripts.create_admin --username "$ADMIN_USERNAME" --password "$ADMIN_PASSWORD"
    rm -f "$INITIAL_ADMIN_STATE"
  fi
  deactivate
}

configure_firewall() {
  log "Configuring firewall (UFW)..."
  ufw allow OpenSSH </dev/null >/dev/null 2>&1 || true

  if [[ "$DIRECT_SSL" == true ]]; then
    log "Direct HTTPS enabled on this server (HTTP-01 on port 80)."
  elif [[ -n "$REVERSE_PROXY_IP" ]]; then
    # حیاتی: بدون این، هرکسی که مستقیماً IP این سرور را بداند (نه فقط
    # دامنه) می‌تواند هدرهای X-Forwarded-For جعلی بفرستد و محدودیت‌هایی
    # مثل «رنج‌های IP مجاز» (ضدVPN) را کاملاً دور بزند — چون سرور فقط به
    # این هدر اعتماد می‌کند و نمی‌تواند خودش تشخیص بدهد این هدر واقعاً از
    # همان پروکسی خارجی معتبر آمده یا مستقیماً توسط یک مهاجم جعل شده است.
    # این یافته واقعی از یک تست نفوذ زنده تأیید شد.
    log "Restricting ports 80/443 to only the reverse proxy IP (${REVERSE_PROXY_IP})..."
    ufw allow from "$REVERSE_PROXY_IP" to any port 80 </dev/null >/dev/null 2>&1 || true
    ufw allow from "$REVERSE_PROXY_IP" to any port 443 </dev/null >/dev/null 2>&1 || true
    # قانون‌های «باز برای همه» (از اجراهای قبلی بدون این گزینه) قانون‌های محدود بالا را بی‌اثر می‌کنند؛ برداشته می‌شوند.
    # --force حیاتی است: «ufw delete» بدون آن سؤال تأیید (y/n) می‌پرسد و در اجرای بدون ترمینال (آپدیت از پنل)
    # برای همیشه منتظر پاسخ می‌ماند — پنل روی «در حال آپدیت…» گیر می‌کرد. </dev/null هم هر سؤال دیگری را می‌بندد.
    local rule
    for rule in "'Nginx Full'" "'Nginx HTTP'" "'Nginx HTTPS'" 80 443 80/tcp 443/tcp; do
      eval "ufw --force delete allow $rule" </dev/null >/dev/null 2>&1 || true
    done
  elif ufw status 2>/dev/null | grep -Eq '^(80|443)(/tcp)?[[:space:]]+ALLOW[[:space:]]+[0-9]'; then
    # پورت‌ها قبلاً (دستی یا با اجرای قدیمی) فقط به یک IP محدود شده‌اند: دوباره برای همه باز نمی‌شوند
    warn "Ports 80/443 are already restricted to specific IPs in UFW — leaving them as they are."
    warn "Save the reverse proxy IP once so the backend trusts its X-Forwarded-For (real client IPs) and"
    warn "future updates keep this rule:  sudo bash install.sh --reverse-proxy-ip <its-IP>"
  else
    warn "No --reverse-proxy-ip given — ports 80/443 remain open to the whole internet."
    warn "If you have an external SSL reverse proxy in front of this server, re-run with:"
    warn "  sudo bash install.sh --reverse-proxy-ip <its-IP>"
    warn "Otherwise, anyone who finds this server's direct IP can bypass IP-based restrictions"
    warn "(like the IP allowlist / anti-VPN feature) by connecting directly and forging headers."
    ufw allow 'Nginx Full' </dev/null >/dev/null 2>&1 || true
  fi

  ufw --force enable </dev/null >/dev/null 2>&1 || true
}

print_summary() {
  local ip_url="http://$(hostname -I | awk '{print $1}')"
  local domain_note=""
  if [[ "$DIRECT_SSL" == true ]]; then
    domain_note=" Public URL: https://${DOMAIN}\n"
  elif [[ -n "$DOMAIN" ]]; then
    domain_note=" Public URL (via your reverse proxy): https://${DOMAIN}\n"
  fi

  echo ""
  echo -e "${GREEN}=============================================="
  if [[ "$IS_UPDATE" == "true" ]]; then
    echo " FAIPCO Portal | Deployment details"
  else
    echo " FAIPCO Portal | Installation details"
  fi
  echo -e "==============================================${NC}"
  echo -e "$domain_note Local/IP URL:    ${ip_url}"
  if [[ "$IS_UPDATE" == "true" ]]; then
    echo -e " Admin account:   unchanged — use your existing username/password"
  else
    echo -e " Admin username:  ${ADMIN_USERNAME}"
    echo -e " Use the initial password supplied to the installer."
  fi
  echo -e " Install path:    ${INSTALL_DIR}"
  echo -e " Config file:     ${INSTALL_DIR}/backend/.env"
  echo -e " Full install log: ${LOG_FILE}"
  echo ""
  if [[ "$IS_UPDATE" != "true" && "$ADMIN_PASSWORD" == "admin" ]]; then
    echo -e "${YELLOW}⚠ You're using the default password 'admin' — change it right after logging in.${NC}"
    echo ""
  fi
  echo " Useful commands:"
  echo "   systemctl status faipco-backend    # Backend service status"
  echo "   journalctl -u faipco-backend -f    # Live backend logs"
  echo "   systemctl restart faipco-backend   # Restart backend after editing .env"
  echo ""
}

# Use the Git object, not a mutable working-tree script. The array exists only
# inside the new shell; it cannot be supplied by environment or CLI options.
prepare_target_installer() {
  local script mode
  mode="$(git -C "$INSTALL_DIR" ls-tree "$TARGET_SHA" -- install.sh)"
  [[ "$mode" =~ ^100(644|755)[[:space:]]blob ]] || { err "Invalid installer object"; return 1; }
  if [[ -n "${FAIPCO_APPROVED_INSTALLER_SHA256:-}" ]]; then
    local actual
    actual="$(git -C "$INSTALL_DIR" cat-file blob "$TARGET_SHA:install.sh" | sha256sum | cut -d' ' -f1)"
    [[ "$actual" == "$FAIPCO_APPROVED_INSTALLER_SHA256" ]] || { err "Target installer SHA-256 mismatch"; return 1; }
  fi
  script="$(git -C "$INSTALL_DIR" cat-file blob "$TARGET_SHA:install.sh")"
  /bin/bash -n <<<"$script"
  if ! grep -Fxq '# FAIPCO_TARGET_CONTEXT_V1' <<<"$script"; then
    # One-line bootstrap may point at a stable release older than this protocol.
    [[ -z "$PIN_SHA" ]] || { err "Panel target lacks installer handoff support"; return 1; }
    warn "Legacy release: using bootstrap installer"
    return 0
  fi
  if grep -Fxq '# FAIPCO_PREBUILD_V1' <<<"$script"; then
    DEFER_CHECKOUT=true
  fi
  exec 8<<<"$script"
  TARGET_PREPARED=true
}

handoff_installer() {
  [[ "$TARGET_PREPARED" == true ]] || return 0
  log "Starting installer from approved commit $TARGET_SHA"
  timing step handoff
  exec /bin/bash -c '
    declare -ar FAIPCO_TARGET_CONTEXT=("$1" "$2" "$3" "$4" "$5" "$6" "$7")
    shift 7
    source /dev/fd/8
  ' "$INSTALL_DIR/install.sh" "$INSTALL_DIR" "$UPDATE_CHANNEL" "$TARGET_REF" "$TARGET_SHA" "$PREVIOUS_HEAD" "$TIMING_START" "$TIMING_STEP_START" "${INSTALL_ARGS[@]}"
}

install_state() {
  git -C "$INSTALL_DIR" cat-file blob "$TARGET_SHA:scripts/install_state.py" |
    python3 -I -B - "$1" "$INSTALL_DIR" "${@:2}"
}

python_dependencies_ok() (
  cd "$INSTALL_DIR/backend" || exit 1
  local py=.venv/bin/python
  "$py" -I -B -m pip --disable-pip-version-check check >/dev/null 2>&1 || exit 1
  "$py" -I -B -m pip --disable-pip-version-check install --dry-run --no-index --no-cache-dir --no-input \
     -r requirements.txt >/dev/null 2>&1
)

source_clean() {
  GIT_OPTIONAL_LOCKS=0 git -C "$INSTALL_DIR" diff --no-ext-diff --quiet "$TARGET_SHA" -- &&
    GIT_OPTIONAL_LOCKS=0 git -C "$INSTALL_DIR" diff --cached --no-ext-diff --quiet "$TARGET_SHA" --
}

schema_ready() (
  cd "$INSTALL_DIR/backend" || exit 1
  .venv/bin/python -I -B ../scripts/verify_release.py after
)

release_ready() {
  local STAGED_BUILD
  [[ -s "$INSTALL_DIR/backend/.env" ]] || return 1
  source_clean || { err "Tracked source differs"; return 1; }
  packages_ready || { err "System packages incomplete"; return 1; }
  if [[ "$DIRECT_SSL" == true ]]; then
    local cert_dir="/etc/letsencrypt/live/faipco-$DOMAIN"
    verify_current_tls || return 1
    openssl x509 -in "$cert_dir/fullchain.pem" -noout -checkend 2592000 >/dev/null || return 1
    systemctl is-active --quiet certbot.timer || return 1
  fi
  if [[ "$INSTALL_MODE" == auto && "$UPDATE_CHANNEL" == branch ]]; then
    local label
    label="$(git -C "$INSTALL_DIR" describe --tags --abbrev=0 --match 'v[0-9]*' --match '[0-9]*' "$TARGET_SHA" 2>/dev/null || true)"
    grep -Fxq "APP_VERSION=${label:-untagged}" "$INSTALL_DIR/backend/.env" || return 1
  fi
  STAGED_BUILD="$(install_state match "$TARGET_SHA" "$UPDATE_CHANNEL" "$TARGET_REF")" ||
    { err "Active build, dependencies or installation evidence differs"; return 1; }
  [[ "$STAGED_BUILD" =~ ^[a-zA-Z0-9._-]+$ ]] || return 1
  python_dependencies_ok || { err "Python dependencies incomplete"; return 1; }
  schema_ready || return 1
  if [[ "$INSTALL_MODE" == repair ]]; then
    local unit attempt
    for unit in faipco-backend nginx; do
      if ! systemctl is-active --quiet "$unit"; then
        log "repair=start unit=$unit"
        systemctl start "$unit" || return 1
        REPAIRED_UNIT=true
        if [[ "$R_STARTED" == none ]]; then R_STARTED="$unit"; else R_STARTED=both; fi
      fi
    done
    if [[ "${REPAIRED_UNIT:-}" == true ]]; then
      for attempt in {1..20}; do
        if health_json "http://127.0.0.1:${BACKEND_PORT}/api/health" 2>/dev/null; then break; fi
        sleep 1
      done
    fi
  fi
  check_services || return 1
  health_json "http://127.0.0.1:${BACKEND_PORT}/api/health" || return 1
  proxy_check after || return 1
  verify_active_release || return 1
}

local_target() {
  [[ -d "$INSTALL_DIR/.git" && -s "$INSTALL_DIR/backend/.env" ]] ||
    { err "Local mode needs an installed portal"; return 1; }
  TARGET_SHA="$(git -C "$INSTALL_DIR" rev-parse --verify HEAD)" || return 1
  [[ "$TARGET_SHA" =~ ^[0-9a-f]{40}$ ]] &&
    grep -Fxq "APP_COMMIT=$TARGET_SHA" "$INSTALL_DIR/backend/.env" ||
    { err "Checkout and installed commit differ. Verify the approved source first."; return 1; }
  if [[ "$UPDATE_CHANNEL" == branch ]]; then TARGET_REF="$REPO_BRANCH"
  else TARGET_REF="$(sed -n 's/^APP_VERSION=//p' "$INSTALL_DIR/backend/.env" | head -1)"; fi
  [[ "$TARGET_REF" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] || return 1
  grep -Eq '^VAPID_PUBLIC_KEY=.+' "$INSTALL_DIR/backend/.env" || { err "Incomplete push configuration"; return 1; }
  if [[ -n "$PANEL_RUN" ]]; then
    [[ "$PIN_SHA" == "$TARGET_SHA" && "$PIN_CHANNEL" == "$UPDATE_CHANNEL" ]] ||
      { err "Installed revision or channel changed"; return 1; }
  fi
  PREVIOUS_HEAD="$TARGET_SHA"
  if [[ -n "${FAIPCO_APPROVED_INSTALLER_SHA256:-}" ]]; then
    [[ "$(git -C "$INSTALL_DIR" cat-file blob "$TARGET_SHA:install.sh" | sha256sum | cut -d' ' -f1)" == "$FAIPCO_APPROVED_INSTALLER_SHA256" ]] || return 1
  fi
  source_clean || { err "Local changes detected; refusing to overwrite"; return 1; }
}

inspect_local() {
  # No fetch, checkout, installer log, state write or service operation.
  if [[ -f /run/lock/faipco-install.lock ]]; then
    exec 9</run/lock/faipco-install.lock
    flock -sn 9 || { err "Installer busy"; return 1; }
  fi
  resolve_ssl_mode
  resolve_update_channel
  REPO_BRANCH="$(sed -n 's/^UPDATE_BRANCH=//p' "$INSTALL_DIR/backend/.env" | head -1)"
  REPO_BRANCH="${REPO_BRANCH:-main}"
  local_target
  DEPLOY_PHASE=credentials
  guard_credentials
  DEPLOY_PHASE=verification
  release_ready || { err "Local release could not be verified"; return 1; }
  log "mode=check status=healthy commit=$TARGET_SHA"
}

# Separate from the legacy completion marker. Best effort, never authorizes a release.
report_run() {
  local kind="$1" part="${2:-none}" code="${3:-0}" title previous="$PREVIOUS_HEAD" target="${TARGET_SHA:-}"
  [[ "$previous" =~ ^[0-9a-f]{40}$ ]] || previous=na
  [[ "$target" =~ ^[0-9a-f]{40}$ ]] || target=na
  case "$kind" in
    checked) title="Local checks passed" ;;
    unchanged) title="Installer checks passed - no installation needed" ;;
    recovered) title="Stopped service(s) started and verified" ;;
    repaired) title="Local release repaired and verified" ;;
    reapplied) title="Same revision redeployed and verified" ;;
    forced) title="Forced installation completed" ;;
    installed) title="Portal installed" ;;
    updated) title="Portal updated" ;;
    failed) title="Installation failed at $DEPLOY_PHASE / $part (exit $code)" ;;
  esac
  if [[ "$R_WARN" != none && "$kind" != failed ]]; then title+=" (with installer warnings)"; fi
  printf '\n=== FAIPCO | %s ===\n' "$title"
  printf 'Frontend activation: %s\n' "$R_SWITCH"
  if [[ "$kind" == failed ]]; then
    case "$R_SWITCH" in
      activated) echo "Frontend switched, but final checks did not complete successfully. Verify live state before retrying." ;;
      attempted) echo "Frontend switch not confirmed. Check active release before retrying." ;;
    esac
    case "$part" in
      credentials_*) echo "Stored credentials could not be verified." ;;
      disk_*) echo "Storage space or inode check failed." ;;
      npm_ci) echo "Node dependency setup failed." ;;
      vite_pwa) echo "Frontend build failed." ;;
      validate_assets) echo "Frontend validation failed." ;;
      alembic) echo "Database upgrade did not complete." ;;
      schema_*) echo "Database revision check failed." ;;
      health) echo "Backend readiness check failed." ;;
      restart) echo "Backend restart command failed." ;;
      *) echo "Review the preceding error in the installer log." ;;
    esac
  fi
  printf 'Mode: %s    Previous: %.12s    Target: %.12s\n' "$INSTALL_MODE" "$previous" "$target"
  printf 'System packages: %s    Python: %s    Node packages: %s\n' "$R_SYSTEM" "$R_PYTHON" "$R_NODE"
  printf 'Frontend build: %s    Schema migration: %s\n' "$R_BUILD" "$R_DB"
  printf 'Backend restart: %s    Services started by repair: %s\n' "$R_RESTART" "$R_STARTED"
  if [[ "$R_READY" != na ]]; then printf 'Restart return to API ready (s): %s\n' "$R_READY"; fi
  printf 'Installer warnings: %s    Elapsed (s): %s\n' "$R_WARN" "$R_TOTAL"
  if [[ "$TIMING_SCOPE" == target_only ]]; then echo "Time excludes bootstrap."; fi
  printf '\n[FAIPCO-REPORT] v1 %s %s %s %s %s %s %s %s %s %s %s %s %s %s %s %s %s %s %s %s\n' \
    "$kind" "$INSTALL_MODE" "$previous" "$target" "$R_SYSTEM" "$R_PYTHON" "$R_NODE" \
    "$R_BUILD" "$R_DB" "$R_RESTART" "$R_STARTED" "$R_READY" "$R_TOTAL" "$TIMING_SCOPE" \
    "$R_WARN" "$DEPLOY_PHASE" "$part" "$code" "${EPOCHSECONDS:-0}" "$R_SWITCH" >> "$LOG_FILE" 2>/dev/null || :
}

finish_install() {
  timing finish
  report_run "$R_KIND" || :
  local action=installed
  if [[ "$IS_UPDATE" == true ]]; then action=updated; fi
  printf '\n[FAIPCO-RESULT] FAIPCO Portal %s successfully\n' "$action" >> "$LOG_FILE" 2>/dev/null || true
  panel_end
  sleep 1
}

panel_end() {
  if [[ -n "$PANEL_RUN" ]]; then
    printf '\n[FAIPCO-RUN] end %s\n' "$PANEL_RUN" >> "$LOG_FILE" 2>/dev/null || :
  fi
}

# Check never appends to the installation log. Only a fixed-format, ephemeral
# receipt is published to the panel, without command output or configuration.
check_exit() {
  local rc="$1" kind=checked
  trap - EXIT
  set +e
  if (( rc != 0 )); then
    echo "Local check failed (exit $rc). No installation or restart." >&2
    kind=failed
    timing_read
    timing_emit "total scope=check" "$TIMING_START" failed
  fi
  if [[ -n "$PANEL_RUN" ]]; then
    local receipt=/run/faipco-panel-check
    LOG_FILE="$(mktemp "$receipt.XXXXXXXX")" || exit "$rc"
    printf '[FAIPCO-RUN] begin %s check %s\n' "$PANEL_RUN" "$PIN_SHA" > "$LOG_FILE"
    report_run "$kind" none "$rc" >/dev/null
    if (( rc == 0 )); then
      printf '\n[FAIPCO-RESULT] Local check passed\n' >> "$LOG_FILE"
    else
      printf '\n[FAIPCO-RESULT] Install failed at line 0 (exit code: %s). phase=%s\n' "$rc" "$DEPLOY_PHASE" >> "$LOG_FILE"
    fi
    panel_end
    chgrp www-data "$LOG_FILE" && chmod 640 "$LOG_FILE" && mv -fT "$LOG_FILE" "$receipt" || rm -f -- "$LOG_FILE"
  fi
  exit "$rc"
}

main() {
  require_root
  export GIT_NO_REPLACE_OBJECTS=1
  if [[ "$INSTALL_MODE" == check || "$INSTALL_MODE" == repair ]]; then
    if [[ -d .git && -f backend/app/main.py && "$INSTALL_DIR" == /var/www/html ]]; then INSTALL_DIR="$(pwd)"; fi
    INSTALL_DIR="$(cd "$INSTALL_DIR" && pwd -P)"
    export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$INSTALL_DIR"
    if [[ "$INSTALL_MODE" == check ]]; then
      timing_read
      TIMING_START="$TIMING_NOW"
      trap 'check_exit "$?"' EXIT
      inspect_local
      timing_read
      timing_emit "total scope=check" "$TIMING_START" ok
      printf 'Local checks passed. No installation or restart. Elapsed (s): %s\n' "$R_TOTAL"
      return 0
    fi
  fi
  if [[ -v 'FAIPCO_TARGET_CONTEXT[3]' ]]; then
    [[ /proc/$$/fd/9 -ef /run/lock/faipco-install.lock ]] && flock -n 9 ||
      { err "Lost installer lock"; return 1; }
  else
    mkdir -p /run/lock
    exec 9>>/run/lock/faipco-install.lock
    if ! flock -n 9; then
      err "Another FAIPCO installer is already running; refusing overlapping releases."
      return 1
    fi
    setup_logging
    log "Starting FAIPCO Portal installer... (full log saved to ${LOG_FILE})"
  fi

  timing start
  set -E
  trap 'FAILED_LINE=$LINENO' ERR
  trap 'rc=$?; if (( rc != 0 )); then on_error "$rc" "${FAILED_LINE:-$LINENO}"; fi' EXIT
  if [[ ! -v 'FAIPCO_TARGET_CONTEXT[3]' ]]; then
    if [[ -f "${BASH_SOURCE[0]:-}" ]]; then
      log "bootstrap_sha256=$(sha256sum "${BASH_SOURCE[0]}" | cut -d' ' -f1)"
    else
      log "bootstrap_sha256=unavailable-stream"
    fi
  fi

  if [[ -z "$PIN_CHANNEL" && -d .git && -f backend/app/main.py && "$INSTALL_DIR" == "/var/www/html" ]]; then
    INSTALL_DIR="$(pwd)"
  fi
  if [[ -d "$INSTALL_DIR/.git" ]]; then
    REPO_URL="$(git -c safe.directory="$INSTALL_DIR" -C "$INSTALL_DIR" remote get-url origin)"
  fi
  DEPLOY_PHASE=disk_check
  timing part disk_before
  check_install_space before
  timing part source_selection
  DEPLOY_PHASE=selection
  resolve_ssl_mode
  resolve_update_channel
  if [[ -f "$INSTALL_DIR/backend/.env" && -z "$BRANCH_EXPLICIT" ]]; then
    local stored_branch
    stored_branch="$(sed -n 's/^UPDATE_BRANCH=//p' "$INSTALL_DIR/backend/.env" | head -1)"
    REPO_BRANCH="${stored_branch:-$REPO_BRANCH}"
  fi
  [[ -z "$PIN_CHANNEL" || "$PIN_CHANNEL" == "$UPDATE_CHANNEL" ]] || { err "Update channel changed"; return 1; }
  if [[ "$INSTALL_MODE" == repair ]]; then
    local_target
    if [[ "$DIRECT_SSL" == true ]]; then
      local cert_dir="/etc/letsencrypt/live/faipco-$DOMAIN"
      [[ -s "$cert_dir/fullchain.pem" && -s "$cert_dir/privkey.pem" ]] || { err "Repair needs the existing certificate"; return 1; }
    fi
    schema_ready || { err "Repair cannot migrate a database"; return 1; }
  elif ! command -v git >/dev/null || ! command -v curl >/dev/null || ! command -v python3 >/dev/null; then
    apt-get update && apt-get install -y git curl python3
  fi
  if [[ "$INSTALL_MODE" == repair ]]; then
    log "Repair pinned to installed commit $TARGET_SHA"
  elif [[ -v 'FAIPCO_TARGET_CONTEXT[3]' ]]; then
    exec 8<&-
    TARGET_REF="${FAIPCO_TARGET_CONTEXT[2]}"
    TARGET_SHA="${FAIPCO_TARGET_CONTEXT[3]}"
    PREVIOUS_HEAD="${FAIPCO_TARGET_CONTEXT[4]:-}"
    [[ "$INSTALL_DIR" == "${FAIPCO_TARGET_CONTEXT[0]}" &&
       "$UPDATE_CHANNEL" == "${FAIPCO_TARGET_CONTEXT[1]}" &&
       "$TARGET_SHA" =~ ^[0-9a-f]{40}$ &&
       "$(git -C "$INSTALL_DIR" rev-parse HEAD)" == "${PREVIOUS_HEAD:-$TARGET_SHA}" &&
       ( -z "$PIN_SHA" || ( "$PIN_SHA" == "$TARGET_SHA" && "$PIN_REF" == "$TARGET_REF" && -s "$INSTALL_DIR/backend/.env" ) ) ]] ||
      { err "Installer handoff target changed"; return 1; }
  else
    local selected TARGET_PREPARED=false DEFER_CHECKOUT=false
    selected="$(resolve_target "$UPDATE_CHANNEL" "$REPO_URL" "$REPO_BRANCH" "$PIN_REF")" || { err "Unable to verify published target"; return 1; }
    read -r TARGET_REF TARGET_SHA <<<"$selected"
    if [[ -n "$PIN_SHA" ]]; then
      [[ "$PIN_REF" == "$TARGET_REF" && ( "$UPDATE_CHANNEL" == branch || "$PIN_SHA" == "$TARGET_SHA" ) ]] || { err "Approved target changed"; return 1; }
      TARGET_SHA="$PIN_SHA"
    fi

    if [[ -n "$PIN_SHA" && ! -s "$INSTALL_DIR/backend/.env" ]]; then
      err "Panel update requires the existing backend/.env."
      return 1
    fi
    timing step source
    stage "Verifying and fetching the selected source"
    fetch_source

    handoff_installer
  fi

  log "target_sha=$TARGET_SHA installer_object=$(git -C "$INSTALL_DIR" rev-parse "$TARGET_SHA:install.sh") installer_sha256=$(git -C "$INSTALL_DIR" cat-file blob "$TARGET_SHA:install.sh" | sha256sum | cut -d' ' -f1)"
  if [[ -f "$INSTALL_DIR/frontend/dist/version.json" ]]; then
    python3 - "$INSTALL_DIR/frontend/dist" <<'PYACTIVE' || warn "Previous frontend metadata unavailable"
import json, re, sys
from pathlib import Path
dist = Path(sys.argv[1])
for filename, key in [("version.json", "build"), ("deployment.json", "commit")]:
    try:
        value = json.loads((dist / filename).read_text())[key]
        if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,96}", value):
            value = "unknown"
    except (OSError, ValueError, TypeError, KeyError):
        value = "unknown"
    print(f"[FAIPCO-DEPLOY] previous_{key}={value}")
PYACTIVE
  fi
  DEPLOY_PHASE=prerequisites
  timing step 1_prerequisites
  stage "Step 1 - Installing prerequisites"
  DEPLOY_PHASE=credentials
  timing part credentials_before
  guard_credentials
  DEPLOY_PHASE=prerequisites
  log "mode=$INSTALL_MODE target=$TARGET_SHA"
  if [[ "$FULL_RUN" == false && "$PREVIOUS_HEAD" == "$TARGET_SHA" &&
        "$CONFIG_REQUEST" == false && -z "$REVERSE_PROXY_IP" && ( -z "$DOMAIN" || "$DIRECT_SSL" == true ) ]]; then
    timing part existing_release
    source_clean || { err "Local source changes detected. Inspect before forcing a reinstall."; return 1; }
    if release_ready; then
      if [[ "${REPAIRED_UNIT:-}" == true ]]; then
        R_KIND=recovered
        log "action=service_recovered verified=true build_skipped=true"
      else
        R_KIND=unchanged
        log "action=unchanged verified=true build_skipped=true restart_skipped=true"
      fi
      IS_UPDATE=true
      finish_install
      return 0
    fi
    log "action=reconcile reason=verification_incomplete"
  fi
  install_state begin || { RECORD_OK=false; warn "Fast-path evidence unavailable"; }
  timing part swap
  ensure_swap
  timing part packages
  install_prerequisites
  if [[ "$DIRECT_SSL" == true && "$INSTALL_MODE" != repair ]]; then
    DEPLOY_PHASE=direct_ssl
    timing part ssl
    prepare_direct_ssl
    DEPLOY_PHASE=prerequisites
  fi
  timing part node
  install_nodejs

  # On a normal upgrade use the existing public key. Older bootstrap scripts
  # already switched HEAD, but still must not migrate before npm succeeds.
  if [[ -f "$INSTALL_DIR/backend/.env" ]] && grep -q '^VAPID_PUBLIC_KEY=' "$INSTALL_DIR/backend/.env"; then
    VAPID_PUBLIC_KEY="$(grep '^VAPID_PUBLIC_KEY=' "$INSTALL_DIR/backend/.env" | cut -d= -f2-)"
    local build_key="$VAPID_PUBLIC_KEY"
    timing step 2_frontend
    stage "Step 2 - Building and validating frontend"
    build_frontend
  fi
  timing step checkout
  DEPLOY_PHASE=checkout
  if [[ -n "$PREVIOUS_HEAD" && "$INSTALL_MODE" != repair ]]; then
    [[ -n "$STAGED_BUILD" && "$(git -C "$INSTALL_DIR" rev-parse HEAD)" == "$PREVIOUS_HEAD" ]] ||
      { err "Checkout changed or build missing"; return 1; }
    git -C "$INSTALL_DIR" checkout --detach --force "$TARGET_SHA"
  fi
  verify_checkout
  timing step storage_database
  DEPLOY_PHASE=backend_setup
  timing part storage
  setup_office_automation_files
  timing part postgresql
  install_postgresql

  if [[ -f "$INSTALL_DIR/backend/.env" ]]; then
    IS_UPDATE="true"
    log "Existing installation detected at ${INSTALL_DIR} — running in UPDATE mode."
    log "Existing secrets are preserved. Deployment metadata and schema may change."
  fi

  timing step 3_backend
  stage "Step 3 - Setting up backend"
  timing part python
  setup_backend
  timing part database
  setup_database

  timing step 4_environment
  stage "Step 4 - Generating .env file"
  if [[ "$INSTALL_MODE" == repair ]]; then
    REVERSE_PROXY_IP="$(sed -n 's/^REVERSE_PROXY_IP=//p' "$INSTALL_DIR/backend/.env" | head -1)"
  else
    track_initial_admin
    generate_env
  fi

  timing step 5_preflight
  stage "Step 5 - Pre-flight checks"
  preflight_checks

  if [[ -z "$STAGED_BUILD" ]]; then
    timing step 5b_frontend
    stage "Step 5b - Building and validating frontend"
    build_frontend
  elif [[ "$build_key" != "$VAPID_PUBLIC_KEY" ]]; then
    err "Public push key changed during build"
    return 1
  fi
  timing step pre_schema
  verify_checkout
  DEPLOY_PHASE=disk_check
  timing part disk_pre_schema
  check_install_space pre_schema
  DEPLOY_PHASE=credentials
  timing part credentials_pre_schema
  guard_credentials
  DEPLOY_PHASE=schema_check
  timing step 6_migrations
  stage "Step 6 - Database migrations"
  if [[ "$INSTALL_MODE" == repair ]]; then
    schema_ready || return 1
  else
    run_migrations
  fi
  timing step metadata
  DEPLOY_PHASE=metadata
  if [[ "$INSTALL_MODE" != repair ]]; then commit_release_metadata; fi
  DEPLOY_PHASE=services

  timing step 7_services
  stage "Step 7 - Configuring services"
  timing part systemd
  configure_systemd
  timing part nginx
  configure_nginx

  timing step 8_security
  stage "Step 8 - Admin user and security"
  timing part roles
  if [[ "$INSTALL_MODE" != repair ]]; then
    seed_and_create_admin
    timing part firewall
    configure_firewall
  fi

  # Commit + notify only after ALL installer stages have succeeded.
  timing step activation
  DEPLOY_PHASE=activation
  publish_frontend_release
  timing step finalization
  if [[ "$RECORD_OK" != true ]] || ! install_state record "$TARGET_SHA" "$UPDATE_CHANNEL" "$TARGET_REF"; then
    warn "Unable to record verified installation; fast path disabled"
  fi
  if [[ "$INSTALL_MODE" == force ]]; then R_KIND=forced
  elif [[ "$INSTALL_MODE" == repair ]]; then R_KIND=repaired
  elif [[ "$IS_UPDATE" == true && "$PREVIOUS_HEAD" == "$TARGET_SHA" ]]; then R_KIND=reapplied
  elif [[ "$IS_UPDATE" == true ]]; then R_KIND=updated; fi
  print_summary
  finish_install
}

main "$@"
