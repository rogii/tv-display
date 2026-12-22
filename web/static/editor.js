import { api, request, update, paintBackground, paintText, placeFrame, trackDisplayHeight } from "./common.js";
import { t } from "./localization.js";
import { calendarAppearance, createCalendar, paintCalendar, renderAgenda } from "./calendar.js";

const byId = (id) => document.getElementById(id);
const canvas = byId("canvas");
const frameLimit = Number(canvas.dataset.frameLimit);
const editor = document.querySelector(".editor");
const inspector = byId("settings");
const frameOrder = byId("frame-order");
const publish = byId("publish");
const fileBrowser = byId("file-browser");
const fileFolder = byId("file-folder");
const fileList = byId("file-list");
const addButtons = [...document.querySelectorAll("[data-add]")];
const geometry = [...document.querySelectorAll("[data-geometry]")];
const frameElements = new Map();
const calendarPreviews = new Map();
const calendarControls = [...document.querySelectorAll("[data-calendar-appearance]")];
const fontUploads = [...document.querySelectorAll("[data-font-target]")];
const sampleEvents = [
  { start: 1789378200, title: t("Team planning meeting") },
  { start: "2026-09-15", all_day: true, title: t("Office closed") },
  { start: 1789565400, title: t("Project review and planning for next month") },
];
const frameNames = { calendar: t("Calendar"), image: t("Image"), slideshow: t("Slideshow"), web: t("Website"), text: t("Text") };
let frames = [];
let library = {};
let filePending = false;
let fileReady = false;
let fonts = new Map();
let background;
let draftRotation;
let screen;
let system = {};
let savedLayouts = [];
let calendarSources = new Set();
let busy = false;
let selected = null;
let revision;
let dirty = false;
let uploading = false;
trackDisplayHeight(canvas);

function notice(message, error = false) {
  byId("notice").textContent = message;
  byId("notice").classList.toggle("error", error);
}

function refreshButtons() {
  const pending = busy || uploading || revision === undefined;
  publish.disabled = !dirty || pending;
  byId("save-layout").disabled = pending || !byId("layout-name").value.trim();
  byId("restore-layout").disabled = pending || !byId("saved-layout").value;
  byId("saved-layout").disabled = pending || !savedLayouts.length;
  byId("export-layout").disabled = pending;
  byId("open-files").disabled = pending;
  byId("import-layout").disabled = pending;
  for (const button of addButtons) button.disabled = revision === undefined || frames.length >= 24;
}

function changed() {
  dirty = true;
  refreshButtons();
  notice(t("Unpublished changes"));
}

function selectedFrame() {
  return frames.find((frame) => frame.id === selected);
}

function select(id) {
  selected = id;
  for (const [key, element] of frameElements) {
    element.setAttribute("aria-pressed", String(key === id));
    element.querySelector(".resize").hidden = key !== id;
    element.querySelector(".rotate-handle").hidden = key !== id;
  }
  for (const button of frameOrder.querySelectorAll(".frame-select")) {
    button.setAttribute("aria-pressed", String(button.dataset.frameId === id));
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

function moveFrame(frame, index) {
  frames.splice(frames.indexOf(frame), 1);
  frames.splice(index, 0, frame);
  changed();
  renderCanvas();
}

function renderFrameOrder() {
  byId("frame-order-settings").hidden = !frames.length;
  frameOrder.replaceChildren();
  for (let index = frames.length - 1; index >= 0; index--) {
    const frame = frames[index];
    const row = frameOrder.appendChild(document.createElement("li"));
    const name = frame.name || t("Untitled frame");
    const button = row.appendChild(document.createElement("button"));
    button.type = "button";
    button.className = "frame-select";
    button.dataset.frameId = frame.id;
    button.textContent = name;
    button.title = name;
    button.setAttribute("aria-pressed", String(frame.id === selected));
    button.addEventListener("click", () => select(frame.id));
    for (const [offset, direction, symbol] of [[1, "forward", "↑"], [-1, "backward", "↓"]]) {
      const target = index + offset;
      const arrow = iconButton(t(direction === "forward" ? "Move frame {name} forward" : "Move frame {name} backward", { name }), symbol, () => {
        moveFrame(frame, target);
        const movedRow = frameOrder.children[frames.length - 1 - target];
        const control = movedRow.querySelector(`[data-direction="${direction}"]:enabled`) ||
          movedRow.querySelector(".frame-select");
        control.focus({ preventScroll: true });
      }, target < 0 || target >= frames.length);
      arrow.dataset.direction = direction;
      row.append(arrow);
    }
  }
}

function imageOptions(picker, placeholder, folder) {
  picker.replaceChildren(new Option(placeholder, ""));
  for (const entry of library[folder].values()) picker.add(new Option(entry.name, entry.id));
}

function renderSlides(frame) {
  const slides = byId("slides");
  slides.replaceChildren();
  for (const [index, id] of frame.images.entries()) {
    const row = slides.appendChild(document.createElement("li"));
    const name = library.slideshows.get(id)?.name || t("Image");
    row.appendChild(document.createElement("span")).textContent = name;
    const move = (offset) => {
      const other = index + offset;
      [frame.images[index], frame.images[other]] = [frame.images[other], frame.images[index]];
      changed();
      refreshSelected();
    };
    row.append(iconButton(t("Move {name} up", { name }), "↑", () => move(-1), index === 0),
      iconButton(t("Move {name} down", { name }), "↓", () => move(1), index === frame.images.length - 1),
      iconButton(t("Remove {name}", { name }), "×", () => {
        frame.images.splice(index, 1);
        changed();
        refreshSelected();
      }));
  }
  if (!frame.images.length) {
    const empty = slides.appendChild(document.createElement("li"));
    empty.className = "hint";
    empty.textContent = t("Add images to play this slideshow.");
  }
  const selectImage = byId("library");
  imageOptions(selectImage, t("Choose an image…"), "slideshows");
  selectImage.disabled = !library.slideshows.size || frame.images.length >= 100;
}

function renderInspector() {
  const frame = selectedFrame();
  inspector.hidden = !frame;
  byId("empty-inspector").hidden = Boolean(frame);
  if (!frame) return;
  byId("bring-front").disabled = frames.at(-1) === frame;
  byId("send-back").disabled = frames[0] === frame;
  for (const input of geometry) {
    input.min = geometryMinimum(frame, input.dataset.geometry) / 10;
    input.max = frameLimit / 10;
  }
  byId("frame-name").value = frame.name;
  byId("frame-angle").value = frame.angle || 0;
  byId("frame-opacity").value = frame.opacity ?? 100;
  byId("frame-background-color").value = frame.background_color ?? (frame.kind === "calendar" ? "#10191d" : "#080e12");
  byId("frame-background-opacity").value = frame.background_opacity ?? (["text", "image"].includes(frame.kind) ? 0 : 100);
  byId("image-settings").hidden = frame.kind !== "image";
  byId("web-settings").hidden = frame.kind !== "web";
  byId("slide-settings").hidden = frame.kind !== "slideshow";
  byId("calendar-settings").hidden = frame.kind !== "calendar";
  byId("text-settings").hidden = frame.kind !== "text";
  if (frame.kind === "web") {
    byId("frame-url").value = frame.url;
    byId("web-refresh").value = frame.refresh || 0;
  } else if (frame.kind === "image") {
    const picker = byId("image-library");
    imageOptions(picker, t("Choose an image…"), "logos");
    picker.value = frame.image || "";
    byId("image-fit").value = frame.fit;
  } else if (frame.kind === "slideshow") {
    byId("slide-seconds").value = frame.seconds;
    byId("slide-fit").value = frame.fit;
    renderSlides(frame);
  } else if (frame.kind === "calendar") {
    byId("calendar-url").value = "";
    byId("calendar-days").value = frame.days;
    byId("calendar-limit").value = frame.limit;
    byId("calendar-minutes").value = frame.minutes;
    byId("calendar-timezone").value = frame.timezone;
    byId("calendar-hide-keyword").value = frame.hide_keyword ?? "";
    for (const control of calendarControls) {
      const field = control.dataset.calendarAppearance;
      const value = frame[field] ?? calendarAppearance[field];
      if (control.type === "checkbox") {
        control.checked = value;
      } else {
        if (control.tagName === "SELECT") {
          control.replaceChildren(new Option(t("System default"), ""),
            ...Array.from(fonts.values(), (font) => new Option(font.name, font.id)));
        }
        control.value = value ?? "";
      }
    }
    byId("calendar-source-status").textContent = calendarSources.has(frame.id)
      ? t("Subscription configured on this Pi.")
      : t("Set a private subscription link on this Pi. Layout ZIPs omit subscription links.");
    byId("clear-calendar-url").disabled = byId("calendar-url").disabled || !calendarSources.has(frame.id);
  } else {
    byId("frame-text").value = frame.text;
    byId("text-size").value = frame.size / 10;
    byId("text-color").value = frame.color;
    const picker = byId("text-font");
    picker.replaceChildren(...Array.from(fonts.values(), (font) => new Option(font.name, font.id)));
    picker.value = frame.font;
  }
  showGeometry(frame);
}

function renderBackground() {
  const picker = byId("background-image");
  imageOptions(picker, t("Color only"), "backgrounds");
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
  if (frame.kind === "calendar") {
    element.setAttribute("aria-label", frame.name || t("Untitled frame"));
    const view = calendarPreviews.get(frame.id);
    paintCalendar(view, frame);
    renderAgenda(view, { events: sampleEvents.slice(0, frame.limit), status: "ready" });
    return;
  }
  element.querySelector(".frame-name").textContent = frame.name || t("Untitled frame");
  if (frame.kind === "text") {
    paintText(element.querySelector(".frame-text"), frame, system);
    return;
  }
  const image = element.querySelector("img");
  if (!image) return;
  const first = frame.kind === "image" ? frame.image : frame.images[0];
  image.hidden = !first;
  if (first) {
    if (image.getAttribute("src") !== `/media/${first}`) image.src = `/media/${first}`;
    image.style.objectFit = frame.fit;
  } else {
    image.removeAttribute("src");
  }
}

const clamp = (amount, min, max) => Math.round(Math.max(min, Math.min(amount, max)));

function geometryMinimum(frame, field) {
  if (field === "x" || field === "y") return -frameLimit;
  return frame.kind === "image" ? 10 : 50;
}

function constrain(frame, field, value) {
  frame[field] = clamp(value, geometryMinimum(frame, field), frameLimit);
}

function dragFrame(event, element, frame) {
  if (event.button !== 0 || !event.isPrimary) return;
  event.preventDefault();
  select(frame.id);
  element.focus({ preventScroll: true });
  const resizing = event.target.classList.contains("resize");
  const rotating = event.target.classList.contains("rotate-handle");
  const rect = canvas.getBoundingClientRect();
  const bounds = element.getBoundingClientRect();
  const centerX = bounds.left + bounds.width / 2;
  const centerY = bounds.top + bounds.height / 2;
  const pointerAngle = (point) => Math.atan2(point.clientY - centerY, point.clientX - centerX) * 180 / Math.PI;
  const initialAngle = pointerAngle(event);
  const horizontal = resizing ? "w" : "x";
  const vertical = resizing ? "h" : "y";
  const start = { ...frame };
  const radians = (start.angle || 0) * Math.PI / 180;
  const cosine = Math.cos(radians);
  const sine = Math.sin(radians);
  const move = (pointer) => {
    if (pointer.pointerId !== event.pointerId) return;
    if (rotating) {
      const degrees = Math.round((start.angle || 0) + pointerAngle(pointer) - initialAngle);
      frame.angle = ((degrees + 540) % 360) - 180;
      byId("frame-angle").value = frame.angle;
      placeFrame(element, frame);
      changed();
      return;
    }
    const dx = pointer.clientX - event.clientX;
    const dy = pointer.clientY - event.clientY;
    if (resizing) {
      frame.x = start.x;
      frame.y = start.y;
      constrain(frame, "w", start.w + 1000 * (cosine * dx + sine * dy) / rect.width);
      constrain(frame, "h", start.h + 1000 * (cosine * dy - sine * dx) / rect.height);
      const dw = (frame.w - start.w) * rect.width / 1000;
      const dh = (frame.h - start.h) * rect.height / 1000;
      constrain(frame, "x", start.x + 500 * ((cosine - 1) * dw - sine * dh) / rect.width);
      constrain(frame, "y", start.y + 500 * (sine * dw + (cosine - 1) * dh) / rect.height);
    } else {
      constrain(frame, horizontal, start[horizontal] + 1000 * dx / rect.width);
      constrain(frame, vertical, start[vertical] + 1000 * dy / rect.height);
    }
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
  calendarPreviews.clear();
  byId("empty-canvas").hidden = Boolean(frames.length);
  for (const frame of frames) {
    const element = canvas.appendChild(document.createElement("div"));
    element.className = `frame frame--${frame.kind}`;
    element.tabIndex = 0;
    element.setAttribute("role", "button");
    if (frame.kind === "text") {
      element.appendChild(document.createElement("p")).className = "frame-text";
    } else if (frame.kind === "calendar") {
      const view = createCalendar(element);
      view.heading.setAttribute("aria-hidden", "true");
      view.agenda.setAttribute("aria-hidden", "true");
      calendarPreviews.set(frame.id, view);
    } else if (frame.kind === "image" || frame.kind === "slideshow") {
      const image = element.appendChild(document.createElement("img"));
      image.alt = "";
      image.draggable = false;
    }
    if (frame.kind !== "calendar") element.appendChild(document.createElement("span")).className = "frame-name";
    const resize = element.appendChild(document.createElement("span"));
    resize.className = "resize";
    resize.setAttribute("aria-hidden", "true");
    const rotate = element.appendChild(document.createElement("span"));
    rotate.className = "rotate-handle";
    rotate.textContent = "↻";
    rotate.setAttribute("aria-hidden", "true");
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
  renderFrameOrder();
  select(selected);
}

function refreshSelected() {
  const frame = selectedFrame();
  if (!frame) return;
  updatePreview(frameElements.get(frame.id), frame);
  renderInspector();
}

function newFrameId() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  // randomUUID is unavailable on the Pi's plain HTTP LAN address.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

for (const button of addButtons) {
  button.addEventListener("click", () => {
    const kind = button.dataset.add;
    const offset = (Math.floor(frames.length / 4) % 4) * 20;
    const frame = { id: newFrameId(), kind, name: frameNames[kind], angle: 0,
      x: 60 + (frames.length % 2) * 460 + offset,
      y: 60 + (Math.floor(frames.length / 2) % 2) * 460 + offset, w: 420, h: 380 };
    if (kind === "web") Object.assign(frame, { url: "", refresh: 0 });
    else if (kind === "image") Object.assign(frame, { image: null, fit: "contain" });
    else if (kind === "calendar") Object.assign(frame, {
      days: 14, limit: 8, minutes: 15, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
    });
    else if (kind === "text") Object.assign(frame, { text: t("Your text"), font: "sans", size: 55, color: "#ffffff" });
    else Object.assign(frame, { images: [], seconds: 8, fit: "contain" });
    frames.push(frame);
    selected = frame.id;
    changed();
    renderCanvas();
    const input = byId(kind === "text" ? "frame-text" : "frame-name");
    input.focus();
    input.select();
  });
}

for (const [id, field, numeric] of [["frame-name", "name"], ["frame-url", "url"],
  ["slide-seconds", "seconds", true], ["slide-fit", "fit"], ["frame-text", "text"],
  ["web-refresh", "refresh", true], ["image-fit", "fit"], ["image-library", "image"],
  ["text-font", "font"], ["text-color", "color"], ["calendar-days", "days", true],
  ["calendar-hide-keyword", "hide_keyword"],
  ["frame-background-color", "background_color"],
  ["calendar-limit", "limit", true], ["calendar-minutes", "minutes", true], ["calendar-timezone", "timezone"]]) {
  byId(id).addEventListener("input", (event) => {
    const frame = selectedFrame();
    frame[field] = numeric ? event.target.valueAsNumber : event.target.value;
    if (field === "image" && !frame.image) frame.image = null;
    if (field === "name") renderFrameOrder();
    changed();
    updatePreview(frameElements.get(frame.id), frame);
  });
}

for (const control of calendarControls) {
  const field = control.dataset.calendarAppearance;
  control.addEventListener("input", () => {
    const frame = selectedFrame();
    if (control.type === "number") {
      if (!Number.isFinite(control.valueAsNumber)) return;
      frame[field] = clamp(control.valueAsNumber, Number(control.min), Number(control.max));
    } else {
      frame[field] = control.type === "checkbox" ? control.checked : control.value || null;
    }
    changed();
    updatePreview(frameElements.get(frame.id), frame);
  });
  if (control.type === "number") {
    control.addEventListener("change", () => {
      control.value = selectedFrame()[field] ?? calendarAppearance[field];
    });
  }
}

for (const [id, field, scale] of [["frame-angle", "angle", 1], ["text-size", "size", 10],
  ["frame-opacity", "opacity", 1], ["frame-background-opacity", "background_opacity", 1]]) {
  const input = byId(id);
  input.addEventListener("input", () => {
    if (!Number.isFinite(input.valueAsNumber)) return;
    const frame = selectedFrame();
    frame[field] = clamp(input.valueAsNumber * scale, Number(input.min) * scale, Number(input.max) * scale);
    changed();
    updatePreview(frameElements.get(frame.id), frame);
  });
  input.addEventListener("change", () => { input.value = (selectedFrame()[field] || 0) / scale; });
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

for (const [id, front] of [["bring-front", true], ["send-back", false]]) {
  byId(id).addEventListener("click", () => {
    moveFrame(selectedFrame(), front ? frames.length - 1 : 0);
  });
}

byId("insert-field").addEventListener("click", () => {
  const input = byId("frame-text");
  const token = `{{${byId("system-field").value}}}`;
  if (input.value.length - (input.selectionEnd - input.selectionStart) + token.length > input.maxLength) {
    notice(t("Enter up to 2,000 characters for each text frame."), true);
    return;
  }
  input.setRangeText(token, input.selectionStart, input.selectionEnd, "end");
  input.dispatchEvent(new Event("input"));
  input.focus();
});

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

async function uploadImages(input, folder, addImage) {
  const files = [...input.files];
  input.value = "";
  if (!files.length || uploading) return;
  setUploading(true);
  const errors = [];
  for (const file of files) {
    notice(t("Uploading {name}…", { name: file.name }));
    try {
      const form = new FormData();
      form.set("image", file);
      form.set("folder", folder);
      const asset = await api("/api/media", { method: "POST", body: form });
      library[folder].set(asset.id, asset);
      addImage(asset.id);
    } catch (error) {
      errors.push(`${file.name}: ${error.message}`);
    }
  }
  setUploading(false);
  refreshSelected();
  renderBackground();
  notice(errors.join(" ") || (dirty ? t("Unpublished changes") : t("Images are available in the library.")), Boolean(errors.length));
}

function setUploading(active) {
  uploading = active;
  for (const id of ["upload", "upload-image", "upload-background"]) byId(id).disabled = active;
  for (const input of fontUploads) input.disabled = active;
  refreshButtons();
}

byId("upload").addEventListener("change", (event) => {
  const frame = selectedFrame();
  uploadImages(event.target, "slideshows", (id) => {
    if (frames.includes(frame) && frame.images.length < 100) {
      frame.images.push(id);
      changed();
    }
  });
});

byId("upload-image").addEventListener("change", (event) => {
  const frame = selectedFrame();
  uploadImages(event.target, "logos", (id) => {
    if (frames.includes(frame)) {
      frame.image = id;
      updatePreview(frameElements.get(frame.id), frame);
      changed();
    }
  });
});

byId("upload-background").addEventListener("change", (event) => {
  uploadImages(event.target, "backgrounds", (id) => {
    background.image = id;
    changed();
  });
});

async function uploadFont(event) {
  const input = event.target;
  const file = input.files[0];
  const frame = selectedFrame();
  input.value = "";
  if (!file || uploading) return;
  setUploading(true);
  notice(t("Uploading {name}…", { name: file.name }));
  try {
    const form = new FormData();
    form.set("font", file);
    const font = await api("/api/fonts", { method: "POST", body: form });
    fonts.set(font.id, font);
    if (frames.includes(frame)) {
      frame[input.dataset.fontTarget] = font.id;
      changed();
    }
    refreshSelected();
    if (!dirty) notice(t("Font added to the library."));
  } catch (error) {
    notice(error.message, true);
  } finally {
    setUploading(false);
  }
}

for (const input of fontUploads) input.addEventListener("change", uploadFont);

function draft() {
  return { frames, background, rotation: draftRotation ?? screen.rotation };
}

async function layoutAction(message, action) {
  busy = true;
  editor.inert = true;
  refreshButtons();
  notice(message);
  try {
    await action();
  } catch (error) {
    notice(error.message, true);
  } finally {
    busy = false;
    editor.inert = false;
    refreshButtons();
  }
}

function changeCalendarSubscription(url) {
  const frame = selectedFrame();
  layoutAction(url ? t("Setting subscription…") : t("Removing subscription…"), async () => {
    const saved = await update(`/api/calendar/${frame.id}`, { url });
    if (saved.configured) calendarSources.add(frame.id);
    else calendarSources.delete(frame.id);
    renderInspector();
    notice(saved.configured ? t("Calendar subscription set.") : t("Calendar subscription removed."));
  });
}

byId("set-calendar-url").addEventListener("click", () => {
  const url = byId("calendar-url").value.trim();
  if (url) changeCalendarSubscription(url);
  else notice(t("Enter the private subscription link."), true);
});

byId("clear-calendar-url").addEventListener("click", () => {
  if (window.confirm(t("Remove the subscription link and cached events for this calendar?"))) {
    changeCalendarSubscription(null);
  }
});

publish.addEventListener("click", () => layoutAction(t("Publishing…"), async () => {
  const saved = await update("/api/layout", { ...draft(), revision });
  revision = saved.revision;
  setRotation(saved.rotation);
  draftRotation = undefined;
  frames = saved.frames;
  background = saved.background;
  dirty = false;
  renderCanvas();
  renderBackground();
  notice(t("Layout published."));
}));

function showSavedLayouts(names, selectedName = "") {
  savedLayouts = names;
  const picker = byId("saved-layout");
  picker.replaceChildren(new Option(t("Choose a layout…"), ""),
    ...names.map((name) => new Option(name, name)));
  picker.value = selectedName;
}

byId("layout-name").addEventListener("input", refreshButtons);
byId("saved-layout").addEventListener("change", refreshButtons);

byId("save-layout").addEventListener("click", () => {
  const name = byId("layout-name").value.trim();
  if (savedLayouts.includes(name) && !window.confirm(t("Replace the saved layout “{name}”?", { name }))) return;
  layoutAction(t("Saving layout…"), async () => {
    const saved = await update("/api/layout/saved", { ...draft(), name });
    showSavedLayouts(saved.saved_layouts, name);
    notice(dirty ? t("Layout saved. Changes are ready to publish.") : t("Layout saved."));
  });
});

function loadDraft(layout) {
  frames = layout.frames;
  background = layout.background;
  draftRotation = layout.rotation;
  selected = null;
  renderScreen();
  renderCanvas();
  renderBackground();
  changed();
}

byId("restore-layout").addEventListener("click", () => {
  const name = byId("saved-layout").value;
  if (dirty && !window.confirm(t("Replace the unpublished layout in the editor?"))) return;
  layoutAction(t("Restoring layout…"), async () => {
    loadDraft(await api(`/api/layout/saved?name=${encodeURIComponent(name)}`));
    byId("layout-name").value = name;
    notice(t("Layout restored in the editor. Publish it to update the display."));
  });
});

byId("import-layout").addEventListener("change", (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file || (dirty && !window.confirm(t("Replace the unpublished layout in the editor?")))) return;
  layoutAction(t("Importing layout…"), async () => {
    const data = new FormData();
    data.set("layout", file);
    const imported = await api("/api/layout/import", { method: "POST", body: data });
    loadLibraries(imported);
    loadDraft(imported);
    byId("layout-name").value = "";
    byId("saved-layout").value = "";
    notice(t("Layout imported in the editor. Publish it to update the display."));
  });
});

byId("export-layout").addEventListener("click", () => layoutAction(t("Preparing layout ZIP…"), async () => {
  const response = await request("/api/layout/export", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(draft()),
  });
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = "tv-display-layout.zip";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
  notice(t("Layout ZIP downloaded."));
}));

window.addEventListener("beforeunload", (event) => {
  if (dirty || uploading || busy) event.preventDefault();
});

function setRotation(rotation) {
  if ((screen.rotation - rotation) % 180) [screen.width, screen.height] = [screen.height, screen.width];
  screen.rotation = rotation;
}

function renderScreen() {
  let { width, height, detected, rotation } = screen;
  if (draftRotation !== undefined && (draftRotation - rotation) % 180) [width, height] = [height, width];
  system.resolution = detected ? `${width} × ${height}` : t("Unavailable");
  canvas.style.setProperty("--screen-ratio", width / height);
  const orientation = width < height ? t("Portrait") : t("Landscape");
  byId("orientation").textContent = detected ? `${width} × ${height}` : t("{orientation} · TV disconnected", { orientation });
}

async function pollScreen() {
  try {
    screen = await api("/api/screen");
    renderScreen();
    for (const frame of frames) {
      if (frame.kind === "text") updatePreview(frameElements.get(frame.id), frame);
    }
  } catch {
    // Keep the most recent canvas dimensions through a temporary connection loss.
  } finally {
    setTimeout(pollScreen, 5000);
  }
}

function setImageLibrary(folders) {
  library = Object.fromEntries(Object.entries(folders).map(([folder, files]) => [
    folder, new Map(files.map((entry) => [entry.id, entry])),
  ]));
}

function draftUsesFile(folder, id) {
  if (folder === "backgrounds") return background.image === id;
  if (folder === "logos") return frames.some((frame) => frame.kind === "image" && frame.image === id);
  return frames.some((frame) => frame.kind === "slideshow" && frame.images.includes(id));
}

function fileNotice(message, error = false) {
  byId("file-notice").textContent = message;
  byId("file-notice").classList.toggle("error", error);
}

function renderFileList() {
  const folder = fileFolder.value;
  const files = library[folder];
  fileList.replaceChildren();
  byId("file-empty").hidden = !fileReady || files.size > 0;
  if (!fileReady) return;
  for (const asset of files.values()) {
    const row = fileList.appendChild(document.createElement("li"));
    const image = row.appendChild(document.createElement("img"));
    image.alt = "";
    image.loading = "lazy";
    image.src = `/media/${folder}/${asset.id}`;

    const description = row.appendChild(document.createElement("div"));
    description.appendChild(document.createElement("strong")).textContent = asset.name;
    const reasons = [];
    if (asset.published) reasons.push(t("Published layout"));
    if (asset.layouts?.length) reasons.push(...asset.layouts);
    if (!reasons.length && draftUsesFile(folder, asset.id)) reasons.push(t("Open layout"));
    if (reasons.length) {
      description.appendChild(document.createElement("p")).textContent = t("Locked · {reasons}", { reasons: reasons.join(", ") });
    }

    const remove = row.appendChild(document.createElement("button"));
    remove.type = "button";
    remove.className = "danger";
    remove.textContent = t("Delete");
    remove.setAttribute("aria-label", t("Delete {name}", { name: asset.name }));
    remove.disabled = filePending || reasons.length > 0;
    remove.addEventListener("click", () => deleteFile(folder, asset));
  }
}

async function refreshFileBrowser() {
  setImageLibrary(await api("/api/media"));
  renderBackground();
  renderInspector();
}

async function deleteFile(folder, asset) {
  if (filePending || !window.confirm(t("Delete “{name}” from this folder?", { name: asset.name }))) return;
  filePending = true;
  renderFileList();
  try {
    await api(`/api/media/${folder}/${asset.id}`, { method: "DELETE" });
    library[folder].delete(asset.id);
    renderBackground();
    renderInspector();
    fileNotice(t("File deleted."));
  } catch (error) {
    fileNotice(error.message, true);
    await refreshFileBrowser().catch(() => {});
  } finally {
    filePending = false;
    renderFileList();
  }
}

byId("open-files").addEventListener("click", async () => {
  if (filePending) return;
  filePending = true;
  fileReady = false;
  renderFileList();
  fileBrowser.showModal();
  fileNotice(t("Loading files…"));
  try {
    await refreshFileBrowser();
    fileReady = true;
    fileNotice("");
  } catch (error) {
    fileNotice(error.message, true);
  } finally {
    filePending = false;
    renderFileList();
  }
});

fileFolder.addEventListener("change", () => {
  fileNotice("");
  renderFileList();
});

function loadLibraries(data) {
  setImageLibrary(data.library);
  fonts = new Map(data.fonts.map((entry) => [entry.id, entry]));
}

async function load() {
  try {
    const saved = await api("/api/layout");
    frames = saved.frames;
    background = saved.background;
    revision = saved.revision;
    loadLibraries(saved);
    system = saved.system;
    byId("system-field").replaceChildren(...Object.entries(saved.system_fields)
      .map(([key, label]) => new Option(t(label), key)));
    showSavedLayouts(saved.saved_layouts);
    calendarSources = new Set(saved.calendar_sources);
    screen = saved.screen;
    renderScreen();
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
