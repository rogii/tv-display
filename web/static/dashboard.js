import { api } from "./common.js";

const text = (id, value) => { document.getElementById(id).textContent = value; };
const format = timestamp => timestamp ? new Date(timestamp * 1000).toLocaleString() : "Not recorded";
const image = document.getElementById("display-screenshot");
const placeholder = document.getElementById("preview-placeholder");
const refresh = document.getElementById("refresh-preview");
let capture, busy = false;

async function showPreview() {
  if (busy) return;
  busy = true;
  refresh.disabled = true;
  try {
    const state = await api("/api/preview");
    text("hostname", state.hostname);
    text("layout-pushed", format(state.layout_pushed));
    text("last-checked", new Date().toLocaleString());
    text("captured-at", format(state.captured_at));
    if (state.captured_at && state.captured_at !== capture) {
      image.src = "/api/preview/image?t=" + state.captured_at;
      capture = state.captured_at;
    }
    if (!state.captured_at) {
      image.hidden = true;
      placeholder.hidden = false;
      capture = undefined;
    }
    text("preview-status", !state.captured_at ? "Screenshot not available. The TV needs capture support and a connected display."
      : state.stale ? "Showing the last captured screenshot; the TV has not refreshed it recently." : "Automatically refreshes every 30 seconds.");
  } catch {
    text("preview-status", "Could not reach the TV. Any visible screenshot may be out of date.");
  } finally {
    refresh.disabled = false;
    busy = false;
  }
}
image.addEventListener("load", () => { image.hidden = false; placeholder.hidden = true; });
image.addEventListener("error", () => {
  image.hidden = true;
  placeholder.hidden = false;
  capture = undefined;
  text("preview-status", "Screenshot could not be loaded.");
});
refresh.addEventListener("click", showPreview);
showPreview();
setInterval(showPreview, 30000);
