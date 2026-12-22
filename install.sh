#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage:
  sudo bash install.sh [--url URL] [--release-key PEM [--channel production|dev]]
                                    Install or update the kiosk and Tailscale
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
release_key=
channel=
if [[ $# -eq 1 ]]; then
    case "$1" in
        --help|-h) usage; exit 0 ;;
        --tailscale) mode='tailscale'; shift ;;
        --admin-password) mode='admin'; shift ;;
    esac
fi
while [[ $# -gt 0 ]]; do
    [[ $# -ge 2 && -n $2 ]] || fail "Pass a value after $1."
    case "$1" in
        --url)
            kiosk_url=$2
            url_pattern='^https?://[^/[:space:][:cntrl:]]+[^[:space:][:cntrl:]]*$'
            [[ $kiosk_url =~ $url_pattern ]] || fail 'Use an HTTP or HTTPS URL without whitespace.'
            ;;
        --release-key) release_key=$2 ;;
        --channel) channel=$2 ;;
        *) fail 'Unexpected arguments. See --help.' ;;
    esac
    shift 2
done
[[ -z $channel || -n $release_key ]] || fail 'Use --channel with --release-key.'
case "$channel" in
    ''|dev|production) ;;
    *) fail 'Use the dev or production channel.' ;;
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
app_dir=/usr/local/lib/tv-display
updater_dir=/usr/local/lib/tv-display-updater
update_state=/var/lib/tv-display-updater

configure_admin() {
    /usr/bin/python3 "$admin_script"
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
    admin_script="$app_dir/current/web/configure_admin.py"
    if [[ ! -f $admin_script ]]; then
        admin_script="$app_dir/web/configure_admin.py"
    fi
    [[ -f $admin_script ]] || fail 'Run the installer first.'
    configure_admin
    exit
fi

install -d -m 0755 "$config_dir" "$app_dir/releases" "$updater_dir" "$update_state"
exec 9>"$update_state/lock"
flock -n 9 || fail 'A software update is running. Try again after it completes.'
/usr/bin/python3 - "$update_state/status.json" <<'PY'
import json
from pathlib import Path
import sys

status = Path(sys.argv[1])
if status.exists() and json.loads(status.read_text()).get("previous"):
    sys.exit("The updater must finish restoring the previous release before setup can continue.")
PY

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
    ca-certificates curl cage cog dbus-user-session \
    fonts-dejavu-core fonts-lato fonts-liberation grim gunicorn kbd libgl1-mesa-dri libpam-systemd \
    openssl opentype-sanitizer polkitd python3-flask python3-icalendar python3-pil python3-recurring-ical-events wayland-utils

apt_stage=$(mktemp -d)
app_stage=
trap 'rm -rf -- "$apt_stage"; if [[ -n $app_stage ]]; then rm -rf -- "$app_stage"; fi' EXIT
if [[ -n $release_key ]]; then
    channel=${channel:-production}
    installed_key="$config_dir/release-$channel-public.pem"
    openssl pkey -pubin -in "$release_key" -pubout -out "$apt_stage/release-public.pem"
    printf '{"channel":"%s"}\n' "$channel" > "$apt_stage/updates.json"
    if [[ -f $installed_key ]]; then
        cmp -s "$apt_stage/release-public.pem" "$installed_key" ||
            fail "This display is already configured with a different $channel release key."
    fi
fi
if [[ -f $project_dir/release.json ]]; then
    /usr/bin/python3 - "$project_dir/release.json" "$channel" "$config_dir" <<'PY'
import json
from pathlib import Path
import sys

release = json.loads(Path(sys.argv[1]).read_text())
channel = release.get("channel")
if channel not in ("dev", "production") or (
    sys.argv[2] != channel and not (Path(sys.argv[3]) / f"release-{channel}-public.pem").is_file()
):
    sys.exit("Set --release-key for the signed archive's release channel.")
PY
fi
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
if ! getent group tv-preview >/dev/null; then
    groupadd --system tv-preview
fi
bash "$project_dir/system/install-cursor-theme" "$config_dir"
if [[ -n $kiosk_url || ! -f $config_dir/kiosk-url ]]; then
    printf '%s\n' "${kiosk_url:-http://127.0.0.1:8080/}" >"$config_dir/kiosk-url"
    chmod 0644 "$config_dir/kiosk-url"
fi

# Preserve an installed signed application when maintaining its base OS setup.
if [[ ! -f $app_dir/current/release.json ]]; then
    app_stage=$(mktemp -d "$app_dir/releases/app-XXXXXXXX")
    chmod 0755 "$app_stage"
    web_dir="$app_stage/web"
    install -d -m 0755 "$app_stage/system" "$web_dir/templates" "$web_dir/static"
    install -m 0755 "$project_dir/system/kiosk-browser" "$app_stage/system/"
    install -m 0644 "$project_dir"/web/*.py "$web_dir/"
    install -m 0644 "$project_dir"/web/templates/*.html "$web_dir/templates/"
    install -m 0644 "$project_dir"/web/static/* "$web_dir/static/"
    if [[ -f $project_dir/release.json ]]; then
        [[ ! -e $update_state/status.json ]] ||
            fail 'Use the admin update controls to move an enrolled display to a signed release.'
        install -m 0644 "$project_dir/release.json" "$app_stage/"
    fi
    ln -sfn "releases/${app_stage##*/}" "$app_dir/.current-next"
    mv -Tf "$app_dir/.current-next" "$app_dir/current"
    app_stage=
fi
install -m 0644 "$project_dir/device-updates/updater.py" "$project_dir/web/release_policy.py" "$updater_dir/"
if [[ ! -d /etc/polkit-1/rules.d ]]; then
    install -d -m 0755 /etc/polkit-1/rules.d
fi
install -m 0644 "$project_dir/system/49-tv-display-power.rules" /etc/polkit-1/rules.d/
install -m 0644 "$project_dir/system/tv-display.pam" /etc/pam.d/tv-display
install -m 0644 "$project_dir"/system/*.service /etc/systemd/system/
install -m 0644 "$project_dir/system/tv-display-updater.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable tv-display-player.service tv-display-admin.service tv-display-kiosk.service
systemctl restart tv-display-player.service
systemctl restart tv-display-kiosk.service
if [[ -f $config_dir/admin-auth.json ]]; then
    systemctl restart tv-display-admin.service
else
    printf '%s\n' 'Run sudo bash install.sh --admin-password to create the administrator login.'
fi
if [[ -n $release_key ]]; then
    install -m 0644 "$apt_stage/release-public.pem" "$installed_key.next"
    mv -Tf "$installed_key.next" "$installed_key"
    if [[ ! -f $config_dir/updates.json ]]; then
        install -m 0644 "$apt_stage/updates.json" "$config_dir/updates.json.next"
        mv -Tf "$config_dir/updates.json.next" "$config_dir/updates.json"
    fi
fi
if [[ -f $config_dir/updates.json ]]; then
    flock -u 9
    systemctl enable --now tv-display-updater.timer
fi
printf '%s\n' 'Run sudo bash install.sh --tailscale to enable private remote access to the admin page.'
