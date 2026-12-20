import { api, update, paintBackground, placeFrame } from "./common.js";

const byId = (id) => document.getElementById(id);
const canvas = byId("canvas");
const inspector = byId("settings");
const publish = byId("publish");
const addButtons = [...document.querySelectorAll("[data-add]")];
const geometry = [...document.querySelectorAll("[data-geometry]")];
const frameElements = new Map();
let frames = [];
let library = new Map();
let background;
let selected = null;
let revision;
let dirty = false;
let uploading = false;

function notice(message, error = false) {
  byId("notice").textContent = message;
  byId("notice").classList.toggle("error", error);
}

function refreshButtons() {
  publish.disabled = !dirty || uploading;
  for (const button of addButtons) button.disabled = revision === undefined || frames.length >= 24;
}

function changed() {
  dirty = true;
  refreshButtons();
  notice("Unpublished changes");
}

function selectedFrame() {
  return frames.find((frame) => frame.id === selected);
}

function select(id) {
  selected = id;
  for (const [key, element] of frameElements) {
    element.setAttribute("aria-pressed", String(key === id));
    element.querySelector(".resize").hidden = key !== id;
  }
  renderInspector();
}

function showGeometry(frame) {
  for (const input of geometry) input.value = frame[input.dataset.geometry] / 10;
}

function iconButton(label, symbol, handler, disabled) {
  const button = document.createElement("button");
  button.type = "button";
  button.setAttribute("aria-label", label);
  button.textContent = symbol;
  button.disabled = disabled;
  button.addEventListener("click", handler);
  return button;
}

function renderSlides(frame) {
  const slides = byId("slides");
  slides.replaceChildren();
  for (const [index, id] of frame.images.entries()) {
    const row = slides.appendChild(document.createElement("li"));
    const name = library.get(id)?.name || "Image";
    row.appendChild(document.createElement("span")).textContent = name;
    const move = (offset) => {
      const other = index + offset;
      [frame.images[index], frame.images[other]] = [frame.images[other], frame.images[index]];
      changed();
      refreshSelected();
    };
    row.append(iconButton(`Move ${name} up`, "↑", () => move(-1), index === 0),
      iconButton(`Move ${name} down`, "↓", () => move(1), index === frame.images.length - 1),
      iconButton(`Remove ${name}`, "×", () => {
        frame.images.splice(index, 1);
        changed();
        refreshSelected();
      }));
  }
  if (!frame.images.length) {
    const empty = slides.appendChild(document.createElement("li"));
    empty.className = "hint";
    empty.textContent = "Add images to play this slideshow.";
  }
  const selectImage = byId("library");
  selectImage.replaceChildren(new Option("Choose an image…", ""));
  for (const entry of library.values()) selectImage.add(new Option(entry.name, entry.id));
  selectImage.disabled = !library.size || frame.images.length >= 100;
}

function renderInspector() {
  const picker = byId("frame-picker");
  byId("frame-picker-label").hidden = !frames.length;
  picker.replaceChildren(new Option("Choose a frame…", ""));
  for (const entry of frames) picker.add(new Option(entry.name || "Untitled frame", entry.id));
  picker.value = selected || "";
  const frame = selectedFrame();
  inspector.hidden = !frame;
  byId("empty-inspector").hidden = Boolean(frame);
  if (!frame) return;
  byId("frame-name").value = frame.name;
  byId("web-settings").hidden = frame.kind !== "web";
  byId("slide-settings").hidden = frame.kind !== "slideshow";
  if (frame.kind === "web") {
    byId("frame-url").value = frame.url;
  } else {
    byId("slide-seconds").value = frame.seconds;
    byId("slide-fit").value = frame.fit;
    renderSlides(frame);
  }
  showGeometry(frame);
}

function renderBackground() {
  const picker = byId("background-image");
  picker.replaceChildren(new Option("Color only", ""));
  for (const entry of library.values()) picker.add(new Option(entry.name, entry.id));
  picker.value = background.image || "";
  byId("background-color").value = background.color;
  updateBackgroundPreview();
}

function updateBackgroundPreview() {
  paintBackground(canvas, background);
  canvas.classList.toggle("has-background-image", Boolean(background.image));
}

function updatePreview(element, frame) {
  placeFrame(element, frame);
  element.querySelector(".frame-name").textContent = frame.name || "Untitled frame";
  const image = element.querySelector("img");
  const first = frame.images?.[0];
  image.hidden = !first;
  if (first) {
    if (image.getAttribute("src") !== `/media/${first}`) image.src = `/media/${first}`;
    image.style.objectFit = frame.fit;
  } else {
    image.removeAttribute("src");
  }
}

const clamp = (amount, min, max) => Math.round(Math.max(min, Math.min(amount, max)));

function constrain(frame, field, value) {
  if (field === "x") frame.x = clamp(value, 0, 1000 - frame.w);
  if (field === "y") frame.y = clamp(value, 0, 1000 - frame.h);
  if (field === "w") frame.w = clamp(value, 50, 1000 - frame.x);
  if (field === "h") frame.h = clamp(value, 50, 1000 - frame.y);
}

function dragFrame(event, element, frame) {
  if (event.button !== 0 || !event.isPrimary) return;
  event.preventDefault();
  select(frame.id);
  element.focus({ preventScroll: true });
  const resizing = event.target.classList.contains("resize");
  const rect = canvas.getBoundingClientRect();
  const horizontal = resizing ? "w" : "x";
  const vertical = resizing ? "h" : "y";
  const start = { ...frame };
  const move = (pointer) => {
    if (pointer.pointerId !== event.pointerId) return;
    constrain(frame, horizontal, start[horizontal] + 1000 * (pointer.clientX - event.clientX) / rect.width);
    constrain(frame, vertical, start[vertical] + 1000 * (pointer.clientY - event.clientY) / rect.height);
    if (frame[horizontal] !== start[horizontal] || frame[vertical] !== start[vertical]) changed();
    placeFrame(element, frame);
    showGeometry(frame);
  };
  element.setPointerCapture(event.pointerId);
  element.addEventListener("pointermove", move);
  element.addEventListener("lostpointercapture", () => element.removeEventListener("pointermove", move), { once: true });
}

function renderCanvas() {
  for (const element of frameElements.values()) element.remove();
  frameElements.clear();
  byId("empty-canvas").hidden = Boolean(frames.length);
  for (const frame of frames) {
    const element = canvas.appendChild(document.createElement("div"));
    element.className = "frame";
    element.tabIndex = 0;
    element.setAttribute("role", "button");
    const image = element.appendChild(document.createElement("img"));
    image.alt = "";
    image.draggable = false;
    element.appendChild(document.createElement("span")).className = "frame-name";
    const resize = element.appendChild(document.createElement("span"));
    resize.className = "resize";
    resize.setAttribute("aria-hidden", "true");
    frameElements.set(frame.id, element);
    updatePreview(element, frame);
    element.addEventListener("pointerdown", (event) => dragFrame(event, element, frame));
    element.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        select(frame.id);
      }
    });
  }
  select(selected);
}

function refreshSelected() {
  const frame = selectedFrame();
  if (!frame) return;
  updatePreview(frameElements.get(frame.id), frame);
  renderInspector();
}

for (const button of addButtons) {
  button.addEventListener("click", () => {
    const kind = button.dataset.add;
    const offset = (Math.floor(frames.length / 4) % 4) * 20;
    const frame = { id: crypto.randomUUID(), kind, name: kind === "web" ? "Website" : "Slideshow",
      x: 60 + (frames.length % 2) * 460 + offset,
      y: 60 + (Math.floor(frames.length / 2) % 2) * 460 + offset, w: 420, h: 380 };
    if (kind === "web") frame.url = "";
    else Object.assign(frame, { images: [], seconds: 8, fit: "contain" });
    frames.push(frame);
    selected = frame.id;
    changed();
    renderCanvas();
    byId("frame-name").focus();
    byId("frame-name").select();
  });
}

byId("frame-picker").addEventListener("change", (event) => select(event.target.value || null));

for (const [id, field, numeric] of [["frame-name", "name"], ["frame-url", "url"],
  ["slide-seconds", "seconds", true], ["slide-fit", "fit"]]) {
  byId(id).addEventListener("input", (event) => {
    const frame = selectedFrame();
    frame[field] = numeric ? event.target.valueAsNumber : event.target.value;
    if (field === "name") byId("frame-picker").selectedOptions[0].text = frame.name || "Untitled frame";
    changed();
    updatePreview(frameElements.get(frame.id), frame);
  });
}

for (const input of geometry) {
  input.addEventListener("change", () => {
    const frame = selectedFrame();
    if (Number.isFinite(input.valueAsNumber)) {
      constrain(frame, input.dataset.geometry, input.valueAsNumber * 10);
      changed();
    }
    refreshSelected();
  });
}

byId("remove").addEventListener("click", () => {
  frames = frames.filter((frame) => frame.id !== selected);
  selected = null;
  changed();
  renderCanvas();
});

byId("library").addEventListener("change", (event) => {
  if (event.target.value) {
    selectedFrame().images.push(event.target.value);
    changed();
    refreshSelected();
  }
});

byId("background-color").addEventListener("input", (event) => {
  background.color = event.target.value;
  updateBackgroundPreview();
  changed();
});

byId("background-image").addEventListener("change", (event) => {
  background.image = event.target.value || null;
  updateBackgroundPreview();
  changed();
});

async function uploadImages(input, addImage) {
  const files = [...input.files];
  input.value = "";
  if (!files.length || uploading) return;
  for (const id of ["upload", "upload-background"]) byId(id).disabled = true;
  uploading = true;
  refreshButtons();
  const errors = [];
  for (const file of files) {
    notice(`Uploading ${file.name}…`);
    try {
      const form = new FormData();
      form.set("image", file);
      const asset = await api("/api/media", { method: "POST", body: form });
      library.set(asset.id, asset);
      addImage(asset.id);
    } catch (error) {
      errors.push(`${file.name}: ${error.message}`);
    }
  }
  uploading = false;
  for (const id of ["upload", "upload-background"]) byId(id).disabled = false;
  refreshButtons();
  refreshSelected();
  renderBackground();
  notice(errors.join(" ") || (dirty ? "Unpublished changes" : "Images are available in the library."), Boolean(errors.length));
}

byId("upload").addEventListener("change", (event) => {
  const frame = selectedFrame();
  uploadImages(event.target, (id) => {
    if (frames.includes(frame) && frame.images.length < 100) {
      frame.images.push(id);
      changed();
    }
  });
});

byId("upload-background").addEventListener("change", (event) => {
  uploadImages(event.target, (id) => {
    background.image = id;
    changed();
  });
});

publish.addEventListener("click", async () => {
  publish.disabled = true;
  const editor = document.querySelector(".editor");
  editor.inert = true;
  notice("Publishing…");
  try {
    const saved = await update("/api/layout", { frames, revision, background });
    frames = saved.frames;
    background = saved.background;
    revision = saved.revision;
    dirty = false;
    renderCanvas();
    renderBackground();
    notice("Layout published.");
  } catch (error) {
    notice(error.message, true);
  } finally {
    editor.inert = false;
    refreshButtons();
  }
});

window.addEventListener("beforeunload", (event) => {
  if (dirty || uploading) event.preventDefault();
});

function setScreen({ width, height, detected }) {
  canvas.style.setProperty("--screen-ratio", width / height);
  const orientation = width < height ? "Portrait" : "Landscape";
  byId("orientation").textContent = detected ? `${width} × ${height}` : `${orientation} · TV disconnected`;
}

async function pollScreen() {
  try {
    setScreen(await api("/api/screen"));
  } catch {
    // Keep the most recent canvas dimensions through a temporary connection loss.
  } finally {
    setTimeout(pollScreen, 5000);
  }
}

async function load() {
  try {
    const saved = await api("/api/layout");
    frames = saved.frames;
    background = saved.background;
    revision = saved.revision;
    library = new Map(saved.library.map((entry) => [entry.id, entry]));
    setScreen(saved.screen);
    renderCanvas();
    renderBackground();
    byId("background-settings").disabled = false;
    refreshButtons();
    setTimeout(pollScreen, 5000);
  } catch (error) {
    notice(error.message, true);
  }
}

load();
