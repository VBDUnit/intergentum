// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Тексты ленты. Надписи самой либы (служебные, «Скачать», меню поля ввода) — у либы. */

import { defineTexts } from '../../core/lang/index.js';

export const feedTexts = defineTexts('feed', {
  placeholder: { en: 'Message…', ru: 'Сообщение…' },
  thinking: { en: 'Thinking', ru: 'Размышление' },   // заголовок складки размышлений модели
  send: { en: 'Send (Enter)', ru: 'Отправить (Enter)' },
  attachFile: { en: 'Attach…', ru: 'Вложить…' },   // пункт контекстного меню поля ввода
  toEnd: { en: 'To the latest', ru: 'К последним' },   // круглая кнопка «домотать до низа»
  // не отправлено: {reason} — одна из причин ниже
  notSent: { en: 'Not sent: {reason}.', ru: 'Не отправлено: {reason}.' },
  // вложение не загрузилось: {name} — имя файла, {reason} — причина
  uploadFailed: { en: '{name} was not uploaded: {reason}.', ru: '{name} не загрузился: {reason}.' },
  // причины отказа (коды бекенда и канала команд); незнакомый код — 'reason.other' с текстом бекенда или кодом
  'reason.empty_message': { en: 'the message is empty', ru: 'сообщение пустое' },
  'reason.activity_gone': { en: 'the activity has finished', ru: 'активность уже завершилась' },
  'reason.forbidden': { en: 'not allowed for this session', ru: 'этой сессии нельзя' },
  'reason.timeout': { en: 'the backend did not answer', ru: 'бекенд не ответил' },
  'reason.upload_failed': { en: 'an attachment was not uploaded — remove it and attach again', ru: 'вложение не загрузилось — уберите его и прикрепите заново' },
  'reason.upload_missing': { en: 'the backend no longer has an attachment — attach it again', ru: 'вложения у бекенда больше нет — прикрепите заново' },
  'reason.upload_too_large': { en: 'the file is too large', ru: 'файл слишком большой' },
  'reason.other': { en: '{text}', ru: '{text}' },
});
