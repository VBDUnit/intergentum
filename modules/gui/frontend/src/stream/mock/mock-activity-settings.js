// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МАКЕТ НАСТРОЕК АКТИВНОСТИ — вкладки от модулей.

   Как у настоящего модуля gui: шаблоны вкладок лежат у модулей в `.gui/activity_settings/<вкладка>.toml`, модуль gui
   собирает их и отдаёт фронтенду (activity_tabs); значения спрашивает у модуля-владельца его публичными функциями
   gui_activity_settings_get / gui_activity_settings_set и сам проверяет зону и рубильник оператора.

   Модули макета нарочно разные:
   - gui — «Внешний вид» (цвет — мета активности gui.color, полулокальная, владелец gui) и «Сведения» тула (только
     чтение);
   - inference — сэмплинг: своё у активности или базовое; модель — только чтение с пояснением; провайдер — варианты от
     модуля (options);
   - idle_guard — политика стража: варианты от модуля;
   - roles — права: только чтение (правит модуль ролей, правка из GUI — потом);
   - hints — напоминания;
   - files — вкладка только для тулов записи (tools = ["write*"]);
   - skills — шаблон есть, функций нет: вкладка выключена.
   Вне зоны (inZone — одна проверка на макет, mock-source: восходящая идентификация по родословной): отказ out_of_zone. */

import { STATUS } from '../command/schema.js';

// --- шаблоны (шапка — из полей, тело — как в файле .gui/activity_settings/<вкладка>.toml) ---
function header(t) {
  const q = (s) => JSON.stringify(s);
  const lines = [`#@ title = { ru = ${q(t.title.ru)}, en = ${q(t.title.en)} }`, `#@ for = [${t.for.map(q).join(', ')}]`];
  if (t.tools) lines.push(`#@ tools = [${t.tools.map(q).join(', ')}]`);
  lines.push(`#@ order = ${t.order}`);
  return lines.join('\n') + '\n\n';
}

const TABS = [
  { module: 'gui', tab: 'look', title: { ru: 'Внешний вид', en: 'Appearance' }, for: ['agent', 'tool'], order: 0, body: `#@ title = { ru = "Цвет", en = "Color" }
#@ help.ru = "Цвет ноды и ленты. Не выбран — подбирается сам: агентам тёплый, тулам холодный."
#@ help.en = "Color of the node and the feed. Not chosen — picked automatically: warm for agents, cold for tools."
#@ type = "color"
#@ node_highlight = false
color = "#808080"

#@ title = { ru = "Линия к родителю", en = "Line to the parent" }
#@ values = ["shown", "hidden", "attached", "hover"]
#@ labels = { shown = { ru = "Видна", en = "Shown" }, hidden = { ru = "Скрыта", en = "Hidden" }, attached = { ru = "Только если выравнивается по родителю", en = "Only while aligned with the parent" }, hover = { ru = "Только при наведении", en = "Only on hover" } }
#@ help.ru = "«Только если выравнивается по родителю» — видна, пока нода выравнивается относительно родителя; если выравнивание выключено — скрыта."
#@ help.en = "“Only while aligned with the parent” — shown while the node is aligned relative to its parent; hidden once that alignment is turned off."
link_to_emitter = "attached"

#@ title = { ru = "Не выравнивать относительно родителя", en = "Don't align with the parent" }
#@ help.ru = "Только вид графа — на работу агента не влияет. Нода перестаёт выравниваться относительно родителя и стоит там, куда её поставили. «Упорядочить всё» вернёт её на место укладки, Shift+щелчок — оставит."
#@ help.en = "Only how the graph looks — the agent's work is not affected. The node stops being aligned relative to its parent and stays where it is put. “Arrange all” brings it back to its layout place, Shift+click leaves it."
detached = false
` },
  { module: 'gui', tab: 'info', title: { ru: 'Сведения', en: 'Details' }, for: ['tool'], order: 5, body: `#@ title = { ru = "Тул", en = "Tool" }
tool = ""

#@ title = { ru = "Кто вызвал", en = "Called by" }
caller = ""

#@ title = { ru = "Работает", en = "Running for" }
#@ type = "duration"
#@ unit = "s"
running = 0
` },
  { module: 'inference', tab: 'inference', title: { ru: 'Инференс', en: 'Inference' }, for: ['agent'], order: 20, body: `#@ title = { ru = "Модель", en = "Model" }
[model]

#@ title = { ru = "Провайдер", en = "Provider" }
#@ values = ["main"]
provider = "main"

#@ title = { ru = "Модель", en = "Model" }
target_model = ""

#@ title = { ru = "Сэмплинг", en = "Sampling" }
[sampling]

#@ title = { ru = "Температура", en = "Temperature" }
#@ min = 0.0
#@ max = 2.0
#@ step = 0.05
temperature = 0.7

#@ title = { ru = "Предел ответа", en = "Answer limit" }
#@ help.ru = "Токенов в одном ответе."
#@ help.en = "Tokens per answer."
max_tokens_per_answer = 8192
` },
  { module: 'roles', tab: 'rights', title: { ru: 'Права', en: 'Rights' }, for: ['agent'], order: 30, body: `#@ title = { ru = "Роль", en = "Role" }
role = ""

#@ title = { ru = "Тулы", en = "Tools" }
#@ type = "list"
tools = []
` },
  { module: 'skills', tab: 'skills', title: { ru: 'Скиллы', en: 'Skills' }, for: ['agent'], order: 35, body: `#@ title = { ru = "Скиллы", en = "Skills" }
#@ type = "list"
skills = []
` },
  { module: 'idle_guard', tab: 'guard', title: { ru: 'Стражи', en: 'Guards' }, for: ['agent'], order: 40, body: `#@ title = { ru = "Страж простоя", en = "Idle guard" }
[idle]

#@ title = { ru = "Политика", en = "Policy" }
#@ values = ["default"]
policy = "default"

#@ title = { ru = "Будить через", en = "Wake after" }
#@ type = "duration"
#@ unit = "s"
#@ min = 10
after = 300
` },
  { module: 'hints', tab: 'hints', title: { ru: 'Напоминания', en: 'Reminders' }, for: ['agent'], order: 50, body: `#@ title = { ru = "Напоминания", en = "Reminders" }
#@ help.ru = "Короткие фразы, которые модуль подмешивает агенту."
#@ help.en = "Short phrases the module mixes into the agent's context."
#@ type = "list"
reminders = []

#@ title = { ru = "Каждые N сообщений", en = "Every N messages" }
#@ min = 1
every = 10
` },
  { module: 'files', tab: 'write', title: { ru: 'Запись', en: 'Writing' }, for: ['tool'], tools: ['write*'], order: 20, body: `#@ title = { ru = "Спрашивать перед записью", en = "Ask before writing" }
confirm = false

#@ title = { ru = "Резервная копия", en = "Backup copy" }
backup = true
` },
];

const L = (ctx, ru, en) => (ctx.language === 'en' ? en : ru);
const PROVIDERS = [{ value: 'main', label: 'main · demo.lyrics' }, { value: 'local', label: 'local · 127.0.0.1:8080' }];
const POLICIES = [
  { value: 'default', ru: 'Обычная', en: 'Default' },
  { value: 'patient', ru: 'Терпеливая', en: 'Patient' },
  { value: 'strict', ru: 'Строгая', en: 'Strict' },
];
const MODELS = ['lyrics-grand', 'lyrics-middle', 'lyrics-small'];   // выдуманный провайдер макета demo.lyrics
const BASE = { 'sampling.temperature': 0.7, 'sampling.max_tokens_per_answer': 8192, 'idle.policy': 'default', 'idle.after': 300, every: 10, confirm: false, backup: true };

/* deps: { acts, gui: () => GUI-активность, nowUs, setMeta(a, area, name, owner, value | undefined), language: () => язык
   ядра } */
export function createMockActivitySettings({ acts, gui, inZone, nowUs, setMeta }) {
  const own = new Map();          // id активности → { 'модуль/ключ': значение }
  const ownOf = (a, mod) => { let m = own.get(a.id); if (!m) own.set(a.id, (m = {})); return { get: (k) => m[mod + '/' + k], has: (k) => (mod + '/' + k) in m, set: (k, v) => { m[mod + '/' + k] = v; }, del: (k) => { delete m[mod + '/' + k]; } }; };
  const hash = (s) => { let h = 7; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0; return h; };
  const metaOf = (a, name) => { const e = a.meta.find((x) => x[1] === name && x[2] === 'gui'); return e ? e[3] : undefined; };

  // значение «своё или базовое»
  function layered(o, key, base) {
    return o.has(key) ? { value: o.get(key), source: 'own', base } : { value: base, source: 'base', base };
  }
  const intIn = (v, min, max) => Number.isInteger(v) && v >= min && (max == null || v <= max);

  // Публичные функции модулей: get(a, ctx) → { ключ: Setting }; set(a, changes, reset, ctx) → { ключ: null | текст }
  const FN = {
    'gui/look': {
      get(a) {
        const c = metaOf(a, 'gui.color');
        const l = metaOf(a, 'gui.link_to_emitter');
        const d = metaOf(a, 'gui.detached');
        return {
          detached: d === true ? { value: true, source: 'own', base: false } : { value: false, source: 'base', base: false },
          color: typeof c === 'string' ? { value: c, source: 'own' } : { value: null, source: 'base' },
          link_to_emitter: typeof l === 'string' ? { value: l, source: 'own', base: 'attached' } : { value: 'attached', source: 'base', base: 'attached' },
        };
      },
      set(a, changes, reset, ctx) {
        const out = {};
        for (const k of reset) {
          if (k === 'color' || k === 'link_to_emitter' || k === 'detached') { setMeta(a, 'semilocal', 'gui.' + k, 'gui', undefined); out[k] = null; } else out[k] = L(ctx, 'Не меняется', 'Cannot be changed');
        }
        for (const [k, v] of Object.entries(changes)) {
          if (k === 'color') {
            if (typeof v !== 'string' || !/^#[0-9a-f]{6}$/i.test(v)) { out[k] = L(ctx, 'Цвет — #RRGGBB', 'Color: #RRGGBB'); continue; }
            setMeta(a, 'semilocal', 'gui.color', 'gui', v.toUpperCase());
            out[k] = null;
          } else if (k === 'detached') {
            if (typeof v !== 'boolean') { out[k] = L(ctx, 'Да или нет', 'Yes or no'); continue; }
            setMeta(a, 'semilocal', 'gui.detached', 'gui', v ? true : undefined);
            out[k] = null;
          } else if (k === 'link_to_emitter') {
            if (!['shown', 'hidden', 'attached', 'hover'].includes(v)) { out[k] = L(ctx, 'Видна, скрыта, только если присоединена или только при наведении', 'Shown, hidden, only while attached or only on hover'); continue; }
            setMeta(a, 'semilocal', 'gui.link_to_emitter', 'gui', v);
            out[k] = null;
          } else out[k] = L(ctx, 'Не меняется', 'Cannot be changed');
        }
        return out;
      },
    },
    'gui/info': {
      get(a) {
        const caller = acts.get(a.emitter);
        return {
          tool: { value: a.toolName || '', readonly: true },
          caller: { value: caller ? caller.id : (a.emitter || ''), readonly: true },
          running: { value: Math.max(0, Math.round((nowUs() - a.createdUs) / 1e6)), readonly: true },
        };
      },
      set: (a, changes, reset, ctx) => Object.fromEntries([...Object.keys(changes), ...reset].map((k) => [k, L(ctx, 'Только чтение', 'Read-only')])),
    },
    'inference/inference': {
      get(a, ctx) {
        const o = ownOf(a, 'inference');
        return {
          'model.provider': { ...layered(o, 'model.provider', 'main'), options: PROVIDERS },
          // модель живого агента не меняется (канон: модель задаётся при создании)
          'model.target_model': { value: MODELS[hash(a.id) % MODELS.length], readonly: true,
            note: L(ctx, 'Модель живого агента не меняется — она задаётся при создании.', 'A live agent keeps its model: it is set at creation.') },
          'sampling.temperature': layered(o, 'sampling.temperature', BASE['sampling.temperature']),
          'sampling.max_tokens_per_answer': layered(o, 'sampling.max_tokens_per_answer', BASE['sampling.max_tokens_per_answer']),
        };
      },
      set(a, changes, reset, ctx) {
        const o = ownOf(a, 'inference'), out = {};
        for (const k of reset) { o.del(k); out[k] = null; }
        for (const [k, v] of Object.entries(changes)) {
          if (k === 'model.provider') { if (PROVIDERS.some((p) => p.value === v)) { o.set(k, v); out[k] = null; } else out[k] = L(ctx, 'Нет такого провайдера', 'No such provider'); }
          else if (k === 'sampling.temperature') { if (typeof v === 'number' && v >= 0 && v <= 2) { o.set(k, v); out[k] = null; } else out[k] = L(ctx, 'Температура — от 0 до 2', 'Temperature: 0 to 2'); }
          else if (k === 'sampling.max_tokens_per_answer') { if (intIn(v, 1, 64000)) { o.set(k, v); out[k] = null; } else out[k] = L(ctx, 'От 1 до 64000 токенов', '1 to 64000 tokens'); }
          else out[k] = L(ctx, 'Не меняется', 'Cannot be changed');
        }
        return out;
      },
    },
    'roles/rights': {
      get(a, ctx) {
        const note = L(ctx, 'Права меняет модуль ролей; из GUI — позже.', 'Rights are changed by the roles module; from the GUI — later.');
        return { role: { value: a.isRoot ? 'lead' : 'worker', readonly: true, note }, tools: { value: ['read', 'write', 'search', 'send_message'], readonly: true } };
      },
      set: (a, changes, reset, ctx) => Object.fromEntries([...Object.keys(changes), ...reset].map((k) => [k, L(ctx, 'Только чтение', 'Read-only')])),
    },
    'idle_guard/guard': {
      get(a, ctx) {
        const o = ownOf(a, 'idle_guard');
        return {
          'idle.policy': { ...layered(o, 'idle.policy', BASE['idle.policy']), options: POLICIES.map((p) => ({ value: p.value, label: L(ctx, p.ru, p.en) })) },
          'idle.after': layered(o, 'idle.after', BASE['idle.after']),
        };
      },
      set(a, changes, reset, ctx) {
        const o = ownOf(a, 'idle_guard'), out = {};
        for (const k of reset) { o.del(k); out[k] = null; }
        for (const [k, v] of Object.entries(changes)) {
          if (k === 'idle.policy') { if (POLICIES.some((p) => p.value === v)) { o.set(k, v); out[k] = null; } else out[k] = L(ctx, 'Нет такой политики', 'No such policy'); }
          else if (k === 'idle.after') { if (typeof v === 'number' && v >= 10) { o.set(k, Math.round(v)); out[k] = null; } else out[k] = L(ctx, 'Не меньше 10 с', 'At least 10 s'); }
          else out[k] = L(ctx, 'Не меняется', 'Cannot be changed');
        }
        return out;
      },
    },
    'hints/hints': {
      get(a) {
        const o = ownOf(a, 'hints');
        return { reminders: layered(o, 'reminders', []), every: layered(o, 'every', BASE.every) };
      },
      set(a, changes, reset, ctx) {
        const o = ownOf(a, 'hints'), out = {};
        for (const k of reset) { o.del(k); out[k] = null; }
        for (const [k, v] of Object.entries(changes)) {
          if (k === 'reminders') { if (Array.isArray(v) && v.every((x) => typeof x === 'string')) { o.set(k, v); out[k] = null; } else out[k] = L(ctx, 'Список строк', 'A list of strings'); }
          else if (k === 'every') { if (intIn(v, 1, 1000)) { o.set(k, v); out[k] = null; } else out[k] = L(ctx, 'От 1 до 1000', '1 to 1000'); }
          else out[k] = L(ctx, 'Не меняется', 'Cannot be changed');
        }
        return out;
      },
    },
    'files/write': {
      get(a) { const o = ownOf(a, 'files'); return { confirm: layered(o, 'confirm', BASE.confirm), backup: layered(o, 'backup', BASE.backup) }; },
      set(a, changes, reset, ctx) {
        const o = ownOf(a, 'files'), out = {};
        for (const k of reset) { o.del(k); out[k] = null; }
        for (const [k, v] of Object.entries(changes)) {
          if ((k === 'confirm' || k === 'backup') && typeof v === 'boolean') { o.set(k, v); out[k] = null; } else out[k] = L(ctx, 'Не меняется', 'Cannot be changed');
        }
        return out;
      },
    },
    // skills: шаблон есть, функций нет
  };
  function target(args) {
    const a = acts.get(args && args.activity);
    if (!a || a.kind === 'room') return { refuse: { status: STATUS.REFUSED, reason: 'activity_gone' } };
    if (!inZone(a)) return { refuse: { status: STATUS.REFUSED, reason: 'out_of_zone' } };
    const fn = FN[`${args.module}/${args.tab}`];
    if (!TABS.some((t) => t.module === args.module && t.tab === args.tab)) return { refuse: { status: STATUS.REFUSED, reason: 'no_tab' } };
    if (!fn) return { refuse: { status: STATUS.REFUSED, reason: 'no_function' } };
    return { a, fn };
  }
  const ctxOf = (args) => ({ by: gui() ? gui().id : null, user: null, language: args.language === 'en' ? 'en' : 'ru' });

  return {
    tabs() {
      return { status: STATUS.DONE, value: { tabs: TABS.map((t) => ({ module: t.module, tab: t.tab, title: t.title, for: t.for,
        tools: t.tools || null, order: t.order, template: header(t) + t.body })) } };
    },
    get(args) {
      const r = target(args);
      if (r.refuse) return r.refuse;
      try { return { status: STATUS.DONE, value: { settings: r.fn.get(r.a, ctxOf(args)) } }; } catch (e) { return { status: STATUS.REFUSED, reason: 'failed', text: String(e && e.message) }; }
    },
    set(args) {
      const r = target(args);
      if (r.refuse) return r.refuse;
      const changes = args.changes && typeof args.changes === 'object' ? args.changes : {};
      const reset = Array.isArray(args.reset) ? args.reset : [];
      try { return { status: STATUS.DONE, value: { result: r.fn.set(r.a, changes, reset, ctxOf(args)) } }; } catch (e) { return { status: STATUS.REFUSED, reason: 'failed', text: String(e && e.message) }; }
    },
    forget(id) { own.delete(id); },
  };
}
