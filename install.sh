#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage:
  sudo bash install.sh [--url URL]    Install or update the kiosk and cloudflared
  sudo bash install.sh --tunnel      Set or rotate the Cloudflare Tunnel token

The kiosk starts on HDMI. A fresh install without --url opens a blank page.
EOF
}

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

mode=install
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
    --tunnel)
        [[ $# -eq 1 ]] || fail 'Use --tunnel by itself.'
        mode=tunnel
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

configure_tunnel() (
    set +x
    systemctl cat tv-display-tunnel.service >/dev/null 2>&1 ||
        fail 'Install the kiosk and cloudflared first.'
    if systemctl is-active --quiet cloudflared.service; then
        fail 'A separate cloudflared service is already running on this Pi.'
    fi

    [[ -t 0 ]] || fail 'Open an interactive terminal to enter the token.'
    terminal_state=$(stty -g)
    trap 'stty "$terminal_state"' EXIT
    trap 'exit 1' HUP INT TERM
    stty -echo
    printf 'Cloudflare Tunnel token: ' >&2
    IFS= read -r token || fail 'Enter the token in the terminal.'
    stty "$terminal_state"
    printf '\n' >&2
    trap - EXIT HUP INT TERM
    [[ $token =~ ^[A-Za-z0-9_+/=-]+$ ]] || fail 'Paste only the tunnel token.'

    umask 077
    token_file=$(mktemp "$config_dir/.tunnel-token.XXXXXX")
    trap 'rm -f -- "$token_file"' EXIT
    printf '%s\n' "$token" >"$token_file"
    unset token
    mv -fT -- "$token_file" "$config_dir/tunnel-token"
    systemctl enable tv-display-tunnel.service
    systemctl restart tv-display-tunnel.service
    printf '%s\n' 'Check tunnel registration in Cloudflare or with journalctl -u tv-display-tunnel.service.'
)

if [[ $mode == tunnel ]]; then
    configure_tunnel
    exit
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
    ca-certificates curl cage chromium chromium-sandbox dbus-user-session \
    fonts-liberation kbd libpam-systemd

apt_key=$(mktemp)
trap 'rm -f -- "$apt_key"' EXIT
curl --fail --silent --show-error --location --retry 3 \
    https://pkg.cloudflare.com/cloudflare-main.gpg -o "$apt_key"
install -m 0644 "$apt_key" /usr/share/keyrings/cloudflare-main.gpg
printf '%s\n' 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' \
    >/etc/apt/sources.list.d/cloudflared.list
apt-get update
apt-get install -y --no-install-recommends cloudflared

if ! id tv-kiosk >/dev/null 2>&1; then
    useradd --create-home --user-group --shell /usr/sbin/nologin tv-kiosk
fi
install -d -m 0755 "$config_dir" /usr/local/lib/tv-display
if [[ -n $kiosk_url || ! -f $config_dir/kiosk-url ]]; then
    printf '%s\n' "${kiosk_url:-about:blank}" >"$config_dir/kiosk-url"
    chmod 0644 "$config_dir/kiosk-url"
fi

install -m 0755 "$project_dir/system/kiosk-browser" /usr/local/lib/tv-display/kiosk-browser
install -m 0644 "$project_dir/system/tv-display.pam" /etc/pam.d/tv-display
install -m 0644 "$project_dir"/system/*.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable tv-display-kiosk.service
systemctl restart tv-display-kiosk.service
if [[ -s $config_dir/tunnel-token ]]; then
    systemctl try-restart tv-display-tunnel.service
else
    printf '%s\n' 'Run sudo bash install.sh --tunnel when the Cloudflare Tunnel token is ready.'
fi
