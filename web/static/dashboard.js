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
