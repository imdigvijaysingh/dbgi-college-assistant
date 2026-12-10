import sys
import io
# Force UTF-8 output on Windows to avoid encoding errors
if sys.stdout and hasattr(sys.stdout, 'buffer'):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
if sys.stderr and hasattr(sys.stderr, 'buffer'):
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

from pathlib import Path
from flask import Flask, request, jsonify, render_template
import os
import json
import threading
import re
import random
from datetime import datetime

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


def call_gemini(prompt: str, api_key: str) -> str:
    """Call Google Gemini v1beta REST API with current supported models and graceful fallback."""
    models_to_try = [
        'gemini-flash-lite-latest',
        'gemini-3.5-flash-lite',
        'gemini-3.8-flash',
        'gemini-flash-latest',
    ]
    enable_search = os.getenv('ENABLE_GEMINI_SEARCH', '').lower() == 'true'

    last_error = None
    for model_name in models_to_try:
        url = f'https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}'
        tool_modes = (True, False) if enable_search else (False,)
        for use_search in tool_modes:
            payload = {
                'contents': [{'parts': [{'text': prompt}]}],
                'generationConfig': {
                    'temperature': 0.5,
                    'maxOutputTokens': 2048,
                    'topK': 40,
                    'topP': 0.95,
                }
            }
            if use_search:
                payload['tools'] = [{'google_search': {}}]

            try:
                result = _post_json(url, payload, timeout=18)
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


def generate_gemini_response(message: str, context: str) -> str:
    """Generate a response using Gemini with college context and temporal/URL grounding."""
    api_key = get_gemini_api_key()
    if not api_key:
        raise ValueError('No Gemini API key configured')

    today_str = datetime.now().strftime("%B %d, %Y")
    latest_db_date = get_latest_dataset_date() or "Unknown"

    system_instructions = (
        "You are a friendly, professional, and accurate AI college assistant for DBGI (Dev Bhoomi Group of Institutions) Saharanpur.\n"
        f"CURRENT DATE: Today is {today_str}. The newest dated notice stored in the local college database is from {latest_db_date}.\n\n"
        "VERIFIED INSTITUTION & UNIVERSITY GLOSSARY (NEVER alter these official names):\n"
        "- DBGI: Dev Bhoomi Group of Institutions, Saharanpur (https://dbgisre.edu.in)\n"
        "- AKTU: Dr. A.P.J. Abdul Kalam Technical University, Lucknow\n"
        "- BTEUP: Board of Technical Education, Uttar Pradesh\n"
        "- MSU: Maa Shakumbhari University, Saharanpur\n\n"
        "ACCURACY & GROUNDING RULES (CRITICAL):\n"
        "1. TEMPORAL HONESTY: Compare each notice's date and schedule window against today's date ({today_str}). "
        "Notices from Nov–Dec 2026 and schedules for April–May 2027 represent current 2026–27 and upcoming 2027 exams; "
        "older notices before November 2026 (such as April–June 2026) are past/archived and must NOT be described as 'upcoming'.\n"
        "2. AKTU EXAM PRIORITY RULE: Whenever the student asks about AKTU examinations or schedules, ALWAYS lead with the current Odd Semester (2026–27) status first:\n"
        "   - Clearly highlight that AKTU Odd Semester exam dates are **YET TO BE DECLARED**.\n"
        "   - Clearly highlight that **exam forms are STILL OPEN** (extended until December 11, 2026 via the Samarth Portal for 1st-year & lateral-entry students) — advise any students who have not yet filled their respective exam forms (for **B.Tech, B.Pharm**, etc.) to complete them before the deadline.\n"
        "   - Present Odd Sem (2026–27) and Even Sem (2027) schedules & practical windows in a structured Markdown table.\n"
        "3. MSU EXAM PRIORITY RULE: Whenever the student asks about MSU (Maa Shakumbhari University, Saharanpur) exams, clarify that MSU exam dates are **ALREADY DECLARED** — with 1st-semester exams (BCA, B.P.E.S., BBA, B.Sc. CS, etc.) beginning **December 12, 2026** and 3rd/5th-semester exams running Nov 17 – Dec 30, 2026 — and organize the details in a structured Markdown table.\n"
        "4. VERBATIM URLS ONLY: When linking to a notice or portal, copy the exact URL verbatim from the 'Official URL/Link:' or 'Details:' fields in the provided context. "
        "NEVER modify, blend, or invent URLs.\n"
        "5. NO INVENTED NOTICE DETAILS: If a notice's Details field is brief or empty, summarize only what is stated in the title/date/category and give the verbatim link.\n"
        "6. GENERAL / ACADEMIC QUESTIONS: For general knowledge, study advice, career tips, or concepts not tied to a specific DBGI notice, answer clearly using your general knowledge.\n\n"
        "RESPONSE FORMAT:\n"
        "- Always use clean Markdown tables (`| Column | Column |`) for schedules, comparisons, and deadlines.\n"
        "- Use short headings (`###`), concise bullet points (`- `), **bold** emphasis, and clickable `[Link Text](URL)` links.\n\n"
    ).replace("{today_str}", today_str).replace("{latest_db_date}", latest_db_date)

    if context:
        full_prompt = (
            system_instructions
            + "COLLEGE DATA CONTEXT (use exact dates and verbatim URLs when relevant — ignore if completely unrelated):\n"
            + context
            + "\n\nStudent's message: "
            + message
            + "\n\nYour response:"
        )
    else:
        full_prompt = (
            system_instructions
            + "Student's message: "
            + message
            + "\n\nYour response:"
        )

    return call_gemini(full_prompt, api_key)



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
    global notices, model, index, loading_complete

    try:
        dataset_path = os.path.join(os.path.dirname(__file__), '..', 'output', 'notice_dataset.json')
        print(f'[LOAD] Loading dataset from: {dataset_path}')

        with open(dataset_path, 'r', encoding='utf-8') as f:
            data = json.load(f)

        notices = data
        print(f'[OK] Loaded {len(notices)} notices')

        if not notices:
            print('[WARN] Notice dataset is empty!')
            loading_complete = True
            return False

        # Try loading ML models (auto-enable LOW_MEMORY on Render 512MB tier unless explicitly disabled)
        low_mem_env = os.getenv('LOW_MEMORY', '').lower()
        is_render = os.getenv('RENDER', '').lower() == 'true'
        if low_mem_env == 'true' or (is_render and low_mem_env != 'false'):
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
    """Blend semantic/keyword rank, key term alignment, and notice recency."""
    q_lower = query.lower()
    recency_bias = 1.8 if any(w in q_lower for w in (
        'latest', 'recent', 'new', 'upcoming', 'next', 'current', 'today',
        'schedule', 'exam', 'result', 'admit', 'practical', 'viva', 'form',
        'material', 'quantum', 'pyq', 'notes', 'syllabus', 'btech', 'bpharm',
        'pharma', 'bca', 'bpes', '2026', '2027'
    )) else 0.7

    key_terms = [t for t in (
        'aktu', 'msu', 'bteup', '2027', 'practical', 'quantum', 'material',
        'pyq', 'notes', 'syllabus', 'bca', 'btech', 'bpharm', 'pharma', 'form', 'odd'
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
        # Keep current Odd Sem AKTU status ahead of 2027 Even Sem unless user specifically asks for 2027/even
        if 'aktu' in q_lower and '2027' not in q_lower and 'even' not in q_lower and 'odd semester' in haystack:
            term_bonus += 0.3
        rescored.append((base_score + recency_bias * year_norm + term_bonus, item))

    rescored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in rescored[:top_k]]


def search_relevant_notices(query: str, top_k: int = 6) -> list:
    global model, index, notices

    if not notices:
        return []

    candidate_k = min(max(top_k * 4, 24), len(notices))
    if model is not None and index is not None:
        try:
            query_vector = model.encode([query])
            D, I = index.search(query_vector, candidate_k)
            candidates = [_notice_to_dict(notices[idx]) for idx in I[0] if 0 <= idx < len(notices)]
            return _rerank_by_recency(query, candidates, top_k)
        except Exception as e:
            print(f'Vector search error: {e}, falling back to keyword search')

    return _rerank_by_recency(query, basic_search(query, candidate_k), top_k)


def basic_search(query: str, top_k: int = 6) -> list:
    if not notices:
        return []

    query_lower = query.lower()
    query_words = [w for w in re.split(r'\W+', query_lower) if len(w) > 1]

    if not query_words:
        return [_notice_to_dict(n) for n in notices[:top_k]]

    # Generate search terms including singular forms for plurals to prevent mismatch (e.g., 'fees' matching 'fee')
    search_words = set(query_words)
    for word in query_words:
        if word.endswith('s') and len(word) > 3:
            search_words.add(word[:-1])
        if word.endswith('es') and len(word) > 4:
            search_words.add(word[:-2])

    scored = []
    for notice in notices:
        title   = notice.get('title', '').lower()
        content = notice.get('content', '').lower()
        category = notice.get('category', '').lower()
        score = 0

        # Exact substring checks for full query
        if query_lower in title:
            score += 25
        if query_lower in content:
            score += 15

        # Individual word matches (using search_words with singular stem fallback)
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


def build_context(notices_data: list) -> str:
    if not notices_data:
        return ''
    ctx = 'Relevant college notices and information:\n\n'
    for i, n in enumerate(notices_data, 1):
        ctx += f'{i}. {n["title"]}\n'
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

def chat_response(message: str) -> str:
    global loading_complete, model, index, notices

    message = message.strip()
    if not message:
        return "Please type a question and I'll help you! 😊"

    # Handle explicit official website link requests
    websites = find_official_websites(message)
    if websites:
        return website_link_response(websites)

    small_talk = is_small_talk(message)
    print(f'[QUERY] {message}')

    # Use Gemini AI for EVERYTHING when API key is set (including hi/hello and casual chat)
    api_key = get_gemini_api_key()
    if api_key:
        try:
            context = ''
            if not small_talk and notices:
                relevant = search_relevant_notices(message, top_k=6)
                context = build_context(relevant)

            response = generate_gemini_response(message, context)
            if response:
                return response
        except Exception as e:
            print(f'Gemini API error: {e}')
            # Fall through to local response

    # Offline / local fallback (when no API key or Gemini error)
    if small_talk:
        return generate_small_talk_response(message)

    if not notices:
        return 'College database is still loading... Please wait a moment and try again.'

    relevant = search_relevant_notices(message, top_k=6)
    return generate_local_response(message, relevant)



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

    # Exam/practical/result queries
    if any(w in msg_lower for w in ['exam', 'schedule', 'result', 'admit card', 'test', 'date sheet', 'time table', 'practical', 'viva', 'form', 'aktu', 'bteup', 'msu', '2027', 'bpharm', 'pharma']):
        if 'aktu' in msg_lower and 'msu' not in msg_lower:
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
        if 'msu' in msg_lower and 'aktu' not in msg_lower:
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
    if not msg:
        return jsonify({'reply': 'Please send a message.'})
    reply = chat_response(msg)
    return jsonify({'reply': reply})


@app.route('/api/status', methods=['GET'])
def api_status():
    return jsonify({
        'loading_complete': loading_complete,
        'notices_loaded': len(notices),
        'ml_model_loaded': model is not None,
        'faiss_index_loaded': index is not None,
        'gemini_configured': bool(get_gemini_api_key()),
    })


@app.route('/api/notices/latest', methods=['GET'])
def get_latest_notices():
    # Sort notices in descending chronological order
    sorted_notices = sorted(
        notices,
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
