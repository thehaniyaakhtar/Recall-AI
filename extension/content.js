(() => {
  const site = RECALL_SITES[location.hostname];
  if (!site) return;

  const OPEN = "[Context from Recall: things I've told an AI before. Use only what's relevant.]";
  const CLOSE = "[End of Recall context]";
  const BLOCK = /\[Context from Recall:[\s\S]*?\[End of Recall context\]\s*/g;
  const SECRET = /-----BEGIN|\bsk-[\w-]{16,}|\bAKIA[A-Z0-9]{16}|\bgh[pousr]_\w{20,}|\b(password|passcode|otp|cvv)\b\s*(is|:|=)/i;

  let state = { connected: false, learn: false };
  let composer = null;
  let statusTimer = null;

  // ---------- Reading and writing the chatbot's message box ----------

  const visible = (el) => el.getClientRects().length > 0;

  function findComposer() {
    for (const selector of site.composer) {
      const match = [...document.querySelectorAll(selector)].find(visible);
      if (match) return match;
    }
    // Redesigned page: the lowest text box is nearly always the message box.
    return [...document.querySelectorAll('[contenteditable="true"], textarea')]
      .filter(visible)
      .sort((a, b) => b.getBoundingClientRect().bottom - a.getBoundingClientRect().bottom)[0] || null;
  }

  const readRaw = (el) => (el ? (el.value ?? el.innerText ?? "") : "");
  const readDraft = (el) => readRaw(el).replace(BLOCK, "").trim();
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  async function insertAtStart(el, text) {
    el.focus();
    if (el.value !== undefined) {
      el.setSelectionRange(0, 0);
      document.execCommand("insertText", false, text);
      el.setSelectionRange(el.value.length, el.value.length);
      return readRaw(el).includes(CLOSE);
    }

    // ProseMirror ignores a jump to the start for 200 ms after focus, and rich
    // editors notice cursor moves asynchronously.
    await wait(230);
    const moveCursor = async (side) => {
      const block = side === "collapseToStart" ? el.firstElementChild : el.lastElementChild;
      const selection = getSelection();
      selection.selectAllChildren(block || el);
      selection[side]();
      await wait(60);
    };
    await moveCursor("collapseToStart");

    // A paste keeps line breaks in the editors these sites use.
    const clipboardData = new DataTransfer();
    clipboardData.setData("text/plain", text);
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData, bubbles: true, cancelable: true }));
    await wait(60);
    if (!readRaw(el).includes(CLOSE)) {
      document.execCommand("insertText", false, text);
      await wait(60);
    }
    await moveCursor("collapseToEnd");
    return readRaw(el).includes(CLOSE);
  }

  // ---------- Background worker ----------

  async function ask(type, payload = {}) {
    if (!chrome.runtime?.id) throw new Error("Recall was updated. Reload this page.");
    const reply = await chrome.runtime.sendMessage({ type, ...payload });
    if (!reply?.ok) throw new Error(reply?.error || "Recall didn't respond.");
    return reply.data;
  }

  // ---------- Recall's own interface (closed off from the page) ----------

  const host = document.createElement("div");
  host.id = "recall-extension";
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `
    <style>
      :host { all: initial; position: fixed; z-index: 2147483000; display: none;
        font: 13px/1.5 system-ui, sans-serif; color: #eff2e8; }
      * { box-sizing: border-box; }
      [hidden] { display: none !important; }
      .stack { display: flex; flex-direction: column; align-items: flex-end; gap: 8px; }
      button { font: inherit; color: inherit; cursor: pointer; border: 0; background: none; }
      button:focus-visible, input:focus-visible { outline: 2px solid #c8f169; outline-offset: 2px; }
      .bar { display: flex; max-width: 340px; align-items: center; border-radius: 999px; background: #171a16;
        border: 1px solid #3a4035; box-shadow: 0 3px 14px rgb(0 0 0 / .25); }
      .pill { display: flex; min-width: 0; align-items: center; gap: 6px; padding: 5px 12px; font-weight: 600; }
      .mark { color: #c8f169; }
      .label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .undo { padding: 5px 12px 5px 0; color: #c8f169; font-weight: 600; }
      .panel { width: 340px; max-width: calc(100vw - 24px); padding: 14px; border-radius: 14px;
        background: #171a16; border: 1px solid #3a4035; box-shadow: 0 10px 34px rgb(0 0 0 / .35); }
      .title { margin: 0 0 10px; font-weight: 600; }
      .list { display: grid; gap: 2px; max-height: 230px; overflow-y: auto; }
      label { display: flex; gap: 9px; padding: 6px; border-radius: 8px; cursor: pointer; overflow-wrap: anywhere; }
      label:hover { background: #242920; }
      input { flex: none; margin: 3px 0 0; accent-color: #c8f169; }
      .actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 12px; }
      .actions button { padding: 6px 12px; border-radius: 8px; }
      .add { background: #c8f169; color: #1c2610; font-weight: 600; }
      .note { margin: 0; color: #b4bbab; }
    </style>
    <div class="stack">
      <div class="panel" role="dialog" aria-label="Recall memories" hidden>
        <p class="title"></p>
        <div class="list"></div>
        <div class="actions"><button class="close">Close</button><button class="add">Add to message</button></div>
      </div>
      <div class="bar" role="status">
        <button class="pill" title="Find memories for this message (Alt+R)"><span class="mark" aria-hidden="true">✳</span><span class="label">Recall</span></button>
        <button class="undo" hidden>Undo</button>
      </div>
    </div>`;
  const $ = (selector) => root.querySelector(selector);
  const [panel, title, list, add, label, undo] =
    [".panel", ".title", ".list", ".add", ".label", ".undo"].map($);

  function setStatus(text, { undoId = null, ms = 6000 } = {}) {
    clearTimeout(statusTimer);
    label.textContent = text;
    undo.hidden = undoId === null;
    undo.onclick = async () => {
      undo.hidden = true;
      try {
        await ask("forget", { id: undoId });
        setStatus("Forgotten");
      } catch (error) {
        setStatus(error.message);
      }
    };
    if (ms) statusTimer = setTimeout(resetStatus, ms);
  }

  function resetStatus() {
    clearTimeout(statusTimer);
    undo.hidden = true;
    label.textContent = state.connected ? "Recall" : "Connect Recall";
  }

  function closePanel({ refocus = true } = {}) {
    if (panel.hidden) return;
    panel.hidden = true;
    if (refocus) composer?.focus();
  }

  function showPanel(heading, memories = [], note = "") {
    title.textContent = heading;
    list.replaceChildren();
    for (const memory of memories) {
      const row = document.createElement("label");
      const box = Object.assign(document.createElement("input"), { type: "checkbox", checked: true });
      box.dataset.text = memory.memory_text;
      const text = document.createElement("span");
      text.textContent = memory.memory_text.length > 220
        ? `${memory.memory_text.slice(0, 220)}…` : memory.memory_text;
      row.append(box, text);
      list.append(row);
    }
    if (note) {
      list.append(Object.assign(document.createElement("p"), { className: "note", textContent: note }));
    }
    add.hidden = !memories.length;
    panel.hidden = false;
    place();
    (memories.length ? add : $(".close")).focus();
  }

  async function openRecall() {
    if (!state.connected) {
      chrome.runtime.sendMessage({ type: "open-panel" });
      return;
    }
    if (!panel.hidden) return closePanel();
    composer = findComposer();
    if (readRaw(composer).includes(CLOSE)) {
      return showPanel("Already added", [], "This message already has memories in it. Delete that part to search again.");
    }
    const draft = readDraft(composer);
    setStatus("Looking…", { ms: 0 });
    try {
      const { memories } = await ask("recall", { text: draft });
      resetStatus();
      if (memories.length) {
        showPanel(draft ? "Memories that fit this message" : "The main things Recall knows", memories);
      } else {
        showPanel("Nothing relevant yet", [], draft
          ? "Recall has no saved memory that fits this message."
          : "Keep chatting and Recall will pick up lasting facts about you.");
      }
    } catch (error) {
      resetStatus();
      showPanel("Recall couldn't search", [], error.message);
    }
  }

  async function addChosen() {
    const chosen = [...list.querySelectorAll("input:checked")]
      // Shortened, because ChatGPT and Claude turn very long pastes into attachments.
      .map((box) => `- ${box.dataset.text.replace(/\s+/g, " ").slice(0, 400)}`);
    closePanel();
    if (!chosen.length) return;
    composer = findComposer();
    const inserted = composer
      && (await insertAtStart(composer, `${OPEN}\n${chosen.join("\n")}\n${CLOSE}\n\n`));
    setStatus(inserted
      ? `Added ${chosen.length} ${chosen.length === 1 ? "memory" : "memories"}`
      : "Couldn't write in this message box");
  }

  // ---------- Learning from messages you send ----------

  async function learnFrom(el) {
    const text = readDraft(el);
    if (!state.connected || !state.learn || text.length < 12 || SECRET.test(text)) return;

    // Only count it as sent once the site has emptied the message box.
    let sent = false;
    for (let i = 0; i < 20 && !sent; i++) {
      await wait(150);
      sent = !readDraft(findComposer());
    }
    if (!sent) return;

    try {
      const { saved, updated } = await ask("remember", { text });
      if (saved.length === 1 && !updated.length) {
        setStatus(`Remembered: ${saved[0].memory_text}`, { undoId: saved[0].id, ms: 9000 });
      } else if (saved.length || updated.length) {
        setStatus([
          saved.length ? `Remembered ${saved.length} things` : "",
          updated.length ? `updated ${updated.length}` : "",
        ].filter(Boolean).join(", ").replace(/^u/, "U"));
      }
    } catch (error) {
      setStatus(error.message);
    }
  }

  // isTrusted ignores fake events made by the page's own scripts.
  // Capture phase on window: we read the message before the site clears it.
  let pending = false;
  async function onSend(el) {
    if (pending) return;
    pending = true;
    try {
      await learnFrom(el);
    } finally {
      pending = false;
    }
  }

  window.addEventListener("keydown", (event) => {
    if (!event.isTrusted) return;
    if (event.altKey && !event.ctrlKey && !event.metaKey && event.code === "KeyR") {
      event.preventDefault();
      event.stopImmediatePropagation();
      openRecall();
      return;
    }
    if (event.key === "Escape" && !panel.hidden) {
      event.stopImmediatePropagation();
      closePanel();
      return;
    }
    const plainEnter = event.key === "Enter" && !event.shiftKey && !event.isComposing;
    if (plainEnter) {
      const el = findComposer();
      if (el?.contains(event.target)) onSend(el);
    }
  }, true);

  window.addEventListener("click", (event) => {
    if (!event.isTrusted) return;
    if (event.target.closest?.(site.send.join(","))) onSend(findComposer());
    if (event.target !== host) closePanel({ refocus: false });
  }, true);

  // Keep typing inside Recall's panel from triggering the site's shortcuts.
  root.addEventListener("keydown", (event) => event.stopPropagation());
  $(".pill").addEventListener("click", openRecall);
  $(".close").addEventListener("click", () => closePanel());
  add.addEventListener("click", addChosen);

  // ---------- Staying next to the message box ----------

  function place() {
    composer = findComposer();
    if (!composer) {
      host.style.display = "none";
      return;
    }
    if (!host.isConnected) document.documentElement.append(host);
    // The rounded box around the text, not just the text itself.
    const box = (composer.closest("form, fieldset, input-area-v2") || composer).getBoundingClientRect();
    host.style.display = "block";
    host.style.right = `${Math.max(12, innerWidth - box.right + 8)}px`;
    host.style.bottom = `${Math.min(innerHeight - 40, Math.max(12, innerHeight - box.top + 8))}px`;
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (message.type === "state") {
      state = message.state;
      resetStatus();
    }
  });

  ask("state").then((initial) => { state = initial; resetStatus(); }).catch(() => {});
  const timer = setInterval(() => {
    if (!chrome.runtime?.id) { // extension was reloaded or removed
      clearInterval(timer);
      host.remove();
      return;
    }
    place();
  }, 400);
  addEventListener("resize", place);
  place();
})();
