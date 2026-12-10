/* ─── State ──────────────────────────────────────────────────────────────────── */
const messagesEl  = document.getElementById('messages');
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

document.querySelectorAll('.theme-preset-btn').forEach(btn => {
  if (btn.dataset.preset === currentPreset) btn.classList.add('active');
  else btn.classList.remove('active');
  
  btn.addEventListener('click', () => {
    document.querySelectorAll('.theme-preset-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    currentPreset = btn.dataset.preset;
    document.documentElement.setAttribute('data-preset', currentPreset);
    localStorage.setItem('theme-preset', currentPreset);
  });
});



/* ─── Status Poll ──────────────────────────────────────────────────────────── */
async function checkStatus() {
  try {
    const res  = await fetch('/api/status');
    const data = await res.json();
    if (data.loading_complete) {
      const parts = [];
      if (data.ml_model_loaded)   parts.push('Vector Search');
      if (data.gemini_configured) parts.push('Gemini AI');
      if (!parts.length)          parts.push('Keyword Search');

      statusDot.className  = 'status-dot online';
      statusText.textContent = `Online · ${parts.join(' + ')}`;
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
  if (sidebarOpen && !sidebar.contains(e.target) && e.target !== menuBtn) {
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
      <span class="welcome-emoji">🎓</span>
      <h1 class="welcome-heading">Welcome to DBGI Assistant</h1>
      <p class="welcome-sub">Explore notices, placements, exams, and campus life immediately. Click any topic below to start.</p>
    </div>
    <div class="welcome-grid">
      ${suggestions.map(s => `
        <button class="welcome-card" data-query="${s.query}">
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

  messagesEl.appendChild(block);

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

/* ─── Clear Chat Action ─────────────────────────────────────────────────────── */
const clearChatBtn = document.getElementById('clear-chat');
if (clearChatBtn) {
  clearChatBtn.addEventListener('click', () => {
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

function stopCurrentRequest() {
  if (currentAbortController) {
    currentAbortController.abort();
    currentAbortController = null;
  }
  isBusy = false;
  if (typeof window._cancelActiveStream === 'function') {
    const fn = window._cancelActiveStream;
    window._cancelActiveStream = null;
    fn();
  } else {
    removeLoading();
    appendMessage('bot', '⏹️ Request stopped.');
  }
  sendBtn.disabled = false;
  if (stopBtn) stopBtn.disabled = true;
}

async function sendMessage() {
  const text = inputEl.value.trim();
  if (!text || isBusy) return;

  inputEl.value = '';
  autoResize();

  appendMessage('user', text);
  isBusy = true;
  sendBtn.disabled = true;
  if (stopBtn) stopBtn.disabled = false;

  currentAbortController = new AbortController();
  const signal = currentAbortController.signal;

  showLoading();

  try {
    const res = await fetch('/api/chat', {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify({ message: text }),
      signal,
    });
    removeLoading();

    if (!res.ok) {
      appendMessage('bot', '❌ Server error. Please try again.');
    } else {
      const data = await res.json();
      const reply = data.reply || 'I received an empty response. Please try again.';
      await streamBotMessage(reply);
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
    isBusy = false;
    sendBtn.disabled = false;
    if (stopBtn) stopBtn.disabled = true;
    inputEl.focus();
  }
}

/* ─── Input handlers ───────────────────────────────────────────────────────── */
sendBtn.addEventListener('click', sendMessage);
if (stopBtn) stopBtn.addEventListener('click', stopCurrentRequest);

inputEl.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
});

function autoResize() {
  inputEl.style.height = 'auto';
  inputEl.style.height = Math.min(inputEl.scrollHeight, 130) + 'px';
}
inputEl.addEventListener('input', autoResize);
