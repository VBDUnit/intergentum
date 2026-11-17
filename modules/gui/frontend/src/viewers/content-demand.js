// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Только востребованные источники: конечная очередь, объединение запросов и конечный кеш без тел чанков.
export function createContentDemand(commands, changed, limits = {}) {
  let revision = 0, sequence = 0, epoch = 0;
  const jobs = new Map(), cache = new Map();
  let active = 0;
  const config = { window_active: 4, window_queue: 64, ...limits };
  const error = (code) => Object.assign(new Error(code), { code });
  function pump() {
    for (const job of jobs.values()) {
      if (active >= config.window_active) break;
      if (job.started || !job.users) continue;
      active++; job.started = true;
      const mine = epoch;
      let completed = false;
      commands.send('content_detect', { source: job.source, ticket: job.ticket }).then((r) => {
        if (mine !== epoch || !job.users) throw error('cancelled');
        if (r.status !== 'done') throw error(r.reason || 'failed');
        if (r.value.revision !== revision) throw error('changed');
        cache.delete(job.source); cache.set(job.source, r.value);
        while (cache.size > 512) cache.delete(cache.keys().next().value);
        job.resolve(r.value);
        completed = true;
      }).catch(job.reject).finally(() => {
        active--;
        if (jobs.get(job.source) === job) jobs.delete(job.source);
        pump();
        if (completed) changed({ capacity: true });
      });
    }
  }
  return {
    configure(value = {}) { Object.assign(config, value); revision = value.revision ?? revision; },
    acquire(source) {
      if (cache.has(source)) {
        const value = cache.get(source); cache.delete(source); cache.set(source, value);
        return { promise: Promise.resolve(value), release() {} };
      }
      let job = jobs.get(source);
      if (!job) {
        if (jobs.size >= config.window_active + config.window_queue) {
          return { promise: Promise.reject(error('busy')), release() {} };
        }
        job = { source, ticket: `${epoch}:${++sequence}`, users: 0, started: false };
        job.promise = new Promise((resolve, reject) => Object.assign(job, { resolve, reject }));
        jobs.set(source, job);
      }
      job.users++; pump();
      let released = false;
      return { promise: job.promise, release() {
        if (released) return; released = true; job.users--;
        if (job.users) return;
        if (jobs.get(source) !== job) return;
        if (job.started) commands.send('content_cancel', { ticket: job.ticket });
        else { jobs.delete(source); job.reject(error('cancelled')); }
      } };
    },
    invalidate(next = revision) {
      epoch++; revision = next; cache.clear();
      for (const job of jobs.values()) {
        job.users = 0; job.reject(error('changed'));
        if (job.started) commands.send('content_cancel', { ticket: job.ticket });
      }
      jobs.clear(); changed({ invalidated: true });
    },
    counts: () => ({ active, queued: [...jobs.values()].filter(j => !j.started).length, cached: cache.size }),
  };
}
