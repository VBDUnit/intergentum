// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Знак автора и карточка «О системе» в экранном слое графа. */

import { bindAction, inputPort, pointerKey, popupOwner } from '../../vendor/controls/l1/input.js';
import { APP } from '../core/app-name.js';
import { bindAttr, bindText } from '../core/lang/index.js';
import { vbdAboutTexts as AT } from './texts.js';

const NS = 'http://www.w3.org/2000/svg';
const CONTOURS = [
  'M25 25l950 0 0 490-950 0 0-490zM0 540l1000 0 0-540-1000 0 0 540z',
  'M77 73l846 0 0 394-846 0 0-394zM52 491l896 0 0-442-896 0 0 442z',
  'M483 390l-38 0 0-108 62 0c8 0 16 1 23 3 11 3 25 12 29 24 4 10 4 16 4 28 0 12-1 19-6 27-4 8-10 11-17 16-7 4-18 6-25 '
    + '8-9 1-21 2-32 2zM501 257l-56 0 0-105 50 0c22 0 50 8 57 33 2 7 2 26 1 35-1 12-6 21-16 28-11 7-22 9-36 9zM411 414l71 '
    + '0c15 0 29-1 42-3 6-1 12-3 18-5 2-1 5-2 8-3 7-3 15-7 21-12l3-3c12-10 19-26 19-43 0-13 2-27-2-39-3-9-8-16-14-22-10-8-'
    + '28-17-40-17 1-1 7-2 10-3 12-4 24-12 31-23 0-1 0-1 1-2 3-6 5-15 5-22 0-20 2-36-8-53-7-12-14-17-25-23-2-1-4-2-6-3-9-4-'
    + '20-7-30-8-5-1-12-2-18-2l-86 0 0 286z',
  'M750 389l-42 0 0-236 47 0c16 0 26 2 39 7 2 0 3 1 4 2l16 10c14 9 18 22 23 37 5 20 4 51 4 74 0 23-1 43-11 63-2 4-4 8-7 '
    + '11-9 12-17 18-32 24-11 5-29 8-41 8zM675 414l70 0c20 0 38-3 53-8 4-1 8-3 11-4 6-3 9-5 15-8 7-5 11-8 17-15 5-5 10-12 '
    + '14-19 1-1 1-2 2-3 1-1 2-3 3-5 0-2 1-3 2-5 6-16 10-34 10-52l0-56c0-29-10-60-30-80l-5-5c-4-3-5-5-10-8-5-3-13-7-19-9-6-3-'
    + '13-5-21-6-8-2-17-3-25-3l-87 0 0 286z',
  'M214 414l42 0 3-9c7-20 13-42 20-62 4-12 8-24 12-36 4-12 7-24 11-36 4-12 8-24 12-36 4-12 7-23 11-35 2-6 4-12 6-18 2-6 '
    + '4-12 6-18 1-7 6-19 8-27l3-9-32 0c-25 80-54 162-76 243 0 2-5 14-5 16-1-1-1-2-1-4l-9-28c-7-18-13-38-19-56l-5-17c-1-3-'
    + '2-5-3-8-9-27-17-54-26-81l-8-24c-1-6-12-37-13-41l-32 0 6 18c2 6 4 12 6 18l35 107c8 24 16 47 24 71 4 12 8 24 12 36 2 6 '
    + '4 12 6 18l5 13c0 2 1 3 1 5z',
];

const SHOW_MS = 360, HIDE_MS = 700;
// При линейной оси времени первая половина — t², вторая — 2t−t².
const SPEED_UP = 'cubic-bezier(.333333, 0, .666667, .333333)';
const SLOW_DOWN = 'cubic-bezier(.333333, .666667, .666667, 1)';
let serial = 0;

function svgElement(tag, attrs) {
  const el = document.createElementNS(NS, tag);
  for (const [name, value] of Object.entries(attrs)) el.setAttribute(name, value);
  return el;
}

function artwork(id) {
  const outline = id + '-outline', mask = id + '-mask', sheen = id + '-sheen';
  const svg = svgElement('svg', { viewBox: '0 0 1000 540', 'aria-hidden': 'true', class: 'vbd-mark__art' });
  const defs = svgElement('defs', {});
  const contours = svgElement('g', { id: outline, 'fill-rule': 'evenodd' });
  for (const d of CONTOURS) contours.append(svgElement('path', { d }));
  const stencil = svgElement('mask', { id: mask, x: '0', y: '0', width: '1000', height: '540', maskUnits: 'userSpaceOnUse' });
  stencil.append(svgElement('use', { href: '#' + outline, fill: '#fff' }));
  const gradient = svgElement('linearGradient', { id: sheen, x1: '0%', y1: '60%', x2: '100%', y2: '40%' });
  for (const [offset, opacity] of [['0%', '0'], ['50%', '1'], ['100%', '0']]) {
    gradient.append(svgElement('stop', { offset, 'stop-color': 'white', 'stop-opacity': opacity }));
  }
  defs.append(contours, stencil, gradient);
  const sweep = svgElement('g', { mask: 'url(#' + mask + ')' });
  sweep.append(svgElement('rect', { x: '-480', width: '480', height: '540',
    fill: 'url(#' + sheen + ')', class: 'vbd-mark__sweep' }));
  svg.append(defs, svgElement('use', { href: '#' + outline, fill: 'currentColor' }), sweep);
  return svg;
}

export function installVbdMark(overlay, mirror) {
  const id = 'vbd-about-' + ++serial;
  const host = document.createElement('div');
  host.className = 'vbd-mark';
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'vbd-mark__button';
  button.setAttribute('aria-controls', id);
  button.setAttribute('aria-expanded', 'false');
  bindAttr(button, 'aria-label', AT.title, { name: APP.title });
  const glow = document.createElement('span');
  glow.className = 'vbd-mark__glow';
  glow.setAttribute('aria-hidden', 'true');
  const art = artwork(id);
  button.append(glow, art);

  const card = document.createElement('section');
  card.id = id;
  card.className = 'vbd-about';
  card.hidden = true;
  bindAttr(card, 'aria-label', AT.title, { name: APP.title });
  const title = document.createElement('h2');
  title.textContent = APP.title;
  const version = document.createElement('p');
  version.className = 'vbd-about__version';
  version.hidden = true;
  const offVersion = mirror?.watchKernelVersion?.((value) => {
    version.hidden = !value;
    if (value) bindText(version, AT.version, { version: value });
  });
  const subtitle = document.createElement('p');
  subtitle.className = 'vbd-about__subtitle';
  bindText(subtitle, AT.subtitle);
  const author = document.createElement('p');
  bindText(author, AT.author);
  const city = document.createElement('p');
  bindText(city, AT.city);
  const sheet = document.createElement('div');
  sheet.className = 'vbd-about__sheet';
  sheet.append(title, version, subtitle, author, city);
  card.append(sheet);
  for (const email of ['vbdunit@yandex.ru', 'vbdunit@gmail.com']) {
    const link = document.createElement('a');
    link.href = 'mailto:' + email;
    link.textContent = email;
    sheet.append(link);
  }
  host.append(button, card);
  overlay.append(host);

  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  let expanded = false, generation = 0, sliding = null, closeOnLeave = false;

  const port = inputPort(document);
  let owner = null, release;
  function slide(show, done) {
    const wasHidden = card.hidden;
    card.hidden = false;
    const travel = card.offsetWidth + 50;
    const from = wasHidden ? travel : new DOMMatrixReadOnly(getComputedStyle(card).transform).m41;
    const to = show ? 0 : travel;
    sliding?.cancel();
    sliding = null;
    const translate = (px) => `translateX(${px}px)`;
    card.style.transform = translate(to);
    if (reducedMotion.matches || Math.abs(to - from) < 0.5) { done(); return; }
    const animation = card.animate([
      { transform: translate(from), easing: SPEED_UP },
      { transform: translate((from + to) / 2), easing: SLOW_DOWN },
      { transform: translate(to) },
    ], { duration: show ? SHOW_MS : HIDE_MS });
    sliding = animation;
    animation.onfinish = () => {
      if (sliding !== animation) return;
      sliding = null;
      done();
    };
  }

  function close({ restoreFocus = false, immediate = false } = {}) {
    if (!expanded && !immediate) return;
    expanded = false;
    generation++;
    button.setAttribute('aria-expanded', 'false');
    host.removeAttribute('data-turned');
    host.removeAttribute('data-shine');
    card.inert = true;
    document.removeEventListener('pointerdown', outside, true);
    document.removeEventListener('keydown', escape, true);
    release?.(restoreFocus);
    release = null;
    if (restoreFocus && !owner) button.focus();
    owner = null;
    if (immediate || card.hidden) {
      sliding?.cancel();
      sliding = null;
      card.hidden = true;
    } else {
      slide(false, () => { card.hidden = true; });
    }
  }
  function outside(event) { if (!host.contains(event.target)) close(); }
  function escape(event) {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();
    close({ restoreFocus: true });
  }
  async function open(event) {
    owner = pointerKey(event);
    if (owner) {
      release = port.popup(owner, {
        followTaps: true, contains: n => host.contains(n), close: () => close(),
        key(e) { if (e.type === 'keydown') escape(e); return e.defaultPrevented; },
      });
      if (!release) { owner = null; return; }
    }
    expanded = true;
    const current = ++generation;
    closeOnLeave = event.pointerType !== 'touch'
      && (event.detail !== 0 || host.hasAttribute('data-hover'));
    button.setAttribute('aria-expanded', 'true');
    if (!owner) document.addEventListener('pointerdown', outside, true);
    if (!owner) document.addEventListener('keydown', escape, true);
    host.setAttribute('data-turned', '');
    const turn = art.getAnimations().find(animation => animation.transitionProperty === 'transform');
    if (turn) {
      try { await turn.finished; } catch { return; } // закрытие отменило поворот
    }
    if (current !== generation) return;
    card.inert = false;
    slide(true, () => {
      if (current === generation && !reducedMotion.matches) host.setAttribute('data-shine', '');
    });
  }
  const action = bindAction(button, event => {
    if (expanded) close();
    else open(event);
  }, () => true, null, { accept: e => !expanded || popupOwner(owner, e), reset: () => close({immediate: true}) });
  const hover = new Set();
  function pointerenter(event) {
    if (event.pointerType === 'touch') return;
    hover.add(event.pointerId);
    host.setAttribute('data-hover', '');
    if (expanded && popupOwner(owner, event)) closeOnLeave = true;
  }
  function pointerleave(event) {
    if (event.pointerType === 'touch' || (event.relatedTarget instanceof Node && host.contains(event.relatedTarget))) return;
    hover.delete(event.pointerId);
    if (!hover.size) host.removeAttribute('data-hover');
    if (closeOnLeave && popupOwner(owner, event)) close();
  }
  const observe = port?.register(host, {observe: true, pointerenter, pointerleave, reset: () => hover.clear()});
  host.addEventListener('pointerenter', pointerenter);
  host.addEventListener('pointerleave', pointerleave);

  function hide() {
    action.cancel('hidden');
    hover.clear();
    host.removeAttribute('data-hover');
    close({ immediate: true });
  }
  return { hide, destroy() { offVersion?.(); hide(); observe?.close(); action.close(); host.remove(); } };
}
