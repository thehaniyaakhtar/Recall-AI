// Where each chatbot keeps its message box and send button.
// If a site redesigns and Recall stops working there, this is the file to fix.
// eslint-disable-next-line no-unused-vars
const RECALL_SITES = {
  "chatgpt.com": {
    composer: ["#prompt-textarea"],
    send: ['[data-testid="send-button"]', "#composer-submit-button"],
  },
  "claude.ai": {
    composer: ['[data-testid="chat-input"]', 'div.ProseMirror[contenteditable="true"]'],
    send: ['button[aria-label="Send message" i]'],
  },
  "gemini.google.com": {
    composer: ['rich-textarea .ql-editor[contenteditable="true"]'],
    send: ["button.send-button", 'button[aria-label="Send message" i]'],
  },
};
