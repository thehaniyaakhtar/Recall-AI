// Talks to the Recall server. Used by the background worker and the side panel,
// never by content scripts, so chat sites can't reach the server key.

export const USER_ID = 1;
export const MAX_TEXT = 4000;

const DEFAULTS = { serverUrl: "", key: "", learn: true };

export async function getSettings() {
  return { ...DEFAULTS, ...(await chrome.storage.local.get(Object.keys(DEFAULTS))) };
}

export function saveSettings(changes) {
  return chrome.storage.local.set(changes);
}

/** Returns a clean origin, or throws a message that can be shown as is. */
export function normalizeServerUrl(value) {
  let url;
  try {
    url = new URL(value.trim());
  } catch {
    throw new Error("Enter a full address, like http://127.0.0.1:8000");
  }
  const local = ["127.0.0.1", "localhost"].includes(url.hostname);
  if (url.protocol !== "https:" && !(local && url.protocol === "http:")) {
    throw new Error("Use https:// for any server that isn't on this computer.");
  }
  return url.origin;
}

export async function api(path, { method = "GET", body, settings } = {}) {
  const { serverUrl, key } = settings || (await getSettings());
  if (!serverUrl) throw new Error("Connect Recall to your server first.");

  let response;
  try {
    response = await fetch(serverUrl + path, {
      method,
      credentials: "omit",
      headers: {
        ...(key ? { "X-Recall-Key": key } : {}),
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("Can't reach your Recall server. Is it running?");
  }

  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof data?.detail === "string" ? data.detail : null;
    throw new Error(detail || `The Recall server returned an error (${response.status}).`);
  }
  if (data === null) throw new Error("That address isn't a Recall server.");
  return data;
}

export const recall = (text) =>
  api("/recall", { method: "POST", body: { user_id: USER_ID, text: text.slice(0, MAX_TEXT) } });

export const remember = (message) =>
  api("/remember", {
    method: "POST",
    body: { user_id: USER_ID, message: message.slice(0, MAX_TEXT) },
  });

export const saveMemory = (text) =>
  api("/memories", {
    method: "POST",
    body: {
      user_id: USER_ID,
      memory_text: text.slice(0, 2000),
      memory_type: "personal",
      importance_score: 5,
    },
  });

export const forget = (id) =>
  api(`/memory/${Number(id)}?user_id=${USER_ID}`, { method: "DELETE" });
