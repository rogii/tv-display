export async function request(path, options = {}) {
  const headers = new Headers(options.headers);
  if (options.method) {
    headers.set("X-CSRF-Token", document.querySelector('meta[name="csrf-token"]').content);
  }
  const response = await fetch(path, { ...options, headers, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || "The display could not complete that request.");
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

export function paintText(element, frame, system) {
  const family = `tv-display-${frame.font}`;
  if (!requestedFonts.has(frame.font)) {
    requestedFonts.add(frame.font);
    const font = new FontFace(family, `url("/fonts/${encodeURIComponent(frame.font)}")`);
    font.load().then((loaded) => document.fonts.add(loaded)).catch(() => requestedFonts.delete(frame.font));
  }
  const text = expandSystemFields(frame.text, system);
  if (element.textContent !== text) element.textContent = text;
  element.style.fontFamily = `${family}, sans-serif`;
  element.style.fontSize = `calc(var(--display-height, 400px) * ${frame.size / 1000})`;
  element.style.color = frame.color;
}

export function paintBackground(element, background) {
  element.style.backgroundColor = background.color;
  element.style.backgroundImage = background.image ? `url("/media/${background.image}")` : "";
}
