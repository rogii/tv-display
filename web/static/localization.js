const messages = JSON.parse(document.getElementById("translations").textContent);

export function t(message, values) {
  const localized = document.documentElement.lang === "sv" && Object.hasOwn(messages, message)
    ? messages[message] : message;
  return values ? localized.replace(/\{(\w+)\}/g, (token, key) =>
    Object.hasOwn(values, key) ? values[key] : token) : localized;
}

export function locale() {
  return document.documentElement.lang === "sv" ? "sv-SE" : "en-US";
}
