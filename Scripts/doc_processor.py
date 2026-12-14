"""Admin document processor for 20-30 page Hindi & English PDF datasheets, notices, and images."""

import base64
import io
import os
import re
import uuid
from datetime import datetime

try:
    from pypdf import PdfReader, PdfWriter
except ImportError:
    PdfReader = None
    PdfWriter = None

try:
    from docx import Document as DocxDocument
except ImportError:
    DocxDocument = None

from Scripts.storage_service import extract_keywords, save_uploaded_document, upload_to_imagekit


def _looks_like_hindi_heavy(text: str) -> bool:
    s = text or ''
    hindi_chars = len(re.findall(r'[\u0900-\u097F]', s))
    ascii_words = len(re.findall(r'\b[a-zA-Z]{3,}\b', s))
    return hindi_chars >= 20 and ascii_words < 25


def _looks_like_clean_text(text: str) -> bool:
    """Detect whether pypdf extracted usable text vs empty scans or garbled Kruti Dev Hindi font bytes."""
    s = (text or '').strip()
    if len(s) < 60:
        return False
    # Count Unicode Devanagari or standard ASCII alphanumeric characters
    good_chars = len(re.findall(r'[a-zA-Z0-9\u0900-\u097F]', s))
    ratio = good_chars / max(len(s), 1)
    # If text contains replacement/garbled chars without Devanagari, prefer Gemini multimodal
    if ratio < 0.45 or '\ufffd' in s:
        return False
    return True


def _extract_batch_with_gemini(batch_bytes: bytes, mime_type: str, title: str, page_label: str, gemini_fn) -> str:
    """Use Gemini multimodal REST call to parse Hindi/English dates, courses, and notices from PDF/image."""
    b64 = base64.b64encode(batch_bytes).decode('ascii')
    prompt_parts = [
        {'inlineData': {'mimeType': mime_type, 'data': b64}},
        {
            'text': (
                f"You are extracting official college notice / exam datasheet data from '{title}' ({page_label}).\n"
                "This document may be in Hindi, English, or scanned tables.\n"
                "Extract ALL important information accurately:\n"
                "1. Notice title, university/board (AKTU, MSU, BTEUP, DBGI), and issue date.\n"
                "2. Every exam date, practical date, deadline, course/branch, semester, subject code, and timing.\n"
                "3. Key rules or instructions (translate/summarize Hindi notices clearly in English while keeping important Hindi terms/dates exact).\n"
                "Keep the output structured and concise so a student chatbot can answer any question from these pages."
            )
        },
    ]
    return gemini_fn(prompt_parts)


def process_admin_document(
    file_bytes: bytes,
    filename: str,
    title: str,
    category: str,
    imagekit_url: str = '',
    imagekit_file_id: str = '',
    gemini_multimodal_fn=None,
) -> dict:
    """Upload raw file to ImageKit (if needed), parse pages (Hindi/English), and index searchable chunks in MongoDB."""
    doc_id = f"doc_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    cleaned_filename = re.sub(r'\.(crdownload|part|tmp)$', '', filename or 'notice.pdf', flags=re.IGNORECASE)
    safe_name = re.sub(r'[^a-zA-Z0-9._-]', '_', cleaned_filename)
    ext = os.path.splitext(safe_name)[1].lower()
    header = file_bytes.lstrip()[:16]
    is_pdf = (ext == '.pdf') or header.startswith(b'%PDF-')
    is_docx = (ext == '.docx')
    is_image = ext in ('.png', '.jpg', '.jpeg', '.webp') or header.startswith(b'\x89PNG') or header.startswith(b'\xff\xd8\xff')
    if is_pdf and not safe_name.lower().endswith('.pdf'):
        safe_name += '.pdf'
    clean_title = re.sub(r'\.(crdownload|part|tmp)$', '', (title or safe_name).strip(), flags=re.IGNORECASE)
    today_str = datetime.now().strftime('%B %d, %Y')

    # Upload to ImageKit if not already uploaded directly from browser
    if not imagekit_url:
        up = upload_to_imagekit(file_bytes, f'{doc_id}_{safe_name}', folder='/dbgi_admin_notices', overwrite=False)
        if up.get('ok'):
            imagekit_url = up.get('url', '')
            imagekit_file_id = up.get('file_id', '')

    chunks = []
    page_count = 1
    now_iso = datetime.now().isoformat(timespec='seconds')

    if is_pdf and PdfReader is not None:
        reader = PdfReader(io.BytesIO(file_bytes))
        page_count = len(reader.pages)
        # Process up to 35 pages in batches of 5 pages so 20-30 page datasheets stay fast & within serverless timeouts
        max_pages = min(page_count, 35)
        batch_size = 5
        for start in range(0, max_pages, batch_size):
            end = min(start + batch_size, max_pages)
            page_label = f'Pages {start + 1}-{end}' if end > start + 1 else f'Page {start + 1}'
            raw_texts = []
            for p_idx in range(start, end):
                try:
                    raw_texts.append(reader.pages[p_idx].extract_text() or '')
                except Exception:
                    raw_texts.append('')
            combined_pypdf = '\n'.join(raw_texts).strip()

            extracted = ''
            needs_ai = (not _looks_like_clean_text(combined_pypdf)) or _looks_like_hindi_heavy(combined_pypdf) or page_count <= 15
            if gemini_multimodal_fn is not None and PdfWriter is not None and needs_ai:
                try:
                    writer = PdfWriter()
                    for p_idx in range(start, end):
                        writer.add_page(reader.pages[p_idx])
                    buf = io.BytesIO()
                    writer.write(buf)
                    extracted = _extract_batch_with_gemini(
                        buf.getvalue(), 'application/pdf', clean_title, page_label, gemini_multimodal_fn
                    )
                except Exception as e:
                    print(f'[WARN] Gemini PDF batch extraction failed ({page_label}): {e}')

            final_text = (extracted or combined_pypdf).strip()
            if not final_text:
                final_text = f'Uploaded PDF document: {clean_title} ({page_label}). View PDF: {imagekit_url}'

            chunks.append({
                'doc_id': doc_id,
                'page_range': page_label,
                'title': clean_title,
                'category': category or 'Notice Board',
                'date': today_str,
                'text': final_text,
                'keywords': extract_keywords(f'{clean_title} {category} {final_text}', max_terms=20),
                'imagekit_url': imagekit_url,
                'created_at': now_iso,
            })

    elif is_docx and DocxDocument is not None:
        docx_obj = DocxDocument(io.BytesIO(file_bytes))
        lines = [p.text.strip() for p in docx_obj.paragraphs if p.text and p.text.strip()]
        for tbl in docx_obj.tables:
            for row in tbl.rows:
                cells = [c.text.strip().replace('\n', ' ') for c in row.cells]
                if any(cells):
                    lines.append(' | '.join(cells))
        text_data = '\n'.join(lines).strip()
        chunk_size = 3500
        parts = [text_data[i:i + chunk_size] for i in range(0, max(len(text_data), 1), chunk_size)][:12]
        page_count = len(parts)
        for idx, part in enumerate(parts, 1):
            chunks.append({
                'doc_id': doc_id,
                'page_range': f'Section {idx}',
                'title': clean_title,
                'category': category or 'Notice Board',
                'date': today_str,
                'text': part,
                'keywords': extract_keywords(f'{clean_title} {category} {part}', max_terms=20),
                'imagekit_url': imagekit_url,
                'created_at': now_iso,
            })

    elif is_image:
        mime = 'image/png' if (ext == '.png' or header.startswith(b'\x89PNG')) else ('image/webp' if ext == '.webp' else 'image/jpeg')
        extracted = ''
        if gemini_multimodal_fn is not None:
            try:
                extracted = _extract_batch_with_gemini(file_bytes, mime, clean_title, 'Image Notice', gemini_multimodal_fn)
            except Exception as e:
                print(f'[WARN] Gemini image extraction failed: {e}')
        final_text = extracted or f'Uploaded notice image: {clean_title}. View file: {imagekit_url}'
        chunks.append({
            'doc_id': doc_id,
            'page_range': 'Page 1',
            'title': clean_title,
            'category': category or 'Notice Board',
            'date': today_str,
            'text': final_text,
            'keywords': extract_keywords(f'{clean_title} {category} {final_text}', max_terms=20),
            'imagekit_url': imagekit_url,
            'created_at': now_iso,
        })

    else:
        # Plain text / Markdown / CSV notice file
        text_data = file_bytes.decode('utf-8', errors='replace').strip()
        chunk_size = 3500
        parts = [text_data[i:i + chunk_size] for i in range(0, max(len(text_data), 1), chunk_size)][:12]
        page_count = len(parts)
        for idx, part in enumerate(parts, 1):
            chunks.append({
                'doc_id': doc_id,
                'page_range': f'Section {idx}',
                'title': clean_title,
                'category': category or 'Notice Board',
                'date': today_str,
                'text': part,
                'keywords': extract_keywords(f'{clean_title} {category} {part}', max_terms=20),
                'imagekit_url': imagekit_url,
                'created_at': now_iso,
            })

    summary_preview = chunks[0]['text'][:320] if chunks else ''
    doc_meta = {
        'doc_id': doc_id,
        'title': clean_title,
        'filename': safe_name,
        'category': category or 'Notice Board',
        'date': today_str,
        'page_count': page_count,
        'chunk_count': len(chunks),
        'imagekit_url': imagekit_url,
        'imagekit_file_id': imagekit_file_id,
        'summary': summary_preview,
        'created_at': now_iso,
    }
    save_uploaded_document(doc_meta, chunks)
    return {'doc': doc_meta, 'chunks': chunks}
