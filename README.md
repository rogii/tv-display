# TV display

Turn a Raspberry Pi Zero 2 W into an HDMI web kiosk with private remote administration through Tailscale Serve. The installer uses Raspberry Pi OS Lite, Cage and Cog.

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

The kiosk starts immediately and at boot. A fresh install opens the local display at `http://127.0.0.1:8080/`. To point it directly at a different site, pass `--url 'https://example.com/'`. Reinstalling retains an existing kiosk URL unless you pass `--url`.

## Administration overview and host

**Overview** shows the last HDMI screenshot captured by the Wayland kiosk (half resolution, every 30 seconds), its capture time, and the last recorded layout publication. The preview compensates for screen rotation to show the content upright. Refreshing the preview fetches the latest cached capture; it does not restart playback. Screenshots are held in memory under the kiosk runtime directory and are accessible through the authenticated admin interface. The publication timestamp is recorded on the next successful layout or rotation change after upgrading.

The kiosk keeps the last successful screenshot during a capture failure and retries automatically. New still raster uploads are limited to 1920 × 1080 pixels in landscape or 1080 × 1920 in portrait. On hosts with up to 512 MiB of RAM, playback uses smaller versions of oversized still images and displays the first frame of animations whose decoded frames would exceed 32 MiB. The editor and layout exports use the stored library versions.

**Host** contains uptime, memory and disk usage, three hours of CPU, memory, disk and CPU temperature history sampled once per minute, screen rotation, power controls, and software releases. History starts accumulating once the updated admin service starts, even without an open admin page. Missing samples appear as gaps. Restart and shutdown require confirmation; shutdown may require physical access to power the Pi back on.

Under **Host → Language**, choose English or Swedish and select **Save language**. The setting is stored on the Pi and controls the admin interface and TV playback. Swedish calendar dates use Swedish weekday and month names, day before month, and 24-hour times. Calendar event titles and frame names come from your content, and each calendar uses its configured time zone.

Run the current installer on an existing Pi to install the screenshot capture utility, restricted preview group, updated system services and narrowly scoped logind power policy. Installing a signed application release alone does not install these system components. If a local kiosk unit override bypasses `system/kiosk-browser`, reconcile it with the installer-managed launcher to enable capture. The Overview reports unavailable or stale captures rather than substituting a simulated layout.

## Software updates

Obtain the trusted release public key for your channel from the release operator. Enable updates on a new or existing Pi from a current checkout.

```sh
sudo bash install.sh --release-key /path/to/release-public.pem
```

The installer registers the production key by default. To trust the dev channel, run it with `--channel dev` and the trusted dev public key. You can enroll both keys on the same display. The installer stores each key separately under `/etc/tv-display` and preserves them when you rerun setup.

```sh
sudo bash install.sh --channel dev --release-key /path/to/dev-release-public.pem
```

The public key for this repository's dev signing environment is available in [device-updates/keys/dev-release-public.pem](device-updates/keys/dev-release-public.pem).

On **Host → Software updates**, check the installed version, select a release and choose **Install selected release**. The Pi checks GitHub for releases every five minutes and picks up queued updates within roughly 20 seconds when idle. **Release notes** links to the selected GitHub release. The installation dialog follows the updater’s queued, downloading, installing, and completed or failed states; it may temporarily lose its connection during a service restart. The header displays the installed version, an update arrow when an eligible release is available, and the admin connection status.

Enable **Show dev releases** on Host to include dev builds in the release list when a dev key is installed. Once the updater discovers a published production release, it excludes dev builds for that version and older versions. For example, production 1.1.0 supersedes 1.1.0-rc.12 and leaves 1.1.1-rc.1 eligible. Re-run the installer on an existing Pi to update its background updater to enforce this rule. The toggle starts enabled on a display first enrolled in dev. The admin header shows a **Dev build** tag while a dev version is running. To switch back, turn off the toggle and queue a production release. The last successfully installed production release is eligible again when it is still the display's highest production sequence.

The Pi verifies the archive signature against its installed public key and matches the signed version and channel to the selected release. It then switches application directories and checks the player, admin when configured, and kiosk services. After a failed health check or interrupted activation, it restores the previous application. A rolled-back activation consumes its release sequence. Publish a fix with a higher sequence to try again.

The layout, fonts, media, admin login, Tailscale configuration and kiosk URL live outside the release directories. The local installer maintains system services, OS dependencies and the updater itself. Re-running it on a Pi with a signed application preserves the installed application. Keep database changes compatible with the previous release so the restored application can read existing content.

### Start a new Pi from a signed release

Download `tv-<sequence>.zip` and its `.zip.sig` from the chosen GitHub release. The example installs production sequence 1 from a directory containing both downloads and the public key obtained from the release operator. [GitHub releases](https://github.com/rogii/tv-display/releases)

```sh
sudo apt-get install -y --no-install-recommends openssl unzip
setup_dir=$(mktemp -d)
openssl dgst -sha256 -verify release-public.pem -signature tv-1.zip.sig tv-1.zip &&
  unzip tv-1.zip -d "$setup_dir" &&
  sudo bash "$setup_dir/install.sh" --release-key release-public.pem
```

For a dev archive, include `--channel dev` in the installer command. Then use the extracted installer with `--admin-password` and `--tailscale` as in the source installation. On an enrolled Pi, select the desired signed release in Host.

### Build and publish releases

In GitHub, create the `device-release-dev` and `device-release-production` environments. Give each a distinct `TV_DISPLAY_RELEASE_PRIVATE_KEY` secret with a PEM signing key and a `TV_DISPLAY_RELEASE_PUBLIC_KEY_SHA256` variable with the SHA-256 fingerprint of the DER-encoded public key. Configure required reviewers for production and limit which branches may sign in each environment. Keep the signing private keys off the Pis.

```sh
umask 077
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out release-private.pem
openssl pkey -in release-private.pem -pubout -out release-public.pem
openssl pkey -pubin -in release-public.pem -outform DER | openssl dgst -sha256
```

Run **Actions → Device releases → Run workflow** and enter the channel, increasing sequence and semantic version. Use a prerelease label such as `1.0.0-rc.1` for dev and a stable label such as `1.0.0` for production. The channels track independent sequences. Test the dev release on a Pi and use the same commit SHA when signing production from `main`. GitHub publishes the signed assets and generated release notes under `device-<channel>-tv-<sequence>-v<version>`.

To package a committed revision locally, use the same builder with the appropriate channel key.

```sh
python3 device-updates/build-release.py 1 HEAD /path/to/release-private.pem tv-1.zip \
  --channel dev --semver 1.0.0-rc.1
```

## Admin and content

The admin app listens on `127.0.0.1:8081`. For local administration from another computer, open an SSH forward, then visit [localhost:8081](http://localhost:8081/).

```sh
ssh -N -L 8081:127.0.0.1:8081 your-user@your-pi.local
```

Sign in using the account set by `--admin-password`. Overview shows the current HDMI screenshot. On Host, choose 0°, 90°, 180° or 270° to rotate the local playback page.

On **Content**, add an image, slideshow, website, calendar or text frame. Drag frames to position them and use the corner handle to resize them. Use the round handle to rotate a frame. The inspector also has numeric controls. Drag a frame past an edge or use a negative position to show only part of its content. The editor dims the area beyond the TV, where the player clips the frame. The frame list shows the order from front to back. Select a name to edit that frame, or use its arrows to move it one layer at a time. **Bring to front** and **Send to back** move the selected frame directly to either end.

**File browser** lists uploads in separate Logos, Backgrounds and Slideshows folders. Image frames use Logos. Uploads stay in the folder for the control used to add them. Files used by a saved or published layout are locked against deletion. The browser also protects files in the open editor layout. To free a locked file, remove it from each listed layout and save or publish the change.

Upload SVG, PNG, JPEG, GIF or WebP images. SVG artwork should be self-contained. Choose **Fit** to show the full image or **Fill** to cover the frame. Slideshows play images in the selected order. A website frame uses a sandboxed iframe and requires a site that allows embedding. Set its refresh interval to 0 to disable the timer or 5–86,400 seconds for automatic reloads.

Text frames support font, size and color controls. **Upload font** adds a TTF, OTF, WOFF or WOFF2 font to the library after validation on the Pi. Use **System field** and **Insert field** to place the installed software version, hostname, primary IP address, uptime or HDMI resolution in text. The player resolves these fields on the Pi displaying the layout.

Add a **Calendar** frame and set a private HTTPS or `webcal://` iCalendar subscription link from the HTTPS admin page or an SSH forward. Choose the look-ahead window, maximum number of events, refresh interval and time zone, then publish. The Pi refreshes published calendars in the background while the player is open. If a refresh fails, playback uses the last successful sync, including after a Pi restart. Layout ZIPs carry the frame settings. Set the subscription link again on the destination Pi.

Set the font, color and size independently for the date and time and the event title. Adjust the date column width, column and row gaps, heading visibility and title wrapping. The editor previews the appearance with sample events. Enter a keyword to hide events whose titles contain it, regardless of capitalization. Hidden events are excluded before the maximum event count is applied.

On an existing Pi, install the calendar packages once with `sudo apt-get install python3-icalendar python3-recurring-ical-events`, or rerun the updated installer. New installations include these packages. [Debian calendar recurrence package](https://packages.debian.org/trixie/python3-recurring-ical-events)

The editor uses the active HDMI mode and applies screen rotation to the canvas proportions. It uses 16:9 when no TV is detected. Under **Display background**, choose a solid color or an image behind the frames.

Enter a name and choose **Save layout** to keep an editable copy on the Pi. Select it from **Saved layout** and choose **Restore** to load it into the editor. **Export ZIP** packages the current editor layout, including its rotation and all referenced uploaded images and fonts. Choose **Import ZIP** on another Pi to load the layout and its assets. Built-in fonts are installed with the app, and website frames keep their URLs. Choose **Publish layout** to apply any edited, restored or imported layout to the TV.

Published and saved layouts, images and uploaded fonts are stored in `/var/lib/tv-display/display.sqlite3`. Run `sudo bash install.sh --admin-password` again to change the login.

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
systemctl status tv-display-updater.timer
sudo journalctl -u tv-display-updater.service
systemctl status tailscaled.service
tailscale status
sudo tailscale serve status
```

After installation, reboot once and check that the TV returns to the configured page and the Tailscale address still opens the admin login.

Submit changes to `main` through a pull request.
