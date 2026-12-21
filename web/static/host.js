import { api, update } from "./common.js";

const notice = document.querySelector("#notice");
const rotations = [...document.querySelectorAll("#rotations button")];
const text = (id, value) => { document.getElementById(id).textContent = value; };

function bytes(value) {
  const unit = value >= 1024 ** 3 ? 1024 ** 3 : 1024 ** 2;
  return `${(value / unit).toFixed(1)} ${unit === 1024 ** 3 ? "GiB" : "MiB"}`;
}

async function showStatus() {
  try {
    const { hostname, uptime, memory, disk } = await api("/api/status");
    const days = Math.floor(uptime / 86400);
    const hours = Math.floor(uptime / 3600) % 24;
    const minutes = Math.floor(uptime / 60) % 60;
    text("hostname", hostname);
    text("uptime", days ? `${days}d ${hours}h ${minutes}m` : `${hours}h ${minutes}m`);
    text("memory-used", bytes(memory.used));
    text("memory-total", `of ${bytes(memory.total)}`);
    document.getElementById("memory-progress").value = 100 * memory.used / memory.total;
    text("disk-used", bytes(disk.used));
    text("disk-free", `${bytes(disk.free)} available of ${bytes(disk.total)}`);
    document.getElementById("disk-progress").value = 100 * disk.used / disk.total;
  } catch {
    text("hostname", "Host status unavailable");
  }
}

function showRotation(angle) {
  for (const button of rotations) {
    button.setAttribute("aria-pressed", String(Number(button.value) === angle));
    button.disabled = false;
  }
}

async function loadRotation() {
  try {
    showRotation((await api("/api/layout")).rotation);
  } catch (error) {
    notice.textContent = error.message;
    notice.classList.add("error");
  }
}

for (const button of rotations) {
  button.addEventListener("click", async () => {
    for (const item of rotations) item.disabled = true;
    notice.classList.remove("error");
    notice.textContent = "Applying rotation…";
    try {
      showRotation((await update("/api/rotation", { rotation: Number(button.value) })).rotation);
      notice.textContent = "Rotation saved.";
    } catch (error) {
      notice.textContent = error.message;
      notice.classList.add("error");
      for (const item of rotations) item.disabled = false;
    }
  });
}

showStatus();
loadRotation();
setInterval(showStatus, 15000);

async function showHistory() {
  try {
    const { samples, now, interval, duration } = await api("/api/host/history");
    const slots = Math.ceil(duration / interval);
    const end = Math.floor(now / interval) * interval;
    const start = end - (slots - 1) * interval;
    const byTime = new Map(samples.map(sample => [sample.timestamp, sample]));
    for (const key of ["cpu", "memory", "disk", "temperature"]) {
      const chart = document.getElementById(key + "-chart");
      const suffix = key === "temperature" ? "°C" : "%";
      const values = samples.map(sample => sample[key]).filter(value => value != null);
      const maximum = key === "temperature" ? Math.max(100, Math.ceil(Math.max(0, ...values) / 10) * 10) : 100;
      text(key + "-scale", maximum + suffix);
      const bars = Array.from({ length: slots }, (_, index) => {
        const sample = byTime.get(start + index * interval);
        const value = sample?.[key];
        const bar = document.createElement("span");
        if (value != null) {
          bar.style.setProperty("--bar-height", Math.max(1, Math.min(100, 100 * value / maximum)) + "%");
          bar.title = new Date(sample.timestamp * 1000).toLocaleTimeString() + " · " + value + suffix;
          bar.className = "history-bar";
        }
        return bar;
      });
      chart.replaceChildren(...bars);
      const latest = samples.at(-1)?.[key];
      text(key + "-latest", latest == null ? "—" : latest + suffix);
      chart.setAttribute("aria-label", key + " history, " + values.length + " samples, latest " +
        (latest == null ? "unavailable" : latest + suffix) + ", scale 0–" + maximum + suffix);
    }
    text("history-status", !samples.length ? "No samples yet. History requires the updated host installation."
      : now - samples.at(-1).timestamp > 180 ? "Host metric collection has not updated recently." : "");
  } catch {
    text("history-status", "Host metric history is temporarily unavailable.");
  }
}

const powerDialog = document.getElementById("power-dialog");
const powerButtons = [...document.querySelectorAll("[data-power]")];
let powerAction;
for (const button of powerButtons) {
  button.addEventListener("click", () => {
    powerAction = button.dataset.power;
    const shutdown = powerAction === "poweroff";
    text("power-title", shutdown ? "Shut down this host?" : "Restart this host?");
    text("power-description", shutdown
      ? "The TV display and admin connection will stop. You may need physical access to turn it on again."
      : "Playback and the admin connection will be interrupted until the host restarts.");
    powerDialog.returnValue = "";
    powerDialog.showModal();
  });
}
powerDialog.addEventListener("close", async () => {
  if (powerDialog.returnValue !== "confirm") return;
  for (const button of powerButtons) button.disabled = true;
  text("power-status", "Sending power request…");
  try {
    await api("/api/host/power", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: powerAction }) });
    text("power-status", powerAction === "poweroff" ? "Shutdown requested." : "Restart requested.");
  } catch (error) {
    text("power-status", error.message + " The host may be disconnecting; check its status.");
  } finally {
    for (const button of powerButtons) button.disabled = false;
  }
});
showHistory();
setInterval(showHistory, 60000);
