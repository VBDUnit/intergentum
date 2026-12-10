// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Тексты ленты. Надписи самой либы (служебные, «Скачать», меню поля ввода) — у либы. */

import { defineTexts } from '../../core/lang/index.js';

export const feedTexts = defineTexts('feed', {
  loadPreview: { en: 'Load preview', ru: 'Загрузить просмотр' },
  placeholder: { en: 'Message…', ru: 'Сообщение…' },
  copyMessage: { en: 'Copy message', ru: 'Копировать сообщение' },
  editMessage: { en: 'Edit message', ru: 'Изменить сообщение' },
  deleteMessage: { en: 'Delete message', ru: 'Удалить сообщение' },
  deleteConfirm: { en: 'Delete this message?', ru: 'Удалить сообщение?' },
  copyFailed: { en: 'The message was not copied: {reason}.', ru: 'Сообщение не скопировано: {reason}.' },
  'reason.clipboard': { en: 'clipboard unavailable', ru: 'буфер обмена недоступен' },
  thinking: { en: 'Thinking', ru: 'Размышление' },   // заголовок складки размышлений модели
  // заголовки спойлеров служебного (chunks.js); {name} — имя роли, навыка, тула
  groupRole: { en: 'Role: {name}', ru: 'Роль: {name}' },
  groupSkill: { en: 'Skill: {name}', ru: 'Навык: {name}' },
  groupOriginals: { en: 'Original content', ru: 'Оригинальное содержимое' },
  // блок вызова тула (строка вызова и ответы под ней, feed-model.js); «…» — ответа ещё нет; имени ещё нет — без имени
  groupCall: { en: 'Tool call {name}', ru: 'Вызов тула {name}' },
  groupCalls: { en: 'Tool calls {name}', ru: 'Вызов тулов {name}' },
  foldRight: { en: 'tool right', ru: 'право на инструмент' },
  foldDeny: { en: 'tool denial', ru: 'запрет на инструмент' },
  foldCall: { en: 'call: {name}', ru: 'вызов: {name}' },
  foldCallAny: { en: 'tool call', ru: 'вызов тула' },
  send: { en: 'Send (Enter)', ru: 'Отправить (Enter)' },
  // кнопка поля, пока агент генерирует (composer-box.js)
  stop: { en: 'Stop generating', ru: 'Остановить генерацию' },
  attachFile: { en: 'Attach…', ru: 'Вложить…' },   // пункт контекстного меню поля ввода
  toEnd: { en: 'To the latest', ru: 'К последним' },   // круглая кнопка «домотать до низа»
  // карточка вложения с просмотрщиком модуля (chunk-types.js): открыть во вкладке справа / скачать
  viewerOpen: { en: 'Open', ru: 'Открыть' },
  viewerDownload: { en: 'Download', ru: 'Скачать' },
  viewerPreparing: { en: 'Preparing preview…', ru: 'Подготовка просмотра…' },
  // не отправлено: {reason} — одна из причин ниже
  notSent: { en: 'Not sent: {reason}.', ru: 'Не отправлено: {reason}.' },
  // цикл отправки (строка над полем ввода, composer-box.js)
  phaseUpload: { en: 'Uploading {done} / {total} · Esc — cancel', ru: 'Загрузка {done} / {total} · Esc — отменить' },
  phaseSend: { en: 'Sending…', ru: 'Отправка…' },
  phaseWait: { en: 'Delivered · the agent is preparing an answer', ru: 'Доставлено · агент готовит ответ' },
  phaseDelivered: { en: 'Delivered', ru: 'Доставлено' },
  // фаза генерации агента после доставки (мета модуля инференса inference.phase); {progress} — « · 45 %» или пусто
  phasePreparing: { en: 'The agent is preparing the request{progress}', ru: 'Агент готовит запрос{progress}' },
  phaseSendingModel: { en: 'Sending to the model{progress}', ru: 'Отправка модели{progress}' },
  phasePrefill: { en: 'The model is reading the context{progress}', ru: 'Модель читает контекст{progress}' },
  phaseRetry: { en: 'The model did not answer — retrying{progress}', ru: 'Модель не ответила — повтор{progress}' },
  phaseQueued: { en: 'Waiting for the model{progress}', ru: 'Ждёт очереди к модели{progress}' },
  // след провала генерации на агенте (generation-failure.js; мета inference.generation_failed); {n} — число попыток
  generationFailed: { en: 'Generation failed', ru: 'Генерация не удалась' },
  generationAttempts: { en: 'attempts: {n}', ru: 'попыток: {n}' },
  // агент генерирует, а лента молчит: заголовок временного блока ленты и подпись его крутилки (writing-ghost.js)
  writingCall: { en: 'Writing a tool call…', ru: 'Пишет вызов тула…' },
  // вложение не загрузилось: {name} — имя файла, {reason} — причина
  uploadFailed: { en: '{name} was not uploaded: {reason}.', ru: '{name} не загрузился: {reason}.' },
  // правка сообщения не прошла (feed-view.js); {reason} — причина
  editFailed: { en: 'The edit did not go through: {reason}.', ru: 'Правка не прошла: {reason}.' },
  deleteFailed: { en: 'The message was not deleted: {reason}.', ru: 'Сообщение не удалено: {reason}.' },
  // причины отказа (коды бекенда и канала команд); незнакомый код — 'reason.other' с текстом бекенда или кодом
  'reason.empty_message': { en: 'the message is empty', ru: 'сообщение пустое' },
  'reason.activity_gone': { en: 'the activity has finished', ru: 'активность уже завершилась' },
  'reason.message_gone': { en: 'the message is no longer there', ru: 'сообщения уже нет' },
  'reason.message_changed': { en: 'the message changed while you were editing — open it again', ru: 'сообщение изменилось, пока вы правили, — откройте заново' },
  'reason.forbidden': { en: 'not allowed for this session', ru: 'этой сессии нельзя' },
  'reason.timeout': { en: 'the backend did not answer', ru: 'бекенд не ответил' },
  'reason.upload_failed': { en: 'an attachment was not uploaded — remove it and attach again', ru: 'вложение не загрузилось — уберите его и прикрепите заново' },
  'reason.upload_missing': { en: 'the backend no longer has an attachment — attach it again', ru: 'вложения у бекенда больше нет — прикрепите заново' },
  'reason.upload_too_large': { en: 'the file is too large', ru: 'файл слишком большой' },
  'reason.world_view': { en: 'the window shows a module world, not the live one', ru: 'окно показывает мир модуля, а не живой' },
  'reason.other': { en: '{text}', ru: '{text}' },
});
