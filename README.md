# TV display

Turn a Raspberry Pi Zero 2 W into an HDMI web kiosk with a Cloudflare Tunnel for remote access. The installer uses Raspberry Pi OS Lite, Cage and Chromium.

## Install on the Pi

1. In Raspberry Pi Imager, choose **Raspberry Pi OS Lite (64-bit)** based on Debian Trixie. Set a hostname, configure 2.4 GHz Wi-Fi and enable SSH with your public key.
2. Boot with the TV connected over HDMI. Sign in with SSH and run the commands below, substituting the page you want to display.

   ```sh
   sudo apt-get update
   sudo apt-get install -y --no-install-recommends git
   git clone https://github.com/rogii/tv-display.git
   cd tv-display
   sudo bash install.sh --url 'https://example.com/'
   ```

The kiosk starts immediately and at boot. Omit `--url` to install with a blank screen, or run the same command with a new URL to change what the TV displays. The URL is stored in `/etc/tv-display/kiosk-url`. Use a URL without embedded credentials.

## Remote access through Cloudflare

The kiosk loads the display service directly. If it runs on the Pi, use its loopback URL, such as `http://127.0.0.1:8080/`. On the Pi, bind both web services to loopback so the connector can reach them and they stay off the LAN.

1. In Cloudflare Zero Trust, create self-hosted **Access** applications for the admin and display debug hostnames. Give both an Allow policy limited to the administrators who need access.
2. Create a **remotely managed Cloudflare Tunnel**. Add one published application route for each Access hostname, pointing to its own local HTTP origin. For example, use `http://127.0.0.1:8081` for the admin service and `http://127.0.0.1:8080` for the display service. Enable **Protect with Access** for each route using its Access application. [Cloudflare's self-hosted application instructions](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/)

On an interactive first install, enter the Tunnel ID from the Cloudflare dashboard or press Enter to configure it later. The installer then prompts for the matching tunnel token with input hidden. It stores the token in a root-only file, passes it through a systemd credential, and enables the connector service at boot. To configure the tunnel later or rotate its token, run the command below. [Cloudflare's tunnel token instructions](https://developers.cloudflare.com/tunnel/reference/tunnel-tokens/)

```sh
sudo bash install.sh --tunnel
```

Once Cloudflare reports a healthy connector, open both hostnames in a fresh browser session from outside the Pi's network. Each should require Cloudflare Access sign-in. After signing in, check that each hostname opens its intended service and that the TV can still load the local display URL on its own.

## Check the services

```sh
systemctl status tv-display-kiosk.service
sudo journalctl -b -u tv-display-kiosk.service
systemctl status tv-display-tunnel.service
sudo journalctl -b -u tv-display-tunnel.service
```

After installation, reboot once and check that the TV returns to the configured page and Cloudflare reconnects.

Submit changes to `main` through a pull request.
