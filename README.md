# TV display

Turn a Raspberry Pi Zero 2 W into an HDMI web kiosk with a Cloudflare Tunnel for remote access. The installer uses Raspberry Pi OS Lite, Cage and Chromium.

## Install on the Pi

1. In Raspberry Pi Imager, choose **Raspberry Pi OS Lite (64-bit)** based on Debian Trixie. Set a hostname, configure 2.4 GHz Wi-Fi and enable SSH with your public key.
2. Boot with the TV connected over HDMI. Sign in with SSH and run the commands below.

   ```sh
   sudo apt-get update
   sudo apt-get install -y --no-install-recommends git
   git clone https://github.com/rogii/tv-display.git
   cd tv-display
   sudo bash install.sh
   sudo bash install.sh --admin-password
   ```

The kiosk starts immediately and at boot. A fresh install opens the local display at `http://127.0.0.1:8080/`. To point it directly at a different site, pass `--url 'https://example.com/'`. Updates retain an existing kiosk URL unless you pass `--url`.

## Admin and content

The admin app listens on `127.0.0.1:8081`. For local administration from another computer, open an SSH forward, then visit [localhost:8081](http://localhost:8081/).

```sh
ssh -N -L 8081:127.0.0.1:8081 your-user@your-pi.local
```

Sign in using the account set by `--admin-password`. Overview shows the Pi's uptime, memory and disk usage. Choose 0°, 90°, 180° or 270° to rotate the local playback page.

On the Content page, add a slideshow or website frame. Drag it to position it and pull its corner to resize it. The position and size fields offer the same controls numerically. A slideshow plays uploaded JPEG, PNG, GIF or WebP images in the selected order. A website frame uses a sandboxed iframe and requires a site that allows embedding. Select **Publish layout** to apply changes to the TV.

The layout and image library are stored in `/var/lib/tv-display/display.sqlite3`. Run `sudo bash install.sh --admin-password` again to change the login.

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
systemctl status tv-display-player.service tv-display-admin.service
systemctl status tv-display-tunnel.service
sudo journalctl -b -u tv-display-tunnel.service
```

After installation, reboot once and check that the TV returns to the configured page and Cloudflare reconnects.

Submit changes to `main` through a pull request.
