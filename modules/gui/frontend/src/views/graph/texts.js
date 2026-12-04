// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Тексты графа и содержимого нод.
   Подписи самих нод — не здесь: это данные (от бекенда — саммари и имя тула, Р-3). */

import { defineTexts } from '../../core/lang/index.js';

export const graphTexts = defineTexts('graph', {
  title:    { en: 'Graph', ru: 'Граф' },
  overview: { en: 'Overview', ru: 'Общий план' },
  // заголовок ноды агента: {id} — короткое имя активности (первое слово id), как в дереве (владелец, 19.10.2026)
  agentKind: { en: 'Agent {id}', ru: 'Агент {id}' },
  // Shift — оторванные ноды не трогать (патч 32 движка)
  // ориентация укладки (патч 33): что это и какая сейчас (владелец, 15.10.2026); по щелчку — другая, граф упорядочивается
  orientToDown:  { en: 'Where to place subagents: to the right of their parent or below it. Now: to the right\nClick to switch — the graph will be rearranged',
                   ru: 'Как располагать субагентов: справа от родителя или под ним. Сейчас: справа\nЩелчок — переключить, граф упорядочится заново' },
  orientToRight: { en: 'Where to place subagents: to the right of their parent or below it. Now: below\nClick to switch — the graph will be rearranged',
                   ru: 'Как располагать субагентов: справа от родителя или под ним. Сейчас: внизу\nЩелчок — переключить, граф упорядочится заново' },
  arrange:  { en: 'Arrange all, including nodes not aligned with their parent\nShift+click — leave those where they are', ru: 'Упорядочить всё, включая ноды, которые не выравниваются относительно родителя\nShift+щелчок — их оставить на месте' },
});

export const zoomTexts = defineTexts('graphZoom', {
  in: { en: 'Zoom in', ru: 'Приблизить' },
  out: { en: 'Zoom out', ru: 'Отдалить' },
});

// приветственная плашка GUI-ноды
export const guiTexts = defineTexts('gui', {
  hello:       { en: 'Hello!', ru: 'Привет!' },
  task:        { en: 'What shall we do?', ru: 'Что будем делать?' },
  attach:      { en: 'Attach a file', ru: 'Прикрепить файл' },
  createAgent: { en: 'Create agent', ru: 'Создать агента' },
  // провайдер инференса по умолчанию не выбран — плашка просит выбрать
  enterKey: { en: 'Enter key', ru: 'Задать ключ' },
  'provider.key': { en: '{name} needs an API key.', ru: 'Для подключения {name} нужен ключ.' },
  'provider.restart': { en: 'Restart Intergentum to apply {name}.', ru: 'Перезапустите Intergentum, чтобы применить настройки {name}.' },
  'provider.disabled': { en: '{name} is disabled.', ru: 'Провайдер {name} выключен.' },
  'provider.missing': { en: 'The default provider “{name}” has no entry. Select a connection under “Default provider” and save.', ru: 'Для провайдера по умолчанию «{name}» нет карточки. Выберите подключение в поле «Провайдер по умолчанию» и сохраните настройки.' },
  'provider.binding': { en: 'The credential binding for {name} is unavailable.', ru: 'Привязка ключа для {name} недоступна.' },
  retryStatus: { en: 'Check again', ru: 'Проверить ещё раз' },
  'statusError.timeout': { en: 'Intergentum timed out while reading the provider status.', ru: 'Intergentum не успел ответить на запрос статуса провайдера.' },
  'statusError.no_session': { en: 'The GUI session is disconnected. Waiting to reconnect.', ru: 'Сессия GUI прервалась. Ждём восстановления связи с Intergentum.' },
  'statusError.session_changed': { en: 'The GUI session changed.', ru: 'Сессия GUI сменилась во время запроса статуса.' },
  'statusError.transport': { en: 'Lost the connection to Intergentum while reading the provider status.', ru: 'Во время запроса статуса прервалась связь с Intergentum.' },
  'statusError.no_function': { en: 'The inference module is unavailable in this session.', ru: 'В этой сессии недоступна функция статуса модуля инференса.' },
  'provider.unknown': { en: 'Could not read the provider status ({reason}).', ru: 'Не удалось получить статус провайдера ({reason}).' },
  providerChoiceFailed: { en: 'Could not select provider: {reason}', ru: 'Не удалось выбрать провайдера: {reason}' },
  chooseProvider: { en: 'To let agents think, choose an inference provider', ru: 'Чтобы агенты могли думать, выберите провайдера инференса' },
  cloudProvider: { en: 'Cloud provider', ru: 'Облачный провайдер' },
  configureProviders: { en: 'Configure providers', ru: 'Настроить провайдеров' },
  'reason.no_provider': { en: 'no such provider', ru: 'такого провайдера нет' },
  // агентов уже много — пустой старт нельзя: просьба, не ошибка
  enterTask: { en: 'Enter a task for the agent', ru: 'Введите задачу для агента' },
  // «Написать всем»: {n} — сколько получателей
  writeAll: { en: 'Write to all ({n})', ru: 'Написать всем ({n})' },
  notSent: { en: 'Not sent: {reason}.', ru: 'Не отправлено: {reason}.' },
  // часть получателей не получила; кому — подсказкой
  sentPart: { en: 'Delivered to {sent} of {total}', ru: 'Доставлено {sent} из {total}' },
  // агент не создан: {reason} — одна из причин ниже
  notCreated: { en: 'Agent not created: {reason}.', ru: 'Агент не создан: {reason}.' },
  // подсказка выключенной «Создать агента»: у GUI нет права на тул создания агента
  noCreateRight: { en: 'This interface has no right to create agents', ru: 'У этого интерфейса нет права создавать агентов' },
  removeFile: { en: 'Remove', ru: 'Убрать' },
  // вложение не загрузилось: {name} — имя файла, {reason} — причина
  uploadFailed: { en: '{name} was not uploaded: {reason}.', ru: '{name} не загрузился: {reason}.' },
  'reason.upload_missing': { en: 'the backend no longer has an attachment — attach it again', ru: 'вложения у бекенда больше нет — прикрепите заново' },
  'reason.upload_too_large': { en: 'the file is too large', ru: 'файл слишком большой' },
  'reason.empty_task': { en: 'the task is empty', ru: 'задача пустая' },
  'reason.no_gui': { en: 'the GUI session has finished', ru: 'сессия GUI завершилась' },
  'reason.bad_empty_task': { en: 'the first-message template in the GUI settings is broken', ru: 'шаблон первого сообщения в настройках GUI битый' },
  'reason.empty_message': { en: 'the message is empty', ru: 'сообщение пустое' },
  'reason.no_right': { en: 'no right to write', ru: 'нет права писать' },
  'reason.activity_gone': { en: 'the recipient has finished', ru: 'получатель завершил работу' },
  'reason.timeout': { en: 'the backend did not answer', ru: 'бекенд не ответил' },
  'reason.other': { en: '{text}', ru: '{text}' },
});

// бросок элемента палитры на ноду: реплики у курсора
// подсказка навигации в левом нижнем углу графа (nav-hint.js) — по строке
export const navHintTexts = defineTexts('navHint', {
  line: {
    en: 'Mouse wheel - zoom, drag with the left or middle button - pan, double-click a node - fly to it, plus and minus keys - zoom, you can hold Space while dragging or resizing a node',
    ru: 'Колёсико мыши - масштаб, перетаскивание левой или средней кнопкой - панорама, двойной щелчок по ноде - приблизиться к ней, клавиши плюс и минус - масштаб, можно зажать пробел во время перетаскивания или ресайза ноды',
  },
});

export const dropTexts = defineTexts('drop', {
  no:      { en: 'Cannot drop here', ru: 'Сюда нельзя' },
  already: { en: 'Already there', ru: 'Уже есть' },
  failed:  { en: 'Did not work: {reason}', ru: 'Не вышло: {reason}' },
  noFiles: { en: 'Files cannot be attached here now', ru: 'Сюда сейчас файлы не вложить' },
});

// режиссёр камеры (views/graph/director.js): кнопка и субтитры — на языке интерфейса; {a}, {b} — подписи активностей
export const directorTexts = defineTexts('director', {
  button: { en: 'Director: the camera watches the work of agents and tools on its own\nTurns off if you move the camera',
            ru: 'Режиссёр: камера сама обозревает работу агентов и тулов\nВыключается, если сдвинуть камеру' },
  // в мире одна активность — GUI
  guiOnly:  { en: 'The system is waiting for the user', ru: 'Система ждёт пользователя' },
  // мир был из одной активности — родилась новая (первый новенький)
  bornAgent: { en: '{a} is born', ru: 'Родился {a}' },
  bornTool:  { en: 'The {a} tool is launched', ru: 'Запущен тул {a}' },
  solo:     { en: '{a} is at work', ru: '{a} — в работе' },
  soloIdle: { en: '{a} is idle for now', ru: '{a} пока ничего не делает' },
  soloTool: { en: '{a} calls {tool}', ru: '{a} вызывает {tool}' },
  // тул агента задался вопросом к человеку (значок «вопрос» меты внимания — ask_user) и ждёт ответа
  ask:      { en: '{a} has a question and waits for the user to answer', ru: '{a} задался вопросом и ждёт ответа пользователя' },
  dialog:   { en: '{a} and {b} are talking', ru: '{a} и {b} переписываются' },
  brood:    { en: '{a} hands out tasks — new agents: {n}', ru: '{a} раздаёт задачи — новых агентов: {n}' },
  crowd:    { en: 'Busy room — active agents: {n}', ru: 'Оживление в комнате — активных агентов: {n}' },
  overview: { en: 'Overview', ru: 'Общий план' },
  calm:     { en: 'All quiet', ru: 'Всё тихо' },
  // герой плана завершился, пока его показывали (владелец, 21.10.2026)
  gone:     { en: 'Oh — {a} is already done', ru: 'А нет, {a} уже всё' },
  wait:     { en: '{a} is waiting for {b}', ru: '{a} ждёт: {b}' },
  link:     { en: '{a} and {b} are linked — they may write to each other', ru: '{a} и {b} связаны — могут писать друг другу' },
});

// вид ноды тула (tool-views.js): переключатель «вид / чат»
export const toolViewTexts = defineTexts('toolView', {
  toChat: { en: 'Chat', ru: 'Чат' },
  toView: { en: 'View', ru: 'Вид' },
  toChatHint: { en: 'Show the tool feed as a chat', ru: 'Показать ленту тула чатом' },
  toViewHint: { en: 'Show the tool view', ru: 'Показать вид тула' },
});

// внимание к ноде (attention.js, тул set_attention): подсказка значка у края экрана
export const attentionTexts = defineTexts('attention', {
  marker: { en: '{name} asks for attention', ru: '{name} просит внимания' },
});
