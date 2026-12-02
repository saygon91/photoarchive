'use strict';
// Выбор языка интерфейса: русский (страница написана на нём), казахский (kz.js) или английский (en.js).
// Если язык ещё не выбирали, берётся язык браузера: русский → РУС, казахский → ҚАЗ, любой другой → EN.
(function () {
  let lang = null;
  try { lang = localStorage.getItem('fa-lang'); } catch (e) { /* хранилище недоступно */ }
  if (!['ru', 'kz', 'en'].includes(lang)) {
    const browser = String(navigator.language || 'ru').toLowerCase();
    lang = browser.startsWith('ru') ? 'ru' : browser.startsWith('kk') ? 'kz' : 'en';
  }
  window.FA_LANG = lang;
  window.FA_SET_LANG = (value) => {
    try { localStorage.setItem('fa-lang', value); } catch (e) { /* не страшно */ }
    location.reload();
  };
  window.L = (text) => text;  // словарь выбранного языка заменит эту функцию
})();
