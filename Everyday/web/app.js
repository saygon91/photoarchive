'use strict';
// ФотоАрхив — логика страницы. Чистый JavaScript, без библиотек и без обращений в интернет.

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const S = {
  step: 'upload', boot: null, session: null, files: [], byId: new Map(), stats: null,
  settings: null, last: null, groups: [], busy: false,
  analysisFilter: 'all', groupFilter: 'all', search: '',
  filters: { category: 'all', dup: 'all', status: 'all' },
  rename: { template: 'F708_OP1_D25_{n:03}', start: '1', order: 'name', plan: null, folder: '', result: null, confirmed: false },
  registry: null, view: { ids: [], index: 0, defects: false }, compare: null,
};
const STEPS = ['upload', 'analysis', 'duplicates', 'selection', 'rename', 'registry'];
const CAT = { 1: 'ok', 2: 'warn', 3: 'bad' };

// ---------- общение с сервером ----------
async function api(path, options = {}) {
  const init = { method: options.method || (options.body !== undefined ? 'POST' : 'GET'), headers: {} };
  if (options.body instanceof FormData) init.body = options.body;
  else if (options.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(options.body);
  }
  let response;
  try {
    response = await fetch(path, init);
  } catch (e) {
    throw new Error('Нет связи с программой. Проверьте, что окно, в котором запущен ФотоАрхив, не закрыто.');
  }
  let data = null;
  try { data = await response.json(); } catch (e) { /* пустой ответ */ }
  if (!response.ok) {
    const detail = data && data.detail;
    throw new Error(typeof detail === 'string' ? detail : 'Не удалось выполнить действие. Попробуйте ещё раз.');
  }
  return data;
}

let toastTimer = null;
function toast(text, kind = 'info') {
  const box = $('#toast');
  box.textContent = text;
  box.className = 'show ' + kind;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.className = ''; }, kind === 'error' ? 9000 : 4500);
}
async function guard(fn) {
  if (S.busy) return;
  S.busy = true;
  $('#toast').className = '';
  document.body.classList.add('busy');
  try { await fn(); } catch (e) { toast(e.message, 'error'); } finally {
    S.busy = false;
    document.body.classList.remove('busy');
  }
}

// ---------- форматирование ----------
const num = (n) => Number(n).toLocaleString('ru-RU');
function plural(n, forms) {
  const a = Math.abs(n) % 100, b = a % 10;
  if (a > 10 && a < 20) return forms[2];
  if (b > 1 && b < 5) return forms[1];
  return b === 1 ? forms[0] : forms[2];
}
const filesWord = (n) => `${num(n)} ${plural(n, ['файл', 'файла', 'файлов'])}`;
const shotsWord = (n) => `${num(n)} ${plural(n, ['снимок', 'снимка', 'снимков'])}`;
function size(bytes) {
  if (bytes == null) return '—';
  if (bytes < 1024) return `${bytes} байт`;
  if (bytes < 1048576) return `${(bytes / 1024).toLocaleString('ru-RU', { maximumFractionDigits: 0 })} КБ`;
  return `${(bytes / 1048576).toLocaleString('ru-RU', { maximumFractionDigits: 1 })} МБ`;
}
const pct = (v) => `${(v * 100).toLocaleString('ru-RU', { maximumFractionDigits: 1 })} %`;
function dateText(v) {
  if (!v) return '';
  const m = /^(\d{4})-(\d{2})-(\d{2})(.*)$/.exec(v);
  return m ? `${m[3]}.${m[2]}.${m[1]}${m[4]}` : v;
}
const resolution = (f) => (f.status === 'ok' && f.width ? `${f.width}×${f.height}` : '—');

function catBadge(f) {
  if (f.status !== 'ok') return '<span class="badge err">Ошибка обработки</span>';
  return `<span class="badge ${CAT[f.category]}">${esc(f.category_title)}</span>`;
}
function selBadge(f) {
  if (f.status !== 'ok') return '';
  if (f.selection === 'selected') return '<span class="badge sel">В подборке</span>';
  if (f.selection === 'excluded') return '<span class="badge exc">Исключён</span>';
  return '<span class="badge none">Решение не принято</span>';
}
function dupBadges(f) {
  let html = '';
  if (f.exact_group) html += `<span class="badge dup" title="Есть файл с точно таким же содержимым">Точная копия · Т-${f.exact_group}</span>`;
  if (f.similar_group) html += `<span class="badge sim" title="Есть визуально похожие снимки">Похожие · П-${f.similar_group}</span>`;
  return html;
}
function thumb(f) {
  if (f.status !== 'ok') return '<div class="nothumb">нет<br>изображения</div>';
  return `<img loading="lazy" src="/api/thumb/${f.id}?s=${encodeURIComponent(S.session.id)}" alt="">`;
}
function reasons(f, withDetail = false) {
  if (f.status !== 'ok') return `<p class="reason-err">${esc(f.error || 'Файл не удалось обработать')}</p>`;
  if (!f.reasons.length) return '<p class="muted">Замечаний нет</p>';
  return '<ul class="reasons">' + f.reasons.map((r) =>
    `<li class="lvl${r.level}" title="${esc(r.detail)}">${esc(r.text)}${withDetail ? ` <small>(${esc(r.detail)})</small>` : ''}</li>`).join('') + '</ul>';
}
function actions(f) {
  if (f.status !== 'ok') return '';
  const b = (act, text, cls) => `<button class="btn small ${cls}" data-act="${act}" data-id="${f.id}">${text}</button>`;
  return '<div class="acts">' +
    (f.selection !== 'selected' ? b('select', '✓ В подборку', 'good') : '') +
    (f.selection !== 'excluded' ? b('exclude', '✕ Исключить', 'danger') : '') +
    (f.selection !== 'none' ? b('reset', '↺ Вернуть', '') : '') + '</div>';
}

// ---------- состояние ----------
function applySnapshot(data) {
  S.session = data.session;
  S.files = data.files;
  S.byId = new Map(data.files.map((f) => [f.id, f]));
  S.stats = data.stats;
  S.settings = data.settings;
  S.last = data.last_decision;
  S.groups = data.groups || [];
  S.batch = data.batch || {};
  renderChrome();
  render();
  if (!$('#lightbox').hidden) renderLightbox();
  if (!$('#compare').hidden) renderCompare();
}
async function loadFiles() { applySnapshot(await api('/api/files')); }

function ready() { return !!S.session && S.files.length > 0 && S.files.every((f) => f.status !== 'pending'); }

function renderChrome() {
  const info = $('#sessionInfo');
  info.innerHTML = S.session
    ? `<span title="${esc(S.session.folder)}">Папка результатов: <b>output/${esc(S.session.id)}</b></span>
       <button class="btn small ghost" data-act="open-folder">Открыть папку</button>`
    : '';
  const counts = S.stats ? {
    analysis: S.stats.defects + S.stats.review, duplicates: S.stats.exact_groups + S.stats.similar_groups,
    selection: S.stats.selected, rename: S.stats.renamed,
  } : {};
  $$('#steps button').forEach((btn) => {
    const step = btn.dataset.step;
    btn.classList.toggle('active', step === S.step);
    btn.classList.toggle('done', STEPS.indexOf(step) < STEPS.indexOf(S.step));
    btn.disabled = step !== 'upload' && !ready();
    let em = $('em', btn);
    if (counts[step]) {
      if (!em) { em = document.createElement('em'); btn.appendChild(em); }
      em.textContent = counts[step];
    } else if (em) em.remove();
  });
}
function go(step) {
  if (step !== 'upload' && !ready()) return;
  S.step = step;
  STEPS.forEach((s) => { $(`#step-${s}`).hidden = s !== step; });
  const section = $(`#step-${step}`);  // короткое появление шага; при обычных перерисовках не повторяется
  section.classList.remove('enter');
  void section.offsetWidth;
  section.classList.add('enter');
  renderChrome();
  render();
  window.scrollTo({ top: 0 });
}
function render() {
  const y = window.scrollY;
  ({ upload: renderUpload, analysis: renderAnalysis, duplicates: renderDuplicates,
     selection: renderSelection, rename: renderRename, registry: renderRegistry })[S.step]();
  window.scrollTo({ top: y });
}
const nextButton = (step, text) => `<div class="next"><button class="btn primary big" data-go="${step}">${text} →</button></div>`;

// ---------- шаг 1: загрузка ----------
function showProgress(title, done, total) {
  $('#progressCard').hidden = false;
  $('#progressTitle').textContent = title;
  $('#progressBar').style.width = total ? `${Math.round((done / total) * 100)}%` : '0%';
  $('#progressText').textContent = total ? `${num(done)} из ${num(total)}` : 'Подготовка…';
}
function renderUpload() {
  const done = $('#doneCard');
  if (ready()) {
    const st = S.stats;
    done.hidden = false;
    done.innerHTML = `
      <h3>Коллекция обработана</h3>
      <p class="big-number">Загружено: ${filesWord(st.total)}</p>
      <p>Успешно обработано: <b>${num(st.processed)}</b>. С ошибками обработки: <b>${num(st.errors)}</b>
        ${st.errors ? '— они собраны в отдельный список на шаге «Анализ».' : ''}</p>
      ${S.session.elapsed != null ? `<p>Время обработки: <b>${String(S.session.elapsed).replace('.', ',')} с</b></p>` : ''}
      <p class="muted">Источник: ${esc(S.session.source)}</p>
      ${nextButton('analysis', 'Перейти к результатам анализа')}`;
  } else {
    done.hidden = true;
  }
}
async function renderSessions() {
  let data;
  try { data = await api('/api/sessions'); } catch (e) { return; }
  const list = data.sessions.filter((s) => !S.session || s.id !== S.session.id);
  $('#sessionsList').innerHTML = list.length ? `
    <details class="panel"><summary>Продолжить прошлую работу (${list.length})</summary>
      <table class="plain">${list.map((s) => `<tr>
        <td><b>${esc(s.id.replace('_', ' '))}</b></td><td>${filesWord(s.files)}</td>
        <td class="muted">${esc(s.source)}</td>
        <td><button class="btn small" data-act="open-session" data-id="${esc(s.id)}">Открыть</button></td></tr>`).join('')}
      </table></details>` : '';
}
async function pollProgress() {
  for (;;) {
    const p = await api('/api/progress');
    if (p.stage === 'processing') showProgress('Идёт обработка снимков', p.done, p.total);
    if (p.stage === 'error') { $('#progressCard').hidden = true; throw new Error(p.message); }
    if (p.stage === 'done') break;
    if (p.stage === 'idle') return;
    await new Promise((r) => setTimeout(r, 350));
  }
  showProgress('Обработка завершена', 1, 1);
  await loadFiles();
  $('#progressCard').hidden = true;
  renderSessions();
}
function startScan() {
  guard(async () => {
    $('#doneCard').hidden = true;
    await api('/api/scan', { body: { path: $('#folderPath').value } });
    showProgress('Идёт обработка снимков', 0, 0);
    await pollProgress();
    toast('Обработка завершена.');
  });
}
function startDemo() {
  guard(async () => {
    $('#doneCard').hidden = true;
    showProgress('Идёт обработка снимков', 0, 0);
    try {
      await api('/api/demo', { method: 'POST' });
    } catch (e) { $('#progressCard').hidden = true; throw e; }
    await pollProgress();
    toast('Демо-набор обработан.');
  });
}
function pickFolder() {
  guard(async () => {
    toast('Откроется окно выбора папки. Если его не видно — оно может быть позади окна браузера.');
    const data = await api('/api/pick-folder', { method: 'POST' });
    if (data.path) $('#folderPath').value = data.path;
  });
}
function uploadFromBrowser(fileList) {
  const hidden = new Set(['thumbs.db', 'desktop.ini', 'ehthumbs.db']);
  const files = [...fileList].filter((f) => !f.name.startsWith('.') && !hidden.has(f.name.toLowerCase())
    && !(f.webkitRelativePath || '').split('/').some((part) => part.startsWith('.')));
  if (!files.length) { toast('В выбранной папке нет файлов. Выберите папку, в которой лежат фотографии.', 'error'); return; }
  guard(async () => {
    $('#doneCard').hidden = true;
    await api('/api/upload/start', { method: 'POST' });
    try {
      let sent = 0;
      for (let i = 0; i < files.length;) {
        const form = new FormData();
        let bytes = 0, count = 0;
        while (i < files.length && count < 8 && (count === 0 || bytes + files[i].size < 64 * 1048576)) {
          form.append('files', files[i], files[i].name);
          form.append('paths', files[i].webkitRelativePath || files[i].name);
          bytes += files[i].size; count += 1; i += 1;
        }
        showProgress('Копирование файлов в папку результатов', sent, files.length);
        await api('/api/upload/files', { body: form });
        sent += count;
      }
      await api('/api/upload/finish', { method: 'POST' });
    } catch (e) {
      await api('/api/upload/cancel', { method: 'POST' }).catch(() => {});
      $('#progressCard').hidden = true;
      throw e;
    }
    await pollProgress();
    toast('Обработка завершена.');
  });
}

// ---------- шаг 2: анализ ----------
const matchSearch = (f) => !S.search.trim() || f.rel_path.toLowerCase().includes(S.search.trim().toLowerCase());
const searchBox = () => `<label class="search">Поиск по имени файла
  <input type="search" data-search value="${esc(S.search)}" placeholder="например: IMG_1025" autocomplete="off" spellcheck="false"></label>`;

const NOTICE = `<div class="notice"><b>Важно.</b> Результаты проверки носят рекомендательный характер. Программа оценивает
  только технические признаки (яркость, резкость, детальность) и не определяет историческую, культурную или архивную
  ценность фотодокумента. Окончательное решение всегда принимает сотрудник.</div>`;

function metricsText(f) {
  if (f.status !== 'ok') return '';
  return `Яркость ${Math.round(f.brightness)} из 255 · резкость ${Math.round(f.sharpness)} ·
    разброс яркости ${Math.round(f.contrast)} · детали ${pct(f.edges)}<br>
    очень тёмных точек ${pct(f.dark_share)} · пересвеченных ${pct(f.bright_share)}${
    f.lost_share > 0.005 ? ` · оборвано снизу ${pct(f.lost_share)}` : ''}${
    f.glare_share > 0.005 ? ` · светлое пятно ${pct(f.glare_share)}` : ''}`;
}
function renderAnalysis() {
  const st = S.stats;
  const tile = (key, n, text, cls) => `<button class="tile ${cls} ${S.analysisFilter === key ? 'on' : ''}" data-afilter="${key}">
    <b>${num(n)}</b><span>${text}</span></button>`;
  const rows = S.files.filter((f) => {
    if (S.analysisFilter === 'all') return true;
    if (S.analysisFilter === 'error') return f.status !== 'ok';
    return f.status === 'ok' && String(f.category) === S.analysisFilter;
  }).filter(matchSearch);
  S.analysisIds = rows.map((f) => f.id);
  const th = S.settings.thresholds, meta = S.boot.thresholds;
  $('#step-analysis').innerHTML = `
    <h2>Шаг 2. Результаты анализа технического качества</h2>
    ${NOTICE}
    <div class="tiles">
      ${tile('all', st.total, 'Всего файлов', '')}
      ${tile('1', st.clean, 'Без технических замечаний', 'ok')}
      ${tile('2', st.review, 'Требует дополнительной проверки', 'warn')}
      ${tile('3', st.defects, 'С признаками технических недостатков', 'bad')}
      ${tile('error', st.errors, 'Ошибка обработки', 'err')}
    </div>
    <details class="panel" id="thresholds" ${S.thresholdsOpen ? 'open' : ''}>
      <summary>Настройка порогов проверки</summary>
      <p class="muted">У каждого показателя два порога. За порогом «предупреждение» снимок попадает в «Требует
        дополнительной проверки», за порогом «дефект» — в «Имеет признаки технических недостатков».
        Снимки при пересчёте заново не читаются, результат обновляется сразу.</p>
      <table class="plain thresholds">
        <tr><th>Показатель</th><th>Плохо, когда</th><th>Предупреждение</th><th>Дефект</th></tr>
        ${Object.keys(th).map((k) => `<tr>
          <td>${esc(meta[k].title)}<br><small class="muted">${esc(meta[k].unit)}</small></td>
          <td>${meta[k].direction === 'low' ? 'меньше порога' : 'больше порога'}</td>
          <td><input type="number" step="any" min="0" data-th="${k}" data-kind="warn" value="${th[k].warn}"></td>
          <td><input type="number" step="any" min="0" data-th="${k}" data-kind="bad" value="${th[k].bad}"></td></tr>`).join('')}
      </table>
      <div class="row">
        <button class="btn primary" data-act="save-thresholds">Пересчитать</button>
        <button class="btn" data-act="reset-thresholds">Вернуть исходные значения</button>
      </div>
    </details>
    <div class="toolbar listbar">${searchBox()}
      <span class="count">Показано: ${filesWord(rows.length)}. Нажмите на снимок, чтобы рассмотреть его крупно.</span></div>
    <div class="table-wrap"><table class="files">
      <thead><tr><th>Снимок</th><th>Исходное имя</th><th>Формат</th><th>Размер</th><th>Разрешение</th>
        <th>Результат проверки</th><th>Причина</th><th>Показатели</th></tr></thead>
      <tbody>${rows.map((f) => `<tr class="${f.status !== 'ok' ? 'row-err' : ''}">
        <td class="t-thumb"><button class="thumb-btn" data-view="${f.id}" data-list="analysis">${thumb(f)}</button></td>
        <td class="t-name"><b>${esc(f.name)}</b>${f.rel_path !== f.name ? `<br><small class="muted">${esc(f.rel_path)}</small>` : ''}
          <div>${dupBadges(f)}</div></td>
        <td>${f.status === 'ok' ? esc(f.format) : '—'}${f.frames > 1 ? `<br><small class="muted">кадров: ${f.frames}, взят первый</small>` : ''}</td>
        <td title="${f.size != null ? num(f.size) + ' байт' : ''}">${size(f.size)}</td>
        <td>${resolution(f)}</td>
        <td>${catBadge(f)}</td>
        <td>${reasons(f)}</td>
        <td class="t-metrics"><small>${metricsText(f)}</small></td></tr>`).join('')}
      </tbody></table></div>
    ${nextButton('duplicates', 'Дальше: дубликаты')}`;
}
function saveThresholds(reset) {
  guard(async () => {
    S.thresholdsOpen = true;
    const body = { similar_distance: S.settings.similar_distance, thresholds: {} };
    if (reset) body.reset = true;
    else $$('[data-th]').forEach((input) => {
      (body.thresholds[input.dataset.th] ||= {})[input.dataset.kind] = input.value;
    });
    applySnapshot(await api('/api/settings', { body }));
    toast(reset ? 'Пороги возвращены к исходным значениям.' : 'Результаты пересчитаны с новыми порогами.');
  });
}

// ---------- шаг 3: дубликаты ----------
function memberCard(g, f) {
  const best = !g.identical && g.best === f.id;
  return `<div class="member ${f.selection}">
    <button class="thumb-btn" data-view="${f.id}" data-list="group" data-group="${g.kind}:${g.number}">${thumb(f)}</button>
    ${best ? '<div class="best" title="Подсказка: экземпляр без замечаний, затем с большим разрешением, затем более резкий">★ Рекомендуем оставить</div>' : ''}
    <div class="m-name" title="${esc(f.rel_path)}">${esc(f.name)}</div>
    <div class="m-meta">${size(f.size)} · ${resolution(f)}${f.status === 'ok' ? ` · резкость ${Math.round(f.sharpness)}` : ''}</div>
    <div>${catBadge(f)} ${selBadge(f)}</div>
    ${f.status === 'ok' ? `<button class="btn small primary" data-act="choose" data-kind="${g.kind}" data-number="${g.number}" data-id="${f.id}">Оставить этот</button>
      ${actions(f)}` : ''}
  </div>`;
}
function renderDuplicates() {
  const st = S.stats;
  const shown = S.groups.filter((g) => S.groupFilter === 'all' || g.kind === S.groupFilter);
  const chip = (key, text) => `<button class="chip ${S.groupFilter === key ? 'on' : ''}" data-gfilter="${key}">${text}</button>`;
  $('#step-duplicates').innerHTML = `
    <h2>Шаг 3. Дубликаты и похожие снимки</h2>
    <p class="lead">Программа ничего не удаляет и не исключает сама. В каждой группе выберите экземпляр, который
      пойдёт в подборку: кнопка «Оставить этот» включает его и исключает остальные экземпляры группы.
      Любое решение можно отменить.</p>
    <div class="toolbar">
      ${chip('all', `Все группы · ${S.groups.length}`)}
      ${chip('exact', `Точные копии · ${st.exact_groups}`)}
      ${chip('similar', `Визуально похожие · ${st.similar_groups}`)}
      <span class="spacer"></span>
      <label class="inline">Строгость поиска похожих
        <input type="number" id="similarDistance" min="0" max="32" step="1" value="${S.settings.similar_distance}"
          title="Сколько из 64 признаков может различаться. 0 — только почти одинаковые, больше — мягче."></label>
      <button class="btn small" data-act="save-distance">Пересчитать</button>
      ${undoButton()}
    </div>
    <div class="toolbar mass nostick">
      <span>Групп, где решение ещё не принято: <b>${openGroups()}</b>.</span>
      <button class="btn small primary" data-act="accept-all" ${openGroups() ? '' : 'disabled'}>★ Принять рекомендации во всех таких группах</button>
      <span class="muted">В каждой группе останется рекомендованный экземпляр, остальные будут исключены. Группы, где у всех экземпляров есть признаки недостатков, остаются на ваше решение. Действие отменяется одной кнопкой.</span>
    </div>
    <p class="muted">Строгость: 0 — находить только почти одинаковые снимки; чем больше число (до 32), тем более
      далёкие снимки объединяются в группу.</p>
    ${shown.length ? '' : '<div class="empty">Групп дубликатов не найдено.</div>'}
    ${shown.map((g) => {
      const members = g.members.map((id) => S.byId.get(id)).filter(Boolean);
      return `<article class="group ${g.kind}">
        <header>
          <span class="badge ${g.kind === 'exact' ? 'dup' : 'sim'}">${g.kind === 'exact' ? 'Точные копии' : 'Визуально похожие'}</span>
          <b>Группа ${esc(g.label)}</b><span class="muted">${filesWord(members.length)}</span>
          <span class="spacer"></span>
          <button class="btn small" data-act="compare" data-kind="${g.kind}" data-number="${g.number}">Сравнить крупно</button>
        </header>
        <p class="muted">${g.kind === 'exact'
          ? 'Содержимое файлов совпадает байт в байт (одинаковая контрольная сумма SHA-256), различаются только имена. Оставить можно любой.'
          : (g.identical ? 'Снимки выглядят одинаково.' : 'Снимки выглядят одинаково или почти одинаково, но файлы разные. Сравните их и выберите лучший.')}</p>
        <div class="members">${members.map((f) => memberCard(g, f)).join('')}</div>
      </article>`;
    }).join('')}
    ${nextButton('selection', 'Дальше: отбор')}`;
}
function openGroups() {
  const taken = new Set();
  let count = 0;
  [...S.groups].sort((a, b) => (a.kind === 'similar' ? 0 : 1) - (b.kind === 'similar' ? 0 : 1)).forEach((g) => {
    const members = g.members.map((id) => S.byId.get(id)).filter((f) => f && f.status === 'ok');
    if (members.length < 2 || g.best == null) return;
    if (members.some((f) => f.selection !== 'none' || taken.has(f.id))) return;
    members.forEach((f) => taken.add(f.id));
    count += 1;
  });
  return count;
}
function undoButton() {
  return `<button class="btn small" data-act="undo" ${S.last ? '' : 'disabled'}
    title="${S.last ? 'Отменить: ' + esc(S.last.label) : 'Решений пока не было'}">↶ Отменить последнее действие</button>`;
}

// ---------- шаг 4: отбор ----------
function filtered() {
  const F = S.filters;
  return S.files.filter((f) => {
    if (!matchSearch(f)) return false;
    if (F.category === 'error') { if (f.status === 'ok') return false; }
    else if (F.category !== 'all' && (f.status !== 'ok' || String(f.category) !== F.category)) return false;
    const dup = !!(f.exact_group || f.similar_group);
    if (F.dup === 'any' && !dup) return false;
    if (F.dup === 'none' && dup) return false;
    if (F.dup === 'exact' && !f.exact_group) return false;
    if (F.dup === 'similar' && !f.similar_group) return false;
    if (F.status !== 'all' && (f.status !== 'ok' || f.selection !== F.status)) return false;
    return true;
  });
}
function renderSelection() {
  const st = S.stats, F = S.filters;
  const list = filtered();
  const usable = list.filter((f) => f.status === 'ok').length;
  S.selectionIds = list.map((f) => f.id);
  const opt = (value, text, current) => `<option value="${value}" ${current === value ? 'selected' : ''}>${text}</option>`;
  $('#step-selection').innerHTML = `
    <h2>Шаг 4. Отбор снимков в итоговую подборку</h2>
    <p class="lead">В подборку попадают только те снимки, которые вы включили сами. Решение по каждому снимку
      можно изменить или отменить.</p>
    <div class="summary">
      <span class="pill sel">В подборке: <b>${num(st.selected)}</b></span>
      <span class="pill exc">Исключено: <b>${num(st.excluded)}</b></span>
      <span class="pill none">Без решения: <b>${num(st.undecided)}</b></span>
      <span class="pill err">С ошибками: <b>${num(st.errors)}</b></span>
    </div>
    <div class="toolbar filters">
      <label>Результат проверки
        <select data-filter="category">
          ${opt('all', 'Все', F.category)}${opt('1', 'Без технических замечаний', F.category)}
          ${opt('2', 'Требует дополнительной проверки', F.category)}
          ${opt('3', 'С признаками технических недостатков', F.category)}
          ${opt('error', 'Файлы с ошибками обработки', F.category)}</select></label>
      <label>Дубликаты
        <select data-filter="dup">
          ${opt('all', 'Все', F.dup)}${opt('none', 'Без дубликатов', F.dup)}${opt('any', 'Есть дубликаты или похожие', F.dup)}
          ${opt('exact', 'Точные копии', F.dup)}${opt('similar', 'Визуально похожие', F.dup)}</select></label>
      <label>Решение
        <select data-filter="status">
          ${opt('all', 'Все', F.status)}${opt('none', 'Решение не принято', F.status)}
          ${opt('selected', 'В подборке', F.status)}${opt('excluded', 'Исключены', F.status)}</select></label>
      ${searchBox()}
      <button class="btn small" data-act="clear-filters">Сбросить фильтры</button>
    </div>
    <div class="preset">
      <button class="btn primary" data-act="preset-clean">★ Отобрать все без замечаний (кроме исключённых дубликатов)</button>
      <span class="muted">Включает в подборку снимки без технических замечаний, по которым решения ещё нет.
        Исключённые вами снимки и группы дубликатов без выбранного экземпляра не затрагиваются.</span>
    </div>
    <div class="toolbar mass">
      <span>Показано: <b>${filesWord(list.length)}</b>. Действие сразу для всех показанных:</span>
      <button class="btn small good" data-mass="select" ${usable ? '' : 'disabled'}>✓ Все в подборку</button>
      <button class="btn small danger" data-mass="exclude" ${usable ? '' : 'disabled'}>✕ Все исключить</button>
      <button class="btn small" data-mass="reset" ${usable ? '' : 'disabled'}>↺ Все вернуть</button>
      <span class="spacer"></span>
      ${undoButton()}
    </div>
    ${list.length ? '' : '<div class="empty">Под выбранные фильтры не подходит ни один файл.</div>'}
    <div class="grid">${list.map((f) => `<div class="photo ${f.status === 'ok' ? f.selection : 'error'}">
      <button class="thumb-btn" data-view="${f.id}" data-list="selection">${thumb(f)}</button>
      <div class="p-body">
        <div class="p-name" title="${esc(f.rel_path)}">${esc(f.name)}</div>
        <div class="p-meta">${f.status === 'ok' ? `${esc(f.format)} · ${resolution(f)} · ${size(f.size)}` : size(f.size)}</div>
        <div class="p-badges">${catBadge(f)}${dupBadges(f)}</div>
        ${reasons(f)}
        <div class="p-state">${selBadge(f)}</div>
        ${actions(f)}
      </div></div>`).join('')}</div>
    ${nextButton('rename', 'Дальше: переименование')}`;
}
function setSelection(ids, action, message, options = {}) {
  return guard(async () => {
    const data = await api('/api/selection', { body: { ids, action, keep_excluded: !!options.keepExcluded } });
    applySnapshot(data);
    if (message) toast(message(data.changed) + (data.skipped ? ` Исключённые ранее не тронуты: ${data.skipped}.` : ''));
    if (options.then) options.then();
  });
}
function quickDecide(action) {
  const f = S.byId.get(S.view.ids[S.view.index]);
  if (!f || f.status !== 'ok') { stepView(1); return; }
  setSelection([f.id], action, null, { then: () => { if (action !== 'reset') stepView(1); } });
}

// ---------- просмотр крупно ----------
function openView(id, listName, groupKey) {
  let ids = [id];
  if (listName === 'analysis') ids = S.analysisIds || ids;
  if (listName === 'selection') ids = S.selectionIds || ids;
  if (listName === 'group') {
    const g = S.groups.find((x) => `${x.kind}:${x.number}` === groupKey);
    if (g) ids = g.members;
  }
  S.view = { ids, index: Math.max(0, ids.indexOf(id)) };
  $('#lightbox').hidden = false;
  renderLightbox();
}
function renderLightbox() {
  const { ids, index } = S.view;
  const f = S.byId.get(ids[index]);
  if (!f) { $('#lightbox').hidden = true; return; }
  $('#lbPrev').disabled = index <= 0;
  $('#lbNext').disabled = index >= ids.length - 1;
  $('#lbImage').innerHTML = f.status === 'ok'
    ? `<img id="lbImg" src="/api/preview/${f.id}?s=${encodeURIComponent(S.session.id)}" alt="${esc(f.name)}"><canvas id="lbCanvas" hidden></canvas>`
    : '<div class="nothumb big">Изображение недоступно:<br>файл не удалось обработать</div>';
  const line = (k, v) => (v ? `<dt>${k}</dt><dd>${v}</dd>` : '');
  $('#lbInfo').innerHTML = `
    <p class="muted">${index + 1} из ${ids.length}</p>
    <h3>${esc(f.name)}</h3>
    ${f.rel_path !== f.name ? `<p class="muted">${esc(f.rel_path)}</p>` : ''}
    <div class="p-badges">${catBadge(f)}${dupBadges(f)}${selBadge(f)}</div>
    ${reasons(f, true)}
    ${actions(f)}
    ${f.status === 'ok' ? `<p class="keys">Клавиши: <kbd>1</kbd> в подборку и дальше · <kbd>2</kbd> исключить и дальше · <kbd>0</kbd> сбросить решение · <kbd>←</kbd> <kbd>→</kbd> листать</p>
    <button class="btn small ${S.view.defects ? 'primary' : ''}" id="lbDefects" data-act="toggle-defects">${S.view.defects ? 'Скрыть зоны дефектов' : 'Показать зоны дефектов'}</button>
    ${S.view.defects ? `<p class="legend"><i class="lg red"></i>пересвет (светлее 240) <i class="lg blue"></i>провал в тенях (темнее 16)${f.lost_share > 0.02 ? ' <i class="lg hatch"></i>оборванная часть кадра' : ''}</p>` : ''}` : ''}
    <dl>
      ${line('Формат', f.status === 'ok' ? esc(f.format) + (f.frames > 1 ? ` (кадров: ${f.frames}, показан первый)` : '') : '')}
      ${line('Размер файла', f.size != null ? `${size(f.size)} (${num(f.size)} байт)` : '')}
      ${line('Разрешение', f.status === 'ok' ? resolution(f) : '')}
      ${line('Дата съёмки', esc(dateText(f.shot_date)))}
      ${line('Автор', esc(f.author))}
      ${line('Камера', esc(f.camera))}
      ${line('Новое имя', esc(f.new_name))}
      ${f.status === 'ok' ? line('Показатели', `<small>${metricsText(f)}</small>`) : ''}
      ${line('Контрольная сумма SHA-256', f.sha256 ? `<code>${esc(f.sha256)}</code>` : '')}
    </dl>
    <p class="muted small">Оценка рекомендательная и не определяет архивную ценность снимка.</p>`;
  drawDefects();
}
// Подсветка зон дефектов поверх снимка: считается в браузере по точкам превью, на сервер ничего не уходит.
function drawDefects() {
  const img = $('#lbImg'), canvas = $('#lbCanvas');
  if (!img || !canvas) return;
  if (!S.view.defects) { canvas.hidden = true; return; }
  if (!img.complete || !img.naturalWidth) { img.addEventListener('load', drawDefects, { once: true }); return; }
  const f = S.byId.get(S.view.ids[S.view.index]);
  const w = Math.min(img.naturalWidth, 900), h = Math.max(1, Math.round(img.naturalHeight * w / img.naturalWidth));
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  ctx.drawImage(img, 0, 0, w, h);
  const frame = ctx.getImageData(0, 0, w, h), px = frame.data;
  for (let i = 0; i < px.length; i += 4) {
    const light = 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
    if (light > 240) { px[i] = 225; px[i + 1] = 29; px[i + 2] = 72; px[i + 3] = 175; }
    else if (light < 16) { px[i] = 37; px[i + 1] = 99; px[i + 2] = 235; px[i + 3] = 175; }
    else px[i + 3] = 0;
  }
  ctx.putImageData(frame, 0, 0);
  if (f && f.lost_share > 0.02) {
    const top = Math.round(h * (1 - f.lost_share));
    ctx.save();
    ctx.beginPath(); ctx.rect(0, top, w, h - top); ctx.clip();
    ctx.fillStyle = 'rgba(245, 158, 11, 0.18)'; ctx.fillRect(0, top, w, h - top);
    ctx.strokeStyle = 'rgba(217, 119, 6, 0.9)'; ctx.lineWidth = 2;
    for (let x = -h; x < w + h; x += 18) { ctx.beginPath(); ctx.moveTo(x, h); ctx.lineTo(x + (h - top), top); ctx.stroke(); }
    ctx.restore();
    ctx.strokeStyle = 'rgba(217, 119, 6, 1)'; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(0, top); ctx.lineTo(w, top); ctx.stroke();
  }
  const box = img.getBoundingClientRect(), host = $('#lbImage').getBoundingClientRect();
  Object.assign(canvas.style, { left: `${box.left - host.left}px`, top: `${box.top - host.top}px`,
    width: `${box.width}px`, height: `${box.height}px` });
  canvas.hidden = false;
}
window.addEventListener('resize', () => { if (!$('#lightbox').hidden) drawDefects(); });
function stepView(delta) {
  const next = S.view.index + delta;
  if (next < 0 || next >= S.view.ids.length) return;
  S.view.index = next;
  renderLightbox();
}
function openCompare(kind, number) {
  S.compare = { kind, number };
  $('#compare').hidden = false;
  renderCompare();
}
function renderCompare() {
  const g = S.compare && S.groups.find((x) => x.kind === S.compare.kind && x.number === S.compare.number);
  if (!g) { $('#compare').hidden = true; return; }
  const members = g.members.map((id) => S.byId.get(id)).filter(Boolean);
  $('#compareBody').innerHTML = `
    <h3>Сравнение: группа ${esc(g.label)} — ${g.kind === 'exact' ? 'точные копии' : 'визуально похожие снимки'}</h3>
    <div class="compare-row">${members.map((f) => `<figure class="${f.selection}">
      <div class="c-img">${f.status === 'ok'
        ? `<img src="/api/preview/${f.id}?s=${encodeURIComponent(S.session.id)}" alt="">` : '<div class="nothumb big">нет изображения</div>'}</div>
      <figcaption>
        ${!g.identical && g.best === f.id ? '<div class="best">★ Рекомендуем оставить</div>' : ''}
        <b>${esc(f.name)}</b>
        <div>${size(f.size)} · ${resolution(f)}${f.status === 'ok' ? ` · резкость ${Math.round(f.sharpness)}` : ''}</div>
        <div>${catBadge(f)} ${selBadge(f)}</div>
        ${reasons(f)}
        ${f.status === 'ok' ? `<button class="btn primary" data-act="choose" data-kind="${g.kind}" data-number="${g.number}" data-id="${f.id}">Оставить этот</button>` : ''}
      </figcaption></figure>`).join('')}</div>`;
}

// ---------- шаг 5: переименование ----------
function renderRename() {
  const R = S.rename, st = S.stats;
  const plan = R.plan;
  $('#step-rename').innerHTML = `
    <h2>Шаг 5. Переименование по шаблону</h2>
    <p class="lead">В подборке ${shotsWord(st.selected)}. Они будут <b>скопированы</b> под новыми именами в отдельную папку
      <code>renamed</code> внутри папки результатов. Исходные файлы остаются на месте под прежними именами.</p>
    ${renameWarnings()}
    <div class="card builder">
      <h3>Собрать имя по архивному шифру</h3>
      <div class="row">
        <label class="field">Фонд<input type="text" id="bFond" value="${esc(R.fond ?? '708')}" inputmode="numeric"></label>
        <label class="field">Опись<input type="text" id="bOpis" value="${esc(R.opis ?? '1')}" inputmode="numeric"></label>
        <label class="field">Дело<input type="text" id="bDelo" value="${esc(R.delo ?? '25')}" inputmode="numeric"></label>
        <label class="field">Цифр в номере
          <select id="bDigits">${[2, 3, 4, 5].map((n) => `<option value="${n}" ${String(R.digits ?? 3) === String(n) ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
        <button class="btn" data-act="build-template">Собрать шаблон</button>
      </div>
      <p class="hint">Получится имя вида F708_OP1_D25_001.jpg. Шаблон ниже можно поправить и вручную.</p>
    </div>
    <div class="card form">
      <label class="field wide">Шаблон имени
        <input type="text" id="tplInput" value="${esc(R.template)}" spellcheck="false" autocomplete="off"></label>
      <label class="field">Начальный номер
        <input type="number" id="startInput" min="0" step="1" value="${esc(R.start)}"></label>
      <label class="field">Порядок нумерации
        <select id="orderInput">
          <option value="name" ${R.order === 'name' ? 'selected' : ''}>По исходному имени</option>
          <option value="date" ${R.order === 'date' ? 'selected' : ''}>По дате съёмки</option></select></label>
      <p class="hint"><code>{n:03}</code> — место для порядкового номера из трёх цифр: 001, 002, 003…
        <code>{n:04}</code> — из четырёх цифр, <code>{n}</code> — без нулей впереди. Расширение (.jpg, .png, .tif)
        подставляется само по фактическому формату файла. Пример: шаблон <code>F708_OP1_D25_{n:03}</code> даст
        имена F708_OP1_D25_001.jpg, F708_OP1_D25_002.jpg…</p>
      <button class="btn primary" data-act="rename-preview">Показать новые имена</button>
    </div>
    ${R.result ? renameResult(R.result) : ''}
    ${plan ? `
      <h3>Предпросмотр: ${filesWord(plan.length)}</h3>
      <p class="muted">Пока ничего не скопировано. Проверьте таблицу и подтвердите операцию ниже.</p>
      <div class="table-wrap short"><table class="files rename">
        <thead><tr><th>№</th><th>Исходное имя</th><th></th><th>Новое имя</th></tr></thead>
        <tbody>${plan.map((p, i) => `<tr><td>${i + 1}</td>
          <td>${esc(p.old_name)}${p.rel_path !== p.old_name ? `<br><small class="muted">${esc(p.rel_path)}</small>` : ''}</td>
          <td>→</td><td><b>${esc(p.new_name)}</b>${p.previous_name ? `<br><small class="muted">ранее уже скопирован как ${esc(p.previous_name)}</small>` : ''}</td></tr>`).join('')}
        </tbody></table></div>
      <div class="card confirm">
        <label class="check"><input type="checkbox" id="confirmRename" ${R.confirmed ? 'checked' : ''}>
          Я проверил(а) таблицу и подтверждаю копирование под новыми именами</label>
        <p><b>Файлов: ${num(plan.length)}</b></p>
        <p class="muted">Папка назначения: <code>${esc(R.folder)}</code>. Существующие файлы не перезаписываются.</p>
        <button class="btn primary big" data-act="rename-execute" ${R.confirmed ? '' : 'disabled'}>Скопировать с новыми именами</button>
      </div>` : ''}
    ${nextButton('registry', 'Дальше: реестр и статистика')}`;
}
function renameWarnings() {
  const st = S.stats, groups = openGroups();
  if (!st.undecided && !groups) return '';
  return `<div class="notice warn"><b>Проверьте перед переименованием.</b>
    ${st.undecided ? `<span>Решение ещё не принято: ${shotsWord(st.undecided)}. Они не попадут в подборку и не будут переименованы.</span>` : ''}
    ${groups ? `<span>Групп дубликатов без выбранного экземпляра: ${num(groups)}.</span>` : ''}
    <span class="row"><button class="btn small" data-go="selection">Вернуться к отбору</button>
      ${groups ? '<button class="btn small" data-go="duplicates">Вернуться к дубликатам</button>' : ''}</span></div>`;
}
function renameResult(r) {
  return `<div class="card result ${r.errors.length ? 'warn' : 'ok'}">
    <h3>Скопировано: ${filesWord(r.copied)}</h3>
    <p>Каждая копия сверена с оригиналом по контрольной сумме SHA-256. Исходные файлы не изменялись.</p>
    <p class="muted">Папка: <code>${esc(r.folder)}</code></p>
    ${r.errors.length ? `<p><b>Не удалось скопировать: ${r.errors.length}</b></p><ul>${r.errors.map((e) =>
      `<li>${esc(e.old_name)} → ${esc(e.new_name)}: ${esc(e.error)}</li>`).join('')}</ul>` : ''}
    <button class="btn" data-act="open-folder" data-which="renamed">Открыть папку с копиями</button>
  </div>`;
}
function readRenameForm() {
  S.rename.template = $('#tplInput').value;
  S.rename.start = $('#startInput').value;
  S.rename.order = $('#orderInput').value;
  return { template: S.rename.template, start: S.rename.start, order: S.rename.order };
}

// ---------- шаг 6: реестр и статистика ----------
function renderRegistry() {
  const st = S.stats, reg = S.registry;
  const cls = { clean: 'ok', review: 'warn', defects: 'bad', errors: 'err', selected: 'sel', excluded: 'exc' };
  $('#step-registry').innerHTML = `
    <h2>Шаг 6. Реестр и итоговая статистика</h2>
    <div class="tiles stats">${S.boot.stat_lines.map(([key, title]) =>
      `<div class="tile static ${cls[key] || ''}"><b>${num(st[key])}</b><span>${esc(title)}</span></div>`).join('')}</div>
    <div class="card">
      <h3>Сведения о партии</h3>
      <p>В самих файлах автор указан у <b>${num(S.files.filter((f) => f.author).length)}</b> из ${num(st.total)},
        дата съёмки — у <b>${num(S.files.filter((f) => f.shot_date).length)}</b>. Заполните поля — эти значения попадут
        в реестр только в те строки, где в файле данных нет. Данные из файлов не заменяются.</p>
      <div class="row batch">
        <label class="field">Авторы съёмки<input type="text" id="batchAuthors" value="${esc(S.batch.authors || '')}" placeholder="например: Фотослужба, Иванов И. И."></label>
        <label class="field">Дата съёмки<input type="text" id="batchDate" value="${esc(S.batch.shot_date || '')}" placeholder="например: 17.05.1989"></label>
        <label class="field wide">Событие<input type="text" id="batchEvent" value="${esc(S.batch.event || '')}" placeholder="например: Митинг движения «Невада — Семипалатинск»"></label>
        <button class="btn" data-act="save-batch">Сохранить сведения</button>
      </div>
    </div>
    <div class="card">
      <h3>Реестр фотодокументов</h3>
      <p>В реестр попадают все файлы — отобранные, исключённые, без решения и с ошибками обработки, — чтобы было видно
        соответствие исходных и обработанных файлов. Колонки: № п/п, исходное имя, новое имя, авторы, дата съёмки,
        формат, размер, разрешение, результат проверки, выявленные недостатки, наличие дубликатов (с номером группы),
        результат отбора, контрольная сумма SHA-256.</p>
      <div class="row">
        <button class="btn primary big" data-act="make-registry">Сформировать реестр (XLSX и CSV)</button>
        <button class="btn" data-act="open-folder">Открыть папку результатов</button>
      </div>
      ${reg ? `<div class="result ok">
        <p><b>Реестр сформирован:</b> ${num(reg.rows)} ${plural(reg.rows, ['строка', 'строки', 'строк'])}.</p>
        <p><a class="btn" href="/api/download/${esc(reg.xlsx)}" download>Скачать ${esc(reg.xlsx)}</a>
           <a class="btn" href="/api/download/${esc(reg.csv)}" download>Скачать ${esc(reg.csv)}</a></p>
        <p class="muted">Файлы уже лежат в папке результатов: <code>${esc(reg.folder)}</code>. Каждый новый реестр
          сохраняется отдельным файлом, прежние не перезаписываются.</p></div>` : ''}
    </div>`;
}

// ---------- события ----------
document.addEventListener('click', (event) => {
  const langButton = event.target.closest('[data-lang]');
  if (langButton) {
    if (langButton.dataset.lang !== window.FA_LANG) window.FA_SET_LANG(langButton.dataset.lang);
    return;
  }
  const el = event.target.closest('button, a, [data-close]');
  if (!el) {
    if (event.target.classList.contains('overlay')) event.target.hidden = true;
    return;
  }
  const d = el.dataset;
  if (d.close !== undefined) { el.closest('.overlay').hidden = true; return; }
  if (d.step) return go(d.step);
  if (d.go) return go(d.go);
  if (d.view) return openView(Number(d.view), d.list, d.group);
  if (d.afilter) { S.analysisFilter = d.afilter; return render(); }
  if (d.gfilter) { S.groupFilter = d.gfilter; return render(); }
  if (d.mass) {
    const ids = filtered().filter((f) => f.status === 'ok').map((f) => f.id);
    const text = { select: 'В подборку включено', exclude: 'Исключено', reset: 'Возвращено без решения' }[d.mass];
    // «Все в подборку» не возвращает исключённые ранее снимки, пока фильтр «Решение» не показывает именно их
    const keepExcluded = d.mass === 'select' && S.filters.status !== 'excluded';
    return setSelection(ids, d.mass, (n) => `${text}: ${shotsWord(n)}. Действие можно отменить.`, { keepExcluded });
  }
  switch (d.act) {
    case 'select': case 'exclude': case 'reset':
      return setSelection([Number(d.id)], d.act);
    case 'undo':
      return guard(async () => {
        const data = await api('/api/undo', { method: 'POST' });
        applySnapshot(data);
        toast(`Отменено: ${data.undone.label}`);
      });
    case 'choose':
      return guard(async () => {
        applySnapshot(await api('/api/groups/choose', {
          body: { kind: d.kind, number: Number(d.number), file_id: Number(d.id) } }));
        toast('Экземпляр выбран, остальные экземпляры группы исключены. Действие можно отменить.');
      });
    case 'accept-all':
      if (!window.confirm(L(`В группах без решения (${openGroups()}) будет оставлен рекомендованный экземпляр, остальные экземпляры будут исключены из подборки. Файлы не удаляются, действие можно отменить. Продолжить?`))) return;
      return guard(async () => {
        const data = await api('/api/groups/accept', { method: 'POST' });
        applySnapshot(data);
        toast(`Рекомендации приняты в группах: ${data.groups_done}. Действие можно отменить.`
          + (data.manual_groups ? ` Групп, где у всех экземпляров есть недостатки: ${data.manual_groups} — выберите в них вручную.` : ''));
      });
    case 'compare': return openCompare(d.kind, Number(d.number));
    case 'save-thresholds': return saveThresholds(false);
    case 'reset-thresholds': return saveThresholds(true);
    case 'save-distance':
      return guard(async () => {
        applySnapshot(await api('/api/settings', {
          body: { thresholds: S.settings.thresholds, similar_distance: $('#similarDistance').value } }));
        toast('Группы похожих снимков пересчитаны.');
      });
    case 'clear-filters': S.filters = { category: 'all', dup: 'all', status: 'all' }; S.search = ''; return render();
    case 'preset-clean':
      return guard(async () => {
        const data = await api('/api/selection/preset', { method: 'POST' });
        applySnapshot(data);
        toast(`В подборку включено: ${shotsWord(data.changed)}. Действие можно отменить.`
          + (data.kept_excluded ? ` Исключённые ранее не тронуты: ${data.kept_excluded}.` : '')
          + (data.left_in_groups ? ` В группах дубликатов без решения осталось: ${data.left_in_groups}.` : ''));
      });
    case 'toggle-defects': S.view.defects = !S.view.defects; return renderLightbox();
    case 'open-folder':
      return guard(async () => {
        const data = await api('/api/open-folder', { body: { which: d.which || 'session' } });
        toast(`Открыта папка: ${data.folder}`);
      });
    case 'open-session':
      return guard(async () => {
        await api('/api/sessions/open', { body: { id: d.id } });
        S.registry = null; S.rename.plan = null; S.rename.result = null;
        await pollProgress();
        toast('Работа открыта.');
      });
    case 'build-template': {
      const clean = (id) => $(id).value.replace(/[^0-9A-Za-zА-Яа-яЁё]/g, '');
      Object.assign(S.rename, { fond: clean('#bFond'), opis: clean('#bOpis'), delo: clean('#bDelo'), digits: $('#bDigits').value });
      readRenameForm();
      if (!S.rename.fond || !S.rename.opis || !S.rename.delo) { toast('Заполните фонд, опись и дело — цифрами или буквами.', 'error'); return; }
      S.rename.template = `F${S.rename.fond}_OP${S.rename.opis}_D${S.rename.delo}_{n:0${S.rename.digits}}`;
      S.rename.plan = null; S.rename.confirmed = false;
      render();
      return toast(`Шаблон собран: ${S.rename.template}`);
    }
    case 'save-batch':
      return guard(async () => {
        applySnapshot(await api('/api/batch', { body: {
          authors: $('#batchAuthors').value, shot_date: $('#batchDate').value, event: $('#batchEvent').value } }));
        S.registry = null;
        render();
        toast('Сведения о партии сохранены. Они попадут в следующий реестр.');
      });
    case 'rename-preview':
      return guard(async () => {
        const body = readRenameForm();
        S.rename.plan = null; S.rename.confirmed = false; S.rename.result = null;
        try {
          const data = await api('/api/rename/preview', { body });
          S.rename.plan = data.plan; S.rename.folder = data.folder;
        } finally { render(); }
      });
    case 'rename-execute':
      return guard(async () => {
        const data = await api('/api/rename/execute', { body: { ...readRenameForm(), confirm: true } });
        S.rename.plan = null; S.rename.confirmed = false; S.rename.result = data.result;
        applySnapshot(data);
        toast(`Скопировано: ${filesWord(data.result.copied)}.`);
      });
    case 'make-registry':
      return guard(async () => {
        S.registry = await api('/api/registry', { method: 'POST' });
        render();
        toast('Реестр сформирован.');
      });
    default:
  }
});
document.addEventListener('change', (event) => {
  const el = event.target;
  if (el.dataset.filter) { S.filters[el.dataset.filter] = el.value; render(); }
  if (el.id === 'confirmRename') { S.rename.confirmed = el.checked; render(); }
  if (el.id === 'browserFolder') { uploadFromBrowser(el.files); el.value = ''; }
});
document.addEventListener('input', (event) => {
  if (event.target.dataset && event.target.dataset.search !== undefined) {
    S.search = event.target.value;
    const pos = event.target.selectionStart;
    render();
    const again = $(`#step-${S.step} [data-search]`);
    if (again) { again.focus(); try { again.setSelectionRange(pos, pos); } catch (e) { /* не все браузеры */ } }
    return;
  }
  if (['tplInput', 'startInput', 'orderInput'].includes(event.target.id) && S.rename.plan) {
    readRenameForm();
    S.rename.plan = null; S.rename.confirmed = false;
    const at = event.target.id, pos = event.target.selectionStart;
    render();
    const again = document.getElementById(at);
    again.focus();
    if (pos != null && again.setSelectionRange && again.type === 'text') again.setSelectionRange(pos, pos);
  }
});
document.addEventListener('toggle', (event) => {
  if (event.target.id === 'thresholds') S.thresholdsOpen = event.target.open;
}, true);
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') { $('#lightbox').hidden = true; $('#compare').hidden = true; }
  if (!$('#lightbox').hidden) {
    if (event.key === 'ArrowLeft') stepView(-1);
    if (event.key === 'ArrowRight') stepView(1);
    if (!event.ctrlKey && !event.metaKey && !event.altKey && !/^(INPUT|SELECT|TEXTAREA)$/.test(event.target.tagName)) {
      if (event.key === '1') quickDecide('select');
      if (event.key === '2') quickDecide('exclude');
      if (event.key === '0') quickDecide('reset');
    }
  }
  if (event.key === 'Enter' && event.target.id === 'folderPath') startScan();
});
$('#startScan').addEventListener('click', startScan);
$('#pickFolder').addEventListener('click', pickFolder);
$('#demoStart').addEventListener('click', startDemo);
$('#lbPrev').addEventListener('click', () => stepView(-1));
$('#lbNext').addEventListener('click', () => stepView(1));

// ---------- запуск ----------
(async function boot() {
  $$('[data-lang]').forEach((b) => b.classList.toggle('on', b.dataset.lang === window.FA_LANG));
  try {
    S.boot = await api('/api/state');
    S.session = S.boot.session;
    S.rename.template = S.boot.example;
    renderChrome();
    if (S.session) {
      if (S.boot.progress.stage === 'processing') await pollProgress();
      else if (S.boot.progress.stage !== 'upload') await loadFiles();
    }
    renderSessions();
  } catch (e) {
    toast(e.message, 'error');
  }
})();
