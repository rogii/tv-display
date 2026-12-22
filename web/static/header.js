import { api } from "./common.js";

async function refreshHeader() {
  const connection = document.getElementById("connection-status");
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const state = await api("/api/software-updates", { signal: controller.signal });
    document.getElementById("build-version").textContent = state.installed || "Source";
    document.getElementById("dev-build-tag").hidden = state.installed_channel !== "dev";
    document.getElementById("update-available").hidden = !state.releases.length;
    connection.dataset.state = "connected";
    if (connection.textContent !== "Connected") connection.textContent = "Connected";
  } catch {
    connection.dataset.state = "disconnected";
    if (connection.textContent !== "Disconnected") connection.textContent = "Disconnected";
  } finally {
    clearTimeout(timer);
    setTimeout(refreshHeader, 5000);
  }
}
refreshHeader();
