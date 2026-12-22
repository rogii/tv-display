import { api } from "./common.js";
import { locale, t } from "./localization.js";

const text = (id, value) => { document.getElementById(id).textContent = value; };
const format = timestamp => timestamp ? new Date(timestamp * 1000).toLocaleString(locale()) : t("Not recorded");
const preview = document.getElementById("display-screenshot");
const image = new Image();
const placeholder = document.getElementById("preview-placeholder");
const refresh = document.getElementById("refresh-preview");
let capture, rotation, busy = false;

async function showPreview() {
  if (busy) return;
  busy = true;
  refresh.disabled = true;
  try {
    const state = await api("/api/preview");
    text("hostname", state.hostname);
    text("layout-pushed", format(state.layout_pushed));
    text("last-checked", new Date().toLocaleString(locale()));
    text("captured-at", format(state.captured_at));
    if (state.captured_at && state.captured_at !== capture) {
      capture = state.captured_at;
      rotation = state.rotation;
      image.src = "/api/preview/image?t=" + capture;
    }
    if (!state.captured_at) {
      preview.hidden = true;
      placeholder.hidden = false;
      capture = undefined;
    }
    text("preview-status", !state.captured_at ? t("Screenshot not available. The TV needs capture support and a connected display.")
      : state.stale ? t("Showing the last captured screenshot; the TV has not refreshed it recently.") : t("Automatically refreshes every 30 seconds."));
  } catch {
    text("preview-status", t("Could not reach the TV. Any visible screenshot may be out of date."));
  } finally {
    refresh.disabled = false;
    busy = false;
  }
}
image.addEventListener("load", () => {
  if (!capture) return;
  const { naturalWidth, naturalHeight } = image;
  const sideways = rotation % 180 !== 0;
  preview.width = sideways ? naturalHeight : naturalWidth;
  preview.height = sideways ? naturalWidth : naturalHeight;
  const context = preview.getContext("2d");
  context.translate(preview.width / 2, preview.height / 2);
  context.rotate(-rotation * Math.PI / 180);
  context.drawImage(image, -naturalWidth / 2, -naturalHeight / 2);
  preview.hidden = false;
  placeholder.hidden = true;
});
image.addEventListener("error", () => {
  preview.hidden = true;
  placeholder.hidden = false;
  capture = undefined;
  text("preview-status", t("Screenshot could not be loaded."));
});
refresh.addEventListener("click", showPreview);
showPreview();
setInterval(showPreview, 30000);
