// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Байты представления, а не исходника. Общий предел окна и счётчик до накопления всего ответа.
import { contentError as previewError, createCapacity, retryWhenAvailable } from './capacity.js';

export { previewError };

export async function readPreview(response, scope, signal) {
  const reader = response.body?.getReader();
  if (!reader) throw previewError('failed');
  const parts = []; let length = 0;
  try {
    for (;;) {
      if (signal?.aborted) throw previewError('cancelled');
      const { value, done } = await reader.read();
      if (signal?.aborted) throw previewError('cancelled');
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

export function createPreviewTransfers(commands, serverCapacity = createCapacity()) {
  const config = { transfers: 4, auto_bytes: 16777216, manual_bytes: 67108864,
    window_bytes: 134217728, decoded_bytes: 268435456 };
  const scopes = new Set(), waiting = [];
  const transferCapacity = createCapacity(), byteCapacity = createCapacity(), memoryCapacity = createCapacity();
  let evictUnused = null;
  let active = 0, reserved = 0, decoded = 0;
  function pump() {
    while (active < config.transfers && waiting.length) {
      const job = waiting.shift();
      job.signal.removeEventListener('abort', job.abort);
      active++;
      job.resolve(() => { active--; pump(); transferCapacity.release(); });
    }
  }
  function slot(signal) {
    if (signal.aborted) return Promise.reject(previewError('cancelled'));
    if (waiting.length >= 64) return Promise.reject(previewError('busy', transferCapacity));
    return new Promise((resolve, reject) => {
      const job = { signal, resolve, abort() {
        waiting.splice(waiting.indexOf(job), 1);
        reject(previewError('cancelled'));
        transferCapacity.release();
      } };
      waiting.push(job);
      signal.addEventListener('abort', job.abort, { once: true });
      pump();
    });
  }
  function releaseBytes(bytes) {
    if (bytes <= 0) return;
    reserved -= bytes;
    byteCapacity.release();
  }
  function scope(source, entry = null) {
    let opening = null, token = null, allowance = 0, memory = 0, manual = false, ended = false, generation = 0;
    let address = source, addressClosing = null;
    let descriptor = null;
    let lifetime = new AbortController();
    const parts = new Map();
    let partBytes = 0, describing = null, paused = false;
    const signalFor = signal => signal ? AbortSignal.any([lifetime.signal, signal]) : lifetime.signal;
    const self = { source, used: 0, limit: 0, onLimit: null, representation: null,
      get address() { return address; },
      signalFor,
      readdress(next) {
        if (next === address) return addressClosing;
        if (ended) throw previewError('cancelled');
        for (const id of [...parts.keys()]) self.releasePart(id);
        const old = token;
        const pending = opening;
        opening = token = null;
        address = next;
        descriptor = null;
        self.used = 0; self.limit = 0;
        releaseBytes(allowance); allowance = 0;
        const closing = old ? commands.send('content_preview_end', { token: old }) : pending;
        if (closing) {
          const barrier = Promise.allSettled([closing, addressClosing]).then(() => {
            if (addressClosing === barrier) addressClosing = null;
          });
          addressClosing = barrier;
        }
        return addressClosing;
      },
      describeLease(loader) {
        if (!descriptor) {
          const pending = loader().catch(error => {
            if (descriptor === pending) descriptor = null;
            throw error;
          });
          descriptor = pending;
        }
        return descriptor;
      },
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
          lease = await retryWhenAvailable([byteCapacity, serverCapacity], signalFor(part.controller.signal), self.open);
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
        if (value === paused) return;
        paused = value;
        if (value && self.representation?.mode === 'stream') {
          generation++;
          for (const id of [...parts.keys()]) self.releasePart(id);
        }
      },
      partCount: () => ({ count: parts.size, bytes: partBytes }),
      async open() {
        if (ended) throw previewError('cancelled');
        if (token) return token;
        if (opening) return opening;
        const signal = lifetime.signal;
        const requestedAddress = address;
        const limits = entry?.preview_limits;
        const requested = limits
          ? (manual ? limits[1] : Math.min(limits[0], config.window_bytes))
          : (manual ? config.manual_bytes : config.auto_bytes);
        const window = manual && limits ? Math.max(config.window_bytes, requested) : config.window_bytes;
        if (requested > window) throw previewError('too-large');
        if (reserved + requested > window) evictUnused?.();
        if (reserved + requested > window) throw previewError('busy', byteCapacity);
        reserved += requested;
        let granted = false;
        const args = { source: requestedAddress, manual };
        if (limits) args.viewer = entry.viewer;
        const pending = commands.send('content_preview_begin', args).then(async r => {
          if (r.status !== 'done') throw previewError(r.reason || 'failed', r.reason === 'busy' ? serverCapacity : undefined);
          const lease = r.value?.token;
          if (typeof lease !== 'string') throw previewError('failed');
          if (signal.aborted || address !== requestedAddress || !Number.isSafeInteger(r.value.limit) || r.value.limit <= 0) {
            await commands.send('content_preview_end', { token: lease });
            throw signal.aborted ? signal.reason : previewError(address !== requestedAddress ? 'changed' : 'failed');
          }
          granted = true;
          allowance = requested;
          token = lease;
          self.limit = Math.min(allowance, r.value.limit);
          return lease;
        }).finally(() => {
          if (opening === pending) opening = null;
          if (!granted) releaseBytes(requested);
        });
        return opening = pending;
      },
      reserveMemory(bytes) {
        if (!Number.isSafeInteger(bytes) || bytes < 0 || bytes > config.decoded_bytes) throw previewError('too-large');
        if (decoded + bytes - memory > config.decoded_bytes) evictUnused?.();
        if (decoded + bytes - memory > config.decoded_bytes) throw previewError('busy', memoryCapacity);
        const freed = bytes < memory;
        decoded += bytes - memory; memory = bytes;
        if (freed) memoryCapacity.release();
      },
      waitForMemory(bytes, signal, growOnly = false) {
        return retryWhenAvailable([memoryCapacity], signalFor(signal), () => {
          if (!growOnly || bytes > memory) self.reserveMemory(bytes);
        });
      },
      complete() {
        if (token) commands.send('content_preview_end', { token });
        token = null; descriptor = null; releaseBytes(allowance - self.used); allowance = self.used;
      },
      async fetch(url, options = {}, part = null, resultRequest = false) {
        const mine = generation;
        const signal = part ? AbortSignal.any([signalFor(options.signal), part.controller.signal]) : signalFor(options.signal);
        try {
          return await retryWhenAvailable([byteCapacity, transferCapacity, serverCapacity], signal, async () => {
            const lease = await self.open();
            const release = await slot(signal);
            try {
              signal.throwIfAborted();
              const response = await fetch(url, { ...options, signal,
                headers: { ...options.headers, 'X-Preview': lease, ...(part ? { 'X-Preview-Part': part.token } : {}) } });
              if (!response.ok) {
                await response.body?.cancel().catch(() => {});
                signal.throwIfAborted();
                if (response.status === 429) throw previewError('busy', serverCapacity);
                throw previewError(({400:'bad-request',403:'no-session',404:'not-found',409:'changed',
                  413:'too-large',504:'timeout'})[response.status] || 'failed');
              }
              const payload = await readPreview(response, part || self, signal);
              signal.throwIfAborted();
              return { response, payload };
            } finally { release(); }
          });
        } catch (error) {
          if (mine === generation && error.code === 'too-large') self.onLimit?.(undefined, resultRequest);
          throw error;
        }
      },
      close() {
        if (ended) return; ended = true; generation++;
        lifetime.abort(previewError('cancelled'));
        for (const id of [...parts.keys()]) self.releasePart(id);
        const closed = token ? commands.send('content_preview_end', { token }) : null;
        token = null; descriptor = null; releaseBytes(allowance); allowance = 0;
        if (memory) { decoded -= memory; memory = 0; memoryCapacity.release(); }
        scopes.delete(self);
        return closed;
      },
      promote() {
        self.close(); manual = true; ended = false; opening = null; self.used = 0;
        lifetime = new AbortController();
        describing = null; self.representation = null; paused = false; scopes.add(self);
      },
    };
    scopes.add(self); return self;
  }
  return { scope, configure(value) { Object.assign(config, value); },
    setEviction(fn) { evictUnused = fn; },
    get waitingForBudget() { return byteCapacity.waiting || memoryCapacity.waiting; },
    reset() { for (const item of [...scopes]) item.close(); },
    counts: () => ({ active, queued: waiting.length, reserved, decoded }) };
}
