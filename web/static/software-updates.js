import { api, update } from "./common.js";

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
  queued: "Queued",
  downloading: "Downloading and verifying",
  installing: "Installing and checking services",
  recovering: "Restoring the previous version",
  installed: "Installed",
  rolled_back: "Rolled back",
  failed: "Update failed",
  unavailable: "Release unavailable",
};
let busy = false;

function releaseNotes() {
  notes.href = "https://github.com/rogii/tv-display/releases/tag/" + encodeURIComponent(releases.value);
}

function showUpdates(state) {
  const active = activePhases.includes(state.phase);
  installed.textContent = state.installed || "Source installation";
  channel.textContent = { production: "Production", dev: "Development" }[state.installed_channel] || "—";
  devBuild.hidden = state.installed_channel !== "dev";
  devToggle.checked = state.dev_enabled;
  devToggle.disabled = !state.dev_configured || active;
  devHelp.textContent = state.dev_configured
    ? "Choose and queue a release to change the installed version."
    : "Install a trusted dev release key on the Pi to use this option.";
  let message = "Set a trusted release key on the Pi to enable updates.";
  if (state.production_configured || state.dev_configured) {
    if (!state.production_configured && !state.dev_enabled) {
      message = "No production release key is installed.";
    } else if (state.check_failed) {
      message = "Could not check GitHub for releases.";
    } else if (!state.checked_at) {
      message = "Waiting for the first release check.";
    } else if (state.releases.length) {
      message = "A software update is available.";
    } else {
      message = "No newer releases are available.";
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
      new Option(channel === "dev" ? `${semver} (Dev)` : semver, tag)));
    if (state.releases.some(release => release.tag === selected)) releases.value = selected;
    releaseNotes();
  }
}

async function refreshUpdates() {
  if (busy) return;
  busy = true;
  try {
    showUpdates(await api("/api/software-updates"));
  } catch {
    const message = "Update status is temporarily unavailable.";
    if (status.textContent !== message) status.textContent = message;
  } finally {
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
    showUpdates(await update("/api/software-updates", { tag: releases.value }));
  } catch (failure) {
    error.textContent = failure.message;
  } finally {
    submit.disabled = false;
    busy = false;
  }
});

refreshUpdates();
setInterval(refreshUpdates, 4000);
