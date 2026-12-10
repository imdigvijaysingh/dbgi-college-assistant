# 🎓 DBGI College Assistant (v3)

An AI-powered **Retrieval-Augmented Generation (RAG)** campus assistant web application built for **Dev Bhoomi Group of Institutions (DBGI), Saharanpur** (`https://dbgisre.edu.in/`). It answers student queries about **AKTU**, **BTEUP**, and **MSU (Maa Shakumbhari University)** exam schedules, exam forms, practicals, placements, admissions, fee structures, study materials, and college notices.

---

## ✨ Key Features

- **RAG Semantic Search:** Uses `all-MiniLM-L6-v2` Sentence Transformers + **FAISS** (`IndexFlatL2`) over **207** structured college records with recency-weighted reranking.
- **Google Gemini Integration (`v1beta`):** Routes greetings, casual chat, and context-grounded college Q&A through Gemini (`gemini-flash-lite-latest` with multi-model fallback and strict date/URL grounding).
- **Offline & Low-Memory Resilience:**
  - Automatically falls back to formatted local responses (`generate_local_response()`) when no API key is set or if an API call fails.
  - Supports `LOW_MEMORY=true` keyword search (`basic_search()`) to run smoothly on 512MB RAM cloud tiers without loading PyTorch/FAISS.
- **Interactive v3 Web UI:**
  - Animated multi-stage AI *"Thinking..."* indicator and character-by-character typewriter streaming with a **Stop** button.
  - Styled Markdown tables, colored section headings, clickable official links, and status badges (`YET TO BE DECLARED`, `STILL OPEN`, `ALREADY DECLARED`).
  - **Live Announcements** feed (`/api/notices/latest`), 6 Quick Topic shortcuts, Light/Dark mode, and 3 color presets (*Aurora Indigo*, *Emerald Mint*, *Velvet Sunset*).

---

## 🏗️ System Architecture

```text
Offline Pipeline:
  scraper/scrape.py ──▶ Scripts/clean_data.py ──▶ Scripts/build_notice_dataset.py ──▶ output/notice_dataset.json (207)
                                                          ▲                                       │
                                            output/manual_updates.json                            ▼
                                                                                      vector_db/notice_index.faiss

Live Runtime (Flask + RAG):
  Browser UI (index.html + app.js + styles.css)
        │  POST /api/chat
        ▼
  Scripts/app.py
   ├─ Explicit link requests ──▶ Official DBGI portal links
   ├─ Small talk (hi/hello)  ──▶ Gemini API (or local greeting fallback)
   └─ College / General Q&A  ──▶ FAISS Vector Search (or basic_search if LOW_MEMORY)
                                      │
                                      ▼
                               Top-6 Recency-Reranked Context
                                      │
                        ┌─────────────┴─────────────┐
                        ▼                           ▼
               Google Gemini API           Offline Local Formatter
           (gemini-flash-lite-latest)     (Structured tables & bullets)
```

---

## 📦 Tech Stack

- **Backend:** Python 3.8–3.12, Flask, Gunicorn
- **Embeddings & Vector DB:** `sentence-transformers` (`all-MiniLM-L6-v2`), `faiss-cpu`, `numpy`, `torch`
- **LLM API:** Google Gemini REST API (`v1beta`)
- **Scraping & Parsing:** `requests`, `beautifulsoup4`, `lxml`, `pypdf`, `chardet`
- **Frontend:** HTML5, CSS3 (custom variables & responsive themes), Vanilla JavaScript (`fetch`, `AbortController`, custom Markdown/table renderer)

---

## 🚀 Quick Start (Local Development)

### 1. Prerequisites
- Python 3.8 – 3.12
- `pip` package manager

### 2. Install Dependencies
```bash
pip install -r requirements.txt
```
*(If running the offline web scraper `scraper/scrape.py`, also install `beautifulsoup4` and `pypdf`.)*

### 3. Configure Environment Variables
Create `Scripts/.env` (see [Scripts/.env.example](Scripts/.env.example)):

```ini
GEMINI_API_KEY=your_gemini_api_key_here
# Optional: set to true on 512MB RAM hosts (skips PyTorch/FAISS)
# LOW_MEMORY=true
# Optional: enable Gemini Google Search Grounding (requires billing quota)
# ENABLE_GEMINI_SEARCH=true
```

> **Note:** `Scripts/.env` is excluded via `.gitignore` so API keys are never committed. Without an API key, the assistant still runs offline using local structured responses.

### 4. Run the Server
From the project root:
```bash
python run_server.py
```
Or from `Scripts/`:
```bash
cd Scripts
python app.py
```
Open **`http://localhost:5000`** in your browser (first-time startup downloads/loads `all-MiniLM-L6-v2` in the background; the sidebar indicator switches to **Online** once ready).

---

## 🔄 Updating the Notice Database

1. Add or update curated entries in `output/manual_updates.json` (or clean scraped files in `processed/`).
2. Rebuild the unified dataset and FAISS index from `Scripts/`:
   ```bash
   cd Scripts
   python build_notice_dataset.py
   python build_notice_faiss.py
   ```
3. Restart `run_server.py` (startup also auto-rebuilds `notice_index.faiss` if its vector count differs from `notice_dataset.json`).

---

## 🌐 API Endpoints

| Endpoint | Method | Description |
|---|---|---|
| `/` | `GET` | Serves the v3 web chat interface (`Scripts/templates/index.html`). |
| `/api/chat` | `POST` | Accepts `{"message": "..."}` and returns `{"reply": "..."}`. |
| `/api/status` | `GET` | Returns readiness flags (`loading_complete`, `notices_loaded`, `ml_model_loaded`, `faiss_index_loaded`, `gemini_configured`). |
| `/api/notices/latest` | `GET` | Returns the 4 newest chronologically sorted notices for the home screen feed. |

---

## 📁 Project Structure

```text
.
├── run_server.py                                  # Root Flask launcher (port 5000)
├── requirements.txt                               # Runtime & deployment dependencies
├── DEPLOYMENT.md                                  # Local, Nginx+Gunicorn, Docker, and Render guide
├── DBGI_College_Assistant_Project_Documentation.docx  # Complete B.Tech group project report
├── output/
│   ├── notice_dataset.json                        # Unified knowledge base (207 records)
│   └── manual_updates.json                        # Curated AKTU, MSU & study material updates
├── vector_db/
│   └── notice_index.faiss                         # Active 384-D FAISS vector index (207 vectors)
├── scraper/
│   └── scrape.py                                  # HTML & PDF crawler for dbgisre.edu.in
├── processed/                                     # Cleaned text notices & admission.txt JSON
└── Scripts/
    ├── app.py                                     # Flask backend, RAG search & Gemini integration
    ├── build_notice_dataset.py                    # Dataset builder & deduplicator
    ├── build_notice_faiss.py                      # FAISS vector index builder
    ├── clean_data.py                              # Raw text cleaner
    ├── setup.py                                   # Dependency & asset checker
    ├── templates/index.html                       # Chat UI shell
    └── static/                                    # app.js, styles.css, image.png
```

---

## ☁️ Deployment

See [DEPLOYMENT.md](DEPLOYMENT.md) for full instructions on deploying to **Render** (`pip install -r requirements.txt` → `cd Scripts && gunicorn --bind 0.0.0.0:$PORT app:app` with `LOW_MEMORY=true`), **Docker**, or **Linux (Gunicorn + Nginx)**.

---

## 📄 License

MIT License — Built as a B.Tech 7th Semester Group Project for DBGI Saharanpur.
