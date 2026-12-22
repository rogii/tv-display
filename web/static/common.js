import { t } from "./localization.js";

export async function request(path, options = {}) {
  const headers = new Headers(options.headers);
  if (options.method) {
    headers.set("X-CSRF-Token", document.querySelector('meta[name="csrf-token"]').content);
  }
  const response = await fetch(path, { ...options, headers, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(t(body.error || "The display could not complete that request."));
  }
  return response;
}

export async function api(path, options) {
  return (await request(path, options)).json();
}

export function update(path, data) {
  return api(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export function placeFrame(element, frame) {
  for (const [style, field] of [["left", "x"], ["top", "y"], ["width", "w"], ["height", "h"]]) {
    element.style[style] = `${frame[field] / 10}%`;
  }
  element.style.transform = frame.angle ? `rotate(${frame.angle}deg)` : "";
  element.style.opacity = (frame.opacity ?? 100) / 100;
  if (frame.background_color !== undefined || frame.background_opacity !== undefined) {
    const color = frame.background_color ?? (frame.kind === "calendar" ? "#10191d" : "#080e12");
    const defaultOpacity = ["text", "image"].includes(frame.kind) ? 0 : 100;
    const alpha = (frame.background_opacity ?? defaultOpacity) / 100;
    const rgb = [1, 3, 5].map((offset) => parseInt(color.slice(offset, offset + 2), 16));
    element.style.backgroundColor = `rgba(${rgb.join(", ")}, ${alpha})`;
  } else {
    element.style.backgroundColor = "";
  }
}

export function trackDisplayHeight(element) {
  new ResizeObserver(([entry]) => {
    element.style.setProperty("--display-height", `${entry.contentRect.height}px`);
  }).observe(element);
}

const requestedFonts = new Set();

export function expandSystemFields(text, system) {
  return text.replace(/\{\{([a-z_]+)\}\}/g, (token, key) =>
    Object.hasOwn(system, key) ? system[key] : token);
}

export function fontFamily(id) {
  const family = `tv-display-${id}`;
  if (!requestedFonts.has(id)) {
    requestedFonts.add(id);
    const font = new FontFace(family, `url("/fonts/${encodeURIComponent(id)}")`);
    font.load().then((loaded) => document.fonts.add(loaded)).catch(() => requestedFonts.delete(id));
  }
  return `${family}, sans-serif`;
}

export function paintText(element, frame, system) {
  const text = expandSystemFields(frame.text, system);
  if (element.textContent !== text) element.textContent = text;
  element.style.fontFamily = fontFamily(frame.font);
  element.style.fontSize = `calc(var(--display-height, 400px) * ${frame.size / 1000})`;
  element.style.color = frame.color;
}

export function paintBackground(element, background, mediaURL = id => `/media/${id}`) {
  element.style.backgroundColor = background.color;
  element.style.backgroundImage = background.image ? `url("${mediaURL(background.image)}")` : "";
}
