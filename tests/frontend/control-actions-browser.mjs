// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { createInputRouter } from '../../modules/gui/frontend/src/core/input-router.js';
import { setInputPort } from '../../modules/gui/frontend/vendor/controls/l1/input.js';
import { Button } from '../../modules/gui/frontend/vendor/controls/l4/button.js';
import { Toggle } from '../../modules/gui/frontend/vendor/controls/l4/toggle.js';
import { Chip } from '../../modules/gui/frontend/vendor/controls/l4/chip.js';
import { Expander } from '../../modules/gui/frontend/vendor/controls/l4/expander.js';
import { Tabs } from '../../modules/gui/frontend/vendor/controls/l4/tabs.js';
import { Select } from '../../modules/gui/frontend/vendor/controls/l4/select.js';
import { ContextMenu } from '../../modules/gui/frontend/vendor/controls/l4/contextmenu.js';
import { createSidePanel } from '../../modules/gui/frontend/src/panel/side-panel.js';
import { createLayout } from '../../modules/gui/frontend/src/layout/layout.js';
import { Registry } from '../../modules/gui/frontend/src/core/registry.js';
import { contributeLangMenu } from '../../modules/gui/frontend/src/app/lang-menu.js';
import { contributeSoundControl } from '../../modules/gui/frontend/src/app/sound-control.js';
import { contributeWorldPauseBanner } from '../../modules/gui/frontend/src/app/world-pause.js';
import { contributeWorldViewBanner } from '../../modules/gui/frontend/src/app/world-view.js';
import { SoundLevel, SoundSet } from '../../modules/gui/frontend/src/core/sound-level.js';

function check(ok, label) { if (!ok) throw Error(label); }
function send(p, type, target, buttons = 0, button = 0) {
  const box = target.getBoundingClientRect?.();
  const x = box ? box.left + box.width / 2 : target.x;
  const y = box ? box.top + box.height / 2 : target.y;
  return p.send({type, clientX: x, clientY: y, button, buttons});
}
const down = (p, target) => send(p, 'pointerdown', target, 1);
const up = (p, target) => send(p, 'pointerup', target);
const move = (p, target) => send(p, 'pointermove', target);
function click(p, target) { down(p, target); up(p, target); }
const key = (k, code) => k.send({type: 'keydown', code});

function controls(router) {
  const host = document.createElement('div');
  host.style.cssText = 'position:fixed;left:8px;top:8px;width:580px;height:370px;background:white;z-index:9000';
  document.body.appendChild(host);
  const src = router.connect(), p = src.pointer(1), q = src.pointer(2);
  const k = src.keyboard(1);
  k.bind(p);
  const leases = [];
  function add(type, opts, parent = host) {
    const c = type.lease();
    leases.push(() => type.release(c));
    c.mount(parent, opts);
    return c;
  }
  try {
    const log = [];
    const select = name => add(Select, {value: 0, options: [{value: 0, label: name}, {value: 1, label: 'Next'}],
      onChange: v => log.push(name + v)});
    const a = select('First'), b = select('Second');
    b.node.style.marginLeft = '150px';
    const group = add(Expander, {title: 'Group'});
    const toggle = add(Toggle, {label: 'Switch', onToggle: () => log.push('toggle')}, group.body);
    const chip = add(Chip, {label: 'Label', closable: true, onClick: () => log.push('chip'),
      onClose: () => log.push('close')}, group.body);
    let button;
    const tabs = add(Tabs, {tabs: [{id: 'a'}, {id: 'b'}], renderPanel(id, panel) {
      if (id === 'a') button = add(Button, {label: 'Apply', onClick: () => log.push('apply')}, panel);
    }});
    tabs.node.style.height = '110px';
    down(p, toggle.node);
    down(q, chip.closeEl);
    check(router.captures === 2, 'independent actions');
    up(q, chip.closeEl);
    up(p, toggle.node);
    click(p, chip.labelEl);
    check(toggle.hasFocus(p.key) && key(k, 'Space'), 'nonfocusable chip preserves focus');
    check(log.join() === 'close,toggle,chip,toggle', 'chip, close and toggle: ' + log);
    down(p, toggle.node);
    toggle.update({disabled: true});
    toggle.update({disabled: false});
    up(p, toggle.node);
    down(p, toggle.node);
    const head = group.node.querySelector('.ctrl-exp__toggle');
    click(q, head);
    check(group.collapsed && !toggle.hasAnyFocus(), 'hidden group cancels focus');
    check(group.hasFocus(q.key) && getComputedStyle(head).outlineStyle === 'solid', 'logical focus ring');
    click(q, head);
    up(p, toggle.node);
    down(p, button.node);
    click(q, tabs.node.querySelector('[data-id="b"]'));
    check(tabs.active === 'b' && !button.hasAnyFocus(), 'warm panel released focus');
    tabs.setActive('a');
    up(p, button.node);
    down(p, button.node);
    button.update({busy: true});
    button.update({busy: false});
    up(p, button.node);
    check(log.length === 4 && !router.captures, 'late releases on restored controls');

    click(p, a.node);
    click(q, b.node);
    check(a.node.hasAttribute('data-open') && b.node.hasAttribute('data-open'), 'independent selects');
    key(k, 'ArrowDown');
    key(k, 'Enter');
    check(log.at(-1) === 'First1' && b.node.hasAttribute('data-open'), 'keyboard chooses only first');
    click(p, b.panel.children[1]);
    check(log.length === 5 && b.node.hasAttribute('data-open'), 'foreign click cannot select');
    click(q, b.panel.children[1]);
    check(log.at(-1) === 'Second1', 'owner chooses second');
    const touch = device => src.pointer(7, {pointerType: 'touch', device});
    click(touch('screen'), a.node);
    click(touch('other'), a.panel.children[1]);
    check(a.focusedBy().length === 1 && a.hasFocus(p.key) && log.length === 6,
      'touch preserves existing focus and rejects foreign activation');
    click(touch('screen'), a.panel.children[1]);
    check(log.length === 7 && log.at(-1) === 'First1', 'next contact on same device chooses');
    click(touch('screen'), b.node);
    src.close();
    check(!b.node.hasAttribute('data-open') && !router.captures, 'disconnect closes touch popup');
    a.node.click();
    a.panel.children[0].click();
    check(log.at(-1) === 'First0', 'native select');
  } finally {
    src.close();
    for (const release of leases.reverse()) release();
    host.remove();
  }
}

function messages(router) {
  const src = router.connect(), p = src.pointer(1), q = src.pointer(2);
  const k = src.keyboard(1);
  k.bind(p);
  const active = document.activeElement;
  const a = () => feedProbe.rowActionInfo('operator'), b = () => feedProbe.rowActionInfo('agent');
  const del = info => info.bars[0].actions.find(x => x.id === 'delete');
  const outside = {x: 600, y: 5};
  try {
    move(p, a().bubble);
    move(q, a().bubble);
    move(q, b().bubble);
    check(a().bars[0].opacity === 1 && b().bars[0].opacity === 1, 'second hover cannot hide first');
    down(p, del(a()));
    up(p, outside);
    check(!a().confirmation && a().bars[0].opacity === 1, 'focus keeps bar visible after moving away');
    click(p, del(a()));
    click(q, del(b()));
    check(a().confirmation && b().confirmation, 'two independent confirmations');
    click(q, a().confirmation.yes);
    check(a().confirmation && !b().confirmation && !a().confirmed.length, 'foreign confirmation rejected');
    key(k, 'Enter');
    check(!a().confirmation && !a().confirmed.length, 'confirmation defaults to no');
    const edit = a().bars[0].actions.find(x => x.id === 'edit');
    down(q, edit);
    click(p, del(a()));
    check(a().confirmation && !router.captures, 'confirmation cancels held actions');
    key(k, 'Escape');
    up(q, edit);
    check(!a().confirmation && !a().editing && active === document.activeElement, 'escape preserves browser focus');
    const row = feedProbe.actionRow('operator');
    down(p, del(a()));
    row.setLod(1);
    row.setLod(2);
    up(p, del(a()));
    check(!a().confirmation && !router.captures, 'hidden row cancels old press');
    move(p, a().bubble);
    click(p, del(a()));
    check(a().confirmation, 'restored row accepts fresh press');
    row.setPending(true);
    row.setPending(false);
    check(!a().confirmation, 'pending delete closes confirmation');
  } finally { src.close(); }
}

function testPanel(router, host, p, q) {
  const panel = createSidePanel({});
  const answers = [], calls = [];
  panel.defineKind('test', {
    title: id => id,
    onTabClick(id) { calls.push(id); },
    onTabDblClick(id) { calls.push('double-' + id); },
    create(id) {
      const el = document.createElement('div'), button = Button.lease();
      button.mount(el, {label: 'Inside', onClick: () => calls.push('inside')});
      return {el, button, destroy: () => Button.release(button),
        requestClose: id === 'File' ? done => answers.push(done) : null};
    },
  });
  panel.mount(host);
  host.querySelector('.side-panel').style.transition = 'none';
  const labels = () => host.querySelectorAll('.side-panel__tab-label');
  try {
    panel.open('test', 'A', {pin: true});
    panel.open('test', 'B');
    const [a, b] = labels();
    const inner = panel.contentOf('test', 'B').button;
    down(p, inner.node);
    click(q, a);
    click(q, b);
    up(p, inner.node);
    check(calls.join() === 'A,B' && !inner.hasAnyFocus(), 'panel invalidates hidden contents');
    click(p, b);
    check(calls.join() === 'A,B,B' && b.parentNode.hasAttribute('data-preview'), 'no cross-pointer double click');
    click(p, b);
    check(calls.at(-1) === 'double-B' && !b.parentNode.hasAttribute('data-preview'), 'pin by double click');
    down(p, a);
    click(q, host.querySelector('.side-panel__hide'));
    check(!panel.shown && !router.captures, 'hide cancels held tabs');
    panel.show();
    up(p, a);
    check(panel.active.id === 'B', 'stale tab release');
    send(q, 'pointerdown', b, 4, 1);
    send(q, 'pointerup', b, 0, 1);
    check(!panel.has('test', 'B'), 'middle click closes tab');
    panel.open('test', 'File');
    const x = labels()[1].nextElementSibling;
    click(p, x);
    click(q, x);
    answers[0](true);
    check(panel.has('test', 'File'), 'superseded answer ignored');
    answers[1](false);
    answers[1](true);
    check(panel.has('test', 'File'), 'one answer per prompt');
    panel.open('test', 'Later');
    panel.close('test:File');
    panel.open('test', 'File');
    answers[2](true);
    check(panel.has('test', 'File') && !panel.has('test', 'Later'), 'old answer cannot close new file');
    a.click();
    check(panel.active.id === 'A', 'native tab click');
  } finally { panel.destroy(); }
}

async function shell(router) {
  const host = document.createElement('div');
  host.style.cssText = 'position:fixed;left:8px;top:8px;width:580px;height:370px;background:white;z-index:200;display:flex';
  document.body.appendChild(host);
  const src = router.connect(), p = src.pointer(1), q = src.pointer(2);
  const kp = src.keyboard(1), kq = src.keyboard(2);
  kp.bind(p); kq.bind(q);
  const level = SoundLevel.get(), theme = SoundSet.get(), active = document.activeElement;
  const bar = 'input-probe', chosen = [];
  let layout, resumes = 0, leaves = 0, repaint;
  const view = {
    active: null,
    watch(fn) { repaint = fn; return () => { repaint = null; }; },
    async leave() { leaves++; },
  };
  const watch = () => () => {};
  const pop = () => document.querySelector('.sound-pop');
  try {
    testPanel(router, host, p, q);
    Registry.defineView(bar, {factory: () => ({mount() {}, unmount() {}})});
    contributeSoundControl(bar);
    contributeLangMenu(bar, {state: () => null, watch, choose: id => chosen.push(id)});
    contributeWorldPauseBanner(bar, {shown: true, watch, async resume() { resumes++; }});
    contributeWorldViewBanner(bar, view, {watch});
    layout = createLayout(host, {type: 'view', view: bar, bar}, {});
    const resume = host.querySelector('.world-pause-banner__resume');
    down(p, resume);
    down(q, resume);
    up(p, resume);
    await Promise.resolve();
    up(q, resume);
    check(resumes === 1 && !router.captures, 'busy command cancels competing press');
    const back = host.querySelector('.world-view-banner__back');
    view.active = {module: 'recorder', revision: 1};
    repaint();
    down(p, back);
    view.active = {...view.active};
    repaint();
    up(p, back);
    await Promise.resolve();
    check(leaves === 1, 'same published world preserves press');
    down(q, back);
    view.active = {...view.active, revision: 2};
    repaint();
    up(q, back);
    check(leaves === 1 && !router.captures, 'different world cancels press');
    view.active = null;
    repaint();
    const sound = host.querySelector('.shell-btn'), lang = host.querySelector('.shell-btn--text');
    lang.style.marginLeft = '250px';
    click(p, sound);
    click(q, lang);
    check(pop() && ContextMenu.isOpen(q.key), 'independent toolbar popups');
    key(kq, 'Escape');
    check(pop() && !ContextMenu.isOpen(q.key), 'escape routed to language menu');
    const slider = pop().querySelector('.ctrl-slider__groove');
    down(q, slider);
    check(router.captures === 0, 'foreign slider press rejected');
    up(q, slider);
    click(p, slider);
    check(pop() && SoundLevel.get() === -30, 'focus moves inside popup');
    key(kp, 'ArrowRight');
    check(SoundLevel.get() === -29, 'popup forwards keys to slider');
    const mode = pop().querySelector('button:not([data-on])');
    click(q, mode);
    check(SoundSet.get() === theme, 'foreign theme selection rejected');
    click(p, mode);
    check(SoundSet.get() === mode.dataset.set, 'owner chooses theme');
    key(kp, 'Escape');
    check(!pop() && sound.hasAttribute('data-pointer-focus') && active === document.activeElement,
      'escape restores owner without moving native focus');
    const touch = () => src.pointer(3, {pointerType: 'touch'});
    click(touch(), lang);
    const item = [...document.querySelectorAll('.ctrl-ctxmenu__item')].find(el => el.getClientRects().length);
    click(touch(), item);
    check(chosen.length === 1, 'second contact selects language');
    sound.click();
    click(q, sound);
    check(pop(), 'native popup survives foreign click');
    sound.click();
    check(!pop(), 'native close');
    click(p, sound);
    down(p, pop().querySelector('.ctrl-slider__groove'));
    check(router.captures === 1, 'drag before teardown');
    layout.destroy();
    check(!pop() && !router.captures, 'slot teardown closes popup and slider');
  } finally {
    layout?.destroy(); src.close(); host.remove();
    SoundSet.set(theme); SoundLevel.set(level);
  }
}

export function mount() {
  const router = createInputRouter(window);
  setInputPort(document, router.port);
  return {
    controls: () => controls(router),
    messages: () => messages(router),
    shell: () => shell(router),
    dispose() { router.dispose(); setInputPort(document, null); },
  };
}
