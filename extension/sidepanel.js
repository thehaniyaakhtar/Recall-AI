import { api, forget, getSettings, normalizeServerUrl, saveMemory, saveSettings, USER_ID } from "./api.js";

const $ = (id) => document.getElementById(id);
const views = ["chat", "memories", "settings"];
let history = [];
let memories = [];

function show(view) {
  for (const name of views) {
    $(name).hidden = name !== view;
    const tab = document.querySelector(`[data-view="${name}"]`);
    if (name === view) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  if (view === "memories") loadMemories();
  if (view === "chat") $("question").focus();
}

function setStatus(element, text, isError = false) {
  element.textContent = text;
  element.classList.toggle("error", isError);
}

// ---------- Chat ----------

function addMessage(kind, text) {
  const element = document.createElement("p");
  element.className = `message ${kind}`;
  element.textContent = text;
  $("messages").append(element);
  element.scrollIntoView({ block: "end" });
  return element;
}

$("chatForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = $("question").value.trim();
  const button = event.target.querySelector("button");
  if (!question || button.disabled) return;
  $("question").value = "";
  button.disabled = true;
  addMessage("user", question);
  const answer = addMessage("assistant", "Thinking…");
  try {
    const data = await api("/chat", {
      method: "POST",
      body: { user_id: USER_ID, question, history },
    });
    answer.textContent = data.answer;
    history = [
      ...history,
      { role: "user", text: question },
      { role: "assistant", text: data.answer.slice(0, 8000) },
    ].slice(-12);
    const changed = [...data.memories_saved, ...data.memories_updated];
    if (changed.length) addMessage("note", `Remembered: ${changed.map((m) => m.memory_text).join("; ")}`);
    if (data.memory_error) addMessage("note", data.memory_error);
  } catch (error) {
    answer.textContent = error.message;
    answer.classList.add("error");
    $("question").value ||= question;
  } finally {
    button.disabled = false;
    $("question").focus();
  }
});

$("question").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("chatForm").requestSubmit();
  }
});

// ---------- Memories ----------

async function loadMemories() {
  try {
    memories = (await api(`/memories/${USER_ID}`)).reverse();
    renderMemories();
  } catch (error) {
    $("memoryList").replaceChildren();
    setStatus($("memoryStatus"), error.message, true);
  }
}

function renderMemories() {
  const query = $("search").value.trim().toLowerCase();
  const matches = memories.filter((m) => m.memory_text.toLowerCase().includes(query));
  $("memoryList").replaceChildren(...matches.map((memory) => {
    const item = document.createElement("li");
    const text = document.createElement("span");
    text.textContent = memory.memory_text;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "Forget";
    remove.setAttribute("aria-label", `Forget: ${memory.memory_text}`);
    remove.addEventListener("click", async () => {
      // First click asks, second click deletes.
      if (remove.textContent === "Forget") {
        remove.textContent = "Sure?";
        setTimeout(() => { remove.textContent = "Forget"; }, 3000);
        return;
      }
      remove.disabled = true;
      try {
        await forget(memory.id);
        await loadMemories();
      } catch (error) {
        remove.disabled = false;
        setStatus($("memoryStatus"), error.message, true);
      }
    });
    item.append(text, remove);
    return item;
  }));
  setStatus($("memoryStatus"), matches.length ? "" : query ? "No memories match that search." : "Nothing saved yet.");
}

$("search").addEventListener("input", renderMemories);
$("addForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = $("newMemory").value.trim();
  if (!text) return;
  setStatus($("memoryStatus"), "Saving…");
  try {
    await saveMemory(text);
    $("newMemory").value = "";
    await loadMemories();
  } catch (error) {
    setStatus($("memoryStatus"), error.message, true);
  }
});

// ---------- Settings ----------

$("connectForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const status = $("connectStatus");
  try {
    const serverUrl = normalizeServerUrl($("serverUrl").value);
    const settings = { serverUrl, key: $("key").value.trim(), learn: $("learn").checked };
    // Localhost is allowed at install. Ask Chrome for anything else, just that site.
    if (serverUrl.startsWith("https:")) {
      const allowed = await chrome.permissions.request({ origins: [`${serverUrl}/*`] });
      if (!allowed) throw new Error("Chrome needs your permission to contact that server.");
    }
    setStatus(status, "Connecting…");
    const { memories: count } = await api("/status", { settings });
    if (typeof count !== "number") throw new Error("That address isn't a Recall server.");
    await saveSettings(settings);
    setStatus(status, `Connected. ${count} ${count === 1 ? "memory" : "memories"} saved.`);
  } catch (error) {
    setStatus(status, error.message, true);
  }
});

// Takes effect at once, so turning learning off never waits for a reconnect.
$("learn").addEventListener("change", () => saveSettings({ learn: $("learn").checked }));

document.querySelectorAll("[data-view]").forEach((tab) =>
  tab.addEventListener("click", () => show(tab.dataset.view)));

const settings = await getSettings();
$("serverUrl").value = settings.serverUrl || "http://127.0.0.1:8000";
$("key").value = settings.key;
$("learn").checked = settings.learn;
if (settings.serverUrl) {
  addMessage("note", "Recall uses your saved memories here, and remembers new lasting facts you mention.");
  show("chat");
} else {
  show("settings");
}
