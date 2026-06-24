/** Shared utilities for Synapse frontend */
(function () {
    if (!document.getElementById('synapse-toast-styles')) {
        const style = document.createElement('style');
        style.id = 'synapse-toast-styles';
        style.textContent = '@keyframes synapse-toast-in{from{opacity:0;transform:translateY(-8px)}to{opacity:1;transform:translateY(0)}}';
        document.head.appendChild(style);
    }
})();

const Synapse = {
    NAV_LINKS: [
        { href: 'Welcome.html', label: 'Home' },
        { href: 'Dashboard.html', label: 'Dashboard' },
        { href: 'CoursePage.html', label: 'Courses' },
        { href: 'ChatScreen.html', label: 'Tutor' },
        { href: 'Progress.html', label: 'Knowledge Graph' },
        { href: 'Settings.html', label: 'Settings' },
    ],

    escapeHtml(unsafe) {
        return (unsafe || '').toString()
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    },

    showToast(message, type = 'info') {
        let container = document.getElementById('synapse-toast-container');
        if (!container) {
            container = document.createElement('div');
            container.id = 'synapse-toast-container';
            container.className = 'fixed top-4 right-4 z-[9999] flex flex-col gap-2 pointer-events-none';
            document.body.appendChild(container);
        }

        const colors = {
            success: 'bg-emerald-600',
            error: 'bg-red-600',
            info: 'bg-slate-800',
            warning: 'bg-amber-600',
        };

        const toast = document.createElement('div');
        toast.className = `${colors[type] || colors.info} text-white px-4 py-3 rounded-lg shadow-lg text-sm font-medium pointer-events-auto max-w-sm`;
        toast.style.animation = 'synapse-toast-in 0.25s ease-out';
        toast.textContent = message;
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

    setupMobileNav(activeHref, options = {}) {
        const header = document.querySelector('header');
        if (!header || header.dataset.mobileNavInit) return;
        header.dataset.mobileNavInit = 'true';

        const nav = header.querySelector('nav');
        if (nav) nav.classList.add('hidden', 'md:flex');

        const links = options.links || Synapse.NAV_LINKS;
        const dark = !!options.dark;
        const btnClass = dark
            ? 'text-white hover:bg-white/10'
            : 'text-slate-700 hover:bg-slate-100';
        const panelBg = dark ? 'bg-[#0A0A2A] border-gray-800' : 'bg-white border-slate-200';
        const linkClass = dark
            ? 'text-gray-300 hover:bg-white/10 hover:text-white'
            : 'text-slate-700 hover:bg-slate-50';
        const activeClass = dark ? 'text-blue-400 bg-white/10' : 'text-blue-600 bg-blue-50';

        const burger = document.createElement('button');
        burger.type = 'button';
        burger.setAttribute('aria-label', 'Open menu');
        burger.className = `md:hidden flex items-center justify-center h-10 w-10 rounded-lg transition-colors ${btnClass}`;
        burger.innerHTML = '<span class="material-symbols-outlined">menu</span>';

        const overlay = document.createElement('div');
        overlay.id = 'synapse-mobile-nav';
        overlay.className = 'fixed inset-0 z-[9998] hidden';
        overlay.innerHTML = `
            <div class="absolute inset-0 bg-black/40" data-close-nav></div>
            <div class="absolute top-0 right-0 h-full w-72 max-w-[85vw] ${panelBg} border-l shadow-2xl flex flex-col">
                <div class="flex items-center justify-between px-5 py-4 border-b ${dark ? 'border-gray-800' : 'border-slate-200'}">
                    <span class="font-bold ${dark ? 'text-white' : 'text-slate-900'}">Menu</span>
                    <button type="button" data-close-nav class="flex items-center justify-center h-9 w-9 rounded-lg ${btnClass}">
                        <span class="material-symbols-outlined">close</span>
                    </button>
                </div>
                <nav class="flex flex-col p-3 gap-1">
                    ${links.map(link => {
                        const isActive = link.href === activeHref;
                        return `<a href="${link.href}" class="px-4 py-3 rounded-lg text-sm font-medium transition-colors ${isActive ? activeClass : linkClass}">${link.label}</a>`;
                    }).join('')}
                </nav>
            </div>`;

        document.body.appendChild(overlay);

        const open = () => overlay.classList.remove('hidden');
        const close = () => overlay.classList.add('hidden');

        burger.addEventListener('click', open);
        overlay.querySelectorAll('[data-close-nav]').forEach(el => el.addEventListener('click', close));

        const row = header.querySelector('[class*="justify-between"]') || header;
        row.appendChild(burger);
    },
};
