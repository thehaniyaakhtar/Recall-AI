# Recall AI: one long-term memory for every AI chat

**Built with:** Python, FastAPI, LangGraph, PostgreSQL, Qdrant, Sentence Transformers, Google Gemini, Chrome extension (Manifest V3)

ChatGPT, Claude and Gemini each forget you, or remember you separately. Recall
is one memory that you own and can use with all of them:

- **Browser extension.** Learns lasting facts from the messages you send, and
  adds the relevant ones to a new message when you ask it to.
- **Chatbot.** Recall's own chat, in the browser side panel and on the web.
- **Memory server.** A FastAPI app that extracts, de-duplicates, stores and
  searches memories. The other two are both clients of it.

```text
ChatGPT / Claude / Gemini ── extension ──┐
Side panel chat ─────────────────────────┼── Recall server ── Postgres (memories)
Web app (/ui/) ──────────────────────────┘        ├── Qdrant (semantic search)
                                                  └── Gemini (extraction, answers)
```

## Features

- Create, list, update, and delete user-scoped memories through the API.
- Embed and retrieve relevant memories with Sentence Transformers and Qdrant.
- Generate answers with Gemini and LangGraph.
- Automatically extract durable facts from ordinary chat messages, avoid
  duplicates, and update or flag related memories when appropriate.
- Upload TXT and PDF files through the web interface.
- Use the responsive chat UI at `/ui/` to chat, manage memories, and search
  uploaded knowledge with relevant saved context.
- Evaluate retrieval quality and create a graph from measured evaluation runs.

## Requirements

- Python 3.10 to 3.13 (the pinned PyTorch has no 3.14 build)
- PostgreSQL (optional for local development; SQLite is used when
  `DATABASE_URL` is not set)
- Qdrant (optional; without `QDRANT_URL`, search vectors are kept in memory and
  rebuilt from the database at startup)
- A Gemini API key for AI-generated answers

## Setup

From the project directory, create and activate a virtual environment, then
install dependencies:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Create a `.env` file in the project root. Add the values for the services you
use:

```dotenv
GEMINI_API_KEY=your-gemini-api-key

# Needed for any server that isn't on your own computer. Use a long random value.
RECALL_API_KEY=your-recall-key

# Optional: defaults to gemini-2.5-flash. Google limits that model to accounts
# that already used it; new Gemini projects need a newer one.
GEMINI_MODEL=gemini-3.5-flash-lite

# Optional: defaults to a local SQLite database.
DATABASE_URL=postgresql://username:password@localhost:5432/long_term_memory

# Optional: defaults to an in-memory Qdrant collection.
QDRANT_URL=https://your-qdrant-instance
QDRANT_API_KEY=your-qdrant-api-key
```

Do not commit `.env` or put real credentials in source control.

## Run

Start the API and web app:

```powershell
python -m uvicorn app.main:app --reload
```

- Web app: <http://127.0.0.1:8000/ui/>
- API health response: <http://127.0.0.1:8000/>
- Interactive API docs: <http://127.0.0.1:8000/docs>

The database table is created automatically at application startup.

## Browser extension

Works in Chrome, Edge and other Chromium browsers (version 116 or newer).

1. Start the server, or deploy it.
2. Open `chrome://extensions`, turn on **Developer mode**, choose
   **Load unpacked** and pick the `extension` folder.
3. Click the Recall icon, enter the server address and key, and connect.

| Do this | To |
| --- | --- |
| Press `Alt+R`, or click **Recall** by the message box | See memories that fit your draft, then add the ones you want |
| Send a message as usual | Let Recall save any lasting facts in it, with Undo |
| Select text, right-click, **Remember this in Recall** | Save something yourself |
| Click the Recall icon | Chat with Recall, or search and delete memories |

Nothing is added to a message without you choosing it. While **Learn from
messages I send** is on, messages of 12 characters or more on the three
supported sites go to your Recall server and from there to the Gemini API.
Messages that look like they contain a password or API key are skipped, but the
check is simple, so don't rely on it.

If a site redesigns its page and Recall stops finding the message box, update
the selectors in `extension/sites.js`.

## Deploy on Railway

1. Create one project with two services: this repository and a PostgreSQL
   database.
2. In the **repository** service, under Variables, set:

   | Variable | Value |
   | --- | --- |
   | `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` (use your database service's exact name) |
   | `GEMINI_API_KEY` | your Gemini key |
   | `RECALL_API_KEY` | a long random value, also entered in the extension |

3. Under Settings, Networking, generate a public domain. Use that `https://`
   address in the extension.

`railway.json` sets the start command, so no other setup is needed.

| Message in the deploy log | Cause |
| --- | --- |
| `DATABASE_URL is missing or empty` | The variable is on the database service, or was never added to the app service |
| `unresolved variable reference` | The name inside `${{ }}` doesn't match the database service |
| host name can't be resolved | The app and database are in different projects or environments |
| `password authentication failed` | The URL was pasted by hand and is out of date; use the reference |

The app retries for about 40 seconds if the database is still starting.

## Conversational memory

Chat messages are checked for useful long-term facts before the assistant
retrieves context and answers. Greetings, small talk, and temporary details
should not be stored. New facts are embedded and written to PostgreSQL and
Qdrant; repeated facts are skipped. Explicit corrections can update a related
memory, while ambiguous contradictions are kept and reported so they can be
reviewed in the memory library.

The chat response keeps the existing `question`, `memories_used`, and `answer`
fields. It accepts an optional `history` list of earlier turns, and adds:

- `memories_saved` and `memories_updated`: facts that were saved or changed.
- `memory_conflicts`: conflicting facts that were retained for review.
- `memory_status` and `memory_error`: whether automatic memory processing
  succeeded. A memory-processing failure is surfaced, while Recall can still
  answer using previously stored memories.

The UI shows automatic-save feedback, the memories used for the current answer,
memory origin, and a list of uploaded documents. Manually adding, editing,
searching, and deleting memories remains available.

No database schema migration or new environment variable is required. Memory
origin is recorded in the existing `memory_type` column (`conversation:…`,
`manual:…`, or `file_memory`), and the API returns the readable category plus
an `origin` field. Existing rows without an origin marker are shown as saved
memories with an unknown origin; existing file chunks remain identifiable by
their stored source filename. New Qdrant vectors carry the owning `user_id`;
legacy vectors are still checked against PostgreSQL ownership before they can
be returned.

Chat messages are limited to 4,000 characters, saved memories to 2,000
characters, and TXT/PDF uploads to 10 MB.

## API overview

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/memories` | Create a memory |
| `GET` | `/memories/{user_id}` | List a user's memories |
| `GET` | `/memory/{memory_id}?user_id={user_id}` | Get one memory |
| `PUT` | `/memory/{memory_id}?user_id={user_id}` | Update a memory |
| `DELETE` | `/memory/{memory_id}?user_id={user_id}` | Delete a memory |
| `POST` | `/chat` | Chat, save useful facts, and answer using retrieved memories |
| `POST` | `/recall` | Find memories that fit a draft message |
| `POST` | `/remember` | Save lasting facts from a message, without replying |
| `GET` | `/status` | Check the address, key and database |
| `POST` | `/files/{user_id}` | Upload a TXT or PDF file |

When `RECALL_API_KEY` is set, every route above needs it in an `X-Recall-Key`
header. When it isn't, only requests from the same computer are accepted.

## Tests

```powershell
python -m unittest discover -s tests -t .
```

## Retrieval evaluation

`evaluate_memory.py` measures Recall@5, Mean Reciprocal Rank (MRR), and retrieval
latency using the configured database and Qdrant collection. Edit `TEST_CASES`
and `USER_ID` in the script to match memories in your own dataset, then run:

```powershell
python evaluate_memory.py
```

Each successful run appends measured results to
`evaluation/results/history.csv` and updates
`evaluation/results/retrieval_history.png`. The graph plots retrieval-quality
metrics over evaluation runs; latency is printed for each run. These are
retrieval measurements, not end-to-end Gemini response-time benchmarks.

Install the optional plotting dependency before running evaluation:

```powershell
python -m pip install -r requirements-evaluation.txt
```

No before/after benchmark data is included: a valid comparison requires running
both versions against the same dataset and evaluation cases. Do not interpret
the graph as a before/after comparison unless that baseline has been collected.

## Project layout

```text
app/
  agent/          LangGraph chat and retrieval
  database/       SQLAlchemy database setup and models
  memory/         Memory, retrieval, and file-processing services
  static/         Web interface
  vector_store/   Qdrant client and collection operations
  llm.py          The one place that calls Gemini
  security.py     Shared-key check
extension/        Browser extension (Manifest V3)
railway.json      Railway start command and health check
evaluate_memory.py
requirements.txt
```
