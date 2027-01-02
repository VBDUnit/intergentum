// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Только тестовая оснастка. До навигации занимаем ровно адрес пробы. При занятом порте
// запуск прекращается, браузер ни при каких условиях не должен проверять чужой процесс.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { setTimeout as sleep } from 'node:timers/promises';

const marker = 'private-test-marker';
const hello = JSON.stringify({ type: 'server.info.notify.M2A', version: '4.7.9', protocol_version: '1.0.5',
  systemId: marker, name: marker });
const versions = 'версия 4.7.9 · протокол 1.0.5';

// Короткие тестовые кадры от сервера без маски, без сжатия.
function frame(text, opcode = 1) {
  const b = Buffer.from(text);
  const length = b.length < 126 ? [b.length] : [126, b.length >> 8, b.length & 255];
  return Buffer.concat([Buffer.from([128 + opcode, ...length]), b]);
}

async function until(read, reason) {
  const end = Date.now() + 8000;
  while (!await read()) {
    if (Date.now() > end) throw Error(reason);
    await sleep(20);
  }
}

export async function openProbeTest(origin) {
  const sockets = new Set();
  let payload = null, attempts = 0, unexpected = 0;
  const server = createServer((request, response) => {
    unexpected++;
    response.writeHead(404).end();
  });
  server.on('upgrade', (request, socket) => {
    if (request.headers.origin !== origin || request.url !== '/' || request.headers.authorization ||
        request.headers.referer || request.headers['x-token'] || request.headers['x-session']) {
      unexpected++;
      socket.destroy();
      return;
    }
    attempts++;
    sockets.add(socket);
    socket.on('close', () => sockets.delete(socket));
    socket.on('error', () => socket.destroy());
    const accept = createHash('sha1').update(request.headers['sec-websocket-key'] +
      '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
    socket.write('HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n' +
      'Sec-WebSocket-Accept: ' + accept + '\r\n\r\n');
    const sentClose = payload && (payload[0] & 15) === 8;
    if (payload) socket.write(payload);
    let reply = Buffer.alloc(0);
    socket.on('data', data => {
      // Со стороны браузера допустим единственный кадр закрытия с маской.
      reply = Buffer.concat([reply, data]);
      if (reply.length < 2) return;
      const length = reply[1] & 127;
      if (reply[0] !== 0x88 || !(reply[1] & 128) || length > 125 || reply.length > 6 + length) {
        unexpected++;
        socket.destroy();
      } else if (reply.length === 6 + length) {
        socket.end(sentClose ? undefined : frame('', 8));
      }
    });
  });
  server.listen(41001, '127.0.0.1');
  await once(server, 'listening');

  async function run(command, initial, results) {
    let tab = initial;
    const evaluate = async expression => {
      const out = await command('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true}, tab);
      if (out.exceptionDetails) throw Error(out.exceptionDetails.exception?.description);
      return out.result.value;
    };
    const tap = async id => {
      const pt = await evaluate(`(() => {
        const node = document.getElementById('${id}');
        node.scrollIntoView({block: 'center'});
        const r = node.getBoundingClientRect();
        return {x:r.x+r.width/2, y:r.y+r.height/2};
      })()`);
      for (const [type, buttons] of [['mousePressed', 1], ['mouseReleased', 0]]) {
        await command('Input.dispatchMouseEvent', {...pt, type, button:'left', buttons, clickCount:1}, tab);
      }
    };
    const shown = async status => {
      await until(() => evaluate("!document.getElementById('probe').disabled"), 'No probe status ' + status);
      const message = await evaluate("document.getElementById('probeStatus').textContent");
      assert.ok(message.includes(status), 'Expected ' + status + ', got ' + message);
      await until(() => !sockets.size, 'Socket left open');
      assert.equal(unexpected, 0);
      assert.equal(await evaluate(`document.body.textContent.includes('${marker}')`), false);
    };
    const check = async (data, status) => {
      payload = data;
      const before = attempts;
      await tap('probe');
      await shown(status);
      assert.equal(attempts, before + 1);
    };
    await command('Page.bringToFront', {}, tab);
    await evaluate("document.getElementById('probe').click()");
    assert.equal(await evaluate("document.getElementById('probeStatus').dataset.state"), undefined);
    assert.equal(attempts, 0);
    await check(frame(hello), versions);
    // grantPermissions отклоняет все разрешения, не указанные в списке.
    await command('Browser.grantPermissions', {origin, permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite']});
    await tap('copy');
    await until(() => evaluate("document.getElementById('copyStatus').textContent.includes('Скопировано')"), 'Copy failed');
    const report = await evaluate('navigator.clipboard.readText()');
    assert.match(report, /greeting  version=4\.7\.9  protocol_version=1\.0\.5/);
    assert.doesNotMatch(report, /private-test-marker|systemId|127\.0\.0\.1/);
    if (await evaluate(`navigator.permissions.query({name:'loopback-network'}).then(p => p.state === 'denied', () => false)`)) {
      await tap('probe');
      await shown('(blocked)');
      assert.equal(attempts, 1);
      results.push('denied loopback permission prevents connection');
    }
    await command('Browser.resetPermissions');
    await tap('clear');
    assert.equal(await evaluate("document.getElementById('copy').disabled"), true);
    results.push('only trusted button connects, only validated versions on screen and clipboard');

    await check(frame(hello.replace('4.7.9', marker)), 'invalid_version');
    await check(frame(hello.slice(0, -1) + ',"ver\\u0073ion":"1.0.0"}'), '(invalid)');
    await check(frame('{'), '(invalid)');
    await check(frame('Ж'.repeat(4100)), '(limit)');
    await check(frame(marker, 2), '(unexpected)');
    await check(frame(Buffer.concat([Buffer.from([3, 232]), Buffer.from(marker)]), 8), '(closed)');
    const unsolicited = ['keyboard.key.notify.M2A', 'pointer.motion.notify.M2A', 'pointer.button.notify.M2A']
      .map(type => frame(JSON.stringify({type, hwid: marker, button: 1, key: marker})));
    for (const message of unsolicited) {
      await check(message, '(unexpected)');
    }
    // Уведомления могли прийти в том же чтении, что и первое сообщение.
    await check(Buffer.concat([frame(hello), ...unsolicited]), versions);
    assert.equal(await evaluate('document.querySelector("#active").textContent'), '0');
    assert.equal(await evaluate('document.querySelector("#firstRelease").textContent'), '—');
    await check(null, 'timeout');
    results.push('rejects unsolicited input, binary, duplicate keys, invalid versions and oversized text, timeout closes');

    payload = null;
    const before = attempts;
    await tap('probe');
    await until(() => sockets.size === 1, 'Expected one active check');
    const other = await command('Target.createTarget', {url: origin + '/tests/frontend/input-lab.html'});
    tab = (await command('Target.attachToTarget', {targetId: other.targetId, flatten:true})).sessionId;
    await command('Page.bringToFront', {}, tab);
    await until(() => evaluate("document.hasFocus() && document.querySelector('#probe:enabled') !== null"), 'No second page');
    await until(() => !sockets.size, 'Blur did not close the first check');
    assert.equal(attempts, before + 1);
    // Держим блокировку второй вкладкой для проверки гонки. Первая не должна
    // подключиться автоматически ни при возврате фокуса, ни при освобождении.
    await evaluate(`new Promise(resolve => {
      navigator.locks.request('intergentum.input.probe', () => new Promise(() => resolve(true)));
    })`);
    tab = initial;
    await command('Page.bringToFront', {}, tab);
    await shown('cancelled');
    await tap('probe');
    await shown('busy');
    await command('Target.closeTarget', {targetId:other.targetId});
    await until(() => evaluate("navigator.locks.query().then(l => !l.held.length && !l.pending.length)"), 'Stale lock');
    assert.equal(attempts, before + 1);
    await check(frame(hello), versions);
    results.push('two tabs, focus loss releases connection, no queued or automatic retry, explicit restart');
  }

  return {run, close() {
    for (const socket of sockets) socket.destroy();
    server.close();
  }};
}
