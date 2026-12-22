import { api, paintBackground, paintText, placeFrame, trackDisplayHeight } from "./common.js";
import { locale, t } from "./localization.js";

if (new URLSearchParams(location.search).get("hide_cursor") === "1") {
  document.documentElement.classList.add("hide-cursor");
}

const display = document.getElementById("display");
trackDisplayHeight(display);
let revision;
const renderedText = [];
const renderedCalendars = new Map();
const timers = [];
// Old kiosk caches can still hold the larger original at the unversioned URL.
const mediaURL = id => `/media/${id}?playback=1`;

function render(layout) {
  for (const timer of timers.splice(0)) clearInterval(timer);
  display.replaceChildren();
  renderedText.length = 0;
  renderedCalendars.clear();
  display.classList.toggle("portrait", layout.rotation % 180 !== 0);
  display.style.setProperty("--rotation", `${layout.rotation}deg`);
  const background = layout.background || { color: "#080e12", image: null };
  paintBackground(display, background, mediaURL);

  if (!layout.frames.length && !background.image && background.color === "#080e12") {
    const empty = display.appendChild(document.createElement("p"));
    empty.className = "empty";
    empty.textContent = t("No content has been published.");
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
    if (frame.kind === "calendar") {
      element.classList.add("frame--calendar");
      element.appendChild(document.createElement("h2")).textContent = frame.name;
      const agenda = element.appendChild(document.createElement("div"));
      agenda.className = "calendar-agenda";
      renderedCalendars.set(frame.id, { agenda, zone: frame.timezone });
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
        image.src = mediaURL(frame.image);
      }
    }
    if (frame.kind === "slideshow" && frame.images.length) {
      const image = element.appendChild(document.createElement("img"));
      image.alt = frame.name;
      image.style.objectFit = frame.fit;
      let step = 0;
      const show = () => { image.src = mediaURL(frame.images[step++ % frame.images.length]); };
      show();
      if (frame.images.length > 1) timers.push(setInterval(show, frame.seconds * 1000));
    }
  }
}

function renderAgenda(view, data) {
  const snapshot = JSON.stringify([locale(), data]);
  if (view.snapshot === snapshot) return;
  view.snapshot = snapshot;
  const { agenda, zone } = view;
  agenda.replaceChildren();

  if (data.events.length) {
    const list = agenda.appendChild(document.createElement("ol"));
    const dateFields = { weekday: "short", month: "short", day: "numeric" };
    const dates = new Intl.DateTimeFormat(locale(), { ...dateFields, timeZone: "UTC" });
    const dateTimes = new Intl.DateTimeFormat(locale(), {
      ...dateFields, hour: "numeric", minute: "2-digit", timeZone: zone,
    });
    for (const event of data.events) {
      const row = list.appendChild(document.createElement("li"));
      const time = row.appendChild(document.createElement("time"));
      const date = event.all_day ? new Date(`${event.start}T00:00:00Z`) : new Date(event.start * 1000);
      time.dateTime = event.all_day ? event.start : date.toISOString();
      time.textContent = event.all_day ? `${dates.format(date)} · ${t("All day")}` : dateTimes.format(date);
      row.appendChild(document.createElement("span")).textContent = event.untitled ? t("Untitled event") : event.title;
    }
  }

  const messages = {
    unconfigured: "Calendar subscription required",
    waiting: "Waiting for calendar sync…",
    unavailable: "Calendar feed unavailable",
    dependencies: "Calendar support needs to be installed",
    cached: "Showing last sync",
  };
  const message = messages[data.status] || (data.events.length ? "" : "No upcoming events");
  if (message) {
    const status = agenda.appendChild(document.createElement("p"));
    status.className = "calendar-status";
    status.textContent = t(message);
  }
}

async function refresh() {
  try {
    const layout = await api("/api/display");
    const language = layout.language || "en";
    if (document.documentElement.lang !== language) {
      document.documentElement.lang = language;
      display.setAttribute("aria-label", t("TV display"));
      const empty = display.querySelector(".empty");
      if (empty) empty.textContent = t("No content has been published.");
    }
    if (revision !== layout.revision) {
      render(layout);
      revision = layout.revision;
    }
    for (const [element, frame] of renderedText) paintText(element, frame, layout.system || {});
    for (const [id, view] of renderedCalendars) {
      if (layout.agenda?.[id]) renderAgenda(view, layout.agenda[id]);
    }
  } catch {
    if (revision === undefined) display.textContent = t("Waiting for the display service…");
  } finally {
    setTimeout(refresh, 3000);
  }
}

refresh();
