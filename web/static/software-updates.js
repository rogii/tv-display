import { api, update } from "./common.js";
import { t } from "./localization.js";

const installed = document.querySelector("#installed-release");
const channel = document.querySelector("#release-channel");
const devBuild = document.querySelector("#dev-build-tag");
const devToggle = document.querySelector("#include-dev-releases");
const devHelp = document.querySelector("#dev-release-help");
const status = document.querySelector("#update-status");
const form = document.querySelector("#software-update-form");
const releases = document.querySelector("#available-releases");
const notes = document.querySelector("#release-notes");
const error = document.querySelector("#update-error");
const activePhases = ["queued", "downloading", "installing", "recovering"];
const phaseLabels = {
  queued: t("Queued"),
  downloading: t("Downloading and verifying"),
  installing: t("Installing and checking services"),
  recovering: t("Restoring the previous version"),
  installed: t("Installed"),
  rolled_back: t("Rolled back"),
  failed: t("Update failed"),
  unavailable: t("Release unavailable"),
};
let busy = false;
let observedRequest;
let latestState;
const dialog = document.getElementById("update-dialog");
const viewUpdate = document.getElementById("view-update");
viewUpdate.addEventListener("click", () => {
  if (!dialog.open) dialog.showModal();
  showInstallation(latestState);
});
const target = document.getElementById("update-target");
const progress = document.getElementById("update-progress");
const detail = document.getElementById("update-detail");
const steps = [...dialog.querySelectorAll(".update-steps li")];
document.getElementById("close-update").addEventListener("click", () => dialog.close());

function showInstallation(state) {
  const active = activePhases.includes(state.phase);
  if (active && observedRequest !== state.request_id) {
    observedRequest = state.request_id;
    if (!dialog.open) dialog.showModal();
  }
  if (!dialog.open) return;
  const stage = { queued: 1, downloading: 2, installing: 3, installed: 4 }[state.phase];
  target.textContent = state.target ? t("Target version: {version}", { version: state.target }) : t("Selected release");
  if (stage == null) progress.removeAttribute("value");
  else progress.value = stage;
  progress.hidden = !active && state.phase !== "installed";
  for (const [index, step] of steps.entries()) {
    step.classList.toggle("step-complete", stage != null && (index + 1 < stage || state.phase === "installed"));
    step.classList.toggle("step-current", index + 1 === stage && active);
  }
  detail.textContent = phaseLabels[state.phase] || t("Waiting for updater…");
  if (active) detail.textContent += ". " + t("The admin connection may briefly restart.");
}

function releaseNotes() {
  notes.hidden = !releases.value;
  if (releases.value) notes.href = "https://github.com/rogii/tv-display/releases/tag/" + encodeURIComponent(releases.value);
  else notes.removeAttribute("href");
}

function showUpdates(state) {
  const active = activePhases.includes(state.phase);
  latestState = state;
  viewUpdate.hidden = !phaseLabels[state.phase];
  showInstallation(state);
  installed.textContent = state.installed || t("Source installation");
  channel.textContent = { production: t("Production"), dev: t("Development") }[state.installed_channel] || "—";
  devBuild.hidden = state.installed_channel !== "dev";
  devToggle.checked = state.dev_enabled;
  devToggle.disabled = !state.dev_configured || active;
  devHelp.textContent = state.dev_configured
    ? t("Choose a release to change the installed version.")
    : t("Install a trusted dev release key on the Pi to use this option.");
  let message = t("Set a trusted release key on the Pi to enable updates.");
  if (state.production_configured || state.dev_configured) {
    if (!state.production_configured && !state.dev_enabled) {
      message = t("No production release key is installed.");
    } else if (state.check_failed) {
      message = t("Could not check GitHub for releases.");
    } else if (!state.checked_at) {
      message = t("Waiting for the first release check.");
    } else if (state.releases.length) {
      message = t("A software update is available.");
    } else {
      message = t("No newer releases are available.");
    }
    const phase = phaseLabels[state.phase];
    if (phase) {
      const outcome = state.target ? `${phase} · ${state.target}` : phase;
      message = active ? outcome : `${outcome}. ${message}`;
    }
  }
  if (status.textContent !== message) status.textContent = message;
  form.hidden = !state.releases.length || active;
  if (releases.options.length !== state.releases.length ||
      state.releases.some((release, index) => release.tag !== releases.options[index].value)) {
    const selected = releases.value;
    releases.replaceChildren(...state.releases.map(({ semver, channel, tag }) =>
      new Option(channel === "dev" ? t("{version} (Dev)", { version: semver }) : semver, tag)));
    if (state.releases.some(release => release.tag === selected)) releases.value = selected;
    else if (releases.options.length) releases.selectedIndex = 0;
    releaseNotes();
  }
}

async function refreshUpdates() {
  if (busy) return;
  busy = true;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    showUpdates(await api("/api/software-updates", { signal: controller.signal }));
  } catch {
    const message = t("Update status is temporarily unavailable.");
    if (dialog.open) detail.textContent = t("Connection lost. Waiting for the updater and admin service to return…");
    if (status.textContent !== message) status.textContent = message;
  } finally {
    clearTimeout(timer);
    busy = false;
  }
}

releases.addEventListener("change", releaseNotes);
devToggle.addEventListener("change", async () => {
  if (busy) {
    devToggle.checked = !devToggle.checked;
    return;
  }
  busy = true;
  devToggle.disabled = true;
  error.textContent = "";
  try {
    showUpdates(await update("/api/software-updates/preferences", { dev: devToggle.checked }));
  } catch (failure) {
    error.textContent = failure.message;
    devToggle.checked = !devToggle.checked;
    devToggle.disabled = false;
  } finally {
    busy = false;
  }
});
form.addEventListener("submit", async event => {
  event.preventDefault();
  if (busy) return;
  busy = true;
  const submit = form.querySelector("button");
  submit.disabled = true;
  error.textContent = "";
  try {
    const state = await update("/api/software-updates", { tag: releases.value });
    if (!dialog.open) dialog.showModal();
    showUpdates(state);
  } catch (failure) {
    error.textContent = failure.message;
  } finally {
    submit.disabled = false;
    busy = false;
  }
});

refreshUpdates();
setInterval(refreshUpdates, 4000);
