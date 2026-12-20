#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage:
  sudo bash install.sh [--url URL]    Install or update the kiosk and Tailscale
  sudo bash install.sh --tailscale   Connect the Pi and serve the admin page privately
  sudo bash install.sh --admin-password  Set or reset the administrator login

The kiosk starts on HDMI. A fresh install without --url opens the local display.
EOF
}

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

mode='install'
kiosk_url=
case "${1:-}" in
    '') [[ $# -eq 0 ]] || fail 'Unexpected arguments. See --help.' ;;
    --help|-h) usage; exit 0 ;;
    --url)
        [[ $# -eq 2 ]] || fail 'Pass one URL after --url.'
        kiosk_url=$2
        url_pattern='^https?://[^/[:space:][:cntrl:]]+[^[:space:][:cntrl:]]*$'
        [[ $kiosk_url =~ $url_pattern ]] || fail 'Use an HTTP or HTTPS URL without whitespace.'
        ;;
    --tailscale)
        [[ $# -eq 1 ]] || fail 'Use --tailscale by itself.'
        mode='tailscale'
        ;;
    --admin-password)
        [[ $# -eq 1 ]] || fail 'Use --admin-password by itself.'
        mode='admin'
        ;;
    *) fail 'Unexpected arguments. See --help.' ;;
esac

[[ $EUID -eq 0 ]] || fail 'Run this installer with sudo.'
# shellcheck source=/dev/null
source /etc/os-release
[[ ${VERSION_CODENAME:-} == trixie && $(dpkg --print-architecture) == arm64 ]] ||
    fail 'Use 64-bit Raspberry Pi OS Lite (Trixie).'
[[ -r /proc/device-tree/model ]] && [[ -c /dev/tty0 ]] ||
    fail 'Run this installer on the booted Raspberry Pi.'

config_dir=/etc/tv-display
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

configure_admin() {
    /usr/bin/python3 /usr/local/lib/tv-display/web/configure_admin.py
    systemctl restart tv-display-admin.service
}

configure_tailscale() {
    command -v tailscale >/dev/null || fail 'Run the installer first.'
    systemctl is-active --quiet tv-display-admin.service ||
        fail 'Set up the administrator login with sudo bash install.sh --admin-password first.'
    systemctl start tailscaled.service

    local state
    state=$(tailscale status --json | python3 -c 'import json, sys; print(json.load(sys.stdin)["BackendState"])')
    if [[ $state != Running ]]; then
        tailscale up --accept-dns=false
    fi
    tailscale serve --bg --yes http://127.0.0.1:8081
}

if [[ $mode == tailscale ]]; then
    configure_tailscale
    exit
fi
if [[ $mode == admin ]]; then
    [[ -f /usr/local/lib/tv-display/web/configure_admin.py ]] || fail 'Run the installer first.'
    configure_admin
    exit
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
    ca-certificates curl cage chromium chromium-sandbox dbus-user-session \
    fonts-dejavu-core fonts-lato fonts-liberation gunicorn kbd libgl1-mesa-dri libpam-systemd \
    opentype-sanitizer python3-flask python3-pil wayland-utils

apt_stage=$(mktemp -d)
trap 'rm -rf -- "$apt_stage"' EXIT
tailscale_repo=https://pkgs.tailscale.com/stable/debian
curl --fail --silent --show-error --location --retry 3 \
    "$tailscale_repo/trixie.noarmor.gpg" -o "$apt_stage/tailscale.gpg"
curl --fail --silent --show-error --location --retry 3 \
    "$tailscale_repo/trixie.tailscale-keyring.list" -o "$apt_stage/tailscale.list"
install -m 0644 "$apt_stage/tailscale.gpg" /usr/share/keyrings/tailscale-archive-keyring.gpg
install -m 0644 "$apt_stage/tailscale.list" /etc/apt/sources.list.d/tailscale.list
apt-get update
apt-get install -y --no-install-recommends tailscale
systemctl enable --now tailscaled.service

if ! id tv-kiosk >/dev/null 2>&1; then
    useradd --create-home --user-group --shell /usr/sbin/nologin tv-kiosk
fi
if ! id tv-display >/dev/null 2>&1; then
    useradd --system --user-group --home-dir /var/lib/tv-display --shell /usr/sbin/nologin tv-display
fi
install -d -m 0755 "$config_dir" /usr/local/lib/tv-display
bash "$project_dir/system/install-cursor-theme" "$config_dir"
if [[ -n $kiosk_url || ! -f $config_dir/kiosk-url ]]; then
    printf '%s\n' "${kiosk_url:-http://127.0.0.1:8080/}" >"$config_dir/kiosk-url"
    chmod 0644 "$config_dir/kiosk-url"
fi

install -m 0755 "$project_dir/system/kiosk-browser" /usr/local/lib/tv-display/kiosk-browser
web_dir=/usr/local/lib/tv-display/web
install -d -m 0755 "$web_dir" "$web_dir/templates" "$web_dir/static"
install -m 0644 "$project_dir"/web/*.py "$web_dir/"
install -m 0644 "$project_dir"/web/templates/*.html "$web_dir/templates/"
install -m 0644 "$project_dir"/web/static/* "$web_dir/static/"
install -m 0644 "$project_dir/system/tv-display.pam" /etc/pam.d/tv-display
install -m 0644 "$project_dir"/system/*.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable tv-display-player.service tv-display-admin.service tv-display-kiosk.service
systemctl restart tv-display-player.service
systemctl restart tv-display-kiosk.service
if [[ -f $config_dir/admin-auth.json ]]; then
    systemctl restart tv-display-admin.service
else
    printf '%s\n' 'Run sudo bash install.sh --admin-password to create the administrator login.'
fi
printf '%s\n' 'Run sudo bash install.sh --tailscale to enable private remote access to the admin page.'
