// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РУЧКА ЗВУКА — в полосе над графом, в группе «вид» перед языком (владелец, 03.11).

   Кнопка-динамик (перечёркнут — выключено); по щелчку под ней — плашка с ползунком громкости −60 … 0 дБ
   (core/sound-level.js: −60 — выключено, по умолчанию). Щелчок вне плашки или Esc — закрыть. Движение ползунка —
   жест человека: браузер разрешает звук. */

import { Slider } from '../../vendor/controls/l4/slider.js';
import { bindAction, inputPort, pointerKey, popupOwner } from '../../vendor/controls/l1/input.js';
import { Registry } from '../core/registry.js';
import { t, Lang } from '../core/lang/index.js';
import { SoundLevel, LEVEL_MIN, LEVEL_MAX, SoundSet } from '../core/sound-level.js';
import { SOUND_THEMES } from '../core/sound-themes.js';
import { iconButton } from './icon-button.js';
import { soundTexts as T } from './texts.js';

export function contributeSoundControl(barKey) {
  Registry.contribute('bar:' + barKey + ':end', { id: 'shell.sound', order: 29.5, render(host) {
    let pop = null, slider = null, owner = null, release = null, panel = null;
    const actions = [];
    const owns = e => popupOwner(owner, e);
    const btn = iconButton('', T.button, e => (pop ? close() : open(pointerKey(e))), 'theme',
      { accept: e => !pop || owns(e), reset: () => close() });
    const syncIcon = () => btn.setIcon(SoundLevel.off() ? 'src/icons/sound-off.svg' : 'src/icons/sound.svg');
    syncIcon();
    const offLevel = SoundLevel.watch(syncIcon);
    host.appendChild(btn);

    const label = (v) => (v <= LEVEL_MIN ? t(T.off) : `${v} ${t(T.db)}`);
    function open(key) {
      owner = key;
      const port = inputPort(document);
      if (key) {
        release = port.popup(key, {
          followTaps: true, focusInside: true,
          contains: target => btn.contains(target) || pop.contains(target),
          close,
          key(e) {
            if (e.type !== 'keydown' || (e.code || e.key) !== 'Escape') return false;
            close(true);
            return true;
          },
        });
        if (!release) { owner = null; return; }
      }
      pop = document.createElement('div');
      pop.className = 'sound-pop';
      const r = btn.getBoundingClientRect();
      pop.style.cssText = `position:fixed;top:${r.bottom + 6}px;left:${Math.max(8, r.left + r.width / 2 - 120)}px;width:240px;z-index:3000;`;
      const head = document.createElement('div');
      head.className = 'sound-pop__head';
      const name = document.createElement('span'); name.textContent = t(T.volume);
      const value = document.createElement('span'); value.className = 'sound-pop__value'; value.textContent = label(SoundLevel.get());
      head.append(name, value);
      const box = document.createElement('div');
      // звуковые темы — списком, со значками (core/sound-themes.js: название, значок, порядок)
      const modes = document.createElement('div'); modes.className = 'sound-pop__sets';
      const paintModes = () => { for (const b of modes.children) b.toggleAttribute('data-on', b.dataset.set === SoundSet.get()); };
      for (const [id, { title: text, icon }] of Object.entries(SOUND_THEMES)) {
        const b = document.createElement('button'); b.type = 'button'; b.dataset.set = id;
        const i = document.createElement('span'); i.className = 'sound-pop__icon';
        i.style.setProperty('--icon', `url("${new URL(`src/icons/${icon}.svg`, document.baseURI).href}")`);
        const l = document.createElement('span'); l.textContent = t(text);
        b.append(i, l);
        actions.push(bindAction(b, () => { SoundSet.set(id); paintModes(); }, () => !!pop, null, {accept: owns}));
        if (key) b.tabIndex = -1;
        modes.appendChild(b);
      }
      paintModes();
      pop.append(head, box, modes);
      document.body.appendChild(pop);
      // Чужое нажатие остаётся на плашке, не доставая ни ползунок, ни граф.
      panel = port?.register(pop, {
        preserveFocus: true, intercept: e => !owns(e), pointerdown: () => false,
      });
      slider = Slider.lease();
      slider.mount(box, { min: LEVEL_MIN, max: LEVEL_MAX, step: 1, value: SoundLevel.get(),
        onInput: (v) => { value.textContent = label(Math.round(v)); SoundLevel.set(v); },
        onChange: (v) => SoundLevel.set(v) });
      if (key) {
        slider.node.tabIndex = -1;
        const block = e => { e.preventDefault(); e.stopPropagation(); };
        pop.addEventListener('pointerdown', block, true);
        pop.addEventListener('keydown', block, true);
      } else {
        document.addEventListener('pointerdown', outside, true);
        document.addEventListener('keydown', esc, true);
      }
    }
    function close(restore = false) {
      if (!pop) return;
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('keydown', esc, true);
      release?.(restore);
      release = owner = null;
      panel?.close();
      panel = null;
      for (const action of actions) action.close();
      actions.length = 0;
      slider.node.tabIndex = 0;
      Slider.release(slider); slider = null;
      pop.remove(); pop = null;
    }
    const outside = (e) => { if (pop && !pop.contains(e.target) && !btn.contains(e.target)) close(); };
    const esc = (e) => { if (e.key === 'Escape') close(); };
    const offLang = Lang.watch(() => close());
    return { destroy() { close(); offLevel(); offLang(); btn.destroy(); } };
  } });
}
