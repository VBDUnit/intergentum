// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ТОЧКА ВХОДА.

   Порядок важен:
   1. Часы — первыми: они регистрируются в фазе 'apply' Ticker'а библиотеки и должны идти в кадре раньше всех.
   2. Шина — сразу после (подписчик часов с order 0). Тема — до первой отрисовки (ставит data-theme на корень).
   3. Регистрация представлений в реестре; контур 1 (воркер + зеркало модели) и запуск источника кадров.
   4. Оболочка: раскладка из реестра по дереву панелей + кнопки управления ею в шапках.

   Движок графа к этому моменту уже загружен классическими скриптами в index.html (window.Intergentum.graph). */

import { createToolViews } from '../views/graph/tool-views.js';
import { createModuleViewers, setModuleViewers } from '../viewers/module-viewers.js';
import { defineViewerKind } from '../viewers/viewer-kind.js';
import { Clock } from '../core/clock.js';
import { createInputRouter } from '../core/input-router.js';
import { Tooltip } from '../../vendor/controls/l4/tooltip.js';
import { setInputPort } from '../../vendor/controls/l1/input.js';
import { Bus } from '../core/bus.js';
import { Theme } from '../core/theme.js';
import { Registry } from '../core/registry.js';
import { APP } from '../core/app-name.js';
import { createShell } from './shell.js';
import { openBrowserTab, takeToken, takeWindowCamera } from './browser-window.js';
import { createWindowClock, contributeHeaderClock } from './window-clock.js';
import { Lang, T } from '../core/lang/index.js';
import { defineLanguages } from '../lang/index.js';
import { contributeLangMenu } from './lang-menu.js';
import { contributeSoundControl } from './sound-control.js';
import { createLangKernel } from './lang-kernel.js';
import { followLanguageInControls } from './lang-controls.js';
import { createCommands } from '../link/commands.js';
import { createGraphView } from '../views/graph/graph-view.js';
import { contributeGraphCommands } from '../views/graph/graph-commands.js';
import { createPlaceholderView } from '../views/placeholder/placeholder-view.js';
import { createClockStatsView } from '../views/placeholder/clock-stats-view.js';
import { defaultLayout } from './default-layout.js';
import { createMirror } from '../mirror/mirror.js';
import { createFeedModels } from '../views/feed/feed-models.js';
import { createActivityColors } from '../views/activity-color.js';
import { createSidePanel } from '../panel/side-panel.js';
import { createLinksState } from '../links/links-state.js';
import { createMessageReach } from '../links/message-reach.js';
import { contributeDrawButtons } from '../views/graph/link-draw.js';
import { defineActivityKind } from '../panel/activity-kind.js';
import { createActivityMenu } from '../panel/activity-menu.js';
import { createActivityCatalog } from '../activity-settings/catalog.js';
import { createMenuCatalog } from '../activity-menu/menu-catalog.js';
import { defineActivitySettingsKind } from '../activity-settings/activity-settings-kind.js';
import { createSettingsFocus } from '../activity-settings/settings-focus.js';
import { createEnded } from '../mirror/ended.js';
import { createStreamView, STREAM_TITLE } from '../views/console/stream-view.js';
import { createJournalView, JOURNAL_TITLE } from '../views/console/journal-view.js';
import { createInspectorView, INSPECTOR_TITLE } from '../views/console/inspector-view.js';
import { createRecView, REC_TITLE } from '../views/console/rec-view.js';
import { createPalettesState } from '../palettes/palettes-state.js';
import { definePaletteKind, contributePaletteButtons } from '../palettes/palette-kind.js';
import { createCustomTabs, defineCustomTabKind, contributeCustomTabButtons } from '../custom-tabs/custom-tabs.js';
import { createFilesMenu } from '../files/files-menu.js';
import { sayByeOnClose } from './bye.js';
import { createWorldView, contributeWorldViewBanner } from './world-view.js';
import { createWorldPause, contributeWorldPauseBanner } from './world-pause.js';
import { startRoleTitles } from '../views/feed/role-titles.js';
import { contributeLinkBanner } from './link-banner.js';
import { CLOCK_TITLE } from '../views/placeholder/clock-stats-view.js';
import { createActivityTreeView } from '../views/activities/activity-tree-view.js';
import { createFilesView } from '../views/files/files-view.js';
import { createFilesState } from '../files/files-state.js';
import { defineFileKind } from '../panel/file-kind.js';

// Заголовки — ключами текстов (T): строку получает раскладка при рисовании. Приборы консоли — для разработки, не
// переводятся: их заголовки — обычные строки из модулей приборов.
Registry.defineView('graph', { title: T('graph.title'), shape: 'cold', factory: createGraphView });
Registry.defineView('placeholder', { title: T('placeholder.panel'), shape: 'cold', factory: createPlaceholderView });
Registry.defineView('activity-tree', { title: T('activities.title'), shape: 'cold', factory: createActivityTreeView });
Registry.defineView('files', { title: T('files.title'), shape: 'cold', factory: createFilesView });
Registry.defineView('clock-stats', { title: CLOCK_TITLE, shape: 'cold', factory: createClockStatsView });
Registry.defineView('inst-stream', { title: STREAM_TITLE, shape: 'cold', factory: createStreamView });
Registry.defineView('inst-journal', { title: JOURNAL_TITLE, shape: 'cold', factory: createJournalView });
Registry.defineView('inst-inspector', { title: INSPECTOR_TITLE, shape: 'cold', factory: createInspectorView });
Registry.defineView('inst-rec', { title: REC_TITLE, shape: 'cold', factory: createRecView });

// Контур 1: ядро в воркере и зеркало модели в главном потоке. Источник по умолчанию — настоящий бекенд (страницу отдал
// сервер модуля gui: в адресе есть токен); без токена (стенд, открыт как файл) — макет потока. Переключить — прибор
// консоли «Поток».
const mirror = createMirror();
const initialCamera = takeWindowCamera();
const pageToken = takeToken();
// fsBudget — бюджет дерева файлов в снапшоте макета: у ядра по умолчанию 4 МБ, у макета 64 КБ — чтобы обрезка была видна
const MOCK_SOURCE = { kind: 'mock', scenario: 'calm', streaming: 'changed', seed: 1992, periodMs: 100, fsBudget: 64 * 1024 };
mirror.backendSource = pageToken ? { kind: 'backend', origin: location.origin, token: pageToken } : null;
mirror.mockSource = MOCK_SOURCE;
mirror.start(mirror.backendSource || MOCK_SOURCE);

document.title = APP.title;
const root = document.getElementById('app');
Clock.bindInput(root);
const input = createInputRouter(window, () => Clock.wake(), Tooltip.track);
setInputPort(document, input.port);
mirror.watch(ch => { if (ch.world || ch.resets) input.reset(ch.world ? 'world' : 'history'); });
defineLanguages();                   // языки интерфейса — до всего, что рисует надписи (тексты фич регистрируются импортом)
followLanguageInControls();          // тексты либы контролов — на языке интерфейса
contributeGraphCommands('main');      // кнопки «общий план» и «упорядочить всё» — до сборки раскладки
// Канал команд бекенду (намерения пользователя; 078 — в воркере).
const commands = createCommands(mirror);
const windowClock = createWindowClock(mirror, commands);
contributeHeaderClock('main', windowClock);
// «пока» бекенду при закрытии страницы; плашка «нет связи с бекендом»
sayByeOnClose(mirror);
contributeLinkBanner('main', mirror);
// окно показывает мир модуля вместо живого: плашка с надписью и кнопкой модуля, действия над миром — отказ
const worldView = createWorldView(mirror, commands);
worldView.watch(() => input.reset('view'));
const links = createLinksState(mirror, commands);    // связи: кто кому может писать, ожидания, импульсы
contributeWorldViewBanner('main', worldView, links);
startRoleTitles(mirror, commands);
const worldPause = createWorldPause(mirror, commands, worldView);
contributeWorldPauseBanner('main', worldPause);
// виды нод тулов от модулей (.gui/tool_views): реестр из hello — слушать с самого начала
mirror.toolViews = createToolViews(mirror);
// просмотрщики модулей (.gui/viewers): реестр из hello — окно файлов открывает ими документы, картинки, архивы
setModuleViewers(createModuleViewers(mirror, commands));
const reach = createMessageReach(mirror, commands);  // кому может писать GUI — «Написать всем»
const colors = createActivityColors(mirror);          // цвета активностей: мета gui.color или подобранный (activity-color.js)
const feeds = createFeedModels(mirror, commands, colors);     // ленты активностей: одна модель на активность для всех мест показа
contributeDrawButtons('main', links);   // режим рисования связей: две кнопки (видны, если бекенд разрешил)
const panel = createSidePanel({ mirror, feeds, commands });   // правая панель поверх графа
const ended = createEnded(mirror);                     // кто когда завершил работу (вкладка умершей активности)
// настройки активности — вкладки от модулей
const activityCatalog = createActivityCatalog(mirror, commands);
defineActivitySettingsKind(panel, { mirror, commands, colors, catalog: activityCatalog });
const settingsFocus = createSettingsFocus(panel);           // чьи настройки открыты — одно место (открыть, шина settingsOf)
const openSettings = (id) => settingsFocus.open(id);
// «Настройки…» у поля-ссылки на активность во вкладке (тип activity) и у вкладки модуля (api.openActivitySettings)
Bus.on('activitySettings', (p) => { if (p && p.id && mirror.byId.has(p.id)) openSettings(p.id); });
defineActivityKind(panel, { mirror, feeds, commands, ended, colors, openSettings });
const menuCatalog = createMenuCatalog(mirror, commands);   // пункты меню активности от модулей
const activityMenu = createActivityMenu(panel, mirror, { openSettings, menuCatalog });
// палитры модулей: кнопки в полосе, вкладка палитры, бросок на ноду — цель графа
const palettes = createPalettesState(mirror, commands);
definePaletteKind(panel, palettes);
contributePaletteButtons('main', panel, palettes);
// вкладки модулей (.gui/custom_tabs): кнопки за палитрами, вкладка — код модуля, модель — состояние модуля в кадрах
const files = createFilesState(mirror, commands);       // дерево файлов: слепок из кадров + живое уточнение
const filesMenu = createFilesMenu(mirror, commands, files);   // правый щелчок по записи дерева: свои пункты и модулей
// мир модуля вместо живого — дерево файлов слепком из его кадров (без уточнений; момента gui не знает)
worldView.watch((spec) => { if (files.live === !!spec) files.setLive(!spec); });
if (worldView.active) files.setLive(false);
defineFileKind(panel, { files, commands });
const customTabs = createCustomTabs(mirror, commands);
// шестерёнка вкладки модуля — его настройки (вкладка файла «settings:<модуль>»)
defineCustomTabKind(panel, customTabs, mirror, { openSettings: (module) => panel.open('file', 'settings:' + module) });
defineViewerKind(panel);   // вложение из ленты — просмотрщиком модуля во вкладке справа
contributeCustomTabButtons('main', panel, customTabs, mirror, worldView);
// Язык: по умолчанию — язык ядра (kernel_language); выбор пользователя — переключатель, просьба ядру — команда.
const langKernel = createLangKernel(mirror, commands);
contributeLangMenu('main', langKernel);
contributeSoundControl('main');
const openTab = mirror.backendSource ? (camera) => openBrowserTab(mirror.backendSource, camera) : null;
const shell = createShell(root, defaultLayout(), { mirror, feeds, commands, panel, activityMenu, filesMenu, links, reach, files, colors, palettes,
  windowClock, openTab, initialCamera, inputPort: input.port }, { left: 'left', bottom: 'console', bottomTabs: 'console-tabs', mainBar: 'main' });

// Для отладки из консоли браузера.
window.__app = { Clock, Bus, Registry, Theme, Lang, shell, layout: shell.layout, mirror, commands, langKernel, feeds, panel, activityMenu, links, reach, ended, files, colors, palettes, customTabs, worldView, worldPause };
