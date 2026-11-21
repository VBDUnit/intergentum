// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

export const contentError = (code, capacity) => Object.assign(new Error(code), { code, capacity });

export function createCapacity() {
  let version = 0;
  const waiters = new Set();
  return {
    get version() { return version; },
    get waiting() { return waiters.size > 0; },
    release() {
      version++;
      for (const wake of waiters) wake();
    },
    async wait(since, signal) {
      signal.throwIfAborted();
      if (since !== version) return;
      await new Promise((resolve, reject) => {
        const clear = () => { waiters.delete(wake); signal.removeEventListener('abort', abort); };
        const wake = () => { clear(); resolve(); };
        const abort = () => { clear(); reject(signal.reason); };
        waiters.add(wake);
        signal.addEventListener('abort', abort, { once: true });
      });
    },
  };
}

// Снимаем версии до заявки: ресурс может освободиться, пока ответ «занято» ещё в пути.
export async function retryWhenAvailable(capacities, signal, attempt) {
  for (;;) {
    signal.throwIfAborted();
    const versions = capacities.map(capacity => capacity.version);
    try {
      const result = await attempt();
      signal.throwIfAborted();
      return result;
    } catch (error) {
      const index = capacities.indexOf(error?.capacity);
      if (index === -1) throw error;
      await capacities[index].wait(versions[index], signal);
    }
  }
}
