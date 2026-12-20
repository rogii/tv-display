# TV display

Turn a Raspberry Pi Zero 2 W into an HDMI web kiosk with private remote administration through Tailscale Serve. The installer uses Raspberry Pi OS Lite, Cage and Chromium.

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
   sudo bash install.sh --tailscale
   ```

The kiosk starts immediately and at boot. A fresh install opens the local display at `http://127.0.0.1:8080/`. To point it directly at a different site, pass `--url 'https://example.com/'`. Updates retain an existing kiosk URL unless you pass `--url`.

## Admin and content

The admin app listens on `127.0.0.1:8081`. For local administration from another computer, open an SSH forward, then visit [localhost:8081](http://localhost:8081/).

```sh
ssh -N -L 8081:127.0.0.1:8081 your-user@your-pi.local
```

Sign in using the account set by `--admin-password`. Overview shows the Pi's uptime, memory and disk usage. Choose 0°, 90°, 180° or 270° to rotate the local playback page.

On the Content page, add a slideshow or website frame. Drag it to position it and pull its corner to resize it. The position and size fields offer the same controls numerically. A slideshow plays uploaded JPEG, PNG, GIF or WebP images in the selected order. A website frame uses a sandboxed iframe and requires a site that allows embedding. Select **Publish layout** to apply changes to the TV.

Drag the rotation handle on a selected frame or enter **Rotation (°)** in Frame settings. Use **Text** to add a caption or message, pick a font and text color, and set the font size as a percentage of the display height. **Upload font** adds a TTF, OTF, WOFF or WOFF2 font to the library after validation on the Pi.

The editor locks the canvas to the active HDMI mode and accounts for screen rotation. It uses 16:9 when no TV is detected. Under **Display background**, choose a solid color or upload or select an image to fill the screen behind the frames. Background changes go live when you publish the layout.

The layout and image library are stored in `/var/lib/tv-display/display.sqlite3`. Run `sudo bash install.sh --admin-password` again to change the login.

## Remote access through Tailscale

Create a Tailscale account and join its tailnet from the computer or phone you use for administration. On the Pi, run the command below. If Tailscale prints a sign-in link, open it and approve the Pi in the same tailnet. If it asks you to enable HTTPS certificates, approve HTTPS for Serve. [Tailscale quickstart](https://tailscale.com/docs/how-to/quickstart) · [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)

```sh
sudo bash install.sh --tailscale
```

Open the printed HTTPS address from a device connected to your tailnet, then use the admin login you created on the Pi. Serve proxies only the admin app at `127.0.0.1:8081` and resumes after reboot. The TV loads the display directly on the Pi. To verify remote access, switch your admin device to a different network, keep Tailscale connected, and sign in at the same HTTPS address.

## Check the services

```sh
systemctl status tv-display-kiosk.service
sudo journalctl -b -u tv-display-kiosk.service
systemctl status tv-display-player.service tv-display-admin.service
systemctl status tailscaled.service
tailscale status
sudo tailscale serve status
```

After installation, reboot once and check that the TV returns to the configured page and the Tailscale address still opens the admin login.

Submit changes to `main` through a pull request.
