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

The installer installs the connector independently of the kiosk. For private SSH administration, create a **remotely managed Cloudflare Tunnel** and a **self-hosted Cloudflare Access application** for a hostname on your Cloudflare domain. Set an Allow policy limited to the identities that should have SSH access. Add a published application route for the same hostname with service type **SSH** and destination `127.0.0.1:22`. Use the Pi's existing SSH user and key. [Cloudflare's SSH tunnel instructions](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/use-cases/ssh/ssh-cloudflared-authentication/)

On the Pi, run the command below and paste only the tunnel token from the dashboard when prompted. The prompt hides the token. The installer stores it in a root-only file and passes it to the connector through a systemd credential. Run the same command again when rotating the token. [Cloudflare's tunnel token instructions](https://developers.cloudflare.com/tunnel/reference/tunnel-tokens/)

```sh
sudo bash install.sh --tunnel
```

Once Cloudflare reports a healthy connector, install `cloudflared` on your administration computer and connect using the published hostname.

```sh
ssh -o 'ProxyCommand=cloudflared access ssh --hostname %h' your-user@ssh.example.com
```

Test from outside the Pi's network. The kiosk URL and the Cloudflare hostname are configured independently.

## Check the services

```sh
systemctl status tv-display-kiosk.service
sudo journalctl -b -u tv-display-kiosk.service
systemctl status tv-display-tunnel.service
sudo journalctl -b -u tv-display-tunnel.service
```

After installation, reboot once and check that the TV returns to the configured page and Cloudflare reconnects.

Submit changes to `main` through a pull request.
