/** Synapse — shared utilities (API layer, toasts, icons, motion helpers). */

/* Safari's back-forward cache ignores Cache-Control: no-store and restores
   a stale in-memory snapshot on back/forward nav. Force a real reload so the
   page never shows content from before a design/data change. */
window.addEventListener('pageshow', function (e) {
    if (e.persisted) window.location.reload();
});

const Synapse = {
    REDUCED: window.matchMedia('(prefers-reduced-motion: reduce)').matches,

    NAV_LINKS: [
        { href: 'Dashboard.html', label: 'Dashboard', icon: 'layout-dashboard', key: 'dashboard' },
        { href: 'ChatScreen.html', label: 'AI Tutor', icon: 'message-circle', key: 'tutor' },
        { href: 'Library.html', label: 'Documents', icon: 'file-text', key: 'library' },
        { href: 'Quiz.html', label: 'Quizzes', icon: 'list-checks', key: 'quiz' },
        { href: 'Flashcards.html', label: 'Flashcards', icon: 'layers', key: 'flashcards' },
        { href: 'Planner.html', label: 'Exam Planner', icon: 'calendar-days', key: 'planner' },
        { href: 'CoursePage.html', label: 'Learning Paths', icon: 'graduation-cap', key: 'courses' },
        { href: 'Progress.html', label: 'Knowledge Graph', icon: 'git-fork', key: 'progress' },
        { href: 'Analytics.html', label: 'Analytics', icon: 'bar-chart-3', key: 'analytics' },
        { href: 'Settings.html', label: 'Settings', icon: 'settings', key: 'settings' },
    ],

    escapeHtml(unsafe) {
        return (unsafe || '').toString()
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    },

    /* Lucide icon markup. Pages load a pinned, SRI-protected lucide@1.24.0; icons
       render on DOMContentLoaded and after Synapse.refreshIcons() for dynamic content. */
    icon(name, size = 16, cls = '') {
        return `<i data-lucide="${name}" class="${cls}" style="width:${size}px;height:${size}px;display:inline-block;flex-shrink:0"></i>`;
    },
    refreshIcons() {
        if (window.lucide) window.lucide.createIcons();
    },

    showToast(message, type = 'info') {
        let container = document.getElementById('synapse-toast-container');
        if (!container) {
            container = document.createElement('div');
            container.id = 'synapse-toast-container';
            document.body.appendChild(container);
        }
        const dots = {
            success: 'var(--color-accent-green)',
            error: 'var(--color-accent-orange)',
            warning: 'var(--color-accent-orange)',
            info: 'var(--color-accent-sky)',
        };
        const toast = document.createElement('div');
        toast.className = 'toast';
        toast.setAttribute('role', 'status');
        const dot = document.createElement('span');
        dot.className = 'dot';
        dot.style.background = dots[type] || dots.info;
        toast.appendChild(dot);
        toast.appendChild(document.createTextNode(message));
        container.appendChild(toast);
        setTimeout(() => {
            toast.style.opacity = '0';
            toast.style.transition = 'opacity 0.3s';
            setTimeout(() => toast.remove(), 300);
        }, 4000);
    },

    getUserName() {
        return localStorage.getItem('synapse_user_name') || 'Learner';
    },

    async fetchJSON(url, options = {}) {
        const token = localStorage.getItem('synapse_access_token');
        options.headers = options.headers || {};
        if (token && !options.headers['Authorization']) {
            options.headers['Authorization'] = `Bearer ${token}`;
        }
        if (!options.headers['Content-Type'] && !(options.body instanceof FormData)) {
            options.headers['Content-Type'] = 'application/json';
        }

        const response = await fetch(url, options);
        if (response.status === 401 && !url.includes('/auth/login')) {
            localStorage.removeItem('synapse_access_token');
            window.location.href = 'Login.html';
            throw new Error('Unauthorized');
        }
        if (!response.ok) {
            let detail = '';
            try {
                const errJson = await response.json();
                detail = errJson.detail || errJson.message;
            } catch (e) {
                detail = await response.text().catch(() => '');
            }
            throw new Error(detail || `Request failed (${response.status})`);
        }
        return response.json();
    },

    logout() {
        localStorage.removeItem('synapse_access_token');
        window.location.href = 'Login.html';
    },

    /* ---------- Modals (design-system replacements for confirm/prompt) ---------- */

    _modalHost: null,
    _ensureModalHost() {
        if (Synapse._modalHost) return Synapse._modalHost;
        const host = document.createElement('div');
        host.id = 'synapse-modal-host';
        document.body.appendChild(host);
        if (!document.getElementById('synapse-modal-styles')) {
            const st = document.createElement('style');
            st.id = 'synapse-modal-styles';
            st.textContent = `
              .sm-scrim{position:fixed;inset:0;z-index:200;background:rgba(15,15,15,.4);display:flex;align-items:center;justify-content:center;padding:20px;opacity:0;transition:opacity 160ms ease}
              .sm-scrim.in{opacity:1}
              .sm-dialog{background:var(--surface-card);border-radius:var(--rounded-lg);box-shadow:var(--shadow-2);width:420px;max-width:100%;padding:24px;transform:translateY(8px) scale(.98);transition:transform 200ms var(--ease-out);font-family:var(--font-sans)}
              .sm-scrim.in .sm-dialog{transform:none}
              .sm-title{font-size:18px;font-weight:700;letter-spacing:-.3px;margin:0 0 8px;color:var(--text-body)}
              .sm-body{font-size:14.5px;line-height:1.55;color:var(--text-secondary);margin:0 0 18px}
              .sm-actions{display:flex;gap:8px;justify-content:flex-end}
              .sm-input{margin:0 0 18px}`;
            document.head.appendChild(st);
        }
        Synapse._modalHost = host;
        return host;
    },

    /* Generic modal. opts: {title, body(html), input?:{placeholder,value}, confirmText, cancelText, danger}
       Resolves to false (cancel) or true / the input string (confirm). */
    modal(opts = {}) {
        return new Promise((resolve) => {
            const host = Synapse._ensureModalHost();
            const scrim = document.createElement('div');
            scrim.className = 'sm-scrim';
            const inputHtml = opts.input
                ? `<input class="input sm-input" id="sm-input" placeholder="${Synapse.escapeHtml(opts.input.placeholder || '')}" value="${Synapse.escapeHtml(opts.input.value || '')}" maxlength="${opts.input.maxlength || 200}">`
                : '';
            scrim.innerHTML = `
              <div class="sm-dialog" role="dialog" aria-modal="true" aria-label="${Synapse.escapeHtml(opts.title || 'Dialog')}">
                ${opts.title ? `<h2 class="sm-title">${Synapse.escapeHtml(opts.title)}</h2>` : ''}
                ${opts.body ? `<div class="sm-body">${opts.body}</div>` : ''}
                ${inputHtml}
                <div class="sm-actions">
                  <button class="btn btn-utility" data-sm="cancel">${Synapse.escapeHtml(opts.cancelText || 'Cancel')}</button>
                  <button class="btn ${opts.danger ? 'btn-danger' : 'btn-primary'}" data-sm="ok">${Synapse.escapeHtml(opts.confirmText || 'Confirm')}</button>
                </div>
              </div>`;
            host.appendChild(scrim);
            requestAnimationFrame(() => scrim.classList.add('in'));
            const input = scrim.querySelector('#sm-input');
            if (input) { input.focus(); input.select(); }

            const close = (result) => {
                scrim.classList.remove('in');
                setTimeout(() => scrim.remove(), 180);
                document.removeEventListener('keydown', onKey);
                resolve(result);
            };
            const onOk = () => close(opts.input ? (input.value.trim() || false) : true);
            const onKey = (e) => {
                if (e.key === 'Escape') close(false);
                if (e.key === 'Enter' && (opts.input || document.activeElement.dataset.sm)) { e.preventDefault(); onOk(); }
            };
            scrim.querySelector('[data-sm="ok"]').addEventListener('click', onOk);
            scrim.querySelector('[data-sm="cancel"]').addEventListener('click', () => close(false));
            scrim.addEventListener('click', (e) => { if (e.target === scrim) close(false); });
            document.addEventListener('keydown', onKey);
        });
    },

    confirm(opts) {
        return Synapse.modal({ confirmText: 'Confirm', cancelText: 'Cancel', ...opts });
    },
    prompt(opts) {
        return Synapse.modal({ confirmText: 'Save', input: { placeholder: '', value: '', ...(opts.input || {}) }, ...opts });
    },

    /* ---------- Rich content rendering ---------- */

    /* Markdown → HTML with code highlighting hooks, tables, and $math$ preserved
       for KaTeX. Safe: input is escaped first, then a controlled set of inline
       constructs is re-enabled. */
    renderMarkdown(text, opts = {}) {
        const mathStore = [];
        let s = (text || '').toString();

        // Pull math out first so markdown escaping can't touch it.
        s = s.replace(/\$\$([\s\S]+?)\$\$/g, (_, m) => { mathStore.push({ display: true, tex: m }); return ` M${mathStore.length - 1} `; });
        s = s.replace(/\$([^\$\n]+?)\$/g, (_, m) => { mathStore.push({ display: false, tex: m }); return ` M${mathStore.length - 1} `; });

        const codeStore = [];
        s = s.replace(/```(\w+)?\n?([\s\S]*?)```/g, (_, lang, code) => {
            codeStore.push({ lang: lang || '', code: code.replace(/\n$/, '') });
            return ` C${codeStore.length - 1} `;
        });

        s = Synapse.escapeHtml(s);

        // Tables (GitHub style)
        s = s.replace(/(^\|.+\|\n\|[\s:|-]+\|\n(?:\|.*\|\n?)*)/gm, (block) => {
            const rows = block.trim().split('\n');
            const header = rows[0].split('|').slice(1, -1).map(c => `<th>${c.trim()}</th>`).join('');
            const body = rows.slice(2).map(r => {
                const cells = r.split('|').slice(1, -1).map(c => `<td>${c.trim()}</td>`).join('');
                return `<tr>${cells}</tr>`;
            }).join('');
            return `<div class="md-table-wrap"><table class="md-table"><thead><tr>${header}</tr></thead><tbody>${body}</tbody></table></div>`;
        });

        s = s.replace(/`([^`]+)`/g, '<code class="md-inline-code">$1</code>');
        s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
        s = s.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
        s = s.replace(/^###### (.*)$/gm, '<h6>$1</h6>');
        s = s.replace(/^##### (.*)$/gm, '<h5>$1</h5>');
        s = s.replace(/^#### (.*)$/gm, '<h4>$1</h4>');
        s = s.replace(/^### (.*)$/gm, '<div class="md-h3">$1</div>');
        s = s.replace(/^## (.*)$/gm, '<div class="md-h2">$1</div>');
        s = s.replace(/^# (.*)$/gm, '<div class="md-h1">$1</div>');
        // Only http(s) links form anchors; any other scheme (javascript:, data:)
        // simply won't match and is rendered as inert escaped text.
        s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer nofollow">$1</a>');
        // ordered + unordered lists
        s = s.replace(/^\s*\d+\.\s+(.*)$/gm, '<div class="md-li md-li-num">$1</div>');
        s = s.replace(/^\s*[-*]\s+(.*)$/gm, '<div class="md-li"><span class="md-bullet">•</span><span>$1</span></div>');
        // citation markers [source:N] → interactive chips
        if (opts.citations) {
            s = s.replace(/\[source:(\d+)\]/g, (_, n) => `<sup class="cite-chip" data-cite="${n}">${n}</sup>`);
        }
        s = s.replace(/\n{2,}/g, '<br><br>').replace(/\n/g, '<br>');

        // Restore code blocks
        s = s.replace(/ C(\d+) /g, (_, i) => {
            const { lang, code } = codeStore[+i];
            return `<pre class="md-pre"><div class="md-pre-bar"><span>${lang || 'code'}</span><button class="md-copy" type="button" data-copy>Copy</button></div><code>${Synapse.escapeHtml(code)}</code></pre>`;
        });
        // Restore math (render with KaTeX if present, else show raw)
        s = s.replace(/ M(\d+) /g, (_, i) => {
            const { display, tex } = mathStore[+i];
            if (window.katex) {
                try { return window.katex.renderToString(tex, { displayMode: display, throwOnError: false }); }
                catch (e) { /* fall through */ }
            }
            return `<code class="md-inline-code">${Synapse.escapeHtml(tex)}</code>`;
        });
        return s;
    },

    /* Wire copy buttons + citation chips inside a rendered container. */
    bindRichContent(container, sources) {
        container.querySelectorAll('[data-copy]').forEach(btn => {
            if (btn.dataset.bound) return; btn.dataset.bound = '1';
            btn.addEventListener('click', () => {
                const code = btn.closest('.md-pre').querySelector('code').textContent;
                navigator.clipboard.writeText(code).then(() => {
                    btn.textContent = 'Copied'; setTimeout(() => btn.textContent = 'Copy', 1400);
                });
            });
        });
        if (sources) {
            container.querySelectorAll('.cite-chip').forEach(chip => {
                const src = sources.find(s => String(s.n) === chip.dataset.cite);
                if (src) chip.title = src.filename + (src.page ? ` · page ${src.page}` : '');
            });
        }
    },

    /* ---------- SSE streaming ---------- */

    /* POST a JSON body and consume a Server-Sent-Events stream.
       onEvent receives each parsed data object. Returns a promise that
       resolves when the stream ends. */
    async streamSSE(url, body, onEvent, signal) {
        const token = localStorage.getItem('synapse_access_token');
        const res = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
            body: JSON.stringify(body),
            signal,
        });
        if (res.status === 401) { Synapse.logout(); throw new Error('Unauthorized'); }
        if (!res.ok) {
            let detail = '';
            try { detail = (await res.json()).detail; } catch (e) {}
            throw new Error(detail || `Request failed (${res.status})`);
        }
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const parts = buffer.split('\n\n');
            buffer = parts.pop();
            for (const part of parts) {
                const line = part.split('\n').find(l => l.startsWith('data: '));
                if (!line) continue;
                try { onEvent(JSON.parse(line.slice(6))); } catch (e) {}
            }
        }
    },

    /* ---------- File upload with progress ---------- */

    /* XHR-based upload so we get progress events. Returns a promise of the JSON body. */
    uploadFile(url, file, fields = {}, onProgress) {
        return new Promise((resolve, reject) => {
            const token = localStorage.getItem('synapse_access_token');
            const form = new FormData();
            Object.entries(fields).forEach(([k, v]) => form.append(k, v));
            form.append('file', file);
            const xhr = new XMLHttpRequest();
            xhr.open('POST', url);
            xhr.setRequestHeader('Authorization', `Bearer ${token}`);
            xhr.upload.addEventListener('progress', (e) => {
                if (e.lengthComputable && onProgress) onProgress(Math.round((e.loaded / e.total) * 100));
            });
            xhr.addEventListener('load', () => {
                if (xhr.status === 401) { Synapse.logout(); return reject(new Error('Unauthorized')); }
                let data = {};
                try { data = JSON.parse(xhr.responseText); } catch (e) {}
                if (xhr.status >= 200 && xhr.status < 300) resolve(data);
                else reject(new Error(data.detail || `Upload failed (${xhr.status})`));
            });
            xhr.addEventListener('error', () => reject(new Error('Network error during upload')));
            xhr.send(form);
        });
    },

    /* Log an activity event (fire-and-forget). */
    track(eventType, value = 1, meta = null) {
        Synapse.fetchJSON('/study/events', {
            method: 'POST',
            body: JSON.stringify({ event_type: eventType, value, meta }),
        }).catch(() => {});
    },

    /* Accrue study time in ~1-min beats while a page is open & visible. */
    trackStudyTime() {
        let acc = 0;
        setInterval(() => {
            if (document.visibilityState === 'visible') {
                acc += 15;
                if (acc >= 60) { Synapse.track('study_time', Math.round(acc / 60)); acc = 0; }
            }
        }, 15000);
    },

    /* ---------- Motion helpers ---------- */

    /* Fade-up + blur reveal for .reveal elements; charts/progress get .syn-inview. */
    initMotion(root = document) {
        Synapse.refreshIcons();
        if (Synapse.REDUCED) {
            root.querySelectorAll('.reveal').forEach(el => el.classList.add('in'));
            root.querySelectorAll('.syn-spark, .syn-progress').forEach(el => el.classList.add('syn-inview'));
            return;
        }
        const io = new IntersectionObserver((entries) => entries.forEach(e => {
            if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); }
        }), { threshold: 0.12 });
        root.querySelectorAll('.reveal').forEach(el => io.observe(el));

        const io2 = new IntersectionObserver((entries) => entries.forEach(e => {
            if (e.isIntersecting) { e.target.classList.add('syn-inview'); io2.unobserve(e.target); }
        }), { threshold: 0.35 });
        root.querySelectorAll('.syn-spark, .syn-progress').forEach(el => io2.observe(el));

        Synapse.initPointerFX();
        Synapse.initParallax();
    },

    /* Counter — eases up to target when scrolled into view. */
    countUp(el, target, duration = 1400, fmt = null) {
        const render = v => { el.textContent = fmt ? fmt(v) : Math.round(v).toLocaleString(); };
        if (Synapse.REDUCED) { render(target); return; }
        const start = performance.now();
        const step = (now) => {
            const p = Math.min((now - start) / duration, 1);
            render(target * (1 - Math.pow(1 - p, 3)));
            if (p < 1) requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
    },

    /* Sparkline SVG (animated draw via .syn-spark). */
    spark(data, color, height = 40) {
        const max = Math.max(...data);
        const pts = data.map((v, i) => `${(i / (data.length - 1)) * 100},${36 - (v / max) * 32}`).join(' ');
        return `<svg viewBox="0 0 100 40" class="syn-spark" style="width:100%;height:${height}px" preserveAspectRatio="none" aria-hidden="true">
            <polyline points="${pts}" pathLength="1" fill="none" stroke="${color}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>`;
    },

    /* Mouse spotlight on .cap-card/.mock + magnetic .syn-cta buttons. */
    _pointerFXOn: false,
    initPointerFX() {
        if (Synapse._pointerFXOn || Synapse.REDUCED) return;
        Synapse._pointerFXOn = true;
        document.addEventListener('mousemove', (e) => {
            const card = e.target.closest ? e.target.closest('.cap-card, .mock') : null;
            if (card) {
                const r = card.getBoundingClientRect();
                card.style.setProperty('--mx', ((e.clientX - r.left) / r.width * 100).toFixed(1) + '%');
                card.style.setProperty('--my', ((e.clientY - r.top) / r.height * 100).toFixed(1) + '%');
            }
            const btn = e.target.closest ? e.target.closest('.syn-cta') : null;
            if (btn) {
                const b = btn.getBoundingClientRect();
                const dx = (e.clientX - (b.left + b.width / 2)) * 0.12;
                const dy = (e.clientY - (b.top + b.height / 2)) * 0.18;
                btn.style.translate = dx.toFixed(1) + 'px ' + dy.toFixed(1) + 'px';
            }
        }, { passive: true });
        document.addEventListener('mouseout', (e) => {
            const btn = e.target.closest ? e.target.closest('.syn-cta') : null;
            if (btn && !(e.relatedTarget && btn.contains(e.relatedTarget))) btn.style.translate = '0px 0px';
        }, { passive: true });
    },

    /* Subtle scroll parallax on [data-parallax] (GPU-friendly translate3d). */
    initParallax() {
        if (Synapse.REDUCED || !document.querySelector('[data-parallax]')) return;
        let ticking = false;
        const run = () => {
            ticking = false;
            const vh = window.innerHeight;
            document.querySelectorAll('[data-parallax]').forEach((el) => {
                const r = el.getBoundingClientRect();
                const speed = parseFloat(el.getAttribute('data-parallax')) || 0.04;
                const offset = (r.top + r.height / 2 - vh / 2) * -speed;
                el.style.transform = 'translate3d(0,' + offset.toFixed(1) + 'px,0)';
            });
        };
        window.addEventListener('scroll', () => {
            if (!ticking) { ticking = true; requestAnimationFrame(run); }
        }, { passive: true });
        requestAnimationFrame(run);
    },
};
