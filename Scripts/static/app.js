/* ─── State ──────────────────────────────────────────────────────────────────── */
const messagesEl  = document.getElementById('messages');
const chatAreaEl  = document.querySelector('.chat-area');
const inputBarEl  = document.getElementById('input-bar');
const inputEl     = document.getElementById('msg-input');
const sendBtn     = document.getElementById('send-btn');
const stopBtn     = document.getElementById('stop-btn');
const menuBtn     = document.getElementById('menu-btn');
const sidebar     = document.getElementById('sidebar');
const statusDot   = document.getElementById('status-dot');
const statusText  = document.getElementById('status-text');

let isBusy             = false;
let sidebarOpen        = false;
let currentAbortController = null;

/* ─── Dark Mode Theme Setup ─────────────────────────────────────────────────── */
let currentTheme = localStorage.getItem('theme') || 'light';
document.documentElement.setAttribute('data-theme', currentTheme);

const themeToggle = document.getElementById('theme-toggle');
if (themeToggle) {
  themeToggle.addEventListener('click', () => {
    currentTheme = currentTheme === 'light' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', currentTheme);
    localStorage.setItem('theme', currentTheme);
  });
}

/* ─── Aesthetic Presets Palette Setup ────────────────────────────────────────── */
let currentPreset = localStorage.getItem('theme-preset') || 'indigo';
document.documentElement.setAttribute('data-preset', currentPreset);

const PRESET_HUES = { indigo: 242, emerald: 162, sunset: 26 };
let activeBrain = null;

document.querySelectorAll('.theme-preset-btn').forEach(btn => {
  if (btn.dataset.preset === currentPreset) btn.classList.add('active');
  else btn.classList.remove('active');
  
  btn.addEventListener('click', () => {
    document.querySelectorAll('.theme-preset-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    currentPreset = btn.dataset.preset;
    document.documentElement.setAttribute('data-preset', currentPreset);
    localStorage.setItem('theme-preset', currentPreset);
    if (activeBrain && PRESET_HUES[currentPreset] !== undefined) {
      activeBrain.setHue(PRESET_HUES[currentPreset]);
    }
  });
});



/* ─── Session Identity (Companion & ImageKit/MongoDB History) ───────────────── */
function getOrCreateSessionId() {
  let sid = localStorage.getItem('dbgi_session_id');
  if (!sid) {
    sid = 'sess_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);
    localStorage.setItem('dbgi_session_id', sid);
  }
  return sid;
}
let sessionId = getOrCreateSessionId();

/* ─── Status Poll ──────────────────────────────────────────────────────────── */
async function checkStatus() {
  try {
    const res  = await fetch('/api/status');
    const data = await res.json();
    if (data.loading_complete) {
      const parts = [];
      if (data.ml_model_loaded)   parts.push('Vector Search');
      if (data.gemini_configured) parts.push('Gemini AI');
      if (data.mongodb_connected) parts.push('MongoDB');
      if (!parts.length)          parts.push('Keyword Search');

      statusDot.className  = 'status-dot online';
      statusText.textContent = `Online · ${parts.join(' + ')}`;

      const storageMeta = document.getElementById('storage-meta');
      if (storageMeta) {
        const dbTag = data.mongodb_connected ? 'MongoDB' : 'Local';
        const ikTag = data.imagekit_configured ? 'ImageKit' : 'Disk';
        storageMeta.textContent = `Store: ${dbTag} + ${ikTag} · ${data.chat_archives_count || 0} chats · ${data.uploaded_docs_count || 0} docs`;
      }
    } else {
      statusDot.className  = 'status-dot';
      statusText.textContent = `Loading data (${data.notices_loaded} notices)...`;
      setTimeout(checkStatus, 2500);
    }
  } catch {
    statusDot.className  = 'status-dot error';
    statusText.textContent = 'Connection error';
    setTimeout(checkStatus, 5000);
  }
}
checkStatus();

/* ─── Sidebar Toggle ───────────────────────────────────────────────────────── */
menuBtn.addEventListener('click', () => {
  sidebarOpen = !sidebarOpen;
  sidebar.classList.toggle('open', sidebarOpen);
});
document.addEventListener('click', e => {
  if (sidebarOpen && !sidebar.contains(e.target) && !menuBtn.contains(e.target)) {
    sidebarOpen = false;
    sidebar.classList.remove('open');
  }
});

/* ─── Quick-topic chips in sidebar ────────────────────────────────────────── */
document.querySelectorAll('.nav-chip').forEach(chip => {
  chip.addEventListener('click', () => {
    const q = chip.dataset.query;
    if (q) {
      inputEl.value = q;
      sendMessage();
      // Close sidebar on mobile
      sidebarOpen = false;
      sidebar.classList.remove('open');
    }
  });
});

/* ─── Welcome Screen ───────────────────────────────────────────────────────── */
function renderWelcome() {
  const suggestions = [
    { title: 'Placements', query: 'latest placement drives', icon: '💼', desc: 'Job drives, recruitments & companies' },
    { title: 'AKTU Exams', query: 'AKTU exam schedule', icon: '📋', desc: 'Schedules, forms & date sheets' },
    { title: 'BTEUP Updates', query: 'BTEUP notices', icon: '📄', desc: 'Polytechnic exam & result notices' },
    { title: 'Admissions', query: 'admission process and requirements', icon: '🎯', desc: 'Fees, registration & eligibility' },
    { title: 'MSU Updates', query: 'MSU exam results', icon: '🏛️', desc: 'Maa Shakumbhari Univ notices' },
    { title: 'Campus Events', query: 'campus events and news', icon: '📅', desc: 'TVARAN cultural fest & news' }
  ];

  const block = document.createElement('div');
  block.className = 'welcome-block';
  block.id = 'welcome-block';
  block.innerHTML = `
    <div class="welcome-hero">
      <div class="ai-brain-stage" id="ai-brain-stage" aria-hidden="true"></div>
      <h1 class="welcome-heading">Welcome to DBGI Assistant</h1>
      <p class="welcome-sub">Explore notices, placements, exams, and campus life immediately.</p>
    </div>
    <div class="home-input-slot" id="home-input-slot"></div>
    <div class="welcome-carousel-wrap">
      <div class="welcome-section-head">
        <span>Explore quick topics</span>
        <button type="button" class="see-more-topics-btn" id="see-more-topics-btn">See more &rsaquo;</button>
      </div>
      <div class="welcome-grid" id="welcome-grid">
        ${suggestions.map((s, idx) => `
          <button class="welcome-card${idx >= 3 ? ' extra-topic' : ''}" data-query="${s.query}">
            <div class="welcome-card-header">
              <span class="welcome-card-icon">${s.icon}</span>
              <span class="welcome-card-arrow">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
                  <line x1="5" y1="12" x2="19" y2="12"></line>
                  <polyline points="12 5 19 12 12 19"></polyline>
                </svg>
              </span>
            </div>
            <h3 class="welcome-card-title">${s.title}</h3>
            <p class="welcome-card-desc">${s.desc}</p>
          </button>
        `).join('')}
      </div>
      <div class="carousel-controls" aria-label="Topics carousel navigation">
        <button type="button" class="carousel-btn carousel-prev" aria-label="Previous topics" disabled>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="15 18 9 12 15 6"></polyline>
          </svg>
        </button>
        <div class="carousel-dots" role="tablist" aria-label="Carousel pages">
          <button type="button" class="carousel-dot active" data-page="0" aria-label="Page 1"></button>
          <button type="button" class="carousel-dot" data-page="1" aria-label="Page 2"></button>
          <button type="button" class="carousel-dot" data-page="2" aria-label="Page 3"></button>
        </div>
        <button type="button" class="carousel-btn carousel-next" aria-label="Next topics">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="9 18 15 12 9 6"></polyline>
          </svg>
        </button>
      </div>
    </div>
    
    <div class="announcements-panel">
      <div class="announcements-header">
        <span class="announcements-title-icon">📢</span>
        <h2 class="announcements-panel-title">Latest Announcements & Highlights</h2>
        <span class="announcements-badge">Live Feed</span>
      </div>
      <div class="announcements-feed" id="announcements-feed">
        <div class="announcement-skeleton">Loading latest updates...</div>
        <div class="announcement-skeleton">Loading latest updates...</div>
      </div>
    </div>
  `;

  block.querySelectorAll('.welcome-card').forEach(card => {
    card.addEventListener('click', () => {
      const q = card.dataset.query;
      inputEl.value = q;
      sendMessage();
    });
  });

  // Mobile welcome cards carousel controls (2 cards per page)
  const gridEl     = block.querySelector('#welcome-grid');
  const seeMoreBtn = block.querySelector('#see-more-topics-btn');
  if (seeMoreBtn && gridEl) {
    seeMoreBtn.addEventListener('click', () => {
      const expanded = gridEl.classList.toggle('expanded');
      seeMoreBtn.innerHTML = expanded ? 'Show less &lsaquo;' : 'See more &rsaquo;';
    });
  }
  const prevBtn = block.querySelector('.carousel-prev');
  const nextBtn = block.querySelector('.carousel-next');
  const dots    = block.querySelectorAll('.carousel-dot');

  if (gridEl && prevBtn && nextBtn) {
    const getStep = () => {
      const gap = parseFloat(getComputedStyle(gridEl).columnGap || getComputedStyle(gridEl).gap) || 10;
      return gridEl.clientWidth + gap;
    };

    const updateCarouselUI = () => {
      const maxScroll = Math.max(0, gridEl.scrollWidth - gridEl.clientWidth);
      const step = getStep();
      const page = step > 0 ? Math.min(dots.length - 1, Math.round(gridEl.scrollLeft / step)) : 0;

      dots.forEach((d, idx) => d.classList.toggle('active', idx === page));
      prevBtn.disabled = gridEl.scrollLeft <= 4;
      nextBtn.disabled = gridEl.scrollLeft >= maxScroll - 4;
    };

    prevBtn.addEventListener('click', () => {
      gridEl.scrollBy({ left: -getStep(), behavior: 'smooth' });
    });
    nextBtn.addEventListener('click', () => {
      gridEl.scrollBy({ left: getStep(), behavior: 'smooth' });
    });
    dots.forEach(dot => {
      dot.addEventListener('click', () => {
        const page = Number(dot.dataset.page || 0);
        gridEl.scrollTo({ left: page * getStep(), behavior: 'smooth' });
      });
    });

    let rafId = null;
    gridEl.addEventListener('scroll', () => {
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(updateCarouselUI);
    }, { passive: true });
    window.addEventListener('resize', updateCarouselUI, { passive: true });
    updateCarouselUI();
  }

  messagesEl.appendChild(block);
  const homeSlot = block.querySelector('#home-input-slot');
  if (homeSlot && inputBarEl) {
    homeSlot.appendChild(inputBarEl);
    if (chatAreaEl) chatAreaEl.classList.add('home-mode');
  }
  const brainStage = block.querySelector('#ai-brain-stage');
  if (brainStage && typeof window.mountAIBrain === 'function') {
    if (activeBrain) activeBrain.destroy();
    activeBrain = window.mountAIBrain(brainStage, {
      thinking: true,
      hue: PRESET_HUES[currentPreset] ?? 42,
      density: 0.78,
      interactive: true,
    });
  }

  // Asynchronously fetch latest announcements
  fetch('/api/notices/latest')
    .then(res => res.json())
    .then(items => {
      const feedEl = block.querySelector('#announcements-feed');
      if (!feedEl) return;
      if (!items || items.length === 0) {
        feedEl.innerHTML = '<div class="announcement-empty">No recent notifications found.</div>';
        return;
      }
      
      feedEl.innerHTML = items.map(item => {
        const isPdf = item.url && item.url.toLowerCase().endsWith('.pdf');
        const catClass = item.category.toLowerCase().replace(/[^a-z0-9]/g, '');
        return `
          <div class="announcement-item">
            <div class="announcement-meta">
              <span class="announcement-date">📅 ${item.date}</span>
              <span class="announcement-category badge-${catClass}">${item.category}</span>
              ${isPdf ? '<span class="pdf-tag">PDF</span>' : ''}
            </div>
            <h4 class="announcement-title">${item.title}</h4>
            <div class="announcement-actions">
              <button class="announcement-query-btn" data-query="Can you explain the details of the notice: ${item.title}?">Ask AI</button>
              ${item.url ? `<a href="${item.url}" target="_blank" class="announcement-link">View original →</a>` : ''}
            </div>
          </div>
        `;
      }).join('');
      
      // Bind query triggers
      feedEl.querySelectorAll('.announcement-query-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          const q = btn.dataset.query;
          inputEl.value = q;
          sendMessage();
        });
      });
    })
    .catch(err => {
      console.error('Error fetching announcements:', err);
      const feedEl = block.querySelector('#announcements-feed');
      if (feedEl) {
        feedEl.innerHTML = '<div class="announcement-error">Failed to load live announcements.</div>';
      }
    });
}
renderWelcome();

/* ─── Clear Chat Action (Starts New Companion Session) ─────────────────────── */
const clearChatBtn = document.getElementById('clear-chat');
if (clearChatBtn) {
  clearChatBtn.addEventListener('click', () => {
    localStorage.removeItem('dbgi_session_id');
    sessionId = getOrCreateSessionId();
    messagesEl.style.opacity = '0';
    messagesEl.style.transform = 'translateY(12px)';
    setTimeout(() => {
      messagesEl.innerHTML = '';
      messagesEl.style.opacity = '1';
      messagesEl.style.transform = 'none';
      renderWelcome();
    }, 300);
  });
}

/* ─── Chat History Export (.md / .txt / .docx) ───────────────────────────────── */
document.querySelectorAll('.export-pill').forEach(btn => {
  btn.addEventListener('click', () => {
    const fmt = btn.dataset.fmt || 'md';
    window.open(`/api/history/export?session_id=${encodeURIComponent(sessionId)}&format=${encodeURIComponent(fmt)}`, '_blank');
  });
});

/* ─── Admin Upload Modal & Hindi/English PDF Analyzer ────────────────────────── */
const adminModal      = document.getElementById('admin-modal');
const openAdminBtn    = document.getElementById('open-admin-upload');
const closeAdminBtn   = document.getElementById('close-admin-modal');
const adminForm       = document.getElementById('admin-upload-form');
const uploadProgress  = document.getElementById('upload-progress');
const uploadProgTitle = document.getElementById('upload-progress-title');
const uploadProgSub   = document.getElementById('upload-progress-sub');
const uploadResult    = document.getElementById('upload-result');
const uploadedDocsEl  = document.getElementById('uploaded-docs-list');
const uploadSubmitBtn = document.getElementById('upload-submit-btn');

async function loadUploadedDocs() {
  if (!uploadedDocsEl) return;
  try {
    const res = await fetch('/api/admin/docs');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const docs = data.docs || [];
    if (!docs.length) {
      uploadedDocsEl.innerHTML = '<div class="uploaded-doc-empty">No admin notices uploaded yet.</div>';
      return;
    }
    uploadedDocsEl.innerHTML = docs.map(d => `
      <div class="uploaded-doc-item">
        <div>
          <strong>${d.title}</strong>
          <div class="uploaded-doc-meta">${d.category} · ${d.page_count || 1} page(s) · ${d.date || ''}</div>
        </div>
        ${d.imagekit_url ? `<a href="${d.imagekit_url}" target="_blank" rel="noopener noreferrer">Open File</a>` : ''}
      </div>
    `).join('');
  } catch (err) {
    console.error('Failed to load uploaded docs:', err);
    uploadedDocsEl.innerHTML = '<div class="uploaded-doc-empty">Could not load uploaded documents.</div>';
  }
}

if (openAdminBtn && adminModal) {
  openAdminBtn.addEventListener('click', () => {
    adminModal.classList.add('open');
    adminModal.setAttribute('aria-hidden', 'false');
    loadUploadedDocs();
  });
}
if (closeAdminBtn && adminModal) {
  closeAdminBtn.addEventListener('click', () => {
    adminModal.classList.remove('open');
    adminModal.setAttribute('aria-hidden', 'true');
  });
}
if (adminModal) {
  adminModal.addEventListener('click', e => {
    if (e.target === adminModal) {
      adminModal.classList.remove('open');
      adminModal.setAttribute('aria-hidden', 'true');
    }
  });
}

async function uploadDirectToImageKit(file) {
  const authRes = await fetch('/api/imagekit-auth');
  const auth = await authRes.json();
  if (!auth.configured) return null;

  const cleanName = file.name.replace(/\.(crdownload|part|tmp)$/i, '');
  const ikForm = new FormData();
  ikForm.append('file', file);
  ikForm.append('fileName', `admin_${Date.now()}_${cleanName}`);
  ikForm.append('folder', '/dbgi_admin_notices');
  ikForm.append('publicKey', auth.publicKey);
  ikForm.append('signature', auth.signature);
  ikForm.append('expire', String(auth.expire));
  ikForm.append('token', auth.token);

  const ikRes = await fetch('https://upload.imagekit.io/api/v1/files/upload', { method: 'POST', body: ikForm });
  if (!ikRes.ok) throw new Error(`ImageKit upload failed (${ikRes.status})`);
  return await ikRes.json();
}

if (adminForm) {
  adminForm.addEventListener('submit', async e => {
    e.preventDefault();
    const password = document.getElementById('admin-password').value.trim();
    const title    = document.getElementById('admin-title').value.trim();
    const category = document.getElementById('admin-category').value;
    const fileEl   = document.getElementById('admin-file');
    const file     = fileEl.files[0];
    if (!file) return;

    uploadSubmitBtn.disabled = true;
    uploadResult.style.display = 'none';
    uploadProgress.style.display = 'flex';
    uploadProgTitle.textContent = 'Uploading & preparing document...';
    uploadProgSub.textContent = 'Processing pages (Hindi/English dates & tables). Please wait...';

    try {
      let apiRes;
      // Direct browser -> ImageKit upload bypasses Vercel's 4.5 MB request body limit
      const ikData = await uploadDirectToImageKit(file).catch(() => null);
      if (ikData && ikData.url) {
        uploadProgTitle.textContent = 'AI is reading & indexing pages...';
        uploadProgSub.textContent = 'Uploaded to ImageKit CDN! Analyzing pages with AI now...';
        apiRes = await fetch('/api/admin/upload', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            password,
            title,
            category,
            filename: file.name,
            imagekit_url: ikData.url,
            imagekit_file_id: ikData.fileId || '',
          }),
        });
      } else {
        uploadProgTitle.textContent = 'AI is reading & indexing pages...';
        const fd = new FormData();
        fd.append('password', password);
        fd.append('title', title);
        fd.append('category', category);
        fd.append('file', file);
        apiRes = await fetch('/api/admin/upload', { method: 'POST', body: fd });
      }

      const data = await apiRes.json();
      uploadProgress.style.display = 'none';
      if (!apiRes.ok || !data.ok) {
        uploadResult.className = 'upload-result error';
        uploadResult.textContent = `❌ ${data.error || 'Upload failed.'}`;
      } else {
        uploadResult.className = 'upload-result success';
        uploadResult.textContent = `✅ ${data.message}`;
        adminForm.reset();
        loadUploadedDocs();
        checkStatus();
      }
      uploadResult.style.display = 'block';
    } catch (err) {
      uploadProgress.style.display = 'none';
      uploadResult.className = 'upload-result error';
      uploadResult.textContent = `❌ Error: ${err.message}`;
      uploadResult.style.display = 'block';
    } finally {
      uploadSubmitBtn.disabled = false;
    }
  });
}

/* ─── Floating Scroll Button ────────────────────────────────────────────────── */
const scrollBtn = document.getElementById('scroll-bottom-btn');
if (scrollBtn) {
  messagesEl.addEventListener('scroll', () => {
    const isScrolledUp = messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight > 220;
    if (isScrolledUp) {
      scrollBtn.classList.add('visible');
    } else {
      scrollBtn.classList.remove('visible');
    }
  });
  scrollBtn.addEventListener('click', () => {
    messagesEl.scrollTo({ top: messagesEl.scrollHeight, behavior: 'smooth' });
  });
}


/* ─── Message Rendering ────────────────────────────────────────────────────── */
function removeWelcome() {
  if (activeBrain) {
    activeBrain.destroy();
    activeBrain = null;
  }
  if (inputBarEl && chatAreaEl && inputBarEl.parentElement !== chatAreaEl) {
    chatAreaEl.appendChild(inputBarEl);
  }
  if (chatAreaEl) chatAreaEl.classList.remove('home-mode');
  const wb = document.getElementById('welcome-block');
  if (wb) wb.remove();
}

function createMsgGroup(role) {
  const group = document.createElement('div');
  group.className = `msg-group ${role}`;

  const meta = document.createElement('div');
  meta.className = 'msg-meta';

  const avatar = document.createElement('div');
  avatar.className = 'msg-avatar';
  avatar.textContent = role === 'user' ? '🧑' : '🤖';

  const time = document.createElement('span');
  const now  = new Date();
  time.textContent = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

  meta.append(avatar, time);

  const bubble = document.createElement('div');
  bubble.className = 'msg-bubble';

  group.append(meta, bubble);
  return { group, bubble };
}

function appendMessage(role, text) {
  removeWelcome();
  const { group, bubble } = createMsgGroup(role);
  // Render bold **text** as <strong>
  bubble.innerHTML = renderMarkdown(text);
  messagesEl.appendChild(group);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return bubble;
}

function renderMarkdown(text) {
  // Escape HTML first to prevent any script injections
  let safe = text.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  
  const links = [];
  
  // 1. Extract markdown links: [text](url)
  safe = safe.replace(/\[(.*?)\]\((https?:\/\/[^\s)]+)\)/g, function(match, label, url) {
    const placeholder = `__MD_LINK_PLACEHOLDER_${links.length}__`;
    links.push(`<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`);
    return placeholder;
  });
  
  // 2. Extract remaining plain URLs
  safe = safe.replace(/https?:\/\/[^\s<]+/g, function(url) {
    if (url.includes('__MD_LINK_PLACEHOLDER_')) {
      return url;
    }
    const placeholder = `__MD_LINK_PLACEHOLDER_${links.length}__`;
    links.push(`<a href="${url}" target="_blank" rel="noopener noreferrer">${url}</a>`);
    return placeholder;
  });

  // Allow safe <br> line breaks emitted by LLMs inside Markdown table cells
  safe = safe.replace(/&lt;br\s*\/?&gt;/gi, '<br>');

  // 3. Extract inline code & highlight status badges cleanly before adding HTML tags
  safe = safe.replace(/`([^`\n]+)`/g, '<code class="md-code">$1</code>');
  safe = safe.replace(/\b(YET TO BE DECLARED|YET TO BE CONFIRMED)\b/gi, '<span class="status-pill pill-warn">$1</span>');
  safe = safe.replace(/\b(STILL OPEN|ALREADY DECLARED)\b/gi, '<span class="status-pill pill-ok">$1</span>');
  
  // 4. Process line-level blocks (tables, headings, dividers, bullets, numbered items)
  const rawLines = safe.split('\n');
  const outLines = [];
  let i = 0;
  while (i < rawLines.length) {
    const line = rawLines[i];
    const trimmed = line.trim();

    // Markdown table block
    if (
      trimmed.startsWith('|') &&
      i + 1 < rawLines.length &&
      /^\|?[\s:|-]+\|/.test(rawLines[i + 1].trim())
    ) {
      const parseRow = r => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
      const headers = parseRow(trimmed);
      i += 2; // skip header & separator
      const bodyRows = [];
      while (i < rawLines.length && rawLines[i].trim().startsWith('|')) {
        bodyRows.push(parseRow(rawLines[i].trim()));
        i++;
      }
      let tableHtml = '<div class="md-table-wrap"><table class="md-table"><thead><tr>' +
        headers.map(h => `<th>${h}</th>`).join('') + '</tr></thead><tbody>';
      for (const row of bodyRows) {
        tableHtml += '<tr>' + headers.map((_, idx) => `<td>${row[idx] || ''}</td>`).join('') + '</tr>';
      }
      tableHtml += '</tbody></table></div>';
      outLines.push(tableHtml);
      continue;
    }

    if (/^---+$/.test(trimmed)) {
      outLines.push('<hr class="md-hr">');
    } else {
      const hMatch = trimmed.match(/^#{1,4}\s+(.+)$/);
      if (hMatch) {
        outLines.push(`<div class="md-h">${hMatch[1]}</div>`);
      } else {
        const bMatch = line.match(/^(\s*)[*-]\s+(.+)$/);
        if (bMatch) {
          const indent = bMatch[1].length >= 2 ? ' md-li-sub' : '';
          outLines.push(`<div class="md-li${indent}"><span class="md-bullet">•</span> ${bMatch[2]}</div>`);
        } else {
          const nMatch = line.match(/^(\s*)(\d+\.)\s+(.+)$/);
          if (nMatch) {
            const indent = nMatch[1].length >= 2 ? ' md-li-sub' : '';
            outLines.push(`<div class="md-li${indent}"><strong class="md-num">${nMatch[2]}</strong> ${nMatch[3]}</div>`);
          } else {
            outLines.push(line);
          }
        }
      }
    }
    i++;
  }
  safe = outLines.join('\n');

  // 5. Inline formatting and line breaks (avoid extra <br> right after block tags)
  safe = safe.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
  safe = safe.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
  safe = safe.replace(/(<\/div>|<hr class="md-hr">)\n/g, '$1');
  safe = safe.replace(/\n/g, '<br>');
  
  // 6. Substitute placeholders back
  for (let i = 0; i < links.length; i++) {
    safe = safe.replace(`__MD_LINK_PLACEHOLDER_${i}__`, links[i]);
  }
  
  return safe;
}

let thinkingInterval = null;
let typingTimer      = null;

function showLoading() {
  const { group, bubble } = createMsgGroup('bot');
  group.classList.add('loading');
  group.id = 'loading-group';
  const phases = [
    'Thinking & searching college notices...',
    'Analyzing AKTU / MSU / DBGI records...',
    'Organizing structured response...'
  ];
  let phaseIdx = 0;
  bubble.innerHTML = `
    <div class="thinking-box">
      <div class="typing-dots"><span></span><span></span><span></span></div>
      <span class="thinking-label">${phases[0]}</span>
    </div>
  `;
  messagesEl.appendChild(group);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  if (stopBtn) stopBtn.disabled = false;

  clearInterval(thinkingInterval);
  thinkingInterval = setInterval(() => {
    phaseIdx = (phaseIdx + 1) % phases.length;
    const lbl = group.querySelector('.thinking-label');
    if (lbl) lbl.textContent = phases[phaseIdx];
  }, 1100);
}

function removeLoading() {
  clearInterval(thinkingInterval);
  thinkingInterval = null;
  const lg = document.getElementById('loading-group');
  if (lg) lg.remove();
}

function streamBotMessage(fullText) {
  return new Promise(resolve => {
    removeWelcome();
    const { group, bubble } = createMsgGroup('bot');
    messagesEl.appendChild(group);

    let index = 0;
    const total = fullText.length;
    // Dynamic pace: crisp letter-by-letter feel (~1-2 chars per tick, slightly faster on huge replies)
    const stepSize = total > 1400 ? 3 : (total > 700 ? 2 : 1);
    const baseDelay = total > 1400 ? 12 : 16;

    function finishStream(cancelled) {
      clearTimeout(typingTimer);
      typingTimer = null;
      const displayed = cancelled ? fullText.slice(0, index) + (index < total ? '\n\n⏹️ *Response stopped.*' : '') : fullText;
      bubble.innerHTML = renderMarkdown(displayed);
      messagesEl.scrollTop = messagesEl.scrollHeight;
      resolve();
    }

    // Store cancellation hook on stop handler
    window._cancelActiveStream = () => finishStream(true);

    function tick() {
      if (!isBusy) {
        finishStream(true);
        return;
      }
      index = Math.min(total, index + stepSize);
      const partial = fullText.slice(0, index);
      bubble.innerHTML = renderMarkdown(partial) + '<span class="typing-cursor" aria-hidden="true"></span>';

      // Auto-scroll only if near bottom
      const nearBottom = messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 140;
      if (nearBottom) {
        messagesEl.scrollTop = messagesEl.scrollHeight;
      }

      if (index >= total) {
        window._cancelActiveStream = null;
        finishStream(false);
        return;
      }

      const lastChar = fullText[index - 1];
      const extraDelay = (lastChar === '\n' || lastChar === '.' || lastChar === '!') ? 22 : 0;
      typingTimer = setTimeout(tick, baseDelay + extraDelay);
    }

    tick();
  });
}

function setRespondingState(active) {
  isBusy = active;
  if (sendBtn) {
    sendBtn.disabled = active;
    sendBtn.classList.toggle('is-hidden', active);
  }
  if (stopBtn) {
    stopBtn.disabled = !active;
    stopBtn.classList.toggle('active', active);
  }
}

function stopCurrentRequest() {
  if (currentAbortController) {
    currentAbortController.abort();
    currentAbortController = null;
  }
  setRespondingState(false);
  if (typeof window._cancelActiveStream === 'function') {
    const fn = window._cancelActiveStream;
    window._cancelActiveStream = null;
    fn();
  } else {
    removeLoading();
    appendMessage('bot', '⏹️ Request stopped.');
  }
}

async function sendMessage() {
  const text = inputEl.value.trim();
  if (!text || isBusy) return;

  inputEl.value = '';
  autoResize();

  appendMessage('user', text);
  setRespondingState(true);

  currentAbortController = new AbortController();
  const signal = currentAbortController.signal;

  showLoading();

  try {
    const res = await fetch('/api/chat', {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify({ message: text, session_id: sessionId }),
      signal,
    });
    removeLoading();

    if (!res.ok) {
      appendMessage('bot', '❌ Server error. Please try again.');
    } else {
      const data = await res.json();
      const reply = data.reply || 'I received an empty response. Please try again.';
      await streamBotMessage(reply);
      checkStatus();
    }
  } catch (err) {
    removeLoading();
    if (err.name === 'AbortError') {
      appendMessage('bot', '⏹️ Request stopped.');
    } else {
      appendMessage('bot', `❌ Connection error: ${err.message}. Make sure the server is running.`);
    }
  } finally {
    currentAbortController = null;
    window._cancelActiveStream = null;
    setRespondingState(false);
    inputEl.focus();
  }
}

/* ─── Voice Input (Web Speech API + MediaRecorder Gemini Fallback) ──────────── */
const micBtn = document.getElementById('mic-btn');
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
let recognition = null;
let isListening = false;
let micBaseText = '';
let mediaRecorder = null;
let audioChunks = [];
let activeMediaStream = null;

function setMicState(active, hintText = '') {
  isListening = active;
  if (!micBtn) return;
  micBtn.classList.toggle('listening', active);
  micBtn.title = active ? 'Stop listening (click Send when ready)' : 'Speak your query';
  if (hintText) {
    inputEl.placeholder = hintText;
  } else if (!active) {
    inputEl.placeholder = 'Ask about placements, exams, notices, admissions...';
  }
}

function stopVoiceInput() {
  if (recognition && isListening) {
    try { recognition.stop(); } catch {}
  }
  if (mediaRecorder && mediaRecorder.state === 'recording') {
    try { mediaRecorder.stop(); } catch {}
  }
  setMicState(false);
}

if (micBtn) {
  micBtn.addEventListener('click', async () => {
    if (isBusy) return;

    if (isListening) {
      stopVoiceInput();
      inputEl.focus();
      return;
    }

    // 1. Primary zero-cost live transcription via Browser Web Speech API
    if (SpeechRec) {
      try {
        recognition = new SpeechRec();
        recognition.lang = 'en-IN';
        recognition.interimResults = true;
        recognition.continuous = true;
        micBaseText = inputEl.value.trim();

        recognition.onstart = () => {
          setMicState(true, 'Listening... speak now, then click Send');
        };

        recognition.onresult = event => {
          let spoken = '';
          for (let i = 0; i < event.results.length; i++) {
            spoken += event.results[i][0].transcript;
          }
          spoken = spoken.trim();
          inputEl.value = micBaseText ? `${micBaseText} ${spoken}`.trim() : spoken;
          autoResize();
        };

        recognition.onerror = event => {
          setMicState(false);
          if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
            appendMessage('bot', '🎙️ Microphone permission was blocked. Please allow microphone access (works on `http://localhost:5000` or `https://`).');
          }
        };

        recognition.onend = () => {
          setMicState(false);
          inputEl.focus();
        };

        recognition.start();
        return;
      } catch (err) {
        console.warn('Web Speech API fallback:', err);
      }
    }

    // 2. Fallback for browsers without Web Speech API: MediaRecorder -> /api/transcribe
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      appendMessage('bot', '🎙️ Voice input requires microphone access on `http://localhost:5000` or `https://`.');
      return;
    }

    try {
      activeMediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      audioChunks = [];
      mediaRecorder = new MediaRecorder(activeMediaStream);
      mediaRecorder.ondataavailable = e => {
        if (e.data && e.data.size > 0) audioChunks.push(e.data);
      };
      mediaRecorder.onstop = async () => {
        if (activeMediaStream) {
          activeMediaStream.getTracks().forEach(t => t.stop());
          activeMediaStream = null;
        }
        const blob = new Blob(audioChunks, { type: mediaRecorder.mimeType || 'audio/webm' });
        if (!blob.size) return;

        micBtn.disabled = true;
        inputEl.placeholder = 'Transcribing audio...';
        try {
          const fd = new FormData();
          fd.append('audio', blob, 'voice_query.webm');
          const res = await fetch('/api/transcribe', { method: 'POST', body: fd });
          const data = await res.json();
          if (res.ok && data.ok && data.text) {
            const existing = inputEl.value.trim();
            inputEl.value = existing ? `${existing} ${data.text}` : data.text;
            autoResize();
          } else {
            appendMessage('bot', `🎙️ ${data.error || 'Could not transcribe audio.'}`);
          }
        } catch (err) {
          appendMessage('bot', `🎙️ Audio transcription failed: ${err.message}`);
        } finally {
          micBtn.disabled = false;
          setMicState(false);
          inputEl.focus();
        }
      };

      mediaRecorder.start();
      setMicState(true, 'Recording... click Mic again to transcribe, then Send');
    } catch {
      setMicState(false);
      appendMessage('bot', '🎙️ Microphone access denied or unavailable. Please allow mic permission on localhost/HTTPS.');
    }
  });
}

/* ─── Input handlers ───────────────────────────────────────────────────────── */
sendBtn.addEventListener('click', () => {
  if (isListening) stopVoiceInput();
  sendMessage();
});
if (stopBtn) stopBtn.addEventListener('click', stopCurrentRequest);

inputEl.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    if (isListening) stopVoiceInput();
    sendMessage();
  }
});

function autoResize() {
  inputEl.style.height = 'auto';
  inputEl.style.height = Math.min(inputEl.scrollHeight, 130) + 'px';
}
inputEl.addEventListener('input', autoResize);
