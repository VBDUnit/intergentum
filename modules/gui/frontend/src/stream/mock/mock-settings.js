// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МАКЕТ ФАЙЛОВ НАСТРОЕК ядра и модулей.

   Как у настоящего модуля gui: команда settings_list отдаёт корень «Настройки» и файлы настроек ядра и загруженных
   модулей; читаются и пишутся они теми же fs_read_text / fs_write_text, что любой файл. id файла — имя
   («settings:<модуль>», «settings:kernel/global»): своих id модуля файлов у них нет, они вне его корней. Модуль gui сам
   знает путь и зовёт тул чтения / записи с путём.

   Набор — разный нарочно: с разметкой #@ и без, ядро и модули, модуль без права на чтение, файл, изменённый после старта
   системы («ждёт перезапуска»). Значения и ключи — по таблицам §13 канона, сокращённо. */

import { STATUS } from '../command/schema.js';
import { parse as parseToml } from '../../files/settings/toml-cst.js';
import { buildModel } from '../../files/settings/model.js';
import { dottedKey } from '../../files/settings/object-model.js';

const ROOT = 'settings';
const enc = new TextEncoder();
// Иконка настроек модуля (.gui/settings_icon.svg) — как у настоящих инференса и MCP: золотая шестерёнка.
const GOLD_GEAR = enc.encode(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" width="20" height="20">
  <!-- Шестерёнка настроек: торец плоский, кромки — рельеф (свет слева сверху). -->
  <defs>
    <clipPath id="body"><path d="M16.42 8.46 L18.51 8.79 L18.51 11.21 L16.42 11.54 L15.63 13.45 L16.88 15.16 L15.16 16.88 L13.45 15.63 L11.54 16.42 L11.21 18.51 L8.79 18.51 L8.46 16.42 L6.55 15.63 L4.84 16.88 L3.12 15.16 L4.37 13.45 L3.58 11.54 L1.49 11.21 L1.49 8.79 L3.58 8.46 L4.37 6.55 L3.12 4.84 L4.84 3.12 L6.55 4.37 L8.46 3.58 L8.79 1.49 L11.21 1.49 L11.54 3.58 L13.45 4.37 L15.16 3.12 L16.88 4.84 L15.63 6.55 Z M12.60 10.00 A2.6 2.6 0 1 0 7.40 10.00 A2.6 2.6 0 1 0 12.60 10.00 Z" clip-rule="evenodd"/></clipPath>
    <clipPath id="lit"><path d="M0 0 H20 L0 20 Z"/></clipPath>
    <clipPath id="shade"><path d="M20 0 V20 H0 Z"/></clipPath>
  </defs>
  <path d="M16.42 8.46 L18.51 8.79 L18.51 11.21 L16.42 11.54 L15.63 13.45 L16.88 15.16 L15.16 16.88 L13.45 15.63 L11.54 16.42 L11.21 18.51 L8.79 18.51 L8.46 16.42 L6.55 15.63 L4.84 16.88 L3.12 15.16 L4.37 13.45 L3.58 11.54 L1.49 11.21 L1.49 8.79 L3.58 8.46 L4.37 6.55 L3.12 4.84 L4.84 3.12 L6.55 4.37 L8.46 3.58 L8.79 1.49 L11.21 1.49 L11.54 3.58 L13.45 4.37 L15.16 3.12 L16.88 4.84 L15.63 6.55 Z M12.60 10.00 A2.6 2.6 0 1 0 7.40 10.00 A2.6 2.6 0 1 0 12.60 10.00 Z" fill="#c97a34" fill-rule="evenodd"/>
  <g clip-path="url(#body)" fill="none" stroke-width="1.6" stroke-linejoin="round">
    <g clip-path="url(#lit)"><path d="M16.42 8.46 L18.51 8.79 L18.51 11.21 L16.42 11.54 L15.63 13.45 L16.88 15.16 L15.16 16.88 L13.45 15.63 L11.54 16.42 L11.21 18.51 L8.79 18.51 L8.46 16.42 L6.55 15.63 L4.84 16.88 L3.12 15.16 L4.37 13.45 L3.58 11.54 L1.49 11.21 L1.49 8.79 L3.58 8.46 L4.37 6.55 L3.12 4.84 L4.84 3.12 L6.55 4.37 L8.46 3.58 L8.79 1.49 L11.21 1.49 L11.54 3.58 L13.45 4.37 L15.16 3.12 L16.88 4.84 L15.63 6.55 Z" stroke="#eaa762"/><path d="M12.60 10.00 A2.6 2.6 0 1 0 7.40 10.00 A2.6 2.6 0 1 0 12.60 10.00 Z" stroke="#9c5a26"/></g>
    <g clip-path="url(#shade)"><path d="M16.42 8.46 L18.51 8.79 L18.51 11.21 L16.42 11.54 L15.63 13.45 L16.88 15.16 L15.16 16.88 L13.45 15.63 L11.54 16.42 L11.21 18.51 L8.79 18.51 L8.46 16.42 L6.55 15.63 L4.84 16.88 L3.12 15.16 L4.37 13.45 L3.58 11.54 L1.49 11.21 L1.49 8.79 L3.58 8.46 L4.37 6.55 L3.12 4.84 L4.84 3.12 L6.55 4.37 L8.46 3.58 L8.79 1.49 L11.21 1.49 L11.54 3.58 L13.45 4.37 L15.16 3.12 L16.88 4.84 L15.63 6.55 Z" stroke="#9c5a26"/><path d="M12.60 10.00 A2.6 2.6 0 1 0 7.40 10.00 A2.6 2.6 0 1 0 12.60 10.00 Z" stroke="#eaa762"/></g>
  </g>
</svg>`);

const DEMO_PROVIDERS = `[providers.main]
family = "OPENAI_CHAT"
base_url = "https://demo.lyrics"
token = "enc:v1:9f2c…"

[providers.local]
family = "OPENAI_CHAT"
base_url = "http://127.0.0.1:8080"
token = ""

[providers.lmstudio]
family = "OPENAI_CHAT"
base_url = "http://localhost:1234/v1"
token = ""

[providers.openrouter]
family = "OPENAI_CHAT"
base_url = "https://openrouter.ai/api/v1"
token = ""
enabled = false

`;

// Файлы: id → { of, name, path, title, access, text }
const FILES = [
  { id: 'settings:kernel/global', of: 'kernel', name: 'global_settings.toml', path: 'global_settings.toml',
    title: { ru: 'Ядро', en: 'Kernel' }, text: `#@ title = { ru = "Ядро", en = "Kernel" }
#@ tabs = [ { id = "main", ru = "Основное", en = "General" },
#@          { id = "logs", ru = "Журналы", en = "Logs" } ]

#@ title = { ru = "Система", en = "System" }
#@ tab = "main"
[kernel]

#@ title = { ru = "Язык ядра", en = "Kernel language" }
#@ help.ru = "Язык сообщений ядра. «auto» — по языку системы."
#@ help.en = "Language of kernel messages. “auto” follows the system."
#@ values = ["auto", "ru", "en"]
#@ default = "auto"
kernel_language = "auto"

#@ title = { ru = "Рабочая папка", en = "Working folder" }
#@ type = "path"
#@ kind = "dir"
#@ default = "~/Documents/agent_system_workspace"
working_dir = "~/Documents/agent_system_workspace"

#@ title = { ru = "Журналы", en = "Logs" }
#@ tab = "logs"
[logs]

#@ title = { ru = "Уровень", en = "Level" }
#@ values = ["debug", "info", "warning", "error"]
#@ default = "info"
level = "info"

#@ title = { ru = "Предел файла журнала", en = "Log file limit" }
#@ type = "size"
#@ unit = "MB"
#@ min = 1
#@ default = 64
file_max_mb = 64

#@ title = { ru = "Сколько хранить", en = "Keep for" }
#@ type = "duration"
#@ unit = "h"
#@ default = 168
keep_hours = 168
` },
  { id: 'settings:kernel/errors', of: 'kernel', name: 'error_processing.toml', path: 'error_processing.toml',
    title: { ru: 'Ядро: обработка ошибок', en: 'Kernel: error handling' }, text: `# Политика ошибок ядра. Разметки нет — правится текстом.
[retry]
max_attempts = 3
backoff_ms = [200, 1000, 5000]

[escalate]
to_operator = true
levels = ["error", "critical"]
` },
  { id: 'settings:inference', of: 'module', name: 'settings.toml', path: 'modules/inference/settings.toml',
    title: { ru: 'Инференс', en: 'Inference' }, icon: GOLD_GEAR, icon_type: 'image/svg+xml', text: `#@ title = { ru = "Инференс", en = "Inference" }

#@ title = { ru = "Провайдер по умолчанию", en = "Default provider" }
#@ type = "ref"
#@ ref = "inference.providers"
default_provider = "main"

[module]
name = "inference"
priority = 900

#@ type = "entities"
#@ title = { ru = "Провайдеры", en = "Providers" }
#@ item = { ru = "провайдер", en = "provider" }
#@ label = "base_url"
#@ template.family = { default = "OPENAI_CHAT", values = ["OPENAI_CHAT"] }
#@ template.base_url = { default = "" }
#@ template.token = { type = "secret", default = "" }
#@ default = {}
[providers]

${DEMO_PROVIDERS}#@ title = { ru = "Сэмплинг по умолчанию", en = "Default sampling" }
[sampling]

#@ title = { ru = "Температура", en = "Temperature" }
#@ min = 0.0
#@ max = 2.0
#@ step = 0.05
#@ default = 0.7
temperature = 0.7

#@ title = { ru = "Предел ответа", en = "Answer limit" }
#@ unit = { ru = "токенов", en = "tokens" }
#@ default = 8192
max_tokens_per_answer = 8192
` },
  { id: 'settings:files', of: 'module', name: 'settings.toml', path: 'modules/files/settings.toml',
    title: { ru: 'Файлы', en: 'Files' }, text: `#@ title = { ru = "Файлы", en = "Files" }

[module]
name = "files"
priority = 800

#@ title = { ru = "Кодировки", en = "Encodings" }
[encoding]

#@ title = { ru = "Кодировка новых файлов", en = "New files encoding" }
#@ values = ["utf-8", "utf-8-sig", "windows-1251"]
#@ default = "utf-8"
write_new = "utf-8"

#@ title = { ru = "Сохранять кодировку при перезаписи", en = "Keep encoding on overwrite" }
#@ default = true
auto_detect_overwrite = true

#@ title = { ru = "Дерево в снапшоте", en = "Tree in the snapshot" }
[feed_projection]

#@ title = { ru = "Бюджет дерева", en = "Tree budget" }
#@ type = "size"
#@ unit = "KB"
#@ default = 4096
budget_kb = 4096

#@ title = { ru = "Опрос изменений", en = "Change polling" }
#@ type = "duration"
#@ unit = "ms"
#@ min = 250
#@ default = 2000
poll_ms = 2000

#@ title = { ru = "Блокировки файлов", en = "File locks" }
[locks]

#@ title = { ru = "Политика", en = "Policy" }
#@ type = "variant"
#@ values = ["fair", "priority"]
#@ labels.fair = { ru = "Честная очередь", en = "Fair queue" }
#@ labels.priority = { ru = "По приоритету", en = "By priority" }
#@ fields = "locks.params"
#@ default = "fair"
#@ variants.fair.max_wait_s = { type = "duration", unit = "s", default = 30, title = { ru = "Предел ожидания", en = "Max wait" } }
#@ variants.priority.levels = { default = 3, min = 1, max = 10, title = { ru = "Уровней приоритета", en = "Priority levels" } }
#@ variants.priority.starvation_guard = { default = true, title = { ru = "Защита от голодания", en = "Starvation guard" } }
policy = "fair"

#@ title = { ru = "Параметры политики", en = "Policy parameters" }
[locks.params]
max_wait_s = 30
` },
  { id: 'settings:gui', of: 'module', name: 'settings.toml', path: 'modules/gui/settings.toml',
    title: { ru: 'Интерфейс (GUI)', en: 'Interface (GUI)' }, text: `#@ title = { ru = "Интерфейс (GUI)", en = "Interface (GUI)" }

[module]
name = "gui"
priority = 100

#@ title = { ru = "Сервер", en = "Server" }
[server]

#@ title = { ru = "Порт", en = "Port" }
#@ help.ru = "Порт, на котором GUI ждёт браузер."
#@ help.en = "Port the GUI listens on for the browser."
#@ default = 8080
port = 9090

#@ type = "entities"
#@ title = { ru = "Пользователи", en = "Users" }
#@ item = { ru = "пользователь", en = "user" }
#@ unique = "name"
#@ template.name = { default = "" }
#@ template.token = { type = "secret", default = "" }
[[server.users]]
name = "operator"
token = "enc:v1:41ab…"

#@ title = { ru = "Внешний вид", en = "Appearance" }
[look]

#@ title = { ru = "Цвет GUI-активности", en = "GUI activity color" }
#@ type = "color"
#@ default = "#4169E1"
gui_color = "#4169E1"

#@ title = { ru = "Холст", en = "Canvas" }
[canvas]

#@ title = { ru = "Подсказка навигации на холсте", en = "Navigation hint on the canvas" }
#@ help.ru = "Мелкая полупрозрачная подсказка в левом нижнем углу графа: масштаб, панорама, перелёт к ноде. Открытые окна интерфейса применяют сразу."
#@ help.en = "A small translucent hint in the lower left corner of the graph: zoom, pan, flying to a node. Open interface windows apply it at once."
#@ default = true
nav_hint = true

#@ title = { ru = "Множитель расстояния между связанными агентами", en = "Distance multiplier for linked agents" }
#@ type = "float"
#@ default = 1.2
#@ apply = "hot"
link_len_mul = 1.2

#@ title = { ru = "Размер нод", en = "Node size" }
#@ help.ru = "С каким размером появляются новые ноды в графе. Уже живые не меняются — их размер у каждой свой."
#@ help.en = "The size new nodes appear with in the graph. Live nodes keep their own size."
[nodes]

#@ title = { ru = "Агент: ширина", en = "Agent: width" }
#@ unit = "px"
#@ min = 120
#@ max = 1600
#@ default = 336
agent_w = 336

#@ title = { ru = "Агент: высота", en = "Agent: height" }
#@ unit = "px"
#@ min = 120
#@ max = 1600
#@ default = 485
agent_h = 485

#@ title = { ru = "Тул: ширина", en = "Tool: width" }
#@ unit = "px"
#@ min = 120
#@ max = 1600
#@ default = 220
tool_w = 220

#@ title = { ru = "Тул: высота", en = "Tool: height" }
#@ unit = "px"
#@ min = 120
#@ max = 1600
#@ default = 293
tool_h = 293

#@ title = { ru = "Создание агента", en = "Agent creation" }
[create_agent]

#@ title = { ru = "Первое сообщение, если задача пустая", en = "First message when the task is empty" }
#@ help.ru = "Шаблон рендера ядра: {a|b|c} — каждый раз свой вариант, {{#iif}} — условия (здесь — язык ядра)."
#@ help.en = "Kernel render template: {a|b|c} — a new variant each time, {{#iif}} — conditions (here — the kernel language)."
#@ type = "text"
empty_task = '''{{#iif global.kernel_language
assert = "str.value_in"
values = ["ru"]
}}{Привет!|Ку!|Как дела?}{{else}}{Hi!|Hey!|How are you?}{{/iif}}'''

#@ title = { ru = "Без задачи — пока агентов не больше", en = "No task allowed while agents are at most" }
#@ help.ru = "Живых агентов в зоне этой GUI больше — «Создать агента» просит задачу. Бережёт токены от пустых агентов."
#@ help.en = "More live agents in this GUI's zone — “Create agent” asks for a task. Saves tokens from idle agents."
#@ min = 0
#@ default = 3
empty_max = 3
` },
  { id: 'settings:compress', of: 'module', name: 'settings.toml', path: 'modules/compress/settings.toml',
    title: { ru: 'Сжатие', en: 'Compression' }, text: `# Модуль сжатия ленты. Разметки пока нет.
[module]
name = "compress"

[policies]
default = "balanced"
dir = "policies"

[limits]
min_messages = 12
` },
  { id: 'settings:mcp', of: 'module', name: 'settings.toml', path: 'modules/mcp/settings.toml',
    title: { ru: 'MCP', en: 'MCP' }, icon: GOLD_GEAR, icon_type: 'image/svg+xml', text: `[module]
name = "mcp"
` },
  { id: 'settings:recognizer', of: 'module', name: 'settings.toml', path: 'modules/recognizer/settings.toml',
    title: { ru: 'Распознавание вызовов', en: 'Call recognizer' }, access: false, text: `[module]
name = "recognizer"
` },
];

// Текст файла макета + правки окна → копия настроек той же формы, что у настоящего модуля gui (protocol.md, read_settings)
function shapeOf(n) {
  const m = buildModel(n.text);
  const over = n.over || new Map(), secrets = n.secrets || new Map();
  const settings = [], sections = [];
  if (!m.ok) return { target: n.id.slice('settings:'.length), changed_since_start: false, header: {}, sections, settings };
  const sectionMk = (s) => { const mk = {}; for (const k of ['title', 'help', 'tab', 'collapsed', 'advanced', 'order']) if (s[k] != null && s[k] !== false && !(s[k] && s[k].ref)) mk[k] = s[k]; return mk; };
  const fieldEntry = (f) => {
    const key = dottedKey(f.path);
    if (f.type === 'secret') return { key, path: f.path, markup: f.mk || {}, secret: true, secret_set: secrets.has(key) ? secrets.get(key) : !!f.value };
    const value = over.has(key) ? over.get(key) : (f.value === undefined ? null : f.value);
    const def = f.def === undefined ? null : f.def;
    return { key, path: f.path, markup: f.mk || {}, value, default: def, changed: def === null ? over.has(key) : JSON.stringify(value) !== JSON.stringify(def) };
  };
  (function walk(list) {
    for (const c of list) {
      if (c.kind === 'section') {
        if (!c.root && c.path.length && !c.path.some((p) => p === 'module')) sections.push({ path: c.path, markup: sectionMk(c) });
        walk(c.children);
      } else if (c.kind === 'field') {
        if (c.path[0] === 'module' && c.path.join('.') !== 'module.disabled') continue;
        settings.push(fieldEntry(c));
      } else if (c.kind === 'entities') {
        const key = dottedKey(c.path);
        let value = c.aot ? [] : {};
        for (const e of c.entities) {
          const obj = {};
          for (const f of e.fields) if (f.node) obj[f.key.join('.')] = f.type === 'secret' ? '' : f.value;
          if (c.aot) value.push(obj); else value[e.name] = obj;
        }
        if (over.has(key)) value = over.get(key);
        const markup = { type: 'entities', template: c.template };
        for (const k of ['title', 'help', 'item', 'label', 'unique', 'tab']) if (c[k] != null) markup[k] = c[k];
        const entity_write = { writable: !c.aot, other_fields: !c.aot && !Object.keys(c.template).length,
          fields: Object.fromEntries(Object.entries(c.template).map(([n, field]) => [n, !c.aot && !field.readonly])) };
        settings.push({ key, path: c.path, markup, entity_write, value,
          default: c.def === undefined ? [] : c.def, changed: over.has(key) });
      }
    }
  })(m.page.root.children);
  return { target: n.id.slice('settings:'.length), changed_since_start: !!n.over && n.over.size > 0, header: m.page.mk || {}, sections, settings };
}

// noProvider — провайдер инференса по умолчанию не выбран (как после установки)
export function createMockSettings({ nowUs, noProvider }) {
  const started = nowUs();
  const byId = new Map();
  for (const f of FILES) {
    const text = noProvider && f.id === 'settings:inference'
      ? f.text.replace(DEMO_PROVIDERS, '[providers.demo]\nfamily = "OPENAI_CHAT"\nplacement = "local"\n\n').replace(/^default_provider = ".*"$/m, 'default_provider = ""') : f.text;
    const n = { ...f, text, size: enc.encode(text).length, mtime: started - 3600e6, access: f.access !== false };
    byId.set(f.id, n);
  }
  // один файл изменён после старта системы — «ждёт перезапуска»
  const g = byId.get('settings:gui');
  g.mtime = started + 1;

  const expectOf = (n) => `${n.mtime}:${n.size}`;
  const entryOf = (n) => ({
    id: n.id, parent: ROOT, kind: 'f', name: n.name, size: n.size, ctime: started - 86400e6, mtime: n.mtime, flags: 0,
    role: { kind: 'settings', of: n.of, name: n.id.slice('settings:'.length) },
    title: n.title, path: n.path, pending: n.mtime > started, access: n.access,
    icon: n.icon || null, icon_type: n.icon_type || null,
  });

  return {
    has: (id) => typeof id === 'string' && byId.has(id),
    list() {
      return { status: STATUS.DONE, value: { root: { id: ROOT, kind: 's', name: 'settings' }, files: [...byId.values()].map(entryOf) } };
    },
    readText({ id }) {
      const n = byId.get(id);
      if (!n) return { status: STATUS.REFUSED, reason: 'not_found' };
      if (!n.access) return { status: STATUS.REFUSED, reason: 'denied' };
      return { status: STATUS.DONE, value: { text: n.text, encoding: 'utf-8', newline: '\n', bom: false, mtime: n.mtime, size: n.size, expect: expectOf(n), truncated: false, pending: n.mtime > started } };
    },
    writeText({ id, text, expect }) {
      const n = byId.get(id);
      if (!n) return { status: STATUS.REFUSED, reason: 'not_found' };
      if (!n.access) return { status: STATUS.REFUSED, reason: 'no_right' };
      if (typeof text !== 'string') return { status: STATUS.REFUSED, reason: 'bad_args' };
      if (expect != null && expect !== expectOf(n)) return { status: STATUS.REFUSED, reason: 'changed', value: { mtime: n.mtime, size: n.size, expect: expectOf(n) } };
      n.text = text.replace(/\r\n?/g, '\n');
      n.size = enc.encode(n.text).length;
      n.mtime = Math.max(nowUs(), n.mtime + 1);
      return { status: STATUS.DONE, value: { mtime: n.mtime, size: n.size, expect: expectOf(n) } };
    },
    // значение настройки модуля по пути ('create_agent.empty_task'): правка окна поверх ТЕКУЩЕГО текста файла
    // (оператор мог поправить); файла нет / TOML битый / ключа нет → undefined
    value(id, path) {
      const n = byId.get(id);
      if (n && n.over && n.over.has(path)) return n.over.get(path);
      const r = n ? parseToml(n.text) : null;
      if (!r || !r.ok) return undefined;
      let v = r.data;
      for (const k of path.split('.')) { if (!v || typeof v !== 'object') return undefined; v = v[k]; }
      return v;
    },
    // Копия настроек — как ответ команды read_settings настоящего модуля gui (тул read_settings, full = true):
    // разметка — из текста файла (макет держит текст), правки окна — поверх (over), секреты — только «задан ли»
    read({ target }) {
      const n = byId.get('settings:' + target);
      if (!n) return { status: STATUS.REFUSED, reason: 'bad_settings', text: 'refused: no such module' };
      if (!n.access) return { status: STATUS.REFUSED, reason: 'denied' };
      return { status: STATUS.DONE, value: shapeOf(n) };
    },
    write({ target, changes }) {
      const n = byId.get('settings:' + target);
      if (!n) return { status: STATUS.REFUSED, reason: 'bad_settings' };
      if (!n.access) return { status: STATUS.REFUSED, reason: 'denied' };
      if (!Array.isArray(changes) || !changes.length) return { status: STATUS.REFUSED, reason: 'bad_changes' };
      n.over = n.over || new Map();
      for (const [k, v] of changes) { if (v === null) n.over.delete(k); else n.over.set(k, v); }
      n.mtime = Math.max(nowUs(), n.mtime + 1);
      return { status: STATUS.DONE, text: 'written', value: { settings: shapeOf(n) } };
    },
    writeSecret({ target, field, value }) {
      const n = byId.get('settings:' + target);
      if (!n) return { status: STATUS.REFUSED, reason: 'bad_settings' };
      n.secrets = n.secrets || new Map();
      n.secrets.set(field, !!value);
      return { status: STATUS.DONE, text: value ? 'secret written' : 'secret erased', value: { settings: shapeOf(n) } };
    },
    // стенд: «правка снаружи» — оператор поправил файл руками
    debugTouch(id) {
      const n = byId.get(id);
      if (!n) return false;
      n.text = n.text.replace(/\n*$/, '\n') + `# правка снаружи ${new Date().toLocaleTimeString()}\n`;
      n.size = enc.encode(n.text).length;
      n.mtime = Math.max(nowUs(), n.mtime + 1);
      return true;
    },
  };
}
