/** Synapse app shell — light sidebar + topbar for authenticated pages.
    Usage: page includes <div id="synapse-nav"></div>, then
    <div class="app-main"> with <div id="synapse-header"></div> and content.
    Call Synapse.renderNav('<key>'). */
(function () {
  function logoMark(size = 18) {
    return `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect width="24" height="24" rx="6" fill="var(--color-primary)"/>
      <path d="M12 5.5L6.2 15.9H17.8L12 5.5Z" stroke="white" stroke-width="1.5" stroke-linejoin="round" fill="none"/>
      <circle cx="12" cy="5.5" r="1.9" fill="white"/>
      <circle cx="6.2" cy="15.9" r="1.9" fill="white"/>
      <circle cx="17.8" cy="15.9" r="1.9" fill="white"/>
    </svg>`;
  }
  Synapse.logoMark = logoMark;

  Synapse.renderNav = function (active) {
    const name = Synapse.getUserName();
    const initial = (name[0] || 'L').toUpperCase();

    const links = (i) =>
      `<a href="${i.href}" class="${i.key === active ? 'active' : ''}" ${i.key === active ? 'aria-current="page"' : ''}>
        ${Synapse.icon(i.icon, 15)}${i.label}
      </a>`;

    // Grouped sections for the expanded study-platform nav
    const GROUPS = [
      { title: null, keys: ['dashboard', 'tutor'] },
      { title: 'Study tools', keys: ['library', 'quiz', 'flashcards', 'planner'] },
      { title: 'Track', keys: ['courses', 'progress', 'analytics'] },
      { title: null, keys: ['settings'] },
    ];
    const byKey = Object.fromEntries(Synapse.NAV_LINKS.map(l => [l.key, l]));
    const navHtml = GROUPS.map(g =>
      (g.title ? `<div class="nav-section">${g.title}</div>` : '') +
      g.keys.map(k => byKey[k] ? links(byKey[k]) : '').join('')
    ).join('');

    const navRoot = document.getElementById('synapse-nav');
    if (navRoot) {
      navRoot.innerHTML = `
<div id="synapse-scrim" class="scrim"></div>
<nav id="synapse-sidebar" class="app-sidebar" aria-label="Main navigation">
  <a href="Dashboard.html" class="brand">${logoMark(22)} Synapse</a>
  <a href="ChatScreen.html" class="btn btn-primary btn-block sidebar-cta" style="font-size:14px;padding:7px 16px">
    ${Synapse.icon('plus', 15)} New session
  </a>
  <div class="app-nav">
    ${navHtml}
    <div class="nav-section">More</div>
    <a href="Features.html">${Synapse.icon('sparkles', 15)}Features</a>
    <a href="About.html">${Synapse.icon('book-open', 15)}About</a>
  </div>
  <div style="padding:10px 10px 4px;border-top:1px solid var(--border-hairline);display:flex;align-items:center;gap:10px">
    <span class="avatar">${Synapse.escapeHtml(initial)}</span>
    <span style="flex:1;font-size:13px;font-weight:500;color:var(--text-secondary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${Synapse.escapeHtml(name)}</span>
    <button id="synapse-logout" class="icon-btn" style="width:30px;height:30px" title="Sign out" aria-label="Sign out">${Synapse.icon('log-out', 14)}</button>
  </div>
</nav>`;
    }

    const headerRoot = document.getElementById('synapse-header');
    if (headerRoot) {
      headerRoot.innerHTML = `
<header class="app-topbar">
  <div style="display:flex;align-items:center;gap:10px">
    <button id="synapse-burger" class="icon-btn burger" aria-label="Open menu">${Synapse.icon('menu', 18)}</button>
    <span id="synapse-page-title" style="font-size:14px;font-weight:600;color:var(--text-secondary)"></span>
  </div>
  <div class="who">
    <a href="Settings.html" class="icon-btn" style="width:32px;height:32px" title="Settings" aria-label="Settings">${Synapse.icon('settings', 15)}</a>
  </div>
</header>`;
      const activeLink = Synapse.NAV_LINKS.find(l => l.key === active);
      const titleEl = document.getElementById('synapse-page-title');
      if (titleEl && activeLink) titleEl.textContent = activeLink.label;
    }

    // Wiring
    const logout = document.getElementById('synapse-logout');
    if (logout) logout.addEventListener('click', () => Synapse.logout());

    const burger = document.getElementById('synapse-burger');
    const sidebar = document.getElementById('synapse-sidebar');
    const scrim = document.getElementById('synapse-scrim');
    const openNav = () => { sidebar.classList.add('open'); scrim.classList.add('show'); };
    const closeNav = () => { sidebar.classList.remove('open'); scrim.classList.remove('show'); };
    if (burger) burger.addEventListener('click', openNav);
    if (scrim) scrim.addEventListener('click', closeNav);

    Synapse.refreshIcons();
  };
})();
