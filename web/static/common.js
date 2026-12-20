export async function api(path, options = {}) {
  const headers = new Headers(options.headers);
  if (options.method) {
    headers.set("X-CSRF-Token", document.querySelector('meta[name="csrf-token"]').content);
  }
  const response = await fetch(path, { ...options, headers, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || "The display could not complete that request.");
  }
  return response.json();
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
}

export function paintBackground(element, background) {
  element.style.backgroundColor = background.color;
  element.style.backgroundImage = background.image ? `url("/media/${background.image}")` : "";
}
