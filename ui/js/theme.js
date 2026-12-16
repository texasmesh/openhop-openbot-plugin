'use strict';
/* Follow openHop's theme. openHop keeps the user's theme id in the openhop_theme cookie (same
 * origin as this page) and puts it on <html> as data-theme, plus a "dark" class for every theme
 * but light. We do the same from <head>, before anything paints, and again when the tab regains
 * focus so a theme change made in openHop follows us here. css/base.css colours each theme. */
(() => {
  const THEMES = ['light', 'dark', 'midnight', 'cyberpunk', 'dracula', 'nord', 'forest', 'synthwave', 'hacker', 'amoled'];
  const themeFromCookie = () => {
    for (const part of document.cookie.split(';')) {
      const at = part.indexOf('=');
      if (at < 0 || part.slice(0, at).trim() !== 'openhop_theme') continue;
      let v = part.slice(at + 1).trim();
      try { v = decodeURIComponent(v); } catch (_) { /* keep raw */ }
      return THEMES.includes(v) ? v : 'dark';
    }
    return 'dark';
  };
  const applyTheme = () => {
    const id = themeFromCookie(), root = document.documentElement;
    if (root.dataset.theme !== id) root.dataset.theme = id;
    root.classList.toggle('dark', id !== 'light');
  };
  applyTheme();
  document.addEventListener('visibilitychange', () => { if (!document.hidden) applyTheme(); });
  window.addEventListener('focus', applyTheme);
})();
