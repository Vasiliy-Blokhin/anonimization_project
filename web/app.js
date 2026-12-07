/* Сервис обезличивания — клиентская логика (офлайн, без сборки). */
"use strict";

const state = {
  projects: [],
  activeSlug: localStorage.getItem("activeProject") || "",
  planId: null,
  dbPlanReady: false,
  dbOk: false,          // подключение к обезличиваемой БД подтверждено
  aiConfigured: false,  // URL задан, пароль сохранён или введён
  keywordsPresent: false,
  semanticPresent: false,
  instructionLoaded: false,
  manualRules: [],       // список правок вкладки «Ручные правки»
  manualPreviewId: null, // предпросмотр, к которому относится «Применить»
  manualTotal: 0,
};

const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const data = await res.json();
      msg = data.detail || msg;
    } catch (e) { /* тело не JSON */ }
    throw new Error(msg);
  }
  return res.json();
}

function toast(msg, isError = false) {
  const el = $("toast");
  el.textContent = msg;
  el.className = "toast show" + (isError ? " error" : "");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove("show"), 4500);
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function fmtDate(iso) {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    return d.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric",
      hour: "2-digit", minute: "2-digit", second: "2-digit" });
  } catch (e) { return iso; }
}

// ---------------------------------------------------------------------------
// Проекты
// ---------------------------------------------------------------------------

async function loadProjects() {
  const data = await api("/api/projects");
  state.projects = data.projects;
  const sel = $("projectSelect");
  sel.innerHTML = "";
  for (const p of state.projects) {
    const opt = document.createElement("option");
    opt.value = p.slug;
    opt.textContent = p.name;
    sel.appendChild(opt);
  }
  if (!state.projects.find((p) => p.slug === state.activeSlug)) {
    state.activeSlug = state.projects.length ? state.projects[0].slug : "";
  }
  sel.value = state.activeSlug;
  localStorage.setItem("activeProject", state.activeSlug);
  renderProjectList();
  if (state.activeSlug) await loadConfig();
  refreshAvailability();
}

function excludeChips(p, i) {
  const dirs = p.exclude_dirs || [];
  if (!dirs.length) return '<span class="hint">нет — сканируются все каталоги проекта</span>';
  return dirs.map((d, idx) =>
    `<span class="exc-chip">${esc(d)}<button class="exc-x" title="вернуть в поиск" onclick="removeExcludeDir('${p.slug}', ${i}, ${idx})">✕</button></span>`).join("");
}

function renderProjectList() {
  const box = $("projectList");
  if (!state.projects.length) {
    box.innerHTML = '<p class="hint">Проектов пока нет — создайте первый.</p>';
    return;
  }
  box.innerHTML = state.projects.map((p, i) => `
    <div class="project-item">
      <div>
        <div class="name">${esc(p.name)}</div>
        <div class="path">${esc(p.root_dir)}</div>
        <div class="meta">замен в журнале: ${p.changes_total},
          активно (код): ${p.active_changes_code}, активно (БД): ${p.active_changes_db}</div>
      </div>
      <div class="row" style="margin:0">
        <button class="link-btn" onclick="selectProject('${p.slug}')">открыть</button>
        <button class="link-btn danger" onclick="deleteProject('${p.slug}')">удалить</button>
      </div>
      <div class="exclude-box">
        <div class="exclude-title">
          <label class="check" style="margin:0">
            <input type="checkbox" ${p.use_gitignore === false ? "" : "checked"}
              onchange="toggleGitignore('${p.slug}', ${i}, this.checked)">
            <span>Учитывать .gitignore<small>выкл — сканируются все каталоги, кроме исключённых ниже и служебных</small></span>
          </label>
        </div>
        <div class="exclude-title">Исключённые из поиска каталоги
          <small class="hint">имя — на любом уровне; путь с «/» — от корня проекта; всё внутри исключается</small>
        </div>
        <div class="exclude-list">${excludeChips(p, i)}</div>
        <div class="row exclude-add">
          <input id="excInput${i}" class="mono" placeholder="например: src/generated или vendor">
          <button class="btn" onclick="addExcludeDir('${p.slug}', ${i})">Исключить</button>
        </div>
      </div>
    </div>`).join("");
}

async function _saveExcludeDirs(slug, dirs, useGitignore) {
  const p = state.projects.find((x) => x.slug === slug);
  // галочка не должна слетать при обновлении списка чипов
  const gi = useGitignore === undefined
    ? (p.use_gitignore !== false) : useGitignore;
  const res = await api(`/api/projects/${slug}/exclude-dirs`, {
    method: "PUT", body: JSON.stringify({ dirs, use_gitignore: gi }),
  });
  if (p) {
    p.exclude_dirs = res.dirs;
    p.use_gitignore = res.use_gitignore;
  }
  renderProjectList();
}

window.toggleGitignore = async (slug, i, checked) => {
  const p = state.projects.find((x) => x.slug === slug);
  try {
    await _saveExcludeDirs(slug, p.exclude_dirs || [], checked);
    toast(checked ? ".gitignore учитывается при поиске"
      : ".gitignore игнорируется — сканируются все каталоги");
  } catch (e) {
    toast(e.message, true);
    renderProjectList();   // вернуть галочку, если не сохранилось
  }
};

window.addExcludeDir = async (slug, i) => {
  const inp = $("excInput" + i);
  const val = (inp.value || "").trim().replace(/\\/g, "/").replace(/^\/+|\/+$/g, "");
  if (!val) return toast("Укажите каталог", true);
  const p = state.projects.find((x) => x.slug === slug);
  const dirs = [...(p.exclude_dirs || [])];
  if (dirs.some((d) => d.toLowerCase() === val.toLowerCase())) {
    return toast("Каталог уже исключён", true);
  }
  dirs.push(val);
  try {
    await _saveExcludeDirs(slug, dirs);
    toast(`Каталог «${val}» исключён из поиска`);
  } catch (e) { toast(e.message, true); }
};

window.removeExcludeDir = async (slug, i, idx) => {
  const p = state.projects.find((x) => x.slug === slug);
  const dirs = [...(p.exclude_dirs || [])];
  const removed = dirs.splice(idx, 1)[0] || "";
  try {
    await _saveExcludeDirs(slug, dirs);
    toast(`Каталог «${removed}» снова в поиске`);
  } catch (e) { toast(e.message, true); }
};

// результаты сканирования относятся к проекту — при переключении
// сбрасываем план, статистику и планы БД (иначе показывается старое)
function resetScanResults() {
  state.planId = null;
  state.dbPlanReady = false;
  $("btnCodeApply").disabled = true;
  $("btnDbApply").disabled = true;
  $("planBadge").textContent = "";
  $("codeStats").innerHTML = "";
  $("planList").innerHTML = '<p class="hint">Выполните сканирование, чтобы увидеть план замен.</p>';
  $("dbPlan").innerHTML = '<p class="hint">Выполните сканирование, чтобы увидеть план.</p>';
  $("diffSummary").textContent = "";
  $("diffResult").innerHTML = '<p class="hint">Укажите подключения к обеим базам и нажмите «Сравнить».</p>';
}

window.selectProject = (slug) => {
  state.activeSlug = slug;
  localStorage.setItem("activeProject", slug);
  $("projectSelect").value = slug;
  resetScanResults();
  loadConfig().then(refreshAvailability);
  loadJournal();
  resetManualTab();
};

window.deleteProject = async (slug) => {
  if (!confirm(`Удалить проект ${slug}? БД журнала будет стёрта.`)) return;
  try {
    await api(`/api/projects/${slug}`, { method: "DELETE" });
    toast("Проект удалён");
    await loadProjects();
  } catch (e) { toast(e.message, true); }
};

async function loadConfig() {
  if (!state.activeSlug) return;
  try {
    const cfg = await api(`/api/projects/${state.activeSlug}/config`);
    $("codeKeywords").value = cfg.keywords || "";
    $("semanticInput").value = cfg.semantic_prompt || "";
    $("dbHost").value = cfg.db_host || "localhost";
    $("dbPort").value = cfg.db_port || 5432;
    $("dbName").value = cfg.db_name || "postgres";
    $("dbUser").value = cfg.db_user || "postgres";
    const mode = cfg.search_mode || "keywords";
    document.querySelectorAll('input[name="searchMode"]').forEach((r) => {
      r.checked = r.value === mode;
    });
    $("optCheckComments").checked = cfg.check_comments !== false;
    $("optCheckDocstrings").checked = cfg.check_docstrings !== false;
    $("optRemoveComments").checked = cfg.remove_comments === true;
    $("optRemoveDocstrings").checked = cfg.remove_docstrings === true;
    $("optSimpleSearch").checked = cfg.simple_search === true;
    if (cfg.ai_term_count) $("aiTermCount").value = cfg.ai_term_count;
    state.dbOk = cfg.db_ok === true;
  } catch (e) { /* проект мог быть удалён */ }
}

// ---------------------------------------------------------------------------
// Параметры поиска
// ---------------------------------------------------------------------------

function searchSettingsBody() {
  const mode = document.querySelector('input[name="searchMode"]:checked');
  return {
    keywords: $("codeKeywords").value,
    search_mode: mode ? mode.value : "keywords",
    semantic: $("semanticInput").value,
    check_comments: $("optCheckComments").checked,
    check_docstrings: $("optCheckDocstrings").checked,
    remove_comments: $("optRemoveComments").checked,
    remove_docstrings: $("optRemoveDocstrings").checked,
    simple_search: $("optSimpleSearch").checked,
    ai_term_count: Math.max(1, Math.min(parseInt($("aiTermCount").value, 10) || 10, 100)),
  };
}

$("btnSaveSearch").onclick = async () => {
  if (!state.activeSlug) return toast("Сначала создайте проект", true);
  try {
    await api(`/api/projects/${state.activeSlug}/search-settings`, {
      method: "PUT", body: JSON.stringify(searchSettingsBody()),
    });
    $("searchSaved").textContent = "сохранено";
    setTimeout(() => $("searchSaved").textContent = "", 2000);
    refreshAvailability();
  } catch (e) { toast(e.message, true); }
};

// доступность режимов и вкладки БД
function refreshAvailability() {
  state.keywordsPresent = $("codeKeywords").value.trim().length > 0;
  state.semanticPresent = $("semanticInput").value.trim().length > 0;
  const aiPw = $("aiPassword").value || $("aiPassword").placeholder;
  state.aiConfigured = $("aiUrl").value.trim() !== "" && aiPw !== "не задан";

  const semOk = state.aiConfigured && state.semanticPresent;
  const fullOk = state.aiConfigured && state.semanticPresent && state.keywordsPresent;
  $("modeSemantic").disabled = !semOk;
  $("modeFull").disabled = !fullOk;
  $("modeSemantic").closest("label").classList.toggle("disabled", !semOk);
  $("modeFull").closest("label").classList.toggle("disabled", !fullOk);
  const notes = [];
  if (!state.aiConfigured) notes.push("режимы «по смыслу» и «полноценный» требуют настроенного ИИ (URL + пароль)");
  else if (!state.semanticPresent) notes.push("режимы «по смыслу» и «полноценный» требуют смыслового описания");
  if (!state.keywordsPresent) notes.push("полноценный режим требует ключевых слов");
  $("modeAvailability").textContent = notes.join("; ")
    ? "⚠ " + notes.join("; ") : "✔ все режимы доступны";

  // блокировка вкладки БД
  const dbTab = $("tabBtnDb");
  dbTab.classList.toggle("locked", !state.dbOk);
  dbTab.textContent = state.dbOk ? "База данных" : "🔒 База данных";
  $("dbLockedNote").style.display = state.dbOk ? "none" : "";
  $("dbContent").classList.toggle("disabled-block", !state.dbOk);
  $("dbPlanCard").classList.toggle("disabled-block", !state.dbOk);
}

$("codeKeywords").addEventListener("input", refreshAvailability);
$("semanticInput").addEventListener("input", refreshAvailability);

// ---------------------------------------------------------------------------
// Смысловое расширение через ИИ
// ---------------------------------------------------------------------------

$("btnExpand").onclick = async () => {
  if (!state.activeSlug) return toast("Сначала создайте проект", true);
  const semantic = $("semanticInput").value.trim();
  if (!semantic) return toast("Опишите предметную область", true);
  const btn = $("btnExpand");
  btn.disabled = true;
  $("expandResult").textContent = "ИИ думает… обычно до нескольких минут (модель обслуживает один запрос за раз)";
  try {
    const res = await api(`/api/projects/${encodeURIComponent(state.activeSlug)}/ai/expand`, {
      method: "POST",
      body: JSON.stringify({
        semantic,
        existing: $("codeKeywords").value,
        count: Math.max(1, Math.min(parseInt($("aiTermCount").value, 10) || 10, 100)),
      }),
    });
    const current = $("codeKeywords").value.split(/[,\n]/).map((s) => s.trim().toLowerCase()).filter(Boolean);
    const fresh = res.terms.filter((t) => !current.includes(t.toLowerCase()));
    if (fresh.length) {
      $("codeKeywords").value = $("codeKeywords").value.replace(/\s+$/, "")
        + ($("codeKeywords").value.trim() ? ", " : "") + fresh.join(", ");
    }
    $("expandResult").textContent = `добавлено терминов: ${fresh.length}`;
    refreshAvailability();
    toast(fresh.length ? `ИИ добавил: ${fresh.slice(0, 8).join(", ")}${fresh.length > 8 ? "…" : ""}` : "Новых терминов не предложено");
  } catch (e) {
    $("expandResult").textContent = "ошибка: " + e.message;
    toast(e.message, true);
  } finally {
    btn.disabled = false;
  }
};

// ---------------------------------------------------------------------------
// Кодовая база
// ---------------------------------------------------------------------------

$("btnCodeScan").onclick = async () => {
  if (!state.activeSlug) return toast("Сначала создайте проект", true);
  const slug = state.activeSlug;
  const btn = $("btnCodeScan");
  btn.disabled = true;
  // прогресс-бар: опрос хода сканирования, пока работает запрос скана
  const box = $("scanProgress");
  const fill = $("scanProgressBar");
  const label = $("scanProgressText");
  box.style.display = "";
  fill.style.width = "0%";
  const poll = setInterval(async () => {
    try {
      const p = await api(`/api/projects/${slug}/code/scan-progress`);
      if (p.stage === "ai") {
        fill.style.width = "100%";
        fill.classList.add("indeterminate");
        label.textContent = "ИИ подбирает термины по смысловому описанию…";
      } else if (p.stage === "scan") {
        fill.classList.remove("indeterminate");
        fill.style.width = p.total ? Math.round((p.done / p.total) * 100) + "%" : "0%";
        label.textContent =
          `Файлов: ${p.done} из ${p.total} · с заменами: ${p.files_matched} · замен: ${p.replacements}`
          + (p.current ? ` · ${p.current}` : "");
      }
    } catch (e) { /* прогресс недоступен — скан всё равно идёт */ }
  }, 500);
  try {
    await api(`/api/projects/${slug}/search-settings`, {
      method: "PUT", body: JSON.stringify(searchSettingsBody()),
    });
    const data = await api(`/api/projects/${slug}/code/scan`, {
      method: "POST", body: JSON.stringify({ ...searchSettingsBody(), label: "" }),
    });
    state.planId = data.plan_id;
    $("btnCodeApply").disabled = !(data.total_replacements > 0);
    $("codeStats").innerHTML =
      `Просканировано файлов: <b>${data.files_scanned}</b><br>` +
      `Файлов с заменами: <b>${data.files_matched}</b><br>` +
      `Всего замен: <b>${data.total_replacements}</b>`;
    $("planBadge").textContent = data.total_replacements;
    renderPlan(data.files);
    if (!data.total_replacements) toast("Ключевые слова не найдены в кодовой базе");
  } catch (e) { toast(e.message, true); } finally {
    clearInterval(poll);
    fill.classList.remove("indeterminate");
    box.style.display = "none";
    btn.disabled = false;
  }
};

const KIND_LABELS_CODE = {
  identifier: "идентификатор", string: "строка", comment: "комментарий",
  comment_remove: "комментарий", docstring: "докстринг",
  docstring_remove: "докстринг", endpoint: "эндпоинт",
  manual: "ручная правка", manual_delete: "удалённая строка",
};

function renderPlan(files) {
  const box = $("planList");
  if (!files.length) {
    box.innerHTML = '<p class="hint">Замены не требуются.</p>';
    return;
  }
  box.innerHTML = files.map((f) => `
    <details class="plan-file">
      <summary>${esc(f.path)} <span class="count">${f.replacements.length} замен · ${esc(f.language)}</span></summary>
      ${f.replacements.map((r) => `
        <div class="rep">
          <span class="kind-badge">${esc(KIND_LABELS_CODE[r.kind] || r.kind)}</span>
          <span class="ln">стр.${r.line}</span>
          <span class="old">${esc(r.old)}</span>
          <span class="arr">→</span>
          <span class="new">${r.new ? esc(r.new) : "(удалён)"}</span>
        </div>`).join("")}
    </details>`).join("");
}

$("btnCodeApply").onclick = async () => {
  if (!state.planId) return;
  if (!confirm("Применить замены к файлам? Оригиналы будут сохранены в журнале.")) return;
  try {
    const res = await api(`/api/projects/${state.activeSlug}/code/apply`, {
      method: "POST",
      body: JSON.stringify({ keywords: state.planId, label: $("codeIterLabel").value }),
    });
    state.planId = null;
    $("btnCodeApply").disabled = true;
    toast(`Итерация #${res.session_id}: замен ${res.applied_replacements} в ${res.applied_files} файлах`
      + (res.errors.length ? `. Ошибок: ${res.errors.length}` : ""));
    if (res.errors.length) console.warn(res.errors);
  } catch (e) { toast(e.message, true); }
};

$("btnCodeRestore").onclick = async () => {
  if (!state.activeSlug) return toast("Сначала создайте проект", true);
  if (!confirm("Восстановить оригинальное содержимое файлов из резервных копий журнала?")) return;
  try {
    const res = await api(`/api/projects/${state.activeSlug}/code/restore`, { method: "POST", body: "{}" });
    toast(`Восстановлено файлов: ${res.restored_files}`
      + (res.errors.length ? `. Ошибок: ${res.errors.length}` : ""));
  } catch (e) { toast(e.message, true); }
};

// ---------------------------------------------------------------------------
// Ручные правки
// ---------------------------------------------------------------------------

const MANUAL_FLAGS = { regex: "regex", case_sensitive: "Aa", whole_words: "слова" };

function clip(text, max) {
  text = String(text ?? "");
  return text.length > max ? text.slice(0, max - 1) + "…" : text;
}

// форма слова по числу: plural(3, ["замена", "замены", "замен"]) -> "замены"
function plural(n, forms) {
  const n10 = n % 10;
  const n100 = n % 100;
  const index = (n10 === 1 && n100 !== 11) ? 0
    : (n10 >= 2 && n10 <= 4 && (n100 < 12 || n100 > 14)) ? 1 : 2;
  return forms[index];
}

function manualRulesKey() {
  return "manualRules:" + (state.activeSlug || "");
}

function saveManualRules() {
  localStorage.setItem(manualRulesKey(), JSON.stringify(state.manualRules));
}

function loadManualRules() {
  try {
    state.manualRules = JSON.parse(localStorage.getItem(manualRulesKey()) || "[]");
  } catch (e) { state.manualRules = []; }
  renderManualRules();
}

window.removeManualRule = (i) => {
  state.manualRules.splice(i, 1);
  saveManualRules();
  renderManualRules();
  invalidateManualPreview();
};

function renderManualRules() {
  const box = $("manualRules");
  const rules = state.manualRules;
  $("manualRulesBadge").textContent = rules.length || "";
  if (!rules.length) {
    box.innerHTML = '<p class="hint">Список пуст — заполните форму слева и нажмите «Добавить в список».</p>';
    return;
  }
  box.innerHTML = `<div class="table-wrap"><table>
    <thead><tr><th>№</th><th>Где</th><th>Найти</th><th>Заменить на</th><th></th></tr></thead>
    <tbody>${rules.map((r, i) => `
      <tr>
        <td>${i + 1}</td>
        <td title="${esc(r.target)}">${esc(clip(r.target, 36))}</td>
        <td class="manual-cell" title="${esc(r.find)}">${esc(clip(r.find, 44))}</td>
        <td class="manual-cell" title="${esc(r.replace)}">${r.replace ? esc(clip(r.replace, 44)) : "<i>(удалить)</i>"}</td>
        <td class="nowrap">${Object.keys(MANUAL_FLAGS).filter((k) => r[k])
          .map((k) => `<span class="flag">${MANUAL_FLAGS[k]}</span>`).join("")}
          <button class="link-btn danger" title="убрать из списка" onclick="removeManualRule(${i})">✕</button></td>
      </tr>`).join("")}</tbody></table></div>`;
}

// файл и флаги из формы; текст поиска правка добавляет сама
function manualBase() {
  const target = $("manualTarget").value.trim();
  if (!target) { toast("Укажите файл, каталог или маску", true); return null; }
  return {
    target,
    regex: $("manualRegex").checked,
    case_sensitive: $("manualCase").checked,
    whole_words: $("manualWords").checked,
  };
}

function invalidateManualPreview(message = "Список правок изменился — нажмите «Проверить».") {
  state.manualPreviewId = null;
  state.manualTotal = 0;
  $("btnManualApply").disabled = true;
  $("manualBadge").textContent = "";
  $("manualPreview").innerHTML = `<p class="hint">${message}</p>`;
}

function resetManualTab() {
  loadManualRules();
  invalidateManualPreview("Добавьте правки в список и нажмите «Проверить».");
  loadManualFiles();
}

$("btnManualAdd").onclick = () => {
  const base = manualBase();
  if (!base) return;
  const find = $("manualFind").value;
  if (!find) return toast("Укажите, что найти", true);
  state.manualRules.push({ ...base, find, replace: $("manualReplace").value });
  saveManualRules();
  renderManualRules();
  invalidateManualPreview();
  $("manualFind").value = "";
  $("manualReplace").value = "";
};

$("btnManualFormClear").onclick = () => {
  for (const id of ["manualTarget", "manualFind", "manualReplace", "manualBatch"]) $(id).value = "";
  for (const id of ["manualRegex", "manualCase", "manualWords"]) $(id).checked = false;
};

$("btnManualBatch").onclick = () => {
  const base = manualBase();
  if (!base) return;
  const rows = $("manualBatch").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
  const pairs = [];
  let skipped = 0;
  for (const row of rows) {
    const at = row.indexOf("=>");
    const find = at === -1 ? "" : row.slice(0, at).trim();
    if (find) pairs.push({ ...base, find, replace: row.slice(at + 2).trim() });
    else skipped++;
  }
  if (!pairs.length) return toast("Строки вида «старое => новое» не найдены", true);
  state.manualRules.push(...pairs);
  saveManualRules();
  renderManualRules();
  invalidateManualPreview();
  $("manualBatch").value = "";
  toast(`Добавлено пар: ${pairs.length}` + (skipped ? `, пропущено строк: ${skipped}` : ""));
};

$("btnManualClear").onclick = () => {
  if (!state.manualRules.length) return;
  if (!confirm("Очистить список правок?")) return;
  state.manualRules = [];
  saveManualRules();
  renderManualRules();
  invalidateManualPreview();
};

function highlight(text, from, to) {
  text = String(text ?? "");
  return esc(text.slice(0, from)) + `<mark>${esc(text.slice(from, to))}</mark>` + esc(text.slice(to));
}

function renderManualPreview(res) {
  const parts = [];
  if (res.errors.length) {
    parts.push(`<p class="warn">${res.errors.map((e) => "⚠ " + esc(e)).join("<br>")}</p>`);
  }
  if (!res.files.length && !res.errors.length) parts.push('<p class="hint">Совпадений не найдено.</p>');
  for (const f of res.files) {
    const extra = f.matches > f.samples.length ? f.matches - f.samples.length : 0;
    parts.push(`<details class="plan-file"${res.files.length <= 3 ? " open" : ""}>
      <summary>${esc(f.path)} <span class="count">${f.matches} ${plural(f.matches, ["замена", "замены", "замен"])} · ${esc(f.encoding)}</span></summary>
      ${f.warnings.map((w) => `<p class="warn inset">⚠ ${esc(w)}</p>`).join("")}
      ${f.samples.map((s) => `<div class="rep manual-rep">
          <span class="ln">стр.${s.line}</span>
          <span class="old">${highlight(s.before, s.b0, s.b1)}</span><span class="arr">→</span>
          <span class="new">${s.removed ? "<i>(строка удалена)</i>" : highlight(s.after, s.a0, s.a1)}</span>
        </div>`).join("")}
      ${extra ? `<p class="hint inset">… ещё ${extra}</p>` : ""}
    </details>`);
  }
  $("manualPreview").innerHTML = parts.join("");
}

$("btnManualPreview").onclick = async () => {
  if (!state.activeSlug) return toast("Сначала создайте проект", true);
  if (!state.manualRules.length) return toast("Список правок пуст", true);
  const btn = $("btnManualPreview");
  btn.disabled = true;
  try {
    const res = await api(`/api/projects/${state.activeSlug}/manual/preview`, {
      method: "POST", body: JSON.stringify({ rules: state.manualRules }),
    });
    state.manualPreviewId = res.preview_id;
    state.manualTotal = res.total;
    $("btnManualApply").disabled = !(res.total > 0);
    $("manualBadge").textContent = res.total;
    renderManualPreview(res);
  } catch (e) {
    invalidateManualPreview("Предпросмотр не построен — исправьте правки.");
    toast(e.message, true);
  } finally {
    btn.disabled = false;
  }
};

$("btnManualApply").onclick = async () => {
  if (!state.manualPreviewId) return;
  if (!confirm(`Применить правки? Совпадений: ${state.manualTotal}. `
      + "Оригиналы файлов будут сохранены в журнале.")) return;
  let appliedFiles = 0;
  try {
    const res = await api(`/api/projects/${state.activeSlug}/manual/apply`, {
      method: "POST",
      body: JSON.stringify({ preview_id: state.manualPreviewId, label: $("manualIterLabel").value }),
    });
    appliedFiles = res.applied_files;
    toast(`Итерация #${res.session_id}: строк изменено ${res.applied_replacements} `
      + `в ${res.applied_files} ${plural(res.applied_files, ["файле", "файлах", "файлах"])}`
      + (res.errors.length ? `. Ошибок: ${res.errors.length}` : ""));
    if (res.errors.length) console.warn(res.errors);
    if (res.applied_files) {
      // применённые правки из списка убираем — повторное применение не нужно
      state.manualRules = [];
      saveManualRules();
      renderManualRules();
      $("manualIterLabel").value = "";
    }
  } catch (e) { toast(e.message, true); }
  invalidateManualPreview(appliedFiles
    ? "Правки применены — записи появились на вкладке «Журнал»."
    : "Правки не применены — проверьте их заново.");
};

async function loadManualFiles() {
  if (!state.activeSlug) return;
  try {
    const res = await api(`/api/projects/${state.activeSlug}/files`);
    $("manualFiles").innerHTML = res.files.map((f) => `<option value="${esc(f)}">`).join("");
    const cut = res.total > res.files.length ? `, показаны первые ${res.files.length}` : "";
    $("manualRoot").textContent =
      `корень: ${res.root} (${res.total} ${plural(res.total, ["файл", "файла", "файлов"])}${cut})`;
  } catch (e) { /* список недоступен — путь можно ввести вручную */ }
}

// ---------------------------------------------------------------------------
// База данных
// ---------------------------------------------------------------------------

function dbConnBody() {
  return JSON.stringify({
    host: $("dbHost").value.trim(),
    port: parseInt($("dbPort").value, 10) || 5432,
    dbname: $("dbName").value.trim(),
    user: $("dbUser").value.trim(),
    password: $("dbPassword").value,
  });
}

$("btnDbTest").onclick = async () => {
  if (!state.activeSlug) return toast("Сначала создайте проект", true);
  $("dbTestResult").textContent = "подключение…";
  try {
    const res = await api(`/api/projects/${state.activeSlug}/db/test`, {
      method: "POST", body: dbConnBody(),
    });
    $("dbTestResult").textContent = `OK — ${res.database}, PostgreSQL ${res.version}`;
    state.dbOk = true;
    refreshAvailability();
    toast("Подключение подтверждено — вкладка «База данных» разблокирована");
  } catch (e) {
    $("dbTestResult").textContent = "";
    state.dbOk = false;
    refreshAvailability();
    toast(e.message, true);
  }
};

$("btnDbScan").onclick = async () => {
  if (!state.activeSlug) return toast("Сначала создайте проект", true);
  try {
    await api(`/api/projects/${state.activeSlug}/search-settings`, {
      method: "PUT", body: JSON.stringify(searchSettingsBody()),
    });
    const res = await api(`/api/projects/${state.activeSlug}/db/scan`, {
      method: "POST", body: dbConnBody(),
    });
    state.dbPlanReady = res.total > 0;
    $("btnDbApply").disabled = !state.dbPlanReady;
    renderDbPlan(res);
    if (!res.total) toast("Объекты с ключевыми словами не найдены");
  } catch (e) { toast(e.message, true); }
};

const KIND_LABELS = {
  schema: "схема", table: "таблица", view: "представление",
  matview: "матпредставление", column: "поле", sequence: "последовательность",
  index: "индекс", constraint: "ограничение", trigger: "триггер",
  function: "функция", type: "тип", data: "данные поля", truncate: "сокращение строк",
};

function renderDbPlan(res) {
  const box = $("dbPlan");
  const kinds = Object.keys(res.groups);
  if (!kinds.length) {
    box.innerHTML = '<p class="hint">Замены не требуются.</p>';
    return;
  }
  box.innerHTML =
    `<p class="hint">Объектов к переименованию: <b style="color:var(--text)">${res.total}</b></p>` +
    kinds.map((kind) => `
      <details class="plan-file">
        <summary>${KIND_LABELS[kind] || kind} <span class="count">${res.groups[kind].length}</span></summary>
        ${res.groups[kind].map((o) => `
          <div class="rep">
            <span class="kind-badge">${esc(kind)}</span>
            <span class="old">${esc(o.original)}</span>
            <span class="arr">→</span>
            <span class="new">${esc(o.new)}</span>
          </div>`).join("")}
      </details>`).join("");
}

$("btnDbApply").onclick = async () => {
  const replaceData = $("optDbReplaceData").checked;
  const truncate = $("optDbTruncate").checked;
  const truncateRows = truncate ? (parseInt($("dbMaxRows").value, 10) || 15) : 0;
  const warn = [];
  if (replaceData) warn.push("данные в переименованных полях будут безвозвратно заменены");
  if (truncateRows > 0) warn.push(`таблицы будут усечены до первых ${truncateRows} строк`);
  if (!confirm("Применить переименование объектов БД?" +
      (warn.length ? "\nВНИМАНИЕ: " + warn.join("; ") + "." : " Данные в полях не изменятся."))) return;
  try {
    const res = await api(`/api/projects/${state.activeSlug}/db/apply`, {
      method: "POST",
      body: JSON.stringify({
        ...JSON.parse(dbConnBody()),
        label: $("dbIterLabel").value,
        replace_data: replaceData,
        truncate_rows: truncateRows,
      }),
    });
    $("btnDbApply").disabled = true;
    const errs = (res.errors || []).length;
    toast(`Итерация #${res.session_id}. Шагов: ${res.steps.length}, ошибок: ${errs}`);
    if (errs) console.warn(res.errors);
  } catch (e) { toast(e.message, true); }
};

$("btnDbRestore").onclick = async () => {
  if (!state.activeSlug) return toast("Сначала создайте проект", true);
  if (!confirm("Восстановить оригинальные имена объектов БД из журнала?")) return;
  try {
    const res = await api(`/api/projects/${state.activeSlug}/db/restore`, {
      method: "POST", body: dbConnBody(),
    });
    const errs = (res.errors || []).length;
    toast(`Восстановление завершено. Ошибок: ${errs}`);
    if (errs) console.warn(res.errors);
  } catch (e) { toast(e.message, true); }
};

// ---------------------------------------------------------------------------
// Контроль изменений БД (сравнение двух схем)
// ---------------------------------------------------------------------------

function diffConnBody(side) {
  const s = side === "a" ? "A" : "B";
  return {
    host: $(`diffHost${s}`).value.trim(),
    port: parseInt($(`diffPort${s}`).value, 10) || 5432,
    dbname: $(`diffDb${s}`).value.trim(),
    user: $(`diffUser${s}`).value.trim(),
    password: $(`diffPassword${s}`).value,
  };
}

$("btnDiffCompare").onclick = async () => {
  if (!state.activeSlug) return toast("Сначала создайте проект", true);
  const btn = $("btnDiffCompare");
  btn.disabled = true;
  $("diffSummary").textContent = "сравнение…";
  try {
    const res = await api(`/api/projects/${state.activeSlug}/db/compare`, {
      method: "POST",
      body: JSON.stringify({
        original: diffConnBody("a"),
        modified: diffConnBody("b"),
      }),
    });
    renderDbDiff(res);
  } catch (e) {
    $("diffSummary").textContent = "";
    toast(e.message, true);
  } finally {
    btn.disabled = false;
  }
};

const DIFF_KIND_LABELS = { table: "таблица", view: "представление", matview: "матпредставление" };

function renderDbDiff(res) {
  const t = res.total;
  const parts = [
    t.schemas_added || t.schemas_removed
      ? `схемы: +${t.schemas_added} / −${t.schemas_removed}` : "",
    t.tables_added || t.tables_removed
      ? `таблицы: +${t.tables_added} / −${t.tables_removed}` : "",
    t.columns_added || t.columns_removed || t.columns_changed
      ? `поля: +${t.columns_added} / −${t.columns_removed} / ~${t.columns_changed}` : "",
  ].filter(Boolean);
  $("diffSummary").textContent =
    parts.length ? `«${res.original_db}» → «${res.modified_db}»: ${parts.join("; ")}` : "различий нет";
  const box = $("diffResult");
  if (!parts.length) {
    box.innerHTML = `<p class="hint">${esc(res.message || "Схемы баз идентичны.")}</p>`;
    return;
  }

  const row = (badge, cls, html) =>
    `<div class="diff-row ${cls}"><span class="diff-badge ${cls}">${badge}</span><span>${html}</span></div>`;
  const escq = (s) => esc(`${s}`);

  const blocks = [];
  if (t.schemas_added || t.schemas_removed) {
    const rows = [
      ...res.schemas.added.map((s) => row("+", "add", `<b>${escq(s)}</b> — добавлена`)),
      ...res.schemas.removed.map((s) => row("−", "rem", `<b>${escq(s)}</b> — удалена`)),
    ];
    blocks.push(diffBlock("Схемы", rows));
  }
  if (t.tables_added || t.tables_removed) {
    const rows = [
      ...res.tables.added.map((o) => row("+", "add",
        `<b>${escq(o.schema)}.${escq(o.name)}</b> — добавлена (${DIFF_KIND_LABELS[o.kind] || o.kind})`)),
      ...res.tables.removed.map((o) => row("−", "rem",
        `<b>${escq(o.schema)}.${escq(o.name)}</b> — удалена (${DIFF_KIND_LABELS[o.kind] || o.kind})`)),
    ];
    blocks.push(diffBlock("Таблицы и представления", rows));
  }
  if (t.columns_added || t.columns_removed || t.columns_changed) {
    const rows = [
      ...res.columns.added.map((c) => row("+", "add",
        `<b>${escq(c.schema)}.${escq(c.table)}.${escq(c.name)}</b> — добавлено, тип ${escq(c.type)}`)),
      ...res.columns.removed.map((c) => row("−", "rem",
        `<b>${escq(c.schema)}.${escq(c.table)}.${escq(c.name)}</b> — удалено (было ${escq(c.type)})`)),
      ...res.columns.changed.map((c) => {
        const diffs = [`тип: ${escq(c.original_type)} → ${escq(c.modified_type)}`];
        if (c.original_nullable !== c.modified_nullable)
          diffs.push(c.modified_nullable ? "NULL разрешён" : "NOT NULL");
        if (String(c.original_default) !== String(c.modified_default))
          diffs.push(`умолчание: ${escq(c.original_default ?? "—")} → ${escq(c.modified_default ?? "—")}`);
        return row("~", "mod",
          `<b>${escq(c.schema)}.${escq(c.table)}.${escq(c.name)}</b> — ${diffs.join(", ")}`);
      }),
    ];
    blocks.push(diffBlock("Поля", rows));
  }
  box.innerHTML = blocks.join("");
}

function diffBlock(title, rows) {
  return `<details class="plan-file" open>
    <summary>${title} <span class="count">${rows.length}</span></summary>
    ${rows.join("")}
  </details>`;
}

// ---------------------------------------------------------------------------
// Журнал: группировка по итерациям, выборочная отмена/повтор
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Журнал: группировка по итерациям, выборочная отмена/повтор
// ---------------------------------------------------------------------------

const MODE_LABELS = { apply: "замены", restore: "восстановление", manual: "ручные правки" };

async function loadJournal() {
  if (!state.activeSlug) return;
  // сохранить состояние страницы: раскрытые группы и позицию прокрутки
  const box = $("journalGroups");
  const openSessions = new Set(
    [...box.querySelectorAll("details.session-group[data-sess]")]
      .filter((d) => d.open).map((d) => d.dataset.sess));
  const scrollY = window.scrollY;
  const scope = $("journalScope").value;
  const status = $("journalStatus").value;
  const qs = new URLSearchParams();
  qs.set("limit", "5000");
  if (scope) qs.set("scope", scope);
  if (status) qs.set("status", status);
  try {
    const [data, sess] = await Promise.all([
      api(`/api/projects/${state.activeSlug}/changes?${qs}`),
      api(`/api/projects/${state.activeSlug}/sessions`),
    ]);
    const bySession = {};
    for (const c of data.items) {
      (bySession[c.session_id] = bySession[c.session_id] || []).push(c);
    }
    if (!sess.sessions.length) {
      box.innerHTML = '<p class="hint">Записей нет — выполните сканирование и применение.</p>';
      return;
    }
    box.innerHTML = sess.sessions.map((s) => {
      const items = bySession[s.id] || [];
      const label = s.label || `Итерация ${s.id}`;
      const scopeName = s.scope === "code" ? "код" : "БД";
      const canDelete = parseInt(s.changes_active || 0, 10) === 0;
      const isOpen = openSessions.has(String(s.id)) ? "open" : "";
      return `
      <details class="session-group" data-sess="${s.id}" ${isOpen}>
        <summary>
          <span class="sess-title">${esc(label)}</span>
          <span class="count">#${s.id} · ${scopeName} · ${MODE_LABELS[s.mode] || s.mode}
            · ${fmtDate(s.started_at)} · записей: ${s.changes_total}
            · активных: ${s.changes_active}</span>
          ${canDelete && s.changes_total > 0
            ? `<button class="link-btn danger" onclick="deleteSession(${s.id}, event)">удалить итерацию</button>`
            : ""}
        </summary>
        ${items.length ? `
        <div class="table-wrap">
          <table>
            <thead><tr><th>ID</th><th>Объект</th><th>Тип</th><th>Было</th><th>Стало</th>
              <th>Статус</th><th>Время</th><th></th></tr></thead>
            <tbody>
              ${items.map((c) => `
              <tr>
                <td>${c.id}</td>
                <td>${esc(c.path || "")}</td>
                <td>${esc(KIND_LABELS[c.kind] || KIND_LABELS_CODE[c.kind] || c.kind)}</td>
                <td title="${esc(c.original)}">${esc(clip(c.original, 120))}${c.occurrences > 1 ? ` <span class="count" title="связанных одинаковых значений в файле">×${c.occurrences}</span>` : ""}</td>
                <td title="${esc(c.replaced)}">${c.replaced ? esc(clip(c.replaced, 120)) : "<i>(удалено)</i>"}</td>
                <td class="status-${c.status}">${c.status === "applied" ? "применено" : "восстановлено"}</td>
                <td>${fmtDate(c.created_at)}</td>
                <td><button class="link-btn" title="${c.status === "applied" ? "вернуть оригинал во всех связанных местах" : "повторить замену во всех связанных местах"}"
                  onclick="toggleChange(${c.id}, '${c.scope}', event)">${c.status === "applied" ? "↩" : "↪"}</button></td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>` : '<p class="hint" style="padding:8px 12px">Записей по текущему фильтру нет.</p>'}
      </details>`;
    }).join("");
    // вернуть прокрутку — страница не «прыгает» после отмены/повтора
    window.scrollTo(0, scrollY);
  } catch (e) { toast(e.message, true); }
}

window.deleteSession = async (sessionId, ev) => {
  if (ev) ev.stopPropagation();
  if (!confirm(`Удалить итерацию #${sessionId} вместе с её записями журнала?`)) return;
  try {
    await api(`/api/projects/${state.activeSlug}/sessions/${sessionId}`, { method: "DELETE" });
    toast("Итерация удалена");
    loadJournal();
  } catch (e) { toast(e.message, true); }
};

window.toggleChange = async (changeId, scope, ev) => {
  if (ev) ev.stopPropagation();
  try {
    const path = scope === "db"
      ? `/api/projects/${state.activeSlug}/db/changes/${changeId}/restore`
      : `/api/projects/${state.activeSlug}/changes/${changeId}/restore`;
    const body = scope === "db" ? dbConnBody() : "{}";
    const res = await api(path, { method: "POST", body });
    const linked = res.linked > 1 ? ` (связанных записей: ${res.linked})` : "";
    toast((res.status === "restored" ? "Замена отменена — оригинал возвращён" : "Замена применена повторно") + linked);
    loadJournal();
  } catch (e) { toast(e.message, true); }
};

$("btnJournalRefresh").onclick = loadJournal;
$("journalScope").onchange = loadJournal;
$("journalStatus").onchange = loadJournal;

// Отчёт о расхождениях в формате docx: скачивание файла
$("btnJournalReport").onclick = async () => {
  if (!state.activeSlug) return;
  try {
    const res = await fetch(`/api/projects/${state.activeSlug}/report`);
    if (!res.ok) {
      let msg = res.statusText;
      try { msg = (await res.json()).detail || msg; } catch (e) { /* тело не JSON */ }
      throw new Error(msg);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `report_${state.activeSlug}.docx`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    toast("Отчёт сформирован");
  } catch (e) { toast(e.message, true); }
};

// ---------------------------------------------------------------------------
// Проекты: создание
// ---------------------------------------------------------------------------

$("btnCreateProject").onclick = async () => {
  const name = $("newProjectName").value.trim();
  const root = $("newProjectRoot").value.trim();
  if (!name || !root) return toast("Заполните название и папку проекта", true);
  try {
    const p = await api("/api/projects", {
      method: "POST", body: JSON.stringify({ name, root_dir: root }),
    });
    toast(`Проект «${p.name}» создан`);
    $("newProjectName").value = "";
    $("newProjectRoot").value = "";
    state.activeSlug = p.slug;
    await loadProjects();
  } catch (e) { toast(e.message, true); }
};

$("projectSelect").onchange = (ev) => selectProject(ev.target.value);

// ---------------------------------------------------------------------------
// Вкладки
// ---------------------------------------------------------------------------

document.querySelectorAll(".tab").forEach((tab) => {
  tab.onclick = () => {
    if (tab.classList.contains("locked")) {
      toast("Вкладка заблокирована: сначала проверьте подключение к БД в «Параметрах поиска»", true);
      return;
    }
    document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
    document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
    tab.classList.add("active");
    $(`tab-${tab.dataset.tab}`).classList.add("active");
    if (tab.dataset.tab === "journal") loadJournal();
    if (tab.dataset.tab === "manual") loadManualFiles();
    if (tab.dataset.tab === "instruction") loadInstruction();
    if (tab.dataset.tab === "projects") loadProjects();
  };
});

async function loadInstruction() {
  if (state.instructionLoaded) return;
  const box = $("instrPage");
  try {
    const res = await fetch("/api/instruction");
    box.innerHTML = await res.text();
    state.instructionLoaded = true;
  } catch (e) {
    box.innerHTML = '<p class="hint">Не удалось загрузить инструкцию.</p>';
  }
}

// ---------------------------------------------------------------------------
// Настройки: ИИ и PostgreSQL для журналов
// ---------------------------------------------------------------------------

async function loadServiceSettings() {
  try {
    const s = await api("/api/settings");
    $("aiUrl").value = s.ai.url || "";
    $("aiModel").value = s.ai.model || "";
    $("aiPassword").placeholder = s.ai.password ? "сохранён — введите для замены" : "не задан";
    $("pgHost").value = s.storage_pg.host || "localhost";
    $("pgPort").value = s.storage_pg.port || 5432;
    $("pgUser").value = s.storage_pg.user || "postgres";
    $("pgPassword").placeholder = s.storage_pg.password ? "сохранён — введите для замены" : "не задан";
    refreshAvailability();
  } catch (e) { /* настройки недоступны */ }
}

$("btnSaveAi").onclick = async () => {
  const patch = { ai: { url: $("aiUrl").value.trim(), model: $("aiModel").value.trim() } };
  const pw = $("aiPassword").value;
  if (pw) patch.ai.password = pw;
  try {
    await api("/api/settings", { method: "PUT", body: JSON.stringify(patch) });
    $("aiPassword").value = "";
    $("aiPassword").placeholder = "сохранён — введите для замены";
    toast("Настройки ИИ сохранены");
    refreshAvailability();
  } catch (e) { toast(e.message, true); }
};

$("btnTestAi").onclick = async () => {
  $("aiTestResult").textContent = "проверка: отправляю запрос к модели (обычно до нескольких минут)…";
  try {
    const body = { url: $("aiUrl").value.trim(), model: $("aiModel").value.trim() };
    const pw = $("aiPassword").value;
    if (pw) body.password = pw;
    const res = await api("/api/ai/test", { method: "POST", body: JSON.stringify(body) });
    $("aiTestResult").textContent =
      `OK — отвечает модель «${res.model}» за ${res.latency_s} с. Ответ: «${res.reply}»`;
    refreshAvailability();
  } catch (e) {
    $("aiTestResult").textContent = "ошибка: " + e.message;
    toast(e.message, true);
  }
};

$("btnSavePg").onclick = async () => {
  const patch = { storage_pg: {
    host: $("pgHost").value.trim(),
    port: parseInt($("pgPort").value, 10) || 5432,
    user: $("pgUser").value.trim(),
  } };
  const pw = $("pgPassword").value;
  if (pw) patch.storage_pg.password = pw;
  try {
    await api("/api/settings", { method: "PUT", body: JSON.stringify(patch) });
    $("pgPassword").value = "";
    toast("Настройки PostgreSQL сохранены — журналы в нём");
  } catch (e) { toast(e.message, true); }
};

$("btnTestPg").onclick = async () => {
  $("pgTestResult").textContent = "проверка…";
  try {
    const body = {
      host: $("pgHost").value.trim(),
      port: parseInt($("pgPort").value, 10) || 5432,
      user: $("pgUser").value.trim(),
    };
    const pw = $("pgPassword").value;
    if (pw) body.password = pw;
    const res = await api("/api/settings/storage-pg/test", { method: "POST", body: JSON.stringify(body) });
    $("pgTestResult").textContent = `OK — PostgreSQL ${res.version}`;
  } catch (e) {
    $("pgTestResult").textContent = "";
    toast(e.message, true);
  }
};

// ---------------------------------------------------------------------------
// Числовые поля: единый стиль степпера вместо системных кнопок
// ---------------------------------------------------------------------------

document.querySelectorAll('input[type="number"]').forEach((inp) => {
  const wrap = document.createElement("span");
  wrap.className = "num-field";
  inp.parentNode.insertBefore(wrap, inp);
  wrap.appendChild(inp);
  const btns = document.createElement("span");
  btns.className = "num-btns";
  const mk = (text, d) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "num-btn";
    b.textContent = text;
    b.tabIndex = -1;
    b.onclick = () => {
      const step = parseFloat(inp.step) || 1;
      let v = (parseFloat(inp.value) || 0) + d * step;
      if (inp.min !== "" && !isNaN(parseFloat(inp.min))) v = Math.max(v, parseFloat(inp.min));
      if (inp.max !== "" && !isNaN(parseFloat(inp.max))) v = Math.min(v, parseFloat(inp.max));
      inp.value = Number.isInteger(step) ? String(Math.round(v)) : String(v);
      inp.dispatchEvent(new Event("input", { bubbles: true }));
      inp.dispatchEvent(new Event("change", { bubbles: true }));
    };
    return b;
  };
  btns.appendChild(mk("▲", 1));
  btns.appendChild(mk("▼", -1));
  wrap.appendChild(btns);
});

// лимит строк активен только вместе с галочкой усечения
$("optDbTruncate").addEventListener("change", () => {
  $("dbMaxRows").disabled = !$('optDbTruncate').checked;
});
$("dbMaxRows").disabled = true;

// глубокая ссылка на вкладку: http://…/#db, /#journal и т.п.
// (после loadProjects — к тому моменту известно состояние блокировки БД)
function openHashTab() {
  const t = location.hash.replace("#", "");
  const tab = t && document.querySelector(`.tab[data-tab="${t}"]`);
  if (tab) tab.click();
}

// ---------------------------------------------------------------------------

loadServiceSettings().catch(() => {});
loadProjects()
  .then(openHashTab)
  .then(resetManualTab)
  .catch((e) => { toast(e.message, true); openHashTab(); resetManualTab(); });
