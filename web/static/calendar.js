import { fontFamily } from "./common.js";
import { locale, t } from "./localization.js";

export const calendarAppearance = {
  date_font: null, date_color: "#a7bdb9", date_size: 75,
  title_font: null, title_color: "#eef7f4", title_size: 100,
  date_width: 42, column_gap: 50, row_gap: 35, show_heading: true, wrap_titles: false,
};

export function createCalendar(element) {
  element.classList.add("frame--calendar");
  const heading = element.appendChild(document.createElement("h2"));
  const agenda = element.appendChild(document.createElement("div"));
  agenda.className = "calendar-agenda";
  return { element, heading, agenda };
}

export function paintCalendar(view, frame) {
  const { element, heading } = view;
  const appearance = { ...calendarAppearance, ...frame };
  view.zone = frame.timezone;
  heading.textContent = frame.name;
  heading.hidden = !appearance.show_heading;
  element.classList.toggle("calendar-wrap-titles", appearance.wrap_titles);
  for (const part of ["date", "title"]) {
    const font = appearance[`${part}_font`];
    element.style.setProperty(`--calendar-${part}-font`, font ? fontFamily(font) : "inherit");
    element.style.setProperty(`--calendar-${part}-color`, appearance[`${part}_color`]);
    element.style.setProperty(`--calendar-${part}-size`, `${appearance[`${part}_size`]}%`);
  }
  element.style.setProperty("--calendar-date-column", `${appearance.date_width}fr`);
  element.style.setProperty("--calendar-title-column", `${100 - appearance.date_width}fr`);
  element.style.setProperty("--calendar-column-gap", `${appearance.column_gap / 100}em`);
  element.style.setProperty("--calendar-row-gap", `${appearance.row_gap / 100}em`);
}

export function renderAgenda(view, data) {
  const snapshot = JSON.stringify([locale(), view.zone, data]);
  if (view.snapshot === snapshot) return;
  view.snapshot = snapshot;
  const { agenda, zone } = view;
  agenda.replaceChildren();

  if (data.events.length) {
    const list = agenda.appendChild(document.createElement("ol"));
    const dateFields = { weekday: "short", month: "short", day: "numeric" };
    const dates = new Intl.DateTimeFormat(locale(), { ...dateFields, timeZone: "UTC" });
    const timeFields = { ...dateFields, hour: "numeric", minute: "2-digit" };
    let dateTimes;
    try {
      dateTimes = new Intl.DateTimeFormat(locale(), { ...timeFields, timeZone: zone });
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
      // The editor can pass an incomplete time zone while someone is typing.
      dateTimes = new Intl.DateTimeFormat(locale(), { ...timeFields, timeZone: "UTC" });
    }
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

