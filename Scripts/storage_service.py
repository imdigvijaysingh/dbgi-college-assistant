"""Hybrid persistence layer: MongoDB Atlas (metadata/index/cache) + ImageKit (10 GB file/transcript storage) with local fallback."""

import hashlib
import hmac
import io
import json
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:
    requests = None

try:
    from pymongo import MongoClient, DESCENDING
except ImportError:
    MongoClient = None
    DESCENDING = -1

try:
    from docx import Document as DocxDocument
except ImportError:
    DocxDocument = None


STOPWORDS = {
    'what', 'when', 'where', 'which', 'will', 'with', 'this', 'that', 'from',
    'have', 'your', 'about', 'there', 'their', 'please', 'tell', 'give', 'show',
    'make', 'some', 'just', 'like', 'into', 'also', 'hello', 'thanks', 'thank',
    'could', 'would', 'should', 'need', 'want', 'know', 'here', 'been', 'they',
}


def _local_store_dir() -> Path:
    """Use project chat_archives locally or /tmp/chat_archives on read-only serverless hosts."""
    if os.getenv('VERCEL') or os.getenv('AWS_LAMBDA_FUNCTION_NAME'):
        base = Path('/tmp') / 'dbgi_storage'
    else:
        base = Path(__file__).resolve().parent.parent / 'chat_archives'
    base.mkdir(parents=True, exist_ok=True)
    return base


def extract_keywords(text: str, max_terms: int = 12) -> list:
    tokens = re.findall(r'[a-zA-Z0-9\u0900-\u097F]{2,}', (text or '').lower())
    seen = []
    for tok in tokens:
        if tok in STOPWORDS or tok.isdigit():
            continue
        if tok not in seen:
            seen.append(tok)
        if len(seen) >= max_terms:
            break
    return seen


# ─── MongoDB Connection (Lazy Singleton) ──────────────────────────────────────

_mongo_client = None
_mongo_db = None
_mongo_retry_after = 0.0


def _reset_db(reason=None):
    """Reset cached MongoDB handle and apply short backoff so outages stay fast and crash-free."""
    global _mongo_client, _mongo_db, _mongo_retry_after
    if reason:
        print(f'[WARN] MongoDB unavailable, falling back cleanly: {reason}')
    if _mongo_client is not None:
        try:
            _mongo_client.close()
        except Exception:
            pass
    _mongo_client = None
    _mongo_db = None
    _mongo_retry_after = time.time() + 30.0


def _get_mongo_uri() -> str:
    return (os.getenv('MONGODB_URI', '') or os.getenv('MONGO_URI', '')).strip()


def is_mongodb_configured() -> bool:
    return bool(_get_mongo_uri() and MongoClient is not None)


def get_db():
    global _mongo_client, _mongo_db, _mongo_retry_after
    if not is_mongodb_configured():
        return None
    if _mongo_db is not None:
        return _mongo_db
    if time.time() < _mongo_retry_after:
        return None
    try:
        uri = _get_mongo_uri()
        db_name = os.getenv('MONGODB_DB_NAME', 'dbgi_assistant').strip() or 'dbgi_assistant'
        _mongo_client = MongoClient(uri, serverSelectionTimeoutMS=4000, connectTimeoutMS=4000)
        _mongo_db = _mongo_client[db_name]
        # Ensure lightweight indexes (idempotent)
        _mongo_db.chat_archives.create_index('session_id', unique=True)
        _mongo_db.chat_archives.create_index('keywords')
        _mongo_db.faq_cache.create_index('query_norm', unique=True)
        _mongo_db.uploaded_docs.create_index('doc_id', unique=True)
        _mongo_db.doc_chunks.create_index('keywords')
        print(f'[DB] Connected to MongoDB database: {db_name}')
        return _mongo_db
    except Exception as e:
        _reset_db(e)
        return None


# ─── ImageKit Integration (REST + Client Auth) ────────────────────────────────

def get_imagekit_config() -> dict:
    return {
        'public_key': os.getenv('IMAGEKIT_PUBLIC_KEY', '').strip(),
        'private_key': os.getenv('IMAGEKIT_PRIVATE_KEY', '').strip(),
        'url_endpoint': os.getenv('IMAGEKIT_URL_ENDPOINT', '').strip().rstrip('/'),
    }


def is_imagekit_configured() -> bool:
    cfg = get_imagekit_config()
    return bool(cfg['private_key'] and cfg['url_endpoint'] and requests is not None)


def generate_imagekit_auth() -> dict:
    """Return short-lived HMAC-SHA1 upload parameters for direct browser -> ImageKit uploads."""
    cfg = get_imagekit_config()
    if not (cfg['public_key'] and cfg['private_key'] and cfg['url_endpoint']):
        return {'configured': False}
    token = str(uuid.uuid4())
    expire = int(time.time()) + 1800
    signature = hmac.new(
        cfg['private_key'].encode('utf-8'),
        f'{token}{expire}'.encode('utf-8'),
        hashlib.sha1,
    ).hexdigest()
    return {
        'configured': True,
        'token': token,
        'expire': expire,
        'signature': signature,
        'publicKey': cfg['public_key'],
        'urlEndpoint': cfg['url_endpoint'],
    }


def upload_to_imagekit(file_bytes: bytes, file_name: str, folder: str = '/dbgi_assistant', overwrite: bool = True) -> dict:
    """Upload bytes (PDF, MD, TXT) to ImageKit 10 GB CDN storage."""
    cfg = get_imagekit_config()
    if not (cfg['private_key'] and requests is not None):
        return {'ok': False, 'error': 'ImageKit not configured'}

    try:
        resp = requests.post(
            'https://upload.imagekit.io/api/v1/files/upload',
            auth=(cfg['private_key'], ''),
            files={'file': (file_name, file_bytes)},
            data={
                'fileName': file_name,
                'folder': folder,
                'useUniqueFileName': 'false' if overwrite else 'true',
                'overwriteFile': 'true' if overwrite else 'false',
            },
            timeout=45,
        )
        if resp.ok:
            data = resp.json()
            return {
                'ok': True,
                'url': data.get('url', ''),
                'file_id': data.get('fileId', ''),
                'name': data.get('name', file_name),
            }
        return {'ok': False, 'error': f'HTTP {resp.status_code}: {resp.text[:200]}'}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


def fetch_text_from_url(url: str, timeout: int = 8) -> str:
    if not url or requests is None:
        return ''
    try:
        # Append cache-buster for overwritten ImageKit markdown transcripts
        sep = '&' if '?' in url else '?'
        res = requests.get(f'{url}{sep}_t={int(time.time())}', timeout=timeout)
        if res.ok:
            return res.content.decode('utf-8', errors='replace')
    except Exception as e:
        print(f'[WARN] Failed to fetch transcript from ImageKit URL: {e}')
    return ''


# ─── Local JSON Index Fallback Helpers ────────────────────────────────────────

def _read_local_json(name: str, default):
    path = _local_store_dir() / name
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return default


def _write_local_json(name: str, obj):
    path = _local_store_dir() / name
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding='utf-8')


# ─── Chat Transcript Formatting & ImageKit/MongoDB Archiving ──────────────────

def _format_transcript_markdown(session_id: str, turns: list, keywords: list) -> str:
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    lines = [
        f'# DBGI College Assistant — Chat Transcript',
        f'- **Session ID:** `{session_id}`',
        f'- **Last Updated:** {now_str}',
        f'- **Total Turns:** {len(turns)}',
        f'- **Keywords:** {", ".join(keywords) if keywords else "general"}',
        '',
        '---',
        '',
    ]
    for idx, t in enumerate(turns, 1):
        lines.append(f'## Turn {idx} — {t.get("timestamp", "")}')
        lines.append(f'**Student:** {t.get("user", "")}')
        lines.append('')
        lines.append(f'**Assistant:**\n{t.get("assistant", "")}')
        lines.append('')
        lines.append('---')
        lines.append('')
    return '\n'.join(lines)


def _get_session_turns(session_id: str, archive_doc: dict = None) -> list:
    """Retrieve parsed turns from ImageKit MD (or local MD) for a session."""
    md_text = ''
    if archive_doc and archive_doc.get('imagekit_url'):
        md_text = fetch_text_from_url(archive_doc['imagekit_url'])
    if not md_text:
        local_md = _local_store_dir() / 'transcripts' / f'{session_id}.md'
        if local_md.exists():
            md_text = local_md.read_text(encoding='utf-8')

    if not md_text:
        return []

    turns = []
    blocks = re.split(r'^## Turn \d+\s+—\s+', md_text, flags=re.MULTILINE)
    for blk in blocks[1:]:
        header_end = blk.find('\n')
        ts = blk[:header_end].strip() if header_end != -1 else ''
        body = blk[header_end + 1:] if header_end != -1 else blk
        m = re.search(r'\*\*Student:\*\*\s*(.*?)\n+\*\*Assistant:\*\*\n(.*?)(?:\n+---\s*$|\Z)', body, re.DOTALL)
        if m:
            turns.append({
                'timestamp': ts,
                'user': m.group(1).strip(),
                'assistant': m.group(2).strip(),
            })
    return turns


def save_chat_turn(session_id: str, user_msg: str, assistant_reply: str) -> dict:
    """Append chat turn -> convert to Markdown (.md) -> offload to ImageKit (10GB) -> index keywords in MongoDB."""
    if not session_id:
        session_id = 'default'
    safe_sid = re.sub(r'[^a-zA-Z0-9_-]', '_', session_id)[:64]

    db = get_db()
    existing_doc = None
    if db is not None:
        try:
            existing_doc = db.chat_archives.find_one({'session_id': safe_sid}, {'_id': 0})
        except Exception as e:
            _reset_db(e)
            db = None
    if existing_doc is None:
        local_index = _read_local_json('chat_archives.json', {})
        existing_doc = local_index.get(safe_sid)

    turns = _get_session_turns(safe_sid, existing_doc)
    turns.append({
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'user': user_msg.strip(),
        'assistant': assistant_reply.strip(),
    })

    # Keep keyword index compact in MongoDB while full transcript lives in ImageKit/local MD
    all_text = ' '.join(f"{t['user']} {t['assistant'][:220]}" for t in turns[-20:])
    keywords = extract_keywords(all_text, max_terms=25)
    md_content = _format_transcript_markdown(safe_sid, turns, keywords)
    md_bytes = md_content.encode('utf-8')

    # Always write local mirror when filesystem is writable
    t_dir = _local_store_dir() / 'transcripts'
    t_dir.mkdir(parents=True, exist_ok=True)
    (t_dir / f'{safe_sid}.md').write_text(md_content, encoding='utf-8')

    ik_url = (existing_doc or {}).get('imagekit_url', '')
    ik_file_id = (existing_doc or {}).get('imagekit_file_id', '')
    if is_imagekit_configured():
        up = upload_to_imagekit(md_bytes, f'session_{safe_sid}.md', folder='/dbgi_chat_history', overwrite=True)
        if up.get('ok'):
            ik_url = up.get('url', ik_url)
            ik_file_id = up.get('file_id', ik_file_id)
        else:
            print(f'[WARN] ImageKit transcript upload failed: {up.get("error")}')

    meta = {
        'session_id': safe_sid,
        'title': turns[0]['user'][:80] if turns else 'New Chat',
        'keywords': keywords,
        'turn_count': len(turns),
        'imagekit_url': ik_url,
        'imagekit_file_id': ik_file_id,
        'updated_at': datetime.now().isoformat(timespec='seconds'),
    }

    local_index = _read_local_json('chat_archives.json', {})
    local_index[safe_sid] = meta
    _write_local_json('chat_archives.json', local_index)

    if db is not None:
        try:
            db.chat_archives.update_one({'session_id': safe_sid}, {'$set': meta}, upsert=True)
        except Exception as e:
            _reset_db(e)

    return meta


def get_current_session_text(session_id: str) -> str:
    """Return only the current session's recent turns so another user's session never leaks course/sem."""
    safe_sid = re.sub(r'[^a-zA-Z0-9_-]', '_', session_id or 'default')[:64]
    db = get_db()
    current_doc = None
    if db is not None:
        try:
            current_doc = db.chat_archives.find_one({'session_id': safe_sid}, {'_id': 0})
        except Exception as e:
            _reset_db(e)
    if current_doc is None:
        current_doc = _read_local_json('chat_archives.json', {}).get(safe_sid)
    if not current_doc:
        return ''
    curr_turns = _get_session_turns(safe_sid, current_doc)
    return '\n'.join(f"{t['user']} {t['assistant'][:160]}" for t in curr_turns[-6:])


def get_relevant_history_context(session_id: str, query: str) -> str:
    """Query MongoDB index -> fetch matching MD transcripts from ImageKit -> return companion memory context."""
    safe_sid = re.sub(r'[^a-zA-Z0-9_-]', '_', session_id or 'default')[:64]
    query_kws = extract_keywords(query, max_terms=8)

    db = get_db()
    current_doc = None
    past_docs = []

    if db is not None:
        try:
            current_doc = db.chat_archives.find_one({'session_id': safe_sid}, {'_id': 0})
            if query_kws:
                past_docs = list(
                    db.chat_archives.find(
                        {'session_id': {'$ne': safe_sid}, 'keywords': {'$in': query_kws}},
                        {'_id': 0},
                    ).sort('updated_at', DESCENDING).limit(2)
                )
        except Exception as e:
            _reset_db(e)
            db = None

    if db is None:
        local_index = _read_local_json('chat_archives.json', {})
        current_doc = local_index.get(safe_sid)
        if query_kws:
            scored = []
            qset = set(query_kws)
            for sid, doc in local_index.items():
                if sid == safe_sid:
                    continue
                overlap = len(qset & set(doc.get('keywords', [])))
                if overlap > 0:
                    scored.append((overlap, doc))
            scored.sort(key=lambda x: x[0], reverse=True)
            past_docs = [d for _, d in scored[:2]]

    sections = []
    if current_doc:
        curr_turns = _get_session_turns(safe_sid, current_doc)
        if curr_turns:
            lines = ['Current conversation history:']
            for t in curr_turns[-5:]:
                lines.append(f"- Student asked: {t['user']}")
                lines.append(f"  Assistant answered: {t['assistant'][:320]}")
            sections.append('\n'.join(lines))

    for pdoc in past_docs:
        psid = pdoc.get('session_id', '')
        pturns = _get_session_turns(psid, pdoc)
        if pturns:
            source_label = pdoc.get('imagekit_url') or f'session_{psid}.md'
            lines = [f'Relevant past archived session ({source_label}):']
            for t in pturns[-2:]:
                lines.append(f"- Student asked: {t['user']}")
                lines.append(f"  Assistant answered: {t['assistant'][:280]}")
            sections.append('\n'.join(lines))

    return '\n\n'.join(sections)


def list_chat_archives(limit: int = 15) -> list:
    db = get_db()
    if db is not None:
        try:
            return list(db.chat_archives.find({}, {'_id': 0}).sort('updated_at', DESCENDING).limit(limit))
        except Exception as e:
            _reset_db(e)
    local_index = _read_local_json('chat_archives.json', {})
    items = list(local_index.values())
    items.sort(key=lambda x: x.get('updated_at', ''), reverse=True)
    return items[:limit]


def export_session_document(session_id: str, fmt: str = 'md'):
    """Export a session's transcript (fetched from ImageKit or local store) as .md, .txt, or .docx."""
    safe_sid = re.sub(r'[^a-zA-Z0-9_-]', '_', session_id or 'default')[:64]
    db = get_db()
    doc_meta = None
    if db is not None:
        try:
            doc_meta = db.chat_archives.find_one({'session_id': safe_sid}, {'_id': 0})
        except Exception as e:
            _reset_db(e)
    if doc_meta is None:
        doc_meta = _read_local_json('chat_archives.json', {}).get(safe_sid)
    turns = _get_session_turns(safe_sid, doc_meta)
    keywords = (doc_meta or {}).get('keywords', [])
    md_text = _format_transcript_markdown(safe_sid, turns, keywords)

    fmt = (fmt or 'md').lower()
    if fmt == 'txt':
        plain = re.sub(r'[#*`]', '', md_text)
        return plain.encode('utf-8'), 'text/plain; charset=utf-8', f'chat_{safe_sid}.txt'

    if fmt == 'docx' and DocxDocument is not None:
        d = DocxDocument()
        d.add_heading('DBGI College Assistant — Chat History', level=1)
        d.add_paragraph(f'Session ID: {safe_sid}')
        d.add_paragraph(f'Exported: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
        if keywords:
            d.add_paragraph(f'Keywords: {", ".join(keywords)}')
        for idx, t in enumerate(turns, 1):
            d.add_heading(f'Turn {idx} ({t.get("timestamp", "")})', level=2)
            p1 = d.add_paragraph()
            p1.add_run('Student: ').bold = True
            p1.add_run(t.get('user', ''))
            p2 = d.add_paragraph()
            p2.add_run('Assistant: ').bold = True
            p2.add_run(t.get('assistant', ''))
        buf = io.BytesIO()
        d.save(buf)
        buf.seek(0)
        return buf.getvalue(), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', f'chat_{safe_sid}.docx'

    return md_text.encode('utf-8'), 'text/markdown; charset=utf-8', f'chat_{safe_sid}.md'


# ─── FAQ Answer Cache (Fast Zero-Cost Repeat Answers) ─────────────────────────

def _normalize_query(q: str) -> str:
    return ' '.join(re.findall(r'[a-z0-9\u0900-\u097F]+', (q or '').lower()))


def get_cached_faq_reply(query: str) -> str:
    norm = _normalize_query(query)
    if len(norm) < 8:
        return ''
    db = get_db()
    if db is not None:
        try:
            hit = db.faq_cache.find_one({'query_norm': norm}, {'_id': 0})
            if hit and hit.get('reply'):
                db.faq_cache.update_one({'query_norm': norm}, {'$inc': {'hits': 1}})
                return hit['reply']
        except Exception as e:
            _reset_db(e)
    cache = _read_local_json('faq_cache.json', {})
    hit = cache.get(norm)
    if hit and hit.get('reply'):
        return hit['reply']
    return ''


def save_faq_cache(query: str, reply: str):
    norm = _normalize_query(query)
    if len(norm) < 8 or not reply or len(reply) < 40:
        return
    entry = {
        'query_norm': norm,
        'keywords': extract_keywords(query, max_terms=8),
        'reply': reply,
        'hits': 1,
        'updated_at': datetime.now().isoformat(timespec='seconds'),
    }
    cache = _read_local_json('faq_cache.json', {})
    cache[norm] = entry
    _write_local_json('faq_cache.json', cache)

    db = get_db()
    if db is not None:
        try:
            db.faq_cache.update_one({'query_norm': norm}, {'$set': entry}, upsert=True)
        except Exception as e:
            _reset_db(e)


def clear_faq_cache():
    """Invalidate cached FAQ answers whenever an admin uploads a new official document."""
    _write_local_json('faq_cache.json', {})
    db = get_db()
    if db is not None:
        try:
            db.faq_cache.delete_many({})
        except Exception as e:
            _reset_db(e)


# ─── Admin-Uploaded Documents & Searchable Chunks ─────────────────────────────

def _fetch_imagekit_docs_manifest() -> dict:
    """Fallback cloud read from ImageKit manifest JSON when MongoDB is unavailable."""
    cfg = get_imagekit_config()
    if not cfg['url_endpoint']:
        return {}
    raw = fetch_text_from_url(f"{cfg['url_endpoint']}/dbgi_admin_notices/admin_docs_manifest.json", timeout=6)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_uploaded_document(doc_meta: dict, chunks: list):
    """Persist uploaded document metadata and chunks to local mirror, MongoDB, and ImageKit manifest."""
    docs = [d for d in _read_local_json('uploaded_docs.json', []) if d.get('doc_id') != doc_meta['doc_id']]
    docs.insert(0, doc_meta)
    _write_local_json('uploaded_docs.json', docs)

    all_chunks = [c for c in _read_local_json('doc_chunks.json', []) if c.get('doc_id') != doc_meta['doc_id']]
    all_chunks = list(chunks) + all_chunks
    _write_local_json('doc_chunks.json', all_chunks)

    db = get_db()
    if db is not None:
        try:
            db.uploaded_docs.update_one({'doc_id': doc_meta['doc_id']}, {'$set': doc_meta}, upsert=True)
            db.doc_chunks.delete_many({'doc_id': doc_meta['doc_id']})
            if chunks:
                db.doc_chunks.insert_many([dict(c) for c in chunks])
            docs = list(db.uploaded_docs.find({}, {'_id': 0}).sort('created_at', DESCENDING).limit(50))
            all_chunks = list(db.doc_chunks.find({}, {'_id': 0}).sort('created_at', DESCENDING).limit(200))
            _write_local_json('uploaded_docs.json', docs)
            _write_local_json('doc_chunks.json', all_chunks)
        except Exception as e:
            _reset_db(e)

    if is_imagekit_configured():
        try:
            manifest_bytes = json.dumps({'docs': docs, 'chunks': all_chunks}, ensure_ascii=False).encode('utf-8')
            upload_to_imagekit(manifest_bytes, 'admin_docs_manifest.json', folder='/dbgi_admin_notices', overwrite=True)
        except Exception as e:
            print(f'[WARN] ImageKit docs manifest sync failed: {e}')


def load_uploaded_chunks_as_notices() -> list:
    """Return all admin-uploaded document chunks formatted like notice_dataset records."""
    chunks = []
    db = get_db()
    if db is not None:
        try:
            chunks = list(db.doc_chunks.find({}, {'_id': 0}).sort('created_at', DESCENDING).limit(200))
        except Exception as e:
            _reset_db(e)

    if not chunks:
        chunks = _read_local_json('doc_chunks.json', [])
    if not chunks and is_imagekit_configured():
        manifest = _fetch_imagekit_docs_manifest()
        chunks = manifest.get('chunks', []) or []
        if chunks:
            _write_local_json('doc_chunks.json', chunks)

    out = []
    for c in chunks:
        out.append({
            'source_file': f"uploaded:{c.get('doc_id', '')}:{c.get('page_range', '')}",
            'url': c.get('imagekit_url', ''),
            'date': c.get('date', 'Recent'),
            'title': f"{c.get('title', 'Uploaded Notice')} ({c.get('page_range', 'Full')})",
            'category': c.get('category', 'Notice Board'),
            'content': c.get('text', ''),
        })
    return out


def list_uploaded_documents(limit: int = 20) -> list:
    docs = []
    db = get_db()
    if db is not None:
        try:
            docs = list(db.uploaded_docs.find({}, {'_id': 0}).sort('created_at', DESCENDING).limit(limit))
        except Exception as e:
            _reset_db(e)

    if not docs:
        docs = _read_local_json('uploaded_docs.json', [])
    if not docs and is_imagekit_configured():
        manifest = _fetch_imagekit_docs_manifest()
        docs = manifest.get('docs', []) or []
        if docs:
            _write_local_json('uploaded_docs.json', docs)

    return docs[:limit]


def get_storage_stats() -> dict:
    db = get_db()
    if db is not None:
        try:
            return {
                'mongodb_connected': True,
                'imagekit_configured': is_imagekit_configured(),
                'chat_archives_count': db.chat_archives.count_documents({}),
                'uploaded_docs_count': db.uploaded_docs.count_documents({}),
                'doc_chunks_count': db.doc_chunks.count_documents({}),
                'faq_cache_count': db.faq_cache.count_documents({}),
            }
        except Exception as e:
            _reset_db(e)

    return {
        'mongodb_connected': False,
        'imagekit_configured': is_imagekit_configured(),
        'chat_archives_count': len(_read_local_json('chat_archives.json', {})),
        'uploaded_docs_count': len(_read_local_json('uploaded_docs.json', [])),
        'doc_chunks_count': len(_read_local_json('doc_chunks.json', [])),
        'faq_cache_count': len(_read_local_json('faq_cache.json', {})),
    }
