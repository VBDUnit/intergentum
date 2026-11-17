// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Мост просмотрщика к рантайму интерфейса — единственное место, знающее договор кадра (арх gui §8, v26.109; ответ
// сессии gui 27.10). Рантайм `window.viewer` интерфейс вставляет в документ сам, перед нашим кодом; мост его только
// читает и никогда не объявляет. Запрос — `viewer.call(op, args) → {contentType, payload}`: `payload` — `ArrayBuffer`
// (байты) или объект (структура). Тело чанка — общая операция gui `gui.body` (окна `{offset, size}`, не больше 64 МиБ
// за раз), размер — `gui.info`. Ожидаемый отказ бекенд-части приходит структурой `{error: код}` — мост делает из неё
// отказ с этим кодом; поломка — ошибка рантайма (`error.code`: `failed`, `timeout`, …).
"use strict";

const ViewerBridge = (() => {
  const runtime = window.viewer || null;
  const WINDOW_BYTES = 32 * 1024 * 1024;
  const ONE_PIECE_BYTES = 64 * 1024 * 1024;

  function asBytes(payload) {
    if (payload instanceof ArrayBuffer) return new Uint8Array(payload);
    if (ArrayBuffer.isView(payload)) return new Uint8Array(payload.buffer, payload.byteOffset, payload.byteLength);
    return null;
  }

  function refusal(code) {
    return Object.assign(new Error(code), { code });
  }

  async function call(op, args) {
    if (!runtime || typeof runtime.call !== "function") throw refusal("no-runtime");
    const answer = await runtime.call(op, args || {});
    const bytes = asBytes(answer && answer.payload);
    const payload = bytes === null ? (answer && answer.payload) : null;
    if (payload && typeof payload === "object" && typeof payload.error === "string") throw refusal(payload.error);
    return { contentType: (answer && answer.contentType) || null, bytes, payload };
  }

  /** Тело чанка целиком: одним вызовом, а крупное — окнами по размеру из `gui.info`. */
  async function body() {
    const metrics = (await call('preview_info', {})).payload;
    if (!metrics || !Number.isSafeInteger(metrics.decoded_bytes)) throw refusal('raw_needs_meta');
    await call('gui.memory', { bytes: metrics.decoded_bytes });
    const info = (await call("gui.info", {})).payload || {};
    // RAW — контракт пикселей с метаданными, а не браузерный файл. Передаём только PNG/APNG с сервера.
    if (/^image\/(?:bgra8|bgra16|gray8|gray16|gray32f|bgra32f)$/.test(info.type || "")) {
      const answer = await call("png", {});
      if (answer.bytes === null) throw refusal("failed");
      return { bytes: answer.bytes, contentType: answer.contentType };
    }
    const size = Number(info.size) || 0;
    if (size <= ONE_PIECE_BYTES) {
      const answer = await call("gui.body", {});
      if (answer.bytes === null) throw refusal("failed");
      return { bytes: answer.bytes, contentType: answer.contentType || info.type || null };
    }
    const whole = new Uint8Array(size);
    for (let offset = 0; offset < size; offset += WINDOW_BYTES) {
      const answer = await call("gui.body", { offset, size: Math.min(WINDOW_BYTES, size - offset) });
      if (answer.bytes === null) throw refusal("failed");
      whole.set(answer.bytes, offset);
    }
    return { bytes: whole, contentType: info.type || null };
  }

  return {
    lang: () => (runtime && runtime.lang) || "en",
    /** Раздел `[options.view]` манифеста (gui v26.114) — замороженный объект; нет раздела — `{}`. */
    options: () => (runtime && runtime.options) || {},
    call,
    body,
    setState(state) {
      if (runtime && typeof runtime.setState === "function") runtime.setState(state);
    },
    setHeight(px) {
      if (runtime && typeof runtime.setHeight === "function") runtime.setHeight(px);
    },
    on(event, handler) {
      if (runtime && typeof runtime.on === "function") runtime.on(event, handler);
    },
    onLang(handler) {
      if (runtime && typeof runtime.onLang === "function") runtime.onLang(handler);
    },
  };
})();
