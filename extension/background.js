import { forget, getSettings, recall, remember, saveMemory } from "./api.js";

// Content scripts can read local storage by default. The key lives there.
chrome.storage.local.setAccessLevel({ accessLevel: "TRUSTED_CONTEXTS" });
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: "remember-selection",
      title: "Remember this in Recall",
      contexts: ["selection"],
    });
  });
});

chrome.contextMenus.onClicked.addListener(async ({ selectionText }) => {
  const text = (selectionText || "").trim();
  if (!text) return;
  try {
    await saveMemory(text);
    flashBadge("✓", "#4f7a12");
  } catch {
    flashBadge("!", "#b3261e");
  }
});

function flashBadge(text, color) {
  chrome.action.setBadgeBackgroundColor({ color });
  chrome.action.setBadgeText({ text });
  setTimeout(() => chrome.action.setBadgeText({ text: "" }), 3000);
}

// The only things a chat page's content script may ask for.
const handlers = {
  async state() {
    const { serverUrl, learn } = await getSettings();
    return { connected: Boolean(serverUrl), learn };
  },
  recall: ({ text }) => recall(String(text)),
  async remember({ text }) {
    const { serverUrl, learn } = await getSettings();
    if (!serverUrl || !learn) return { saved: [], updated: [], conflicts: [] };
    return remember(String(text));
  },
  forget: ({ id }) => forget(id),
};

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (sender.id !== chrome.runtime.id) return;

  if (message.type === "open-panel" && sender.tab) {
    // Must run straight away: Chrome only allows this during a click.
    chrome.sidePanel.open({ tabId: sender.tab.id }).catch(() => {});
    return;
  }

  const handler = Object.hasOwn(handlers, message.type) ? handlers[message.type] : null;
  if (!handler) return;
  Promise.resolve(handler(message))
    .then((data) => sendResponse({ ok: true, data }))
    .catch((error) => sendResponse({ ok: false, error: error.message }));
  return true; // answer later
});

// Tell open chat tabs when the connection or the learning switch changes.
chrome.storage.onChanged.addListener(async () => {
  const state = await handlers.state();
  for (const tab of await chrome.tabs.query({})) {
    chrome.tabs.sendMessage(tab.id, { type: "state", state }).catch(() => {});
  }
});
