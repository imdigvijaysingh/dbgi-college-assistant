import sys
import io
# Force UTF-8 output on Windows to avoid encoding errors
if sys.stdout and hasattr(sys.stdout, 'buffer'):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
if sys.stderr and hasattr(sys.stderr, 'buffer'):
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

from pathlib import Path
from flask import Flask, request, jsonify, render_template, Response
import os
import json
import threading
import re
import random
import difflib
from datetime import datetime

# Ensure parent directory is importable even when executed via `cd Scripts && python app.py`
_ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from Scripts.storage_service import (
    clear_faq_cache,
    export_session_document,
    generate_imagekit_auth,
    get_cached_faq_reply,
    get_current_session_text,
    get_relevant_history_context,
    get_storage_stats,
    list_chat_archives,
    list_uploaded_documents,
    load_uploaded_chunks_as_notices,
    save_chat_turn,
    save_faq_cache,
)
from Scripts.doc_processor import process_admin_document

try:
    import requests
except ImportError:
    requests = None

import urllib.request
import urllib.error

# ─── Load .env file automatically ─────────────────────────────────────────────
def _load_dotenv():
    """Load .env file from script directory or parent directory."""
    search_dirs = [
        Path(__file__).parent,
        Path(__file__).parent.parent,
    ]
    for d in search_dirs:
        env_file = d / '.env'
        if env_file.exists():
            print(f'[ENV] Loading .env from: {env_file}')
            with open(env_file, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith('#') and '=' in line:
                        key, _, val = line.partition('=')
                        key = key.strip()
                        val = val.strip().strip('"').strip("'")
                        if key and not os.getenv(key):  # Don't override existing env vars
                            os.environ[key] = val
            return True
    return False

_load_dotenv()

# Import ML libraries lazily
faiss = None
SentenceTransformer = None
np = None

app = Flask(__name__, template_folder='templates', static_folder='static')

# Global variables
notices = []
uploaded_notices = []
model = None
index = None
loading_complete = False

# ─── Small Talk ────────────────────────────────────────────────────────────────

SMALL_TALK_PATTERNS = {
    'greetings': ['hello', 'hi', 'hey', 'hiya', 'hii', 'good morning', 'good afternoon', 'good evening', 'sup'],
    'status':    ['how are you', 'how are u', "what's up", 'whats up', 'how are things', 'how is it going'],
    'thanks':    ['thank you', 'thanks', 'thx', 'thankyou', 'thank u', 'ty'],
    'farewell':  ['bye', 'goodbye', 'see you', 'see ya', 'talk later', 'later'],
    'identity':  ['who are you', 'what are you', 'what can you do', 'are you a bot', 'are you human', 'your name'],
}

SMALL_TALK_RESPONSES = {
    'greeting': [
        "👋 Hi there! I'm your DBGI College Assistant. Ask me anything about placements, exams, notices, admissions, or campus events!",
        "Hello! Great to see you here. I can help you with college notices, exam schedules, placement drives, and more. What would you like to know?",
        "Hey! I'm your AI-powered college assistant. Feel free to ask me about AKTU, BTEUP, MSU exams, placements, or any college notice! 🎓",
    ],
    'status': [
        "I'm doing great, thanks for asking! 😊 Ready to help you with any college-related questions. What do you need?",
        "All systems go! 🚀 I'm here and ready to assist. Ask me about exams, placements, admissions, or college notices.",
    ],
    'thanks': [
        "You're welcome! 😊 Feel free to ask anything else about college notices, exams, or placements.",
        "Happy to help! 🎉 Let me know if you have more questions about DBGI or any college-related topics.",
    ],
    'farewell': [
        "Goodbye! 👋 Come back anytime you need help with college information.",
        "See you soon! Take care. I'll be here whenever you need college assistance. 🎓",
    ],
    'identity': [
        "I'm the DBGI College Assistant — an AI chatbot built to help students with college notices, placement drives, exam schedules (AKTU/BTEUP/MSU), admissions, and campus events. Just ask me anything! 🤖",
        "I'm your AI-powered assistant for DBGI Saharanpur. I know about placements, exams, notices, admissions, and campus life. What can I help you with today?",
    ],
}

WEBSITE_QUERY_KEYWORDS = [
    'official website',
    'official site',
    'website link',
    'website of',
    'site of',
    'website for',
    'link for',
    'url for',
]

WEBSITE_LINKS = [
    {
        'name': 'DBGI official website',
        'url': 'https://dbgisre.edu.in',
        'aliases': ['dbgi', 'dev bhoomi', 'dbgi site', 'dbgi website', 'dbgi homepage'],
    },
    {
        'name': 'DBGI notice board',
        'url': 'https://dbgisre.edu.in/category/notice-board/',
        'aliases': ['notice board', 'notice-board', 'noticeboard', 'dbgi notice board', 'dbgi notices', 'notices'],
    },
    {
        'name': 'DBGI placements page',
        'url': 'https://dbgisre.edu.in/category/placements/',
        'aliases': ['placement', 'placements', 'placement drive', 'campus drive', 'job fair', 'job drive', 'placement page'],
    },
    {
        'name': 'DBGI AKTU page',
        'url': 'https://dbgisre.edu.in/category/aktu/',
        'aliases': ['aktu', 'aktu site', 'aktu website', 'aktu page', 'aktu section'],
    },
    {
        'name': 'DBGI BTEUP page',
        'url': 'https://dbgisre.edu.in/category/bteup/',
        'aliases': ['bteup', 'bteup site', 'bteup website', 'bteup page', 'bteup section'],
    },
    {
        'name': 'DBGI MSU page',
        'url': 'https://dbgisre.edu.in/category/msu/',
        'aliases': ['msu', 'msu site', 'msu website', 'msu page', 'msu section'],
    },
    {
        'name': 'DBGI news page',
        'url': 'https://dbgisre.edu.in/category/news/',
        'aliases': ['news', 'dbgi news', 'news page'],
    },
]


def find_official_websites(message: str) -> list:
    """Return official website links only when the user explicitly asks for a site/link/URL."""
    text = message.strip().lower()

    # Do not hijack substantive questions (e.g., 'exam form on portal', 'scholarship link details')
    if any(w in text for w in ('exam', 'schedule', 'date sheet', 'practical', 'result', 'fee', 'syllabus', 'quantum', 'pyq', 'form')):
        if not any(kw in text for kw in WEBSITE_QUERY_KEYWORDS):
            return []

    has_website_intent = any(keyword in text for keyword in WEBSITE_QUERY_KEYWORDS) or (
        len(text.split()) <= 6 and bool(re.search(r'\b(website|link|url|site|portal)\b', text))
    )
    if not has_website_intent:
        return []

    matches = []
    seen_urls = set()

    for site in WEBSITE_LINKS:
        for alias in site['aliases']:
            if alias in text:
                if site['url'] not in seen_urls:
                    matches.append(site)
                    seen_urls.add(site['url'])
                break

    if matches:
        return matches

    return [
        WEBSITE_LINKS[0],  # DBGI official website
        WEBSITE_LINKS[3],  # DBGI AKTU page
        WEBSITE_LINKS[4],  # DBGI BTEUP page
        WEBSITE_LINKS[5],  # DBGI MSU page
        WEBSITE_LINKS[1],  # DBGI notice board
    ]


def website_link_response(sites: list) -> str:
    lines = ['Here are the official links you asked for:']
    for site in sites:
        lines.append(f"- [{site['name']}]({site['url']})")
    lines.append('Click any link above to visit the site directly.')
    return '\n'.join(lines)


def _match_small_talk_category(message: str):
    """Match pure small talk using whole-word boundaries without hijacking real college questions."""
    text = message.strip().lower()
    if not text or len(text) > 100:
        return None
    # Never treat messages containing college/academic keywords as pure small talk
    college_words = (
        'exam', 'schedule', 'aktu', 'msu', 'bteup', 'dbgi', 'placement', 'job',
        'admission', 'fee', 'result', 'admit', 'practical', 'viva', 'notice',
        'syllabus', 'quantum', 'pyq', 'study', 'scholarship', 'university', 'college', 'course'
    )
    if any(re.search(r'\b' + re.escape(cw) + r'\b', text) for cw in college_words):
        return None
    for cat, phrases in SMALL_TALK_PATTERNS.items():
        for phrase in phrases:
            if re.search(r'\b' + re.escape(phrase) + r'\b', text):
                return cat
    return None


def is_small_talk(message: str) -> bool:
    return _match_small_talk_category(message) is not None


def generate_small_talk_response(message: str) -> str:
    cat = _match_small_talk_category(message)
    key_map = {'greetings': 'greeting'}
    resp_key = key_map.get(cat, cat)
    if resp_key in SMALL_TALK_RESPONSES:
        return random.choice(SMALL_TALK_RESPONSES[resp_key])
    return "I'm here to help with your college-related questions! Ask me about placements, exams, notices, or admissions. 🎓"


# ─── Gemini API ────────────────────────────────────────────────────────────────

def get_gemini_api_key() -> str:
    """Try multiple env var names for the Gemini API key."""
    for key_name in ['GEMINI_API_KEY', 'GOOGLE_AI_STUDIO_API_KEY', 'AI_STUDIO_API_KEY', 'GOOGLE_API_KEY']:
        val = os.getenv(key_name, '')
        if val and len(val) > 10:
            return val
    return ''


def parse_notice_date(date_str: str) -> datetime:
    if not date_str or date_str == 'Static Info':
        return datetime.min
    for fmt in ("%B %d, %Y", "%B %Y"):
        try:
            return datetime.strptime(date_str.strip(), fmt)
        except Exception:
            pass
    return datetime.min


def clean_notice_url(url: str) -> str:
    """Strip WordPress #respond comment fragment from scraped notice URLs."""
    if not url:
        return ''
    return re.sub(r'#respond/?$', '', url.strip())


def clean_notice_content(content: str, title: str = '') -> str:
    """Remove leftover WordPress comment boilerplate from scraped notice content."""
    if not content:
        return ''
    boilerplate = {
        '*',
        'leave a reply',
        'cancel reply',
        'save my name, email, and website in this browser for the next time i comment.',
    }
    cleaned = []
    title_norm = title.strip().lower()
    for line in content.splitlines():
        s = line.strip()
        if not s or s.lower() in boilerplate:
            continue
        if title_norm and s.lower() == title_norm and not cleaned:
            continue
        cleaned.append(s)
    return '\n'.join(cleaned)


def get_latest_dataset_date() -> str:
    """Return the formatted date of the newest dated notice in memory."""
    if not notices:
        return ''
    newest = max((parse_notice_date(n.get('date', '')) for n in notices), default=datetime.min)
    return newest.strftime("%B %d, %Y") if newest != datetime.min else ''


def _extract_gemini_text(result: dict) -> str:
    candidates = result.get('candidates', [])
    if not candidates:
        return ''
    parts = candidates[0].get('content', {}).get('parts', [])
    texts = [p.get('text', '') for p in parts if isinstance(p, dict) and not p.get('thought') and p.get('text')]
    return ''.join(texts).strip()


def _post_json(url: str, payload: dict, timeout: int = 25):
    if requests is not None:
        resp = requests.post(url, json=payload, headers={'Content-Type': 'application/json'}, timeout=timeout)
        if not resp.ok:
            raise urllib.error.HTTPError(url, resp.status_code, resp.text[:300], resp.headers, None)
        return resp.json()
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def call_gemini_parts(parts: list, api_key: str, temperature: float = 0.4, allow_search: bool = True) -> str:
    """Call Google Gemini v1beta REST API with arbitrary text/multimodal parts and model fallback."""
    models_to_try = [
        'gemini-flash-lite-latest',
        'gemini-3.5-flash-lite',
        'gemini-3.8-flash',
        'gemini-flash-latest',
    ]
    enable_search = allow_search and os.getenv('ENABLE_GEMINI_SEARCH', '').lower() == 'true'

    last_error = None
    for model_name in models_to_try:
        url = f'https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}'
        tool_modes = (True, False) if enable_search else (False,)
        for use_search in tool_modes:
            payload = {
                'contents': [{'parts': parts}],
                'generationConfig': {
                    'temperature': temperature,
                    'maxOutputTokens': 2048,
                    'topK': 40,
                    'topP': 0.95,
                }
            }
            if use_search:
                payload['tools'] = [{'google_search': {}}]

            try:
                result = _post_json(url, payload, timeout=35)
                text = _extract_gemini_text(result)
                if text:
                    print(f"[GEMINI] OK via {model_name} (search={use_search})")
                    return text
            except urllib.error.HTTPError as e:
                last_error = e
                err_body = ''
                if getattr(e, 'reason', None) and isinstance(e.reason, str):
                    err_body = e.reason
                elif hasattr(e, 'read'):
                    try:
                        err_body = e.read().decode('utf-8')[:200]
                    except Exception:
                        pass
                print(f"Gemini HTTP error ({model_name}, search={use_search}): {e.code} - {err_body[:200]}")
                if e.code in (400, 404, 429, 500, 503):
                    continue
                raise
            except Exception as e:
                last_error = e
                print(f"Gemini error ({model_name}, search={use_search}): {e}")
                continue

    if last_error:
        raise last_error
    return ''


def call_gemini(prompt: str, api_key: str) -> str:
    """Call Google Gemini v1beta REST API with text prompt."""
    return call_gemini_parts([{'text': prompt}], api_key, temperature=0.5, allow_search=True)


def generate_gemini_response(message: str, context: str, history_context: str = '', analysis_summary: str = '') -> str:
    """Generate a response using Gemini with college context, companion history, and temporal/URL grounding."""
    api_key = get_gemini_api_key()
    if not api_key:
        raise ValueError('No Gemini API key configured')

    today_str = datetime.now().strftime("%B %d, %Y")
    latest_db_date = get_latest_dataset_date() or "Unknown"

    system_instructions = (
        "You are the official AI college assistant for DBGI (Dev Bhoomi Group of Institutions), Saharanpur.\n"
        f"CURRENT DATE: Today is {today_str}. The newest dated notice stored in the local college database is from {latest_db_date}.\n\n"
        "VERIFIED INSTITUTION & UNIVERSITY GLOSSARY (NEVER alter these official names):\n"
        "- DBGI: Dev Bhoomi Group of Institutions, Saharanpur (https://dbgisre.edu.in)\n"
        "- AKTU: Dr. A.P.J. Abdul Kalam Technical University, Lucknow\n"
        "- BTEUP: Board of Technical Education, Uttar Pradesh\n"
        "- MSU: Maa Shakumbhari University, Saharanpur\n\n"
        "ACCURACY, COMPANION & GROUNDING RULES (CRITICAL):\n"
        "1. TEMPORAL HONESTY: Compare each notice's date and schedule window against today's date ({today_str}). "
        "Notices from Nov–Dec 2026 and schedules for April–May 2027 represent current 2026–27 and upcoming 2027 exams; "
        "older notices before November 2026 (such as April–June 2026) are past/archived and must NOT be described as 'upcoming'.\n"
        "2. AKTU EXAM PRIORITY RULE: Whenever the student asks about AKTU examinations or schedules, ALWAYS check first whether any [ADMIN-UPLOADED OFFICIAL NOTICE] in context has newer dates/deadlines. Otherwise lead with the Odd Semester (2026–27) status:\n"
        "   - Clearly highlight that AKTU Odd Semester exam dates are **YET TO BE DECLARED** (unless a newer uploaded official notice states otherwise).\n"
        "   - Clearly highlight that **exam forms are STILL OPEN** (extended until December 11, 2026 via the Samarth Portal, or any newer extended deadline stated in an uploaded official notice) — advise students who have not yet filled their exam forms (for **B.Tech, B.Pharm**, etc.) to complete them before the deadline.\n"
        "   - Present Odd Sem (2026–27) and Even Sem (2027) schedules & practical windows in a structured Markdown table.\n"
        "3. MSU EXAM PRIORITY RULE: Whenever the student asks about MSU (Maa Shakumbhari University, Saharanpur) exams, check any uploaded notice first, otherwise clarify that MSU exam dates are **ALREADY DECLARED** — with 1st-semester exams (BCA, B.P.E.S., BBA, B.Sc. CS, etc.) beginning **December 12, 2026** and 3rd/5th-semester exams running Nov 17 – Dec 30, 2026 — and organize the details in a structured Markdown table.\n"
        "4. VERBATIM URLS ONLY: When linking to a notice or portal, copy the exact URL verbatim from the 'Official URL/Link:' or 'Details:' fields in the provided context. "
        "NEVER modify, blend, or invent URLs.\n"
        "5. COMPANION MEMORY & UNIVERSAL COURSE/SEM CLARIFICATION: Use the provided CONVERSATION & PAST SESSION MEMORY (if present) to remember the student's course/year/previous questions so replies feel personal, consistent, and supportive. "
        "Remember: DBGI covers EVERY branch, EVERY course (B.Tech, B.Pharm, BCA, BBA, MBA, MCA, Diploma/Polytechnic, B.P.E.S., B.A., B.Sc., B.Com., LL.B., etc.), and EVERY semester (1st–8th Sem). Never assume the student is B.Tech 4th year unless they tell you. "
        "Whenever a student asks specifically for exam dates or exam result dates without having provided both their course/branch and semester (either in this message or earlier in conversation history), politely ask them which course/branch and semester they are asking for.\n"
        "6. ADMIN-UPLOADED OFFICIAL NOTICES OVERRIDE OLDER DATA: Any notice labeled [ADMIN-UPLOADED OFFICIAL NOTICE] in the context is an authoritative notice uploaded directly by the college admin and SUPERSEDES older dataset entries or default dates above whenever they conflict. Always quote exact dates, fees, and rules from it when relevant.\n"
        "7. NO INVENTED NOTICE DETAILS: If a notice's Details field is brief or empty, summarize only what is stated in the title/date/category and give the verbatim link.\n"
        "8. GENERAL / ACADEMIC QUESTIONS: For general knowledge, study advice, career tips, or concepts not tied to a specific DBGI notice, answer clearly using your general knowledge.\n\n"
        "RESPONSE FORMAT & TONE (CRITICAL):\n"
        "- **NO REPETITIVE INTROS OR FILLER:** Jump straight into the answer. NEVER start with 'Hello again!', 'Welcome back!', 'As your AI companion...', 'I would be more than happy to help...', or 'Based on our conversation history...'. Only say hello if the student literally just said hi/hello.\n"
        "- **CONCISE & SCANNABLE:** Keep replies crisp and to the point—skip repetitive disclaimers or generic closing paragraphs.\n"
        "- Always use clean Markdown tables (`| Column | Column |`) for schedules, comparisons, and deadlines.\n"
        "- Use short headings (`###`), concise bullet points (`- `), **bold** emphasis, and clickable `[Link Text](URL)` links.\n\n"
    ).replace("{today_str}", today_str).replace("{latest_db_date}", latest_db_date)

    prompt_sections = [system_instructions]
    if history_context:
        prompt_sections.append(
            "CONVERSATION & PAST SESSION MEMORY (archived in ImageKit & indexed by MongoDB — use for context and continuity):\n"
            + history_context
            + "\n"
        )
    if context:
        prompt_sections.append(
            "COLLEGE DATA CONTEXT (use exact dates and verbatim URLs when relevant — ignore if completely unrelated):\n"
            + context
            + "\n"
        )
    if analysis_summary:
        prompt_sections.append(
            "FULL STATEMENT KEYWORD ANALYSIS (automatically extracted from the student's complete query — honor all parsed course/year/semester & intent clues):\n"
            + analysis_summary
            + "\n"
        )
    prompt_sections.append("Student's message: " + message + "\n\nYour response:")
    return call_gemini("\n".join(prompt_sections), api_key)



# ─── Data Loading ──────────────────────────────────────────────────────────────

def _build_and_save_faiss_index(faiss_module, np_module, index_path: str, vector_db_path: str):
    """Build FAISS IndexFlatL2 from loaded notices and persist to disk."""
    print('[LOAD] Creating FAISS index from dataset...')
    texts = [f"{n.get('title','')} {n.get('category','')} {n.get('content','')}" for n in notices]
    embeddings = model.encode(texts, batch_size=32, show_progress_bar=True)
    embeddings = np_module.array(embeddings).astype('float32')
    dimension = embeddings.shape[1]
    built_index = faiss_module.IndexFlatL2(dimension)
    built_index.add(embeddings)
    os.makedirs(vector_db_path, exist_ok=True)
    faiss_module.write_index(built_index, index_path)
    print(f'[OK] Created and saved FAISS index with {len(notices)} items')
    return built_index


def load_data():
    global notices, uploaded_notices, model, index, loading_complete

    try:
        dataset_path = os.path.join(os.path.dirname(__file__), '..', 'output', 'notice_dataset.json')
        print(f'[LOAD] Loading dataset from: {dataset_path}')

        with open(dataset_path, 'r', encoding='utf-8') as f:
            data = json.load(f)

        notices = data
        print(f'[OK] Loaded {len(notices)} notices')

        try:
            uploaded_notices = load_uploaded_chunks_as_notices()
            if uploaded_notices:
                print(f'[OK] Loaded {len(uploaded_notices)} admin-uploaded document chunks')
        except Exception as ue:
            print(f'[WARN] Could not load uploaded chunks: {ue}')
            uploaded_notices = []

        if not notices:
            print('[WARN] Notice dataset is empty!')
            loading_complete = True
            return False

        # Try loading ML models (auto-enable LOW_MEMORY on Render/Vercel serverless unless explicitly disabled)
        low_mem_env = os.getenv('LOW_MEMORY', '').lower()
        is_serverless = os.getenv('RENDER', '').lower() == 'true' or bool(os.getenv('VERCEL'))
        if low_mem_env == 'true' or (is_serverless and low_mem_env != 'false'):
            print('[INFO] LOW_MEMORY mode is active. Skipping ML model loading (using keyword search + recency ranking).')
            model = None
            index = None
        else:
            try:
                import faiss as faiss_module
                import numpy as np_module
                from sentence_transformers import SentenceTransformer as ST

                print('[LOAD] Loading sentence transformer model...')
                model = ST('all-MiniLM-L6-v2')
                print('[OK] Loaded sentence transformer model')

                vector_db_path = os.path.join(os.path.dirname(__file__), '..', 'vector_db')
                index_path = os.path.join(vector_db_path, 'notice_index.faiss')

                if os.path.exists(index_path):
                    index = faiss_module.read_index(index_path)
                    if index.ntotal != len(notices):
                        print(f'[WARN] FAISS index count ({index.ntotal}) != dataset count ({len(notices)}); rebuilding...')
                        index = _build_and_save_faiss_index(faiss_module, np_module, index_path, vector_db_path)
                    else:
                        print('[OK] Loaded FAISS index successfully')
                else:
                    index = _build_and_save_faiss_index(faiss_module, np_module, index_path, vector_db_path)

            except Exception as e:
                print(f'[WARN] Could not load ML models: {e}')
                print('  App will use keyword search')
                model = None
                index = None

        loading_complete = True
        print('[OK] College assistant fully loaded and ready!')
        return True

    except Exception as e:
        print(f'[ERROR] Error in load_data: {e}')
        import traceback
        traceback.print_exc()
        loading_complete = True
        return False


print('Initializing college assistant...')
init_thread = threading.Thread(target=load_data, daemon=True)
init_thread.start()
print('College assistant initializing in background...')


# ─── Search ────────────────────────────────────────────────────────────────────

def _notice_to_dict(n: dict) -> dict:
    title = n.get('title', '')
    return {
        'title':    title,
        'date':     n.get('date', ''),
        'category': n.get('category', ''),
        'content':  clean_notice_content(n.get('content', ''), title),
        'url':      clean_notice_url(n.get('url', '')),
        'source':   n.get('source_file', ''),
    }


def _rerank_by_recency(query: str, candidates: list, top_k: int) -> list:
    """Blend semantic/keyword rank, key term alignment, and notice recency (respecting 'previous/past' queries)."""
    q_lower = query.lower()
    is_previous_ask = any(w in q_lower for w in ('previous', 'past', 'old', 'archive', 'last year', '2024', '2025'))
    recency_bias = 0.25 if is_previous_ask else (1.8 if any(w in q_lower for w in (
        'latest', 'recent', 'new', 'upcoming', 'next', 'current', 'today',
        'schedule', 'exam', 'result', 'admit', 'practical', 'viva', 'form',
        'material', 'quantum', 'pyq', 'notes', 'syllabus', 'btech', 'bpharm',
        'pharma', 'bca', 'bpes', '2026', '2027'
    )) else 0.7)

    key_terms = [t for t in (
        'aktu', 'msu', 'bteup', '2027', '2026', '2025', '2024', 'practical', 'quantum', 'material',
        'pyq', 'notes', 'syllabus', 'bca', 'btech', 'b.tech', 'bpharm', 'pharma', 'form', 'odd', 'even',
        'datesheet', 'date sheet', 'schedule', 'examination', '7th', '8th', '4th'
    ) if t in q_lower]

    total = len(candidates)
    rescored = []
    for rank, item in enumerate(candidates):
        base_score = (total - rank) / max(total, 1)
        dt = parse_notice_date(item.get('date', ''))
        if dt != datetime.min:
            year_norm = max(0.0, min(1.0, (dt - datetime(2021, 1, 1)).days / (6.0 * 365.25)))
        else:
            year_norm = 0.35

        haystack = f"{item.get('title', '')} {item.get('category', '')} {item.get('content', '')}".lower()
        term_hits = sum(1 for t in key_terms if t in haystack)
        term_bonus = 0.25 * term_hits
        if item.get('source', '').startswith('uploaded:'):
            term_bonus += 0.65
        if is_previous_ask and dt != datetime.min and dt < datetime(2026, 7, 1) and any(
            w in haystack for w in ('schedule', 'datesheet', 'date sheet', 'examination', 'sessional', 'internal')
        ):
            term_bonus += 0.55
        # Keep current Odd Sem AKTU status ahead of 2027 Even Sem unless user specifically asks for 2027/even/previous
        if not is_previous_ask and 'aktu' in q_lower and '2027' not in q_lower and 'even' not in q_lower and 'odd semester' in haystack:
            term_bonus += 0.3
        rescored.append((base_score + recency_bias * year_norm + term_bonus, item))

    rescored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in rescored[:top_k]]


def search_relevant_notices(query: str, top_k: int = 6) -> list:
    global model, index, notices, uploaded_notices

    if not notices and not uploaded_notices:
        return []

    candidate_k = min(max(top_k * 4, 24), max(len(notices), 1))
    candidates = []
    if model is not None and index is not None and notices:
        try:
            query_vector = model.encode([query])
            D, I = index.search(query_vector, candidate_k)
            candidates = [_notice_to_dict(notices[idx]) for idx in I[0] if 0 <= idx < len(notices)]
        except Exception as e:
            print(f'Vector search error: {e}, falling back to keyword search')
            candidates = basic_search(query, candidate_k)
    else:
        candidates = basic_search(query, candidate_k)

    # Always search admin-uploaded Hindi/English document chunks and keep top uploaded matches in context
    if uploaded_notices:
        uploaded_hits = _score_notices_list(query, uploaded_notices, top_k=min(4, len(uploaded_notices)))
        if len(uploaded_hits) < 2:
            existing_sigs = {(x.get('title', ''), x.get('source', '')) for x in uploaded_hits}
            for u in uploaded_notices[:2]:
                d = _notice_to_dict(u)
                if (d.get('title', ''), d.get('source', '')) not in existing_sigs:
                    uploaded_hits.append(d)
        reranked_base = _rerank_by_recency(query, candidates, top_k)
        seen = set()
        final_list = []
        for item in uploaded_hits[:3] + reranked_base:
            sig = (item.get('title', ''), item.get('source', ''))
            if sig not in seen:
                seen.add(sig)
                final_list.append(item)
        return final_list[:max(top_k, 8)]

    return _rerank_by_recency(query, candidates, top_k)


def _score_notices_list(query: str, source_list: list, top_k: int = 6) -> list:
    if not source_list:
        return []

    query_lower = query.lower()
    query_words = [w for w in re.split(r'[^a-zA-Z0-9\u0900-\u097F]+', query_lower) if len(w) > 1]

    if not query_words:
        return [_notice_to_dict(n) for n in source_list[:top_k]]

    # Generate search terms including singular forms for plurals to prevent mismatch (e.g., 'fees' matching 'fee')
    search_words = set(query_words)
    for word in query_words:
        if word.endswith('s') and len(word) > 3:
            search_words.add(word[:-1])
        if word.endswith('es') and len(word) > 4:
            search_words.add(word[:-2])

    scored = []
    for notice in source_list:
        title = notice.get('title', '').lower()
        content = notice.get('content', '').lower()
        category = notice.get('category', '').lower()
        score = 0

        if query_lower in title:
            score += 25
        if query_lower in content:
            score += 15

        for word in search_words:
            if word in title:
                score += 5
            if word in content:
                score += 3
            if word in category:
                score += 2
            for tw in title.split():
                if len(word) > 2 and len(tw) > 3 and word in tw:
                    score += 1

        if score > 0:
            scored.append((score, notice))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [_notice_to_dict(n) for _, n in scored[:top_k]]


def basic_search(query: str, top_k: int = 6) -> list:
    return _score_notices_list(query, notices, top_k=top_k)


def build_context(notices_data: list) -> str:
    if not notices_data:
        return ''
    ctx = 'Relevant college notices and information:\n\n'
    for i, n in enumerate(notices_data, 1):
        prefix = '[ADMIN-UPLOADED OFFICIAL NOTICE — SUPERSEDES OLDER DATES IF DIFFERENT] ' if str(n.get('source', '')).startswith('uploaded:') else ''
        ctx += f'{i}. {prefix}{n["title"]}\n'
        if n.get('date'):
            ctx += f'   Date: {n["date"]}\n'
        if n.get('category'):
            ctx += f'   Category: {n["category"]}\n'
        if n.get('content'):
            ctx += f'   Details: {n["content"]}\n'
        if n.get('url'):
            ctx += f'   Official URL/Link: {n["url"]}\n'
        ctx += '\n'
    return ctx


# ─── Main Chat Logic ───────────────────────────────────────────────────────────

# ─── Statement Keyword & Intent Analyzer ──────────────────────────────────────

_COURSE_SYNONYMS = {
    'btech': ('B.Tech', ['btech', 'b.tech', 'engineering', 'aktu']),
    'betch': ('B.Tech', ['btech', 'b.tech', 'engineering', 'aktu']),
    'btec': ('B.Tech', ['btech', 'b.tech', 'engineering', 'aktu']),
    'bteck': ('B.Tech', ['btech', 'b.tech', 'engineering', 'aktu']),
    'btehc': ('B.Tech', ['btech', 'b.tech', 'engineering', 'aktu']),
    'btch': ('B.Tech', ['btech', 'b.tech', 'engineering', 'aktu']),
    'btek': ('B.Tech', ['btech', 'b.tech', 'engineering', 'aktu']),
    'b tech': ('B.Tech', ['btech', 'b.tech', 'engineering', 'aktu']),
    'mtech': ('M.Tech', ['mtech', 'm.tech', 'aktu']),
    'm tech': ('M.Tech', ['mtech', 'm.tech', 'aktu']),
    'engineering': ('B.Tech', ['btech', 'b.tech', 'engineering']),
    'bpharma': ('B.Pharm', ['bpharma', 'b.pharm', 'bpharm', 'pharmacy', 'aktu']),
    'bpharm': ('B.Pharm', ['bpharma', 'b.pharm', 'bpharm', 'pharmacy', 'aktu']),
    'bphrm': ('B.Pharm', ['bpharma', 'b.pharm', 'bpharm', 'pharmacy']),
    'bpham': ('B.Pharm', ['bpharma', 'b.pharm', 'bpharm', 'pharmacy']),
    'b pharma': ('B.Pharm', ['bpharma', 'b.pharm', 'bpharm', 'pharmacy']),
    'b pharm': ('B.Pharm', ['bpharma', 'b.pharm', 'bpharm', 'pharmacy']),
    'mpharm': ('M.Pharm', ['mpharm', 'pharmacy']),
    'dpharm': ('D.Pharm', ['dpharm', 'pharmacy', 'bteup']),
    'pharmacy': ('Pharmacy', ['pharmacy', 'pharma', 'bpharm']),
    'pharma': ('Pharmacy', ['pharmacy', 'pharma', 'bpharm']),
    'bca': ('BCA', ['bca', 'msu']),
    'b ca': ('BCA', ['bca', 'msu']),
    'mca': ('MCA', ['mca', 'aktu']),
    'bba': ('BBA', ['bba', 'msu']),
    'mba': ('MBA', ['mba', 'aktu']),
    'bpes': ('B.P.E.S.', ['bpes', 'b.p.e.s', 'msu']),
    'bpess': ('B.P.E.S.', ['bpes', 'b.p.e.s', 'msu']),
    'physical education': ('B.P.E.S.', ['bpes', 'b.p.e.s', 'msu']),
    'diploma': ('Diploma', ['diploma', 'polytechnic', 'bteup']),
    'diplma': ('Diploma', ['diploma', 'polytechnic', 'bteup']),
    'polytechnic': ('Polytechnic', ['diploma', 'polytechnic', 'bteup']),
    'polytecnic': ('Polytechnic', ['diploma', 'polytechnic', 'bteup']),
    'bteup': ('Diploma/BTEUP', ['bteup', 'diploma', 'polytechnic']),
    'ba': ('B.A.', ['ba', 'b.a', 'msu']),
    'b a': ('B.A.', ['ba', 'b.a', 'msu']),
    'bsc': ('B.Sc.', ['bsc', 'b.sc', 'msu']),
    'b sc': ('B.Sc.', ['bsc', 'b.sc', 'msu']),
    'bcom': ('B.Com.', ['bcom', 'b.com', 'msu']),
    'b com': ('B.Com.', ['bcom', 'b.com', 'msu']),
    'llb': ('LL.B.', ['llb', 'll.b', 'msu']),
    'ballb': ('B.A. LL.B.', ['ballb', 'llb', 'msu']),
    'cse': ('B.Tech CSE', ['cse', 'btech', 'b.tech', 'computer science']),
    'computer science': ('CSE', ['cse', 'computer science', 'btech']),
    'mechanical': ('Mechanical', ['mechanical', 'btech', 'diploma']),
    'machanical': ('Mechanical', ['mechanical', 'btech', 'diploma']),
    'civil': ('Civil', ['civil', 'btech', 'diploma']),
    'ece': ('ECE', ['ece', 'electronics', 'btech']),
    'eee': ('EEE', ['eee', 'electrical', 'btech']),
    'electronics': ('ECE', ['electronics', 'ece', 'btech']),
    'electrical': ('Electrical', ['electrical', 'eee', 'btech']),
    'aiml': ('B.Tech AI/ML', ['aiml', 'btech', 'cse']),
    'biotech': ('Biotech', ['biotech', 'btech', 'bsc']),
    'biotechnology': ('Biotechnology', ['biotech', 'btech', 'bsc']),
    'agriculture': ('Agriculture', ['agriculture', 'ag', 'bsc']),
    'ag': ('Agriculture', ['agriculture', 'ag', 'bsc']),
}

_FUZZY_COURSE_KEYS = [k for k in _COURSE_SYNONYMS if ' ' not in k and len(k) >= 4]

_NON_COURSE_WORDS = {
    'batch', 'teach', 'reach', 'beach', 'sheet', 'sheets', 'check', 'which', 'their', 'there',
    'where', 'these', 'those', 'dates', 'dated', 'exams', 'exam', 'about', 'table', 'paper',
    'first', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'final', 'years',
    'previous', 'result', 'results', 'schedule', 'datesheet', 'timetable', 'notice', 'latest',
    'please', 'telling', 'asking', 'college', 'branch', 'course', 'semester', 'annual',
}

_ORDINAL_SEM_ALIASES = {
    '1st': '1st', 'ist': '1st', 'first': '1st', '1th': '1st',
    '2nd': '2nd', 'iind': '2nd', 'second': '2nd', '2th': '2nd',
    '3rd': '3rd', 'iiird': '3rd', 'third': '3rd', '3th': '3rd',
    '4th': '4th', '4rth': '4th', 'ivth': '4th', 'fourth': '4th', 'forth': '4th',
    '5th': '5th', '5rth': '5th', 'fifth': '5th',
    '6th': '6th', 'sixth': '6th',
    '7th': '7th', 'seventh': '7th',
    '8th': '8th', 'eighth': '8th',
}


def analyze_statement_keywords(text: str) -> dict:
    """Break a complete statement into tokens, bigrams, corrected typos, course/year/sem, and intent keywords."""
    raw = (text or '').strip()
    q = raw.lower()
    raw_words = re.findall(r'[a-z0-9.\u0900-\u097F]+', q)
    tokens = []
    for w in raw_words:
        collapsed = w.replace('.', '')
        if collapsed and collapsed not in tokens:
            tokens.append(collapsed)
        for sub in re.split(r'\.', w):
            if sub and sub not in tokens:
                tokens.append(sub)

    ordered_words = [w.replace('.', '') for w in re.findall(r'[a-z0-9.\u0900-\u097F]+', q) if w.replace('.', '')]
    bigrams = [f"{ordered_words[i]} {ordered_words[i + 1]}" for i in range(len(ordered_words) - 1)]

    courses = []
    expansions = []

    def _add_course(alias_key: str):
        label, exp = _COURSE_SYNONYMS[alias_key]
        if label not in courses:
            courses.append(label)
        for t in exp:
            if t not in expansions:
                expansions.append(t)

    # 1. Exact token & bigram course matching (preserving multi-word aliases like 'b tech', 'computer science')
    for candidate in bigrams + ordered_words + tokens:
        if candidate in _COURSE_SYNONYMS:
            _add_course(candidate)

    # Explicit check for uppercase IT branch or "it branch/dept" without colliding with pronoun "it"
    if re.search(r'\bIT\b', raw) or re.search(r'\b(branch|dept|department|btech|b\.tech)\s+it\b|\bit\s+(branch|dept|department|sem|year)\b', q):
        if 'IT' not in courses:
            courses.append('IT')
        for t in ('it', 'btech'):
            if t not in expansions:
                expansions.append(t)

    # 2. Fuzzy typo recovery for misspellings (e.g., betch -> btech, polytecnic -> polytechnic, diplma -> diploma)
    if not courses:
        for tok in ordered_words:
            if len(tok) >= 4 and tok not in _NON_COURSE_WORDS and not tok.isdigit():
                close = difflib.get_close_matches(tok, _FUZZY_COURSE_KEYS, n=1, cutoff=0.80)
                if close:
                    _add_course(close[0])

    # 3. Semester / year extraction across the complete statement
    sems = []
    for m in re.finditer(r'\b(1st|2nd|3rd|4th|5th|6th|7th|8th|first|second|third|fourth|forth|fifth|sixth|seventh|eighth|final|odd|even|1th|2th|3th|4rth|ist|iind|iiird)\s*(?:sem|semester|semster|semister|year|yr|yrs)?\b', q):
        tok = m.group(1)
        norm = _ORDINAL_SEM_ALIASES.get(tok, tok)
        full_phrase = m.group(0).strip()
        has_unit = any(u in full_phrase for u in ('sem', 'year', 'yr'))
        is_numeric_ord = tok in ('1st', '2nd', '3rd', '4th', '5th', '6th', '7th', '8th', '1th', '2th', '3th', '4rth', 'ist', 'iind', 'iiird')
        if is_numeric_ord or tok in ('odd', 'even') or (norm in ('1st', '2nd', '3rd', '4th', '5th', '6th', '7th', '8th', 'final') and has_unit):
            label = full_phrase
            if label not in sems:
                sems.append(label)

    for m in re.finditer(r'\b(?:sem|semester|semster|semister)\s*[-:]?\s*([1-8]|i{1,3}|iv|v|vi{0,3})\b|\b([1-8])\s*(?:sem|semester|semster|semister)\b', q):
        val = (m.group(1) or m.group(2) or '').strip()
        if val:
            label = f'{val} sem'
            if label not in sems:
                sems.append(label)

    for m in re.finditer(r'\b(?:year|yr)\s*[-:]?\s*([1-4])\b|\b([1-4])\s*(?:year|yr|yrs)\b', q):
        val = (m.group(1) or m.group(2) or '').strip()
        if val:
            label = f'{val} year'
            if label not in sems:
                sems.append(label)

    # Expand '4th year' -> '7th sem 8th sem final year', etc. for better notice retrieval
    year_to_sems = {
        '1st': ['1st sem', '2nd sem', '1st year'],
        '2nd': ['3rd sem', '4th sem', '2nd year'],
        '3rd': ['5th sem', '6th sem', '3rd year'],
        '4th': ['7th sem', '8th sem', '4th year', 'final year'],
    }
    for s in sems:
        if 'year' in s or 'yr' in s:
            for ord_k, extra_s in year_to_sems.items():
                if ord_k in s or ord_k[0] in s:
                    for xs in extra_s:
                        if xs not in expansions:
                            expansions.append(xs)

    # 4. Intent & topic keyword normalization (previous/datesheet/schedule/practical/result)
    intents = []
    if any(w in q for w in ('previous', 'past', 'old', 'archive', 'archived', 'earlier', 'last year', '2024', '2025')):
        intents.append('previous_archived')
        for t in ('previous', '2025', '2026', 'schedule', 'examination'):
            if t not in expansions:
                expansions.append(t)
    if any(w in q for w in ('datesheet', 'date sheet', 'date sheets', 'datesheets', 'timetable', 'time table', 'schedule')):
        intents.append('datesheet_schedule')
        for t in ('date sheet', 'datesheet', 'schedule', 'examination', 'time table'):
            if t not in expansions:
                expansions.append(t)
    if any(w in q for w in ('result', 'results', 'marks', 'marksheet')):
        intents.append('results')
    if any(w in q for w in ('practical', 'viva', 'lab')):
        intents.append('practicals')
    if any(w in q for w in ('exam form', 'form extension', 'fee', 'fees')):
        intents.append('exam_form')

    expanded_query = f"{raw} {' '.join(expansions)}".strip() if expansions else raw
    return {
        'tokens': ordered_words,
        'courses': courses,
        'sems': sems,
        'has_course': bool(courses),
        'has_sem': bool(sems),
        'intents': intents,
        'expansions': expansions,
        'expanded_query': expanded_query,
    }


def _is_exam_or_result_date_query(text: str) -> bool:
    q = text.lower()
    # Do not block study material requests, uploaded document/circular queries, or form-extension asks
    if any(w in q for w in (
        'study material', 'quantum', 'pyq', 'previous year', 'notes', 'syllabus',
        'uploaded', 'circular', 'pdf', 'document', 'exam form', 'form extension'
    )):
        return False
    return any(w in q for w in (
        'exam date', 'exam dates', 'exams date', 'next exam', 'exam schedule',
        'date sheet', 'datesheet', 'date sheets', 'datesheets', 'timetable', 'time table',
        'practical date', 'viva date', 'result date', 'results date',
        'exam result', 'exam results', 'results coming', 'back paper',
    )) or bool(re.search(r'\bwhen\b.*\b(exam|exams|practical|viva|result|results)\b', q))


def _extract_course_and_sem_status(text: str) -> tuple:
    info = analyze_statement_keywords(text)
    return info['has_course'], info['has_sem']


def _is_followup_message(message: str, has_current_history: bool = False) -> bool:
    if not has_current_history:
        return False
    q = message.lower()
    has_c, has_s = _extract_course_and_sem_status(q)
    if (has_c or has_s) and len(q.split()) <= 8:
        return True
    return any(re.search(r'\b' + w + r'\b', q) for w in ('it', 'that', 'this', 'more', 'elaborate', 'above', 'previous', 'earlier', 'my', 'i'))


def _build_course_sem_prompt(message: str, has_course: bool, has_sem: bool) -> str:
    missing = []
    if not has_course:
        missing.append("**course / branch** (e.g., B.Tech CSE, B.Pharm, BCA, BBA, MBA, MCA, Diploma/BTEUP, B.P.E.S., B.A./B.Sc./B.Com.)")
    if not has_sem:
        missing.append("**semester / year** (e.g., 1st Sem, 3rd Sem, 5th Sem, 7th Sem, or 2nd/4th Year)")
    need_txt = " and ".join(missing)
    return (
        f"I can check the exact **exam / result dates** for you across any DBGI program (AKTU, MSU, or BTEUP)! 🎓\n\n"
        f"Before I pull the schedule, could you please tell me your {need_txt}?\n\n"
        f"- *Example:* `B.Tech CSE 5th Sem` · `BCA 1st Sem` · `B.Pharm 3rd Sem` · `Diploma 2nd Year`"
    )


def chat_response(message: str, session_id: str = 'default') -> tuple:
    global loading_complete, model, index, notices

    message = message.strip()
    if not message:
        return "Please type a question and I'll help you! 😊", {}

    # Handle explicit official website link requests
    websites = find_official_websites(message)
    if websites:
        reply = website_link_response(websites)
        meta = save_chat_turn(session_id, message, reply)
        return reply, meta

    small_talk = is_small_talk(message)
    print(f'[QUERY] {message} (session={session_id})')

    # Fetch companion history & keyword-matched past MD transcripts from MongoDB -> ImageKit
    history_context = ''
    try:
        history_context = get_relevant_history_context(session_id, message)
    except Exception as he:
        print(f'[WARN] History context lookup skipped: {he}')

    # If asking specifically for exam dates or exam result dates without course + semester, ask first!
    current_session_text = ''
    try:
        current_session_text = get_current_session_text(session_id)
    except Exception:
        pass

    # Analyze the complete current statement by breaking it into normalized keywords
    stmt_msg = analyze_statement_keywords(message)
    stmt_session = stmt_msg if (stmt_msg['has_course'] and stmt_msg['has_sem']) else analyze_statement_keywords(f"{current_session_text}\n{message}".strip())

    if not small_talk and _is_exam_or_result_date_query(message):
        if not (stmt_session['has_course'] and stmt_session['has_sem']):
            reply = _build_course_sem_prompt(message, stmt_session['has_course'], stmt_session['has_sem'])
            meta = save_chat_turn(session_id, message, reply)
            return reply, meta

    # Combine short course/sem reply with recent CURRENT-session intent for better retrieval (never cross-session)
    has_curr_history = bool(current_session_text.strip())
    is_followup = _is_followup_message(message, has_current_history=has_curr_history)
    stmt_active = stmt_msg
    if is_followup and history_context:
        curr_block = history_context.split('Relevant past archived session')[0]
        last_q = re.findall(r'- Student asked:\s*(.+)', curr_block)
        if last_q:
            stmt_active = analyze_statement_keywords(f"{last_q[-1]} {message}")

    search_query = stmt_active['expanded_query']

    analysis_parts = []
    if stmt_active['courses']:
        analysis_parts.append(f"Course/Branch: {', '.join(stmt_active['courses'])}")
    if stmt_active['sems']:
        analysis_parts.append(f"Semester/Year: {', '.join(stmt_active['sems'])}")
    if stmt_active['intents']:
        analysis_parts.append(f"Detected Intents: {', '.join(stmt_active['intents'])}")
    if stmt_active['tokens']:
        analysis_parts.append(f"Statement Keywords: {', '.join(stmt_active['tokens'][:18])}")
    analysis_summary = '\n'.join(analysis_parts)

    # Fast zero-cost FAQ cache for standalone factual questions (bypassed for follow-ups or small talk)
    if not small_talk and not is_followup:
        cached = get_cached_faq_reply(search_query)
        if cached:
            print('[CACHE] Served fast FAQ cached response')
            meta = save_chat_turn(session_id, message, cached)
            return cached, meta

    # Use Gemini AI when API key is configured (including hi/hello and companion chat)
    api_key = get_gemini_api_key()
    if api_key:
        try:
            context = ''
            if not small_talk and (notices or uploaded_notices):
                relevant = search_relevant_notices(search_query, top_k=6)
                context = build_context(relevant)

            response = generate_gemini_response(
                message, context, history_context=history_context, analysis_summary=analysis_summary
            )
            if response:
                if not small_talk and not is_followup:
                    save_faq_cache(search_query, response)
                meta = save_chat_turn(session_id, message, response)
                return response, meta
        except Exception as e:
            print(f'Gemini API error: {e}')

    # Offline / local fallback (when no API key or Gemini error)
    if small_talk:
        reply = generate_small_talk_response(message)
        meta = save_chat_turn(session_id, message, reply)
        return reply, meta

    if not notices and not uploaded_notices:
        return 'College database is still loading... Please wait a moment and try again.', {}

    relevant = search_relevant_notices(search_query, top_k=6)
    reply = generate_local_response(search_query, relevant)
    meta = save_chat_turn(session_id, message, reply)
    return reply, meta



def generate_local_response(message: str, relevant_notices: list) -> str:
    """Generate a structured local response when no API is available."""
    if not relevant_notices:
        return (
            "I couldn't find specific information about that in my database. "
            "Try asking about: **placements**, **AKTU exams**, **BTEUP notices**, "
            "**MSU results**, **admissions**, or **campus events**."
        )

    msg_lower = message.lower()

    def format_notices(notices_list, label, limit=5):
        resp = f'Here are {label} I found:\n\n'
        for n in notices_list[:limit]:
            resp += f'📌 **{n["title"]}**\n'
            if n.get('date'):
                resp += f'   📅 **Date**: {n["date"]}'
            if n.get('category'):
                resp += f' | 🏷️ **Category**: {n["category"]}'
            resp += '\n'
            if n.get('content'):
                resp += f'   📝 **Details**: {n["content"]}\n'
            if n.get('url'):
                resp += f'   🔗 **Link**: [{n["title"]}]({n["url"]})\n'
            resp += '\n'
        return resp.strip()

    # Placement queries
    if any(w in msg_lower for w in ['placement', 'job', 'hiring', 'recruit', 'company', 'interview', 'campus drive']):
        items = [n for n in relevant_notices if 'placement' in (n.get('category','') + n.get('title','')).lower() or 'job' in n.get('title','').lower()]
        if items:
            return format_notices(items, 'placement-related notices')

    # Study material / notes / PYQ queries
    if any(w in msg_lower for w in ['study material', 'quantum', 'pyq', 'previous year', 'notes', 'syllabus', 'playlist']):
        items = [n for n in relevant_notices if any(w in (n.get('title','') + n.get('content','')).lower()
                 for w in ['study material', 'quantum', 'previous year', 'pyq', 'syllabus', 'notes'])]
        if items:
            return format_notices(items, 'study materials & question paper resources')

    # Prioritize specifically matched admin-uploaded documents (Hindi/English datasheets & circulars)
    uploaded_items = [n for n in relevant_notices if n.get('source', '').startswith('uploaded:')]
    if uploaded_items:
        boilerplate = {
            'when', 'what', 'where', 'which', 'how', 'are', 'is', 'the', 'for', 'of', 'in', 'on', 'to', 'and',
            'sem', 'semester', 'year', 'exam', 'exams', 'date', 'dates', 'result', 'results', 'notice',
            'schedule', 'time', 'table', 'datesheet', 'aktu', 'msu', 'bteup', 'btech', 'bca', 'bba', 'mba',
            'mca', 'bpharm', 'pharma', 'bpes', '1st', '2nd', '3rd', '4th', '5th', '6th', '7th', '8th', 'dbgi'
        }
        specific_words = [
            w for w in re.split(r'[^a-zA-Z0-9\u0900-\u097F]+', msg_lower)
            if len(w) > 2 and w not in boilerplate
        ]
        matched_uploaded = [
            n for n in uploaded_items
            if any(sw in (n.get('title', '') + ' ' + n.get('content', '')).lower() for sw in specific_words)
        ] if specific_words else uploaded_items
        if matched_uploaded:
            return format_notices(matched_uploaded, 'matching uploaded official documents & datasheets')

    # Exam/practical/result queries
    is_previous_ask = any(w in msg_lower for w in ('previous', 'past', 'old', 'archive', '2024', '2025'))
    if any(w in msg_lower for w in ['exam', 'schedule', 'result', 'admit card', 'test', 'date sheet', 'datesheet', 'time table', 'practical', 'viva', 'form', 'aktu', 'bteup', 'msu', '2027', 'bpharm', 'pharma', 'btech']):
        if not is_previous_ask and 'aktu' in msg_lower and 'msu' not in msg_lower:
            return (
                "### 📋 AKTU Examination & Form Status (B.Tech, B.Pharm & Carry-Over)\n\n"
                "**Important Advisory:** AKTU Odd Semester (2026–27) exam dates are YET TO BE DECLARED, and **exam forms are STILL OPEN** (extended until **December 11, 2026** via the Samarth Portal for 1st-year & lateral-entry students). Any student who has not yet filled their respective exam form (B.Tech, B.Pharm, etc.) should fill it immediately.\n\n"
                "| Exam Cycle | Theory Dates | Practical / Viva Dates | Status |\n"
                "|---|---|---|---|\n"
                "| **Odd Sem (2026–27)** | YET TO BE DECLARED (Expected mid-Dec 2026) | YET TO BE CONFIRMED (Revised college dates pending) | STILL OPEN till Dec 11 (1st Yr/Lateral); ERP closed Dec 7 |\n"
                "| **Even Sem (2027)** | April 20 – May 20, 2027 (Tentative) | May 1 – May 24, 2027 (Tentative) | Timetable releases March/April 2027 |\n\n"
                "- **Official AKTU Portal:** [AKTU Official Circulars](https://aktu.ac.in/)\n"
                "- **Academic Calendar PDF:** [AKTU Calendar 2026–27](https://recb.ac.in/News_content/25421notice_07142026.pdf)"
            )
        if not is_previous_ask and 'msu' in msg_lower and 'aktu' not in msg_lower:
            return (
                "### 🏛️ Maa Shakumbhari University (MSU), Saharanpur — Exam Schedule\n\n"
                "**Status:** MSU Odd Semester (2026–27) exam dates are ALREADY DECLARED, with 1st-semester exams starting **December 12, 2026**.\n\n"
                "| Semester / Course | Odd-Sem Theory (2026–27) | Even-Sem (2027) | Practical / Viva |\n"
                "|---|---|---|---|\n"
                "| **1st Sem (BCA, B.P.E.S., BBA, B.Sc. CS, B.Voc IT)** | Starts **Dec 12, 2026** (09:00 AM – 12:00 PM) | April – May 2027 | Notified after theory exams |\n"
                "| **1st Sem (B.A., B.Sc., B.Com., LL.B.)** | Starts **Dec 11, 2026** (B.Sc. Ag. started Dec 9) | April – May 2027 | At college centres post-theory |\n"
                "| **3rd & 5th Sem (BCA, B.P.E.S., B.A., B.Sc., B.Com.)** | **Nov 17 – Dec 30, 2026** | April – May 2027 | Notified separately on MSU portal |\n\n"
                "- **Official MSU Portal:** [MSU Saharanpur Notifications](https://msuniversity.ac.in/)"
            )
        items = [n for n in relevant_notices if any(w in (n.get('title','') + n.get('category','') + n.get('content','')).lower()
                 for w in ['exam', 'schedule', 'result', 'admit', 'practical', 'viva', 'aktu', 'bteup', 'msu', '2027'])]
        if items:
            return format_notices(items, 'exam & practical notices')

    # Admission queries
    if any(w in msg_lower for w in ['admission', 'enroll', 'apply', 'form', 'registration']):
        items = [n for n in relevant_notices if 'admission' in (n.get('title','') + n.get('category','')).lower()]
        if items:
            return format_notices(items, 'admission-related notices')

    # Generic — show top results
    return format_notices(relevant_notices, 'relevant college notices', limit=4) + '\n\nNeed more details? Try rephrasing your question with specific keywords.'


# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route('/')
def home():
    return render_template('index.html')


@app.route('/api/chat', methods=['POST'])
def api_chat():
    data = request.get_json() or {}
    msg = data.get('message', '').strip()
    session_id = data.get('session_id', 'default').strip() or 'default'
    if not msg:
        return jsonify({'reply': 'Please send a message.'})
    reply, meta = chat_response(msg, session_id=session_id)
    return jsonify({
        'reply': reply,
        'session_id': meta.get('session_id', session_id),
        'history_url': meta.get('imagekit_url', ''),
        'turn_count': meta.get('turn_count', 0),
    })


@app.route('/api/status', methods=['GET'])
def api_status():
    stats = get_storage_stats()
    return jsonify({
        'loading_complete': loading_complete,
        'notices_loaded': len(notices) + len(uploaded_notices),
        'ml_model_loaded': model is not None,
        'faiss_index_loaded': index is not None,
        'gemini_configured': bool(get_gemini_api_key()),
        'mongodb_connected': stats.get('mongodb_connected', False),
        'imagekit_configured': stats.get('imagekit_configured', False),
        'uploaded_docs_count': stats.get('uploaded_docs_count', 0),
        'chat_archives_count': stats.get('chat_archives_count', 0),
    })


@app.route('/api/imagekit-auth', methods=['GET'])
def api_imagekit_auth():
    return jsonify(generate_imagekit_auth())


@app.route('/api/history', methods=['GET'])
def api_history():
    return jsonify({
        'archives': list_chat_archives(limit=20),
        'storage': get_storage_stats(),
    })


@app.route('/api/history/export', methods=['GET'])
def api_history_export():
    session_id = request.args.get('session_id', 'default')
    fmt = request.args.get('format', 'md')
    content_bytes, mimetype, filename = export_session_document(session_id, fmt=fmt)
    return Response(
        content_bytes,
        mimetype=mimetype,
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )


@app.route('/api/admin/docs', methods=['GET'])
def api_admin_docs():
    global uploaded_notices
    docs = list_uploaded_documents(limit=25)
    if docs and not uploaded_notices:
        uploaded_notices = load_uploaded_chunks_as_notices()
    return jsonify({'docs': docs})


@app.route('/api/admin/upload', methods=['POST'])
def api_admin_upload():
    global uploaded_notices
    expected_pw = os.getenv('ADMIN_PASSWORD', 'dbgi-admin').strip()

    if request.content_type and 'application/json' in request.content_type:
        body = request.get_json() or {}
        password = (body.get('password') or '').strip()
        title = (body.get('title') or '').strip()
        category = (body.get('category') or 'Notice Board').strip()
        imagekit_url = (body.get('imagekit_url') or '').strip()
        imagekit_file_id = (body.get('imagekit_file_id') or '').strip()
        filename = (body.get('filename') or 'notice.pdf').strip()
        file_bytes = b''
        if imagekit_url and requests is not None:
            res = requests.get(imagekit_url, timeout=45)
            if not res.ok:
                return jsonify({'ok': False, 'error': f'Could not fetch uploaded file from ImageKit ({res.status_code}).'}), 400
            file_bytes = res.content
    else:
        password = (request.form.get('password') or '').strip()
        title = (request.form.get('title') or '').strip()
        category = (request.form.get('category') or 'Notice Board').strip()
        imagekit_url = (request.form.get('imagekit_url') or '').strip()
        imagekit_file_id = (request.form.get('imagekit_file_id') or '').strip()
        f = request.files.get('file')
        if not f or not f.filename:
            return jsonify({'ok': False, 'error': 'Please choose a PDF, image, or text notice file.'}), 400
        filename = f.filename
        file_bytes = f.read()

    if password != expected_pw:
        return jsonify({'ok': False, 'error': 'Invalid admin passcode.'}), 403
    if not file_bytes:
        return jsonify({'ok': False, 'error': 'Uploaded file is empty.'}), 400

    api_key = get_gemini_api_key()
    gemini_mm = (lambda parts: call_gemini_parts(parts, api_key, temperature=0.2, allow_search=False)) if api_key else None

    try:
        result = process_admin_document(
            file_bytes=file_bytes,
            filename=filename,
            title=title or filename,
            category=category,
            imagekit_url=imagekit_url,
            imagekit_file_id=imagekit_file_id,
            gemini_multimodal_fn=gemini_mm,
        )
        uploaded_notices = load_uploaded_chunks_as_notices()
        clear_faq_cache()
        doc = result['doc']
        return jsonify({
            'ok': True,
            'message': f"The data and documents for '{doc['title']}' ({doc['page_count']} pages) have been read, analyzed, and are ready to answer questions for anyone!",
            'doc': doc,
        })
    except Exception as e:
        print(f'[ERROR] Admin upload failed: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/transcribe', methods=['POST'])
def api_transcribe():
    """Fallback audio transcription via Gemini multimodal when browser Web Speech API is unavailable."""
    api_key = get_gemini_api_key()
    if not api_key:
        return jsonify({'ok': False, 'error': 'Gemini API key is required for audio transcription fallback.'}), 503

    audio_file = request.files.get('audio')
    if not audio_file:
        return jsonify({'ok': False, 'error': 'No audio recording received.'}), 400

    audio_bytes = audio_file.read()
    if not audio_bytes:
        return jsonify({'ok': False, 'error': 'Audio recording is empty.'}), 400
    if len(audio_bytes) > 4 * 1024 * 1024:
        return jsonify({'ok': False, 'error': 'Audio clip is too large (max 4 MB).'}), 400

    import base64
    mime = (audio_file.mimetype or 'audio/webm').split(';')[0].strip()
    if not mime.startswith('audio/'):
        mime = 'audio/webm'
    b64 = base64.b64encode(audio_bytes).decode('ascii')

    try:
        transcript = call_gemini_parts(
            [
                {'inlineData': {'mimeType': mime, 'data': b64}},
                {'text': 'Transcribe this student voice query accurately into plain text (English/Hinglish/Hindi college terms as spoken). Return ONLY the transcribed text.'},
            ],
            api_key,
            temperature=0.1,
            allow_search=False,
        )
        return jsonify({'ok': True, 'text': (transcript or '').strip()})
    except Exception as e:
        print(f'[ERROR] Audio transcription failed: {e}')
        return jsonify({'ok': False, 'error': 'Could not transcribe audio. Please try again.'}), 500


@app.route('/api/notices/latest', methods=['GET'])
def get_latest_notices():
    # Sort merged notices (admin-uploaded + base) in descending chronological order
    sorted_notices = sorted(
        uploaded_notices + notices,
        key=lambda x: parse_notice_date(x.get('date', '')),
        reverse=True
    )
    
    seen_titles = set()
    latest_four = []
    for item in sorted_notices:
        title = item.get('title', '').strip()
        if not title or title in seen_titles:
            continue
        seen_titles.add(title)
        latest_four.append({
            'title': title,
            'category': item.get('category', 'Notice Board'),
            'date': item.get('date', 'Recent'),
            'url': clean_notice_url(item.get('url', ''))
        })
        if len(latest_four) >= 4:
            break
            
    return jsonify(latest_four)



if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False, use_reloader=False)
