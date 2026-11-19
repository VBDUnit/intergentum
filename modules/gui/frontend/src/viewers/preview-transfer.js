// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Байты представления, а не исходника. Общий предел окна и счётчик до накопления всего ответа.
export const previewError = code => Object.assign(new Error(code), { code });

export async function readPreview(response, scope, signal) {
  const reader = response.body?.getReader();
  if (!reader) throw previewError('failed');
  const parts = []; let length = 0;
  try {
    for (;;) {
      if (signal?.aborted) throw previewError('cancelled');
      const { value, done } = await reader.read();
      if (done) break;
      if (value.byteLength > scope.limit - scope.used) throw previewError('too-large');
      scope.used += value.byteLength; length += value.byteLength; parts.push(value);
    }
    const result = new Uint8Array(length);
    let offset = 0;
    for (const part of parts) { result.set(part, offset); offset += part.length; }
    return result.buffer;
  } finally { await reader.cancel().catch(() => {}); reader.releaseLock(); }
}

export function createPreviewTransfers(commands) {
  const config = { transfers: 4, auto_bytes: 16777216, manual_bytes: 67108864,
    window_bytes: 134217728, decoded_bytes: 268435456 };
  const scopes = new Set(), waiting = [];
  let active = 0, reserved = 0, decoded = 0;
  function pump() {
    while (active < config.transfers && waiting.length) {
      const job = waiting.shift();
      if (job.signal.aborted) { job.reject(previewError('cancelled')); continue; }
      active++; job.resolve(() => { active--; pump(); });
    }
  }
  function slot(signal) {
    if (signal.aborted) return Promise.reject(previewError('cancelled'));
    if (waiting.length >= 64) return Promise.reject(previewError('busy'));
    return new Promise((resolve, reject) => {
      const job = { signal, resolve, reject }; waiting.push(job);
      signal.addEventListener('abort', () => {
        const index = waiting.indexOf(job);
        if (index >= 0) { waiting.splice(index, 1); reject(previewError('cancelled')); }
      }, { once: true });
      pump();
    });
  }
  function scope(source) {
    let opening = null, token = null, allowance = 0, memory = 0, manual = false, ended = false, generation = 0;
    const controllers = new Set();
    const parts = new Map();
    let partBytes = 0, describing = null, paused = false;
    const self = { source, used: 0, limit: 0, onLimit: null, onBusy: null, representation: null,
      describe(loader) {
        const mine = generation;
        if (!describing) describing = loader().then(value => {
          if (ended || mine !== generation) throw previewError('cancelled');
          if (!value || value.version !== 1 || !['finite', 'stream'].includes(value.mode)) throw previewError('failed');
          self.representation = value;
          if (value.transfer_bytes != null && (!Number.isSafeInteger(value.transfer_bytes) || value.transfer_bytes < 0)) {
            throw previewError('failed');
          }
          if (value.mode === 'stream') {
            for (const name of ['part_bytes', 'buffer_bytes', 'bytes_per_s']) {
              if (!Number.isSafeInteger(value[name]) || value[name] <= 0) throw previewError('failed');
            }
            if (value.buffer_bytes > self.limit || value.part_bytes > value.buffer_bytes) throw previewError('failed');
          }
          if (value.mode === 'finite' && value.transfer_bytes != null && value.transfer_bytes > self.limit - self.used) {
            self.onLimit?.(value.transfer_bytes); throw previewError('too-large');
          }
          if (value.decoded_bytes != null && (!Number.isSafeInteger(value.decoded_bytes) ||
              value.decoded_bytes < 0 || value.decoded_bytes > config.decoded_bytes)) {
            self.onLimit?.(); throw previewError('too-large');
          }
          return value;
        });
        return describing;
      },
      async beginPart(size, signal) {
        const desc = self.representation;
        if (ended || paused || signal?.aborted) throw previewError('cancelled');
        if (desc?.mode !== 'stream' || !Number.isSafeInteger(size) || size <= 0 || size > desc.part_bytes) throw previewError('bad-request');
        if (parts.size >= 64 || partBytes + size > desc.buffer_bytes) throw previewError('busy');
        const key = {}, mine = generation;
        const part = { limit: size, used: 0, token: null, controller: new AbortController() };
        parts.set(key, part); partBytes += size;
        let lease;
        const abort = () => part.controller.abort();
        signal?.addEventListener('abort', abort, { once: true });
        const deadline = performance.now() + (config.timeout_s || 5) * 1000;
        try {
          lease = await self.open();
          for (let attempt = 0; attempt < 8; attempt++) {
            if (mine !== generation || part.controller.signal.aborted || paused) throw previewError('cancelled');
            const r = await commands.send('content_preview_part_begin', { token: lease, bytes: size });
            if (r.status !== 'done') throw previewError(r.reason || 'failed');
            if (typeof r.value?.part === 'string' && r.value.limit === size) {
              part.token = r.value.part;
              if (mine !== generation || part.controller.signal.aborted || paused) {
                commands.send('content_preview_part_end', { token: lease, part: part.token });
                throw previewError('cancelled');
              }
              parts.delete(key); parts.set(part.token, part); return part;
            }
            const wait = r.value?.wait_ms;
            if (!Number.isSafeInteger(wait) || wait <= 0 || performance.now() + wait > deadline) throw previewError('rate_limited');
            await new Promise((resolve, reject) => {
              const cancel = () => { clearTimeout(timer); reject(previewError('cancelled')); };
              const timer = setTimeout(() => { part.controller.signal.removeEventListener('abort', cancel); resolve(); }, wait);
              part.controller.signal.addEventListener('abort', cancel, { once: true });
            });
          }
          throw previewError('rate_limited');
        } catch (error) {
          if (parts.delete(key)) partBytes -= size;
          throw error;
        } finally { signal?.removeEventListener('abort', abort); }
      },
      releasePart(id) {
        const part = parts.get(id);
        if (!part) return;
        parts.delete(id); partBytes -= part.limit; part.controller.abort();
        if (part.token && token) commands.send('content_preview_part_end', { token, part: part.token });
      },
      pause(value) {
        paused = value;
        if (value && self.representation?.mode === 'stream') {
          generation++;
          for (const id of [...parts.keys()]) self.releasePart(id);
        }
      },
      partCount: () => ({ count: parts.size, bytes: partBytes }),
      async open() {
        if (ended) throw previewError('cancelled');
        if (opening) return opening;
        const mine = generation;
        const requested = manual ? config.manual_bytes : config.auto_bytes;
        if (reserved + requested > config.window_bytes) throw previewError('busy');
        allowance = requested;
        reserved += allowance;
        opening = commands.send('content_preview_begin', { source, manual }).then(r => {
          if (r.status !== 'done') throw previewError(r.reason || 'failed');
          if (typeof r.value?.token !== 'string' || !Number.isSafeInteger(r.value.limit) || r.value.limit <= 0) {
            throw previewError('failed');
          }
          if (mine !== generation || ended) {
            commands.send('content_preview_end', { token: r.value.token }); throw previewError('cancelled');
          }
          token = r.value.token; self.limit = Math.min(allowance, r.value.limit);
          return token;
        }).catch(error => {
          if (mine === generation) {
            reserved -= allowance;
            allowance = 0;
            opening = null;
          }
          throw error;
        });
        return opening;
      },
      reserveMemory(bytes) {
        if (!Number.isSafeInteger(bytes) || bytes < 0 || decoded + bytes - memory > config.decoded_bytes) throw previewError('too-large');
        decoded += bytes - memory; memory = bytes;
      },
      ensureMemory(bytes) {
        if (!Number.isSafeInteger(bytes) || bytes < 0) throw previewError('too-large');
        if (bytes > memory) self.reserveMemory(bytes);
      },
      complete() {
        if (token) commands.send('content_preview_end', { token });
        token = null; reserved += self.used - allowance; allowance = self.used;
      },
      async fetch(url, options = {}, part = null, resultRequest = false) {
        const mine = generation;
        const controller = new AbortController(); controllers.add(controller);
        const abort = () => controller.abort(); options.signal?.addEventListener('abort', abort, { once: true });
        part?.controller.signal.addEventListener('abort', abort, { once: true });
        if (options.signal?.aborted) abort();
        if (part?.controller.signal.aborted) abort();
        let release;
        try {
          const lease = await self.open();
          release = await slot(controller.signal);
          const response = await fetch(url, { ...options, signal: controller.signal,
            headers: { ...options.headers, 'X-Preview': lease, ...(part ? { 'X-Preview-Part': part.token } : {}) } });
          if (!response.ok) throw previewError(({400:'bad-request',403:'no-session',404:'not-found',409:'changed',
            413:'too-large',429:'busy',504:'timeout'})[response.status] || 'failed');
          const payload = await readPreview(response, part || self, controller.signal);
          return { response, payload };
        } catch (error) {
          if (mine === generation && error.code === 'too-large') self.onLimit?.(undefined, resultRequest);
          if (mine === generation && error.code === 'busy') self.onBusy?.();
          throw error;
        } finally {
          release?.(); controllers.delete(controller); options.signal?.removeEventListener('abort', abort);
          part?.controller.signal.removeEventListener('abort', abort);
        }
      },
      close() {
        if (ended) return; ended = true; generation++;
        for (const id of [...parts.keys()]) self.releasePart(id);
        for (const c of controllers) c.abort(); controllers.clear();
        const closed = token ? commands.send('content_preview_end', { token }) : null;
        token = null; reserved -= allowance; allowance = 0; decoded -= memory; memory = 0; scopes.delete(self);
        return closed;
      },
      promote() {
        self.close(); manual = true; ended = false; opening = null; self.used = 0;
        describing = null; self.representation = null; paused = false; scopes.add(self);
      },
    };
    scopes.add(self); return self;
  }
  return { scope, configure(value) { Object.assign(config, value); },
    reset() { for (const item of [...scopes]) item.close(); },
    counts: () => ({ active, queued: waiting.length, reserved, decoded }) };
}
