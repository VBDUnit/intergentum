// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import {createLinksLayer} from '/static/src/views/graph/links-layer.js';
import {contributeDrawButtons, installLinkDraw} from '/static/src/views/graph/link-draw.js';
import {Registry} from '/static/src/core/registry.js';
import {INTENT} from '/static/src/link/commands.js';
import {KIND, AF} from '/static/src/world/world.js';
import {bindField} from '/static/vendor/controls/l1/field_input.js';

export async function setupLinks({engine, mirror, bodies, ids, refs, frame, pair, center, start, router}) {
  const host = document.querySelector('#graph'), {overlay: ov, draw} = engine;
  await ov.loadDashStyle('link', 'assets/overlay/line-d/line-d-atlas.json', {blurM: 0.5, shadow: {frame: 18}});
  const queries = [], writes = [], replies = [], watchers = new Set(), changes = new Set();
  const watch = set => fn => { set.add(fn); return () => set.delete(fn); };
  const emit = what => { for (const fn of watchers) fn(what); };
  const binding = {nodeOfActivity: id => bodies[ids.indexOf(id)] ?? -1,
    activityOfNode: i => ids[bodies.indexOf(i)], birthOfBody: i => i};
  Object.assign(mirror.A, {kind: ids.map(() => KIND.AGENT), present: [1,1], room: [0,0],
    flags: [AF.ALIVE, AF.ALIVE], meta: [[], []]});
  mirror.watch = watch(changes);
  const links = {
    caps: {drawLinks: true, eraseLinks: true, noteOne: {en: 'default'}, noteTwo: {en: 'mutual'}},
    rights: new Map(), waits: new Map(), watch: watch(watchers), onPulse: () => () => {},
    canWrite(x, y) { return this.rights.get(x)?.targets.includes(y) || false; },
  };
  const grant = (x, y) => { links.rights.set(x, {targets: [y], cross: []}); emit('rights'); };
  let auto = true;
  const commands = {send(type, payload) {
    return new Promise(resolve => {
      if (type === INTENT.LINK_TARGETS) {
        const answer = (activities = ids) => resolve({status: 'done', value: {links: {activities}}});
        queries.push({payload, answer});
        if (auto) answer();
      } else {
        writes.push({type, ...payload});
        replies.push(resolve);
        if (auto) { grant(payload.from, payload.to); resolve({status: 'done'}); }
      }
    });
  }};
  const layer = createLinksLayer(engine, binding, mirror, links, host, () => {}, {has: () => true, watch: () => () => {}});
  const control = installLinkDraw({engine, binding, mirror, links, layer, commands, host});
  const bar = document.body.appendChild(document.createElement('div'));
  bar.style.cssText = 'position:fixed;left:8px;top:380px;display:flex;gap:12px';
  contributeDrawButtons('test', links);
  const buttons = Registry.slot('bar:test:end').map(b => b.render(bar));
  const editors = bodies.map(i => {
    const card = engine.dom.cards.get(i);
    if (!card || card._lod !== 0) throw Error('Card LOD ' + card?._lod);
    const box = card._slot.appendChild(document.createElement('div'));
    box.style.cssText = 'position:absolute;inset:0;display:grid;place-items:center';
    const input = box.appendChild(document.createElement('input'));
    input.style.cssText = 'width:100px;height:24px';
    const surface = bindField({}, box, input, {});
    return {input, box, surface};
  });
  const note = () => document.querySelector('.link-note__input');
  const step = () => { draw.tick(performance.now()); layer.tick(performance.now()); engine.step(1 / 60); };
  let raf;
  function tick() { step(); raf = requestAnimationFrame(tick); }
  tick();
  async function reset(mode) {
    document.activeElement.blur();
    router.reset('view');
    links.rights.clear(); emit('rights');
    await start(mode);
    for (const editor of editors) editor.input.value = '';
    queries.length = writes.length = replies.length = 0;
    for (let n = 0; n < 15; n++) step();
    await frame();
    const [one, two, erase] = [...bar.children].map(center), [left, right] = editors.map(e => center(e.input));
    if (!editors.every(({input}) => document.elementFromPoint(center(input).x, center(input).y) === input)) {
      throw Error('Expected editable slots ' + JSON.stringify({left,right,hit:document.elementFromPoint(left.x,left.y)?.outerHTML.slice(0,200)}));
    }
    return {left, right, one, two, erase};
  }
  function trace() {
    return {queries: queries.map(q => q.payload), writes, note: note()?.value, text: editors.map(e => e.input.value),
      modes: [...draw.tools.values()].filter(t => t.on).length, held: router.captures, pending: layer.debug().pending};
  }
  async function parallel() {
    auto = false;
    const results = [];
    function check(ok, label) {
      if (!ok) throw Error(label + ' ' + JSON.stringify(trace()));
      results.push(label);
    }
    const p = await reset(1), a = globalThis.one, b = pair(2), c = pair(3);
    const drag = (dev, from, to) => { dev.down(from); dev.move(to); };
    const text = (dev, text) => dev.k.send({type:'text', text});
    const enter = dev => { dev.key('Enter'); dev.key('Enter', 'keyup'); };
    const tool = dev => draw.get(dev.p.key);
    a.hit(p.one); b.hit(p.one);
    await frame();
    check(tool(a) && tool(b) && !tool(a).ses && !queries.length, 'Two one-way tools wait for individual presses');
    drag(a, p.left, p.right);
    c.hit(p.right); text(c, 'Tea');
    check(editors[1].input.value === 'Tea' && tool(a).ses && queries.length === 1, 'Typing in the target card while another pointer draws');
    drag(b, p.right, p.left);
    check(tool(a).ses.h !== tool(b).ses.h && queries[1].payload.from === 'right', 'Two captures, source queries and distinct handles');
    const transfer = {};
    engine.dragT.set({allow: [refs[1]]}, transfer);
    engine.dragT.tick(performance.now());
    for (let i = 1; i <= 5; i++) engine.dragT.tick(performance.now() + i * 50);
    check(engine.dom._dimK(bodies[0], false) === 1 && engine.dom._dimK(bodies[1], false) === 1,
      'A palette transfer cannot dim the active link source');
    engine.dragT.set(null, transfer);
    a.up(p.right); b.up(p.left);
    queries[1].answer(['left']);
    await frame();
    const box = note();
    check(box?.value === 'default' && tool(a).ses.wait, 'Second release wins the form while the first still waits');
    text(b, 'Keep me');
    queries[0].answer(['right']);
    await frame();
    check(box === note() && box.value === 'Keep me' && layer.debug().pending === 1 && !tool(a).ses, 'Delayed first reply cannot overwrite a draft or leave a pending line');
    c.hit(center(box)); text(c, 'intruder'); enter(c);
    check(!writes.length && box.value === 'Keep me', 'A foreign pointer and keyboard cannot change or send a note');
    enter(b); enter(b);
    check(writes.length === 1 && writes[0].from === 'right' && writes[0].to === 'left' && writes[0].note === 'Keep me', 'Only the owner can submit, once');
    replies[0]({status:'done'}); await frame();
    check(!note() && !tool(b) && tool(a) && layer.debug().pending === 1, 'Single-use completion leaves the other tool active');
    drag(a, p.right, p.left); a.up(p.left); queries.at(-1).answer();
    await frame();
    check(!note() && writes.length === 1, 'Awaiting the rights update blocks the same operation');
    grant('right', 'left'); await frame();
    check(!layer.debug().pending, 'Only the confirmed operation is cleared');
    b.hit(p.one); await frame();
    drag(a, p.left, p.right); drag(b, p.left, p.right);
    const old = queries.at(-2);
    a.escape(); a.up(p.right);
    check(!tool(a).ses && tool(b).ses && draw._ring.has(bodies[0]), 'Escape on one keyboard keeps the shared source highlighted');
    drag(a, p.left, p.right);
    old.answer(); await frame();
    check(!tool(a).ses.ask.ready && tool(b).ses, 'Old permission reply cannot unlock the next attempt');
    queries.at(-2).answer([]); b.up(p.right);
    a.up(p.right); queries.at(-1).answer([]); await frame();
    check(!note() && writes.length === 1, 'Permission denial on either side of release is inert');
    drag(a, p.left, p.right); a.up(p.right);
    a.p.close(); queries.at(-1).answer(); await frame();
    check(!tool(a) && tool(b) && !note(), 'Disconnect after release discards only the orphaned answer');
    drag(b, p.left, p.right); b.up(p.right);
    router.reset('view'); queries.at(-1).answer(); await frame();
    check(!note() && !tool(b) && !router.captures && writes.length === 1, 'View change closes tools before old requests complete');

    b.hit(p.one); router.reset('view'); await frame();
    check(!tool(b), 'A queued toolbar click cannot activate a tool in the next view');
    const d = pair(4), e = pair(5, {pointerType:'pen', hover:true});
    d.hit(p.two); e.hit(p.erase);
    await frame();
    const two = queries.at(-2), erase = queries.at(-1), count = queries.length;
    check(two.payload.mode === 'two' && erase.payload.mode === 'erase' && !tool(d) && !tool(e),
      'Two-way and eraser permissions requested on entry');
    erase.answer(); two.answer(); await frame();
    check(tool(e) && tool(d) && !tool(e).canFrom(bodies[0]) && tool(d).canFrom(bodies[0]),
      'Reversed entry replies stay with the selected tools');
    drag(d, p.left, p.right); d.up(p.right); await frame();
    check(note()?.value === 'mutual' && queries.length === count, 'Two-way drag uses the entry check and its own template');
    d.escape(); await frame();
    check(!note() && !layer.debug().pending && tool(e), 'Esc in a draft removes the provisional direction only');
    const h = layer.handleOf('right','left');
    const at = ov.screenPointOf(h, 0.5);
    check(at && ov.hitTest(at.x, at.y, false, e.p.key)?.h === h &&
      !ov.hitTest(at.x, at.y, false, d.p.key) && !ov.hitTest(at.x, at.y, false, null),
      'Only the eraser may click an on-screen line');
    const f = pair(6);
    f.hit(p.erase); await frame(); queries.at(-1).answer(); await frame();
    e.hit(at); f.hit(at);
    check(writes.length === 2 && writes.at(-1).type === INTENT.LINK_REMOVE, 'Simultaneous erasers issue a single removal');
    e.hit(p.one); await frame();
    replies.at(-1)({status:'refused', reason:'denied'}); await frame();
    check(tool(e)?.o.ask && tool(f) && ov.isLive(h), 'A late refusal cannot turn off the replacement tool');
    drag(e, p.left, p.right); e.up(p.right);
    e.escape(); queries.at(-1).answer(); await frame();
    check(tool(e) && !tool(e).ses && !note(), 'Escape after release cancels just the pending check');
    drag(e, p.left, p.right); e.escape(); e.up(p.right); e.escape();
    check(!tool(e) && tool(f), 'After cancelling the drag, a second Escape turns off only its tool');
    router.reset('view');
    links.rights.clear(); emit('rights');
    const many = Array.from({length: 15}, (_, i) => pair(10 + i));
    for (const dev of many) dev.hit(p.one);
    await frame();
    const before = queries.length;
    for (const dev of many) drag(dev, p.left, p.right);
    const previews = many.map(dev => tool(dev)?.ses?.h);
    check(router.captures === many.length && new Set(previews).size === many.length &&
      previews.every(h => ov.isLive(h)), 'Fifteen concurrent gestures have independent live previews');
    for (const dev of many) { dev.escape(); dev.up(p.right); dev.p.close(); }
    for (const q of queries.slice(before).reverse()) q.answer();
    await frame();
    check(!router.captures && !draw._ring.size && previews.every(h => !ov.isLive(h)) && !note(),
      'Late replies after fifteen cancellations leave no highlights or pending note');
    const g = pair(7);
    g.hit(p.one); await frame();
    drag(g, p.left, p.right); g.up(p.right);
    mirror.A.sgen[1]++;
    queries.at(-1).answer(); await frame();
    check(!note() && !layer.debug().pending, 'A reused mirror slot cannot become the target of an old release');
    drag(g, p.left, p.right); g.up(p.right);
    queries.at(-1).answer(); await frame();
    check(!!note(), 'Fresh attempt after reuse starts normally');
    mirror.A.sgen[0]++;
    enter(g); await frame();
    check(!note() && writes.length === 2, 'Source generation is checked again on submit');
    drag(g, p.left, p.right); g.up(p.right);
    links.caps.drawLinks = false; emit('caps');
    queries.at(-1).answer(); await frame();
    check(!tool(g) && !note() && !layer.debug().pending, 'Revoking the capability retires pending requests');
    links.caps.drawLinks = true; emit('caps');
    const first = layer.setPending('left', 'right', false), second = layer.setPending('right', 'left', false);
    step();
    check(layer.debug().both === 1, 'Independent pending directions share one visible line');
    layer.clearPending('left', 'right', first); step();
    check(layer.debug().pending === 1 && layer.debug().both === 0 && layer.handleOf('left','right') >= 0,
      'Removing an old stamp preserves the other direction');
    layer.clearPending('right', 'left', second);
    g.hit(p.one); await frame();
    drag(g, p.left, p.right); g.up(p.right);
    const late = queries.at(-1);
    draw.tick(performance.now() + engine.cfg.drawAskTimeoutMs + 1);
    late.answer(); await frame();
    check(!tool(g).ses && !note(), 'Late answer after a permission timeout cannot open a draft');
    drag(g, p.left, p.right); g.up(p.right);
    check(engine.demiurge.kill(bodies[1]), 'A pending link does not prevent target removal');
    step();
    queries.at(-1).answer(); await frame();
    check(!tool(g).ses && !note() && !router.captures && writes.length === 2,
      'Death of the released body before the answer cancels the link');
    return results;
  }
  return {reset, trace, parallel, finish() {
    cancelAnimationFrame(raf); control.destroy(); layer.destroy(); buttons.forEach(b => b.destroy()); bar.remove();
    for (const e of editors) { e.surface.close(); e.box.remove(); }
  }};
}
