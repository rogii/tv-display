import { api, paintBackground, paintText, placeFrame, trackDisplayHeight } from "./common.js";

if (new URLSearchParams(location.search).get("hide_cursor") === "1") {
  document.documentElement.classList.add("hide-cursor");
}

const display = document.getElementById("display");
trackDisplayHeight(display);
let revision;
const renderedText = [];
const timers = [];

function render(layout) {
  for (const timer of timers.splice(0)) clearInterval(timer);
  display.replaceChildren();
  renderedText.length = 0;
  display.classList.toggle("portrait", layout.rotation % 180 !== 0);
  display.style.setProperty("--rotation", `${layout.rotation}deg`);
  const background = layout.background || { color: "#080e12", image: null };
  paintBackground(display, background);

  if (!layout.frames.length && !background.image && background.color === "#080e12") {
    const empty = display.appendChild(document.createElement("p"));
    empty.className = "empty";
    empty.textContent = "No content has been published.";
  }
  for (const frame of layout.frames) {
    const element = display.appendChild(document.createElement("section"));
    element.className = "frame";
    element.setAttribute("aria-label", frame.name);
    placeFrame(element, frame);
    if (frame.kind === "text") {
      element.classList.add("frame--text");
      const text = element.appendChild(document.createElement("p"));
      text.className = "frame-text";
      renderedText.push([text, frame]);
    }
    if (frame.kind === "web" && frame.url) {
      const load = () => {
        const embed = document.createElement("iframe");
        embed.title = frame.name;
        embed.sandbox = "allow-scripts";
        embed.referrerPolicy = "no-referrer";
        embed.src = frame.url;
        element.replaceChildren(embed);
      };
      load();
      if (frame.refresh > 0) timers.push(setInterval(load, frame.refresh * 1000));
    }
    if (frame.kind === "image") {
      element.classList.add("frame--image");
      if (frame.image) {
        const image = element.appendChild(document.createElement("img"));
        image.alt = frame.name;
        image.style.objectFit = frame.fit;
        image.src = `/media/${frame.image}`;
      }
    }
    if (frame.kind === "slideshow" && frame.images.length) {
      const image = element.appendChild(document.createElement("img"));
      image.alt = frame.name;
      image.style.objectFit = frame.fit;
      let step = 0;
      const show = () => { image.src = `/media/${frame.images[step++ % frame.images.length]}`; };
      show();
      if (frame.images.length > 1) timers.push(setInterval(show, frame.seconds * 1000));
    }
  }
}

async function refresh() {
  try {
    const layout = await api("/api/display");
    if (revision !== layout.revision) {
      render(layout);
      revision = layout.revision;
    }
    for (const [element, frame] of renderedText) paintText(element, frame, layout.system || {});
  } catch {
    if (revision === undefined) display.textContent = "Waiting for the display service…";
  } finally {
    setTimeout(refresh, 3000);
  }
}

refresh();
