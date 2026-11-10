// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* «ГЕНЕРАЦИЯ НЕ УДАЛАСЬ» — своё сообщение места показа в хвосте ленты агента (письмо головной 10.11, трасса stable).

   Модуль инференса, когда генерацию оставил совсем (окончательный отказ провайдера или исчерпанные повторы), ставит
   агенту полулокальную мету `inference.generation_failed` — словарь `kind` (вид сбоя), `provider`, `model`, `attempts`,
   `detail` (начало ответа провайдера) — и снимает её удачной генерацией. В ленту агента инференс намеренно ничего не
   пишет: новое сообщение снова позвало бы генерацию, и при мёртвом провайдере вышел бы круг. Окно показывает след
   своим сообщением (local-tail.js): модель ленты о нём не знает, в ядро ничего не уходит.

   Мета поменялась — сообщение заменяется (новый след — новое сообщение на том же месте), снята — уходит. Сообщение
   стоит после «Пишет вызов тула…» (тот — первым из своих). */

/* tail — свой хвост; failureOf(id) → словарь следа | null; make(id, след) → сообщение; lang() — язык окна (сменился —
   текст пересобирается: хозяин зовёт sync на смене языка). */
export function createFailureNote({ tail, failureOf, make, lang = () => '' }) {
  let act = null, note = null, sig = '';

  function sync() {
    const failure = act ? failureOf(act) : null;
    const next = failure ? [lang(), failure.kind, failure.provider, failure.model, failure.attempts, failure.detail].map(String).join('\u0000') : '';
    if (next === sig) return;
    if (note) { tail.drop(note); note = null; }
    sig = next;
    if (failure) { note = make(act, failure); tail.add(note); }
  }

  return {
    get note() { return note; },
    bind(id) { act = id; sig = ''; note = null; sync(); },
    /* Место показа отдаёт ленту: хвост и Feed чистит хозяин. */
    unbind() { act = null; note = null; sig = ''; },
    /* Мета активности могла смениться. */
    sync,
  };
}

/* Текст следа: «Генерация не удалась: вид — поставщик · модель, попыток N.» и начало ответа провайдера отдельной
   строкой. labels — { title, attempts } на языке окна. */
export function failureText(failure, labels) {
  const where = [failure.provider, failure.model].filter((x) => typeof x === 'string' && x).join(' · ');
  const parts = [typeof failure.kind === 'string' && failure.kind ? failure.kind : null, where || null].filter(Boolean);
  let line = labels.title + (parts.length ? ': ' + parts.join(' — ') : '');
  const attempts = Number(failure.attempts);
  if (Number.isFinite(attempts) && attempts > 0) line += ', ' + labels.attempts.replace('{n}', String(attempts));
  line += '.';
  const detail = typeof failure.detail === 'string' ? failure.detail.trim() : '';
  return detail ? line + '\n' + detail : line;
}
