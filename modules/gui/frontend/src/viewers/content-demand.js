// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Только востребованные источники: конечная очередь, объединение запросов и конечный кеш без тел чанков.
import { createCapacity, contentError, retryWhenAvailable } from './capacity.js';

export function createContentDemand(commands, changed, limits = {}, serverCapacity = createCapacity(),
  detect = (source, ticket) => commands.send('content_detect', { source, ticket })) {
  let revision = 0, sequence = 0, epoch = 0;
  let lifetime = new AbortController();
  const jobs = new Map(), cache = new Map();
  const capacity = createCapacity();
  let active = 0, queued = 0;
  const config = { window_active: 4, window_queue: 64, ...limits };
  function freed() {
    pump();
    capacity.release();
  }
  function retire(job, reason) {
    jobs.delete(job.source);
    job.controller.abort(contentError(reason));
    job.reject(contentError(reason));
    if (!job.started) queued--;
    else if (typeof job.source === 'string') commands.send('content_cancel', { ticket: job.ticket });
  }
  function pump() {
    for (const job of jobs.values()) {
      if (active >= config.window_active) break;
      if (job.started || !job.users) continue;
      active++; queued--; job.started = true;
      execute(job).then(job.resolve, job.reject);
    }
  }
  async function execute(job) {
    try {
      const reply = await detect(job.source, job.ticket, job.controller.signal);
      if (jobs.get(job.source) !== job) throw contentError('cancelled');
      if (reply.status !== 'done') throw contentError(reply.reason || 'failed', reply.reason === 'busy' ? serverCapacity : undefined);
      if (reply.value.revision !== revision) throw contentError('changed');
      cache.set(job.source, reply.value);
      while (cache.size > 512) cache.delete(cache.keys().next().value);
      return reply.value;
    } finally {
      active--;
      if (jobs.get(job.source) === job) jobs.delete(job.source);
      freed();
    }
  }
  function tryAcquire(source) {
    if (cache.has(source)) {
      const value = cache.get(source); cache.delete(source); cache.set(source, value);
      return { promise: Promise.resolve(value), release() {} };
    }
    let job = jobs.get(source);
    if (!job) {
      if (active + queued >= config.window_active + config.window_queue) {
        throw contentError('busy', capacity);
      }
      job = { source, ticket: `${epoch}:${++sequence}`, users: 0, started: false, controller: new AbortController() };
      job.promise = new Promise((resolve, reject) => Object.assign(job, { resolve, reject }));
      jobs.set(source, job);
      queued++;
    }
    job.users++;
    pump();
    let released = false;
    return { promise: job.promise, release() {
      if (released) return;
      released = true;
      job.users--;
      if (job.users || jobs.get(source) !== job) return;
      retire(job, 'cancelled');
      if (!job.started) freed();
    } };
  }
  return {
    configure(value = {}) { Object.assign(config, value); revision = value.revision ?? revision; },
    acquire(source) {
      const owner = new AbortController();
      const signal = AbortSignal.any([owner.signal, lifetime.signal]);
      const promise = retryWhenAvailable([capacity, serverCapacity], signal, () => {
        const demand = tryAcquire(source);
        return new Promise((resolve, reject) => {
          const abort = () => { demand.release(); reject(signal.reason); };
          signal.addEventListener('abort', abort, { once: true });
          demand.promise.then(resolve, reject).finally(() => signal.removeEventListener('abort', abort));
        });
      });
      return { promise, release() { owner.abort(contentError('cancelled')); } };
    },
    invalidate(next = revision) {
      const previous = lifetime;
      lifetime = new AbortController();
      epoch++; revision = next; cache.clear();
      for (const job of jobs.values()) retire(job, 'changed');
      previous.abort(contentError('changed'));
      changed();
    },
    counts: () => ({ active, queued, cached: cache.size }),
  };
}
