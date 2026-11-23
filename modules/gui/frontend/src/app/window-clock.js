// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Одни часы на окно. Время браузера — местное, время сервера сверяется через намерение GUI.

import { bindText, Lang } from '../core/lang/index.js';
import { Registry } from '../core/registry.js';
import { INTENT } from '../link/commands.js';
import { windowClockTexts as TT } from './texts.js';

const MINUTE = 60_000;
const byMinute = ms => Math.floor(ms / MINUTE);
const minuteOfDay = min => ((min % 1440) + 1440) % 1440;
const pad = n => String(n).padStart(2, '0');
export function clockDigits(minute, format) {
  const local = minuteOfDay(minute), hour = Math.floor(local / 60), min = pad(local % 60);
  return format === '24h' ? `${pad(hour)}:${min}` : `${hour % 12 || 12}:${min} ${hour < 12 ? 'AM' : 'PM'}`;
}
const hourChanged = (previous, current) => previous !== null && previous + 1 === current && current % 60 === 0;
const nextMinute = ms => MINUTE - ms % MINUTE;

function lane(root, name) {
  const row = document.createElement('span');
  row.className = 'window-clock__lane';
  const label = document.createElement('span');
  label.className = 'window-clock__label';
  bindText(label, TT[name]);
  const face = document.createElement('span');
  face.className = 'window-clock__face';
  const digits = document.createElement('time');
  const flare = document.createElement('span');
  flare.className = 'window-clock__flare';
  flare.setAttribute('aria-hidden', 'true');
  face.append(digits, flare);
  row.append(label, face);
  root.append(row);
  let textFx, flareFx, flashed = null;
  function cancel() { textFx?.cancel(); flareFx?.cancel(); }
  return {
    paint(minute, format, labelled, flash) {
      row.hidden = minute === null;
      if (row.hidden) { cancel(); return; }
      label.hidden = !labelled;
      const shown = clockDigits(minute, format);
      if (digits.textContent !== shown) digits.textContent = shown;
      digits.dateTime = clockDigits(minute, '24h');
      if (!flash || minute === flashed) return;
      flashed = minute;
      cancel();
      const light = document.documentElement.dataset.theme === 'light';
      const motion = !matchMedia('(prefers-reduced-motion: reduce)').matches;
      textFx = digits.animate([{ color: light ? '#fff' : '#000' }, { color: 'inherit' }], { duration: 480, easing: 'ease-out' });
      flareFx = flare.animate([{ transform: `scale(${motion ? 3 : 1})`, opacity: 1 },
        { transform: 'scale(1)', opacity: 0 }], { duration: 620, easing: 'ease-out' });
    },
    cancel,
  };
}

export function createWindowClock(mirror, commands, {
  wall = () => Date.now(), monotonic = () => performance.now(),
  offset = ms => -new Date(ms).getTimezoneOffset() * MINUTE,
} = {}) {
  const faces = new Set();
  let settings = { header: true, plate: false, format: 'auto', flash: true };
  let session = null, pending = null, server = null, sampleAt = 0, timer = 0, serverLanguage = null;
  let prevHere = null, prevServer = null;
  const active = face => face.shown && settings[face.place] && !document.hidden;
  const haveFaces = () => [...faces].some(active);
  const backend = () => session && mirror.sourceCfg?.kind !== 'mock';

  function draw(allowFlash) {
    const local = wall();
    const here = local + offset(local);
    const remote = server && backend() ? server.local + (monotonic() - server.at) : null;
    const localMinute = byMinute(here);
    const serverMinute = remote === null ? null : byMinute(remote);
    const dual = serverMinute !== null && minuteOfDay(serverMinute) !== minuteOfDay(localMinute);
    const systemLanguage = (backend() && serverLanguage) || Lang.backend() || navigator.language;
    const format = settings.format === 'auto' ? (systemLanguage.slice(0, 2).toLowerCase() === 'ru' ? '24h' : '12h') : settings.format;
    const animate = allowFlash && settings.flash;
    for (const face of faces) {
      face.el.hidden = !active(face);
      if (face.el.hidden) { face.here.cancel(); face.server.cancel(); continue; }
      face.el.toggleAttribute('data-dual', dual);
      face.here.paint(localMinute, format, dual, animate && hourChanged(prevHere, localMinute));
      face.server.paint(dual ? serverMinute : null, format, dual, animate && hourChanged(prevServer, serverMinute));
    }
    prevHere = localMinute;
    prevServer = serverMinute;
    return Math.min(nextMinute(here), remote === null ? Infinity : nextMinute(remote));
  }

  async function sample() {
    const ticket = pending = { session };
    const sent = monotonic();
    sampleAt = sent + MINUTE;
    try {
      const result = await commands.send(INTENT.CLOCK_SAMPLE);
      if (pending !== ticket || ticket.session !== session || !backend() || !haveFaces()) return;
      if (result.status === 'done' && Number.isSafeInteger(result.value?.local_ms)) {
        server = { local: result.value.local_ms, at: (sent + monotonic()) / 2 };
      }
    } finally {
      if (pending === ticket) { pending = null; tick(); }
    }
  }
  function tick(flash = true) {
    clearTimeout(timer);
    const delay = draw(flash);
    if (!haveFaces()) { prevHere = prevServer = null; return; }
    const now = monotonic();
    if (backend() && !pending && now >= sampleAt) void sample().catch(error => console.warn('[clock]', error.message));
    timer = setTimeout(tick, Math.max(20, Math.min(delay, backend() && !pending ? sampleAt - now : Infinity)));
  }
  const refresh = () => { sampleAt = 0; tick(false); };
  const offNotice = mirror.listen('notice', ({ kind, value }) => {
    if (kind === 'hello' && value?.session !== session) {
      session = value?.session || null;
      pending = server = null;
      serverLanguage = null;
      sampleAt = 0;
    }
    if ((kind === 'hello' || kind === 'system') && typeof value?.kernel_language === 'string') serverLanguage = value.kernel_language;
    const look = kind === 'hello' ? value?.look : kind === 'look' ? value : null;
    if (look?.clock) settings = look.clock;
    if (kind === 'hello' || look?.clock || kind === 'system') tick(false);
  });
  const offLang = Lang.watch(() => tick(false));
  document.addEventListener('visibilitychange', refresh);
  window.addEventListener('focus', refresh);

  return {
    mount(host, place, shown = true) {
      const el = document.createElement('span');
      el.className = 'window-clock window-clock--' + place;
      const face = { el, place, shown, here: lane(el, 'here'), server: lane(el, 'server') };
      host.append(el);
      faces.add(face);
      tick(false);
      return {
        setShown(value) { if (value !== face.shown) { face.shown = value; tick(false); } },
        destroy() { faces.delete(face); face.here.cancel(); face.server.cancel(); el.remove(); tick(false); },
      };
    },
    destroy() {
      clearTimeout(timer);
      faces.clear();
      pending = null;
      offNotice(); offLang();
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('focus', refresh);
    },
  };
}

export function contributeHeaderClock(bar, clock) {
  Registry.contribute('bar:' + bar + ':end', {
    id: 'window.clock', order: -10, render(host) { return clock.mount(host, 'header'); },
  });
}
