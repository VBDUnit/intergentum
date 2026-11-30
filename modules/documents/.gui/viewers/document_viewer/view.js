// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Просмотрщик документов: столбец страниц, каждая просится у бекенда (`page`) только когда видна или вот-вот станет
// видна (`prefetch`); масштаб — кнопками, клавишами + / − и колесом с Ctrl. Сведения (`info`) — число страниц.
// Состояние наружу — масштаб и верхняя видимая страница. Надписи — на языке интерфейса.
"use strict";

(() => {
  const OPTIONS = ViewerBridge.options();
  const option = (key, fallback) => (typeof OPTIONS[key] === "number" ? OPTIONS[key] : fallback);
  const ZOOM_STEP = Math.max(option("zoom_step", 1.15), 1.01);
  const ZOOM_MIN = option("zoom_min", 0.25);
  const ZOOM_MAX = Math.max(option("zoom_max", 4), ZOOM_MIN);
  const PREFETCH = Math.max(0, Math.round(option("prefetch", 1)));
  const A4 = 297 / 210;

  const TEXTS = {
    ru: { not_document: "Это не документ.", no_page: "Нет такой страницы.", encrypted: "Документ зашифрован.",
          broken: "Не удалось прочитать документ.", failed: "Не удалось показать документ.",
          "too-large": "Страница не поместилась в лимит предпросмотра.", busy: "Просмотрщик временно занят.",
          page: "стр. {n} из {count}" },
    en: { not_document: "This is not a document.", no_page: "No such page.", encrypted: "The document is encrypted.",
          broken: "Could not read the document.", failed: "The document could not be shown.",
          "too-large": "The page exceeds the preview limit.", busy: "The viewer is temporarily busy.",
          page: "page {n} of {count}" },
  };
  const words = () => TEXTS[String(ViewerBridge.lang()).slice(0, 2) === "ru" ? "ru" : "en"];

  const pagesBox = document.getElementById("pages");
  const message = document.getElementById("message");
  const zoomLabel = document.getElementById("zoom");
  const where = document.getElementById("where");
  let count = 0, zoom = 1, slots = [], started = false, restored = null, saved = null, documentError = null;

  function say(code) {
    documentError = code || "failed";
    message.textContent = words()[documentError] || words().failed;
    message.hidden = false;
  }

  function width() {
    return Math.max(80, Math.round((pagesBox.clientWidth - 24) * zoom));
  }

  function layout() {
    for (const slot of slots) {
      slot.box.style.width = width() + "px";
      slot.box.style.height = Math.round(width() * slot.aspect) + "px";
    }
    zoomLabel.textContent = Math.round(zoom * 100) + "%";
  }

  async function load(slot) {
    if (slot.loading) return;
    slot.loading = true;
    try {
      // Страница — вектором: при любом масштабе резкая, буквы — кривыми (глиф хранится в svg один раз).
      const answer = await ViewerBridge.call("page", { page: slot.index, format: "svg" });
      if (!answer.bytes) throw Object.assign(new Error("failed"), { code: "failed" });
      const image = new Image();
      image.alt = "";
      image.onload = () => {
        if (image.naturalWidth > 0) slot.aspect = image.naturalHeight / image.naturalWidth;
        layout();
      };
      image.src = URL.createObjectURL(new Blob([answer.bytes], { type: answer.contentType || "image/svg+xml" }));
      slot.box.prepend(image);
    } catch (error) {
      // Отказ одной страницы — надпись в её месте, а не слой на весь просмотрщик: слой во весь кадр перехватывал
      // мышь, и уже нарисованные страницы переставали листаться (12.11). Повторного запроса нет: место помечено.
      if (error && error.code === "no_page") {
        slot.box.remove();
        return;
      }
      const note = document.createElement("div");
      note.className = "failed";
      slot.error = error && error.code;
      slot.note = note;
      note.textContent = words()[slot.error] || words().failed;
      slot.box.append(note);
    }
  }

  function visible() {
    const top = pagesBox.scrollTop, bottom = top + pagesBox.clientHeight;
    let first = -1;
    slots.forEach((slot, index) => {
      if (!slot.box.isConnected) return;
      const y = slot.box.offsetTop, h = slot.box.offsetHeight;
      if (y + h >= top && y <= bottom) {
        if (first < 0) first = index;
        for (let k = index; k <= Math.min(slots.length - 1, index + PREFETCH); k += 1) load(slots[k]);
      }
    });
    if (first < 0) return;
    where.textContent = words().page.replace("{n}", first + 1).replace("{count}", count);
    if (saved?.page !== first || saved.zoom !== zoom) {
      saved = { zoom, page: first };
      ViewerBridge.setState(saved);
    }
  }

  function setZoom(value) {
    zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, value));
    layout();
    visible();
  }

  function applyState() {
    if (typeof restored?.zoom === "number") zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, restored.zoom));
    layout();
    if (slots[restored?.page]?.box.isConnected) pagesBox.scrollTop = slots[restored.page].box.offsetTop;
    visible();
  }

  async function start() {
    if (started) return;
    started = true;
    let sources = [];
    try {
      const info = (await ViewerBridge.call("info", {})).payload || {};
      count = Number(info.page_count) || 0;
      sources = Array.isArray(info.source_units) ? info.source_units : [];
    } catch (error) {
      say(error && error.code);
      return;
    }
    for (let index = 0; index < count; index += 1) {
      const box = document.createElement("div");
      box.className = "page";
      const number = document.createElement("span");
      number.className = "number";
      const source = sources[index];
      number.textContent = source?.name ? `${source.number} · ${source.name}` : String(source?.number ?? index + 1);
      if (source?.name) number.title = source.name;
      box.append(number);
      pagesBox.append(box);
      slots.push({ index, box, aspect: A4, loading: false });
    }
    ViewerBridge.setAspectRatio(1 / A4);
    applyState();
  }

  document.getElementById("smaller").addEventListener("click", () => setZoom(zoom / ZOOM_STEP));
  document.getElementById("bigger").addEventListener("click", () => setZoom(zoom * ZOOM_STEP));
  pagesBox.addEventListener("scroll", visible, { passive: true });
  pagesBox.addEventListener("wheel", (event) => {
    if (!event.ctrlKey) return;
    event.preventDefault();
    setZoom(event.deltaY < 0 ? zoom * ZOOM_STEP : zoom / ZOOM_STEP);
  }, { passive: false });
  window.addEventListener("keydown", (event) => {
    if (event.key === "+" || event.key === "=") setZoom(zoom * ZOOM_STEP);
    if (event.key === "-") setZoom(zoom / ZOOM_STEP);
  });
  window.addEventListener("resize", () => { layout(); visible(); });
  ViewerBridge.on("restore", (state) => {
    restored = state;
    if (slots.length) applyState();
  });
  ViewerBridge.on("show", start);
  ViewerBridge.onLang(() => {
    if (documentError) say(documentError);
    for (const slot of slots) {
      if (slot.note) slot.note.textContent = words()[slot.error] || words().failed;
    }
    visible();
  });
})();
