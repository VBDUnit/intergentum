// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Дерево архива: `tree` и `info` у бекенд-части (публичная функция модуля), папки раскрываются щелчком. Содержимое
// членов не показывается и не распаковывается. Ожидаемый отказ бекенда — структура `{error: код}`: надпись по коду.
"use strict";

(() => {
  const runtime = window.viewer;
  const view = (runtime && runtime.options) || {};
  const openLevels = view.open_levels ?? 1;
  const rowPx = view.row_px ?? 20;
  const TEXT = {
    ru: { not_archive: "Это не архив.", password: "Архив зашифрован: без пароля оглавление не видно.",
          bad_password: "Пароль не подошёл.", broken: "Архив повреждён.", heavy: "Архив слишком тяжёл для показа.",
          unsupported: "Формат архива не поддержан.", failed: "Не удалось прочитать архив.",
          files: "файлов", encrypted: "зашифрованные члены" },
    en: { not_archive: "This is not an archive.", password: "The archive is encrypted: its contents need a password.",
          bad_password: "The password is wrong.", broken: "The archive is damaged.",
          heavy: "The archive is too heavy to show.", unsupported: "The archive format is not supported.",
          failed: "The archive could not be read.", files: "files", encrypted: "encrypted members" },
  };
  const state = { open: {} };
  let data = null;

  function words() { return TEXT[(runtime && runtime.lang) || "en"] || TEXT.en; }
  function theme() { document.body.className = (runtime && runtime.theme) === "light" ? "light" : "dark"; }

  async function call(op, args) {
    const answer = await runtime.call(op, args || {});
    const payload = answer && answer.payload;
    if (payload && typeof payload.error === "string") throw Object.assign(new Error(payload.error), { code: payload.error });
    return payload;
  }

  function build(members) {
    const root = { children: {}, size: 0 };
    for (const member of members) {
      const parts = member.name.split("/").filter(Boolean);
      let node = root;
      parts.forEach((part, index) => {
        const last = index === parts.length - 1;
        if (!node.children[part]) node.children[part] = { children: {}, file: last && !member.is_dir, size: 0 };
        node = node.children[part];
        if (last) { node.size = member.size || 0; node.encrypted = member.encrypted; }
      });
    }
    return root;
  }

  function human(size) {
    const units = ["B", "KB", "MB", "GB", "TB"];
    let value = size, unit = 0;
    while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
    return new Intl.NumberFormat((runtime && runtime.lang) || "en", { maximumFractionDigits: 1 }).format(value) + " " + units[unit];
  }

  function draw() {
    const tree = document.getElementById("tree");
    tree.textContent = "";
    const walk = (node, path, level) => {
      const names = Object.keys(node.children).sort((a, b) => {
        const fa = node.children[a].file, fb = node.children[b].file;
        return fa === fb ? a.localeCompare(b) : (fa ? 1 : -1);
      });
      for (const name of names) {
        const child = node.children[name];
        const key = path + "/" + name;
        const row = document.createElement("div");
        row.className = "row" + (child.file ? "" : " folder");
        row.style.paddingLeft = (level * 14) + "px";
        row.style.lineHeight = rowPx + "px";
        const opened = state.open[key] ?? level < openLevels;
        row.textContent = (child.file ? "" : (opened ? "▾ " : "▸ ")) + name.replace(/!$/, "");
        if (child.file) {
          const size = document.createElement("span");
          size.className = "size";
          size.textContent = human(child.size);
          row.appendChild(size);
          if (child.encrypted) { const lock = document.createElement("span"); lock.className = "lock"; lock.textContent = "🔒"; row.appendChild(lock); }
        } else {
          row.addEventListener("click", () => { state.open[key] = !opened; runtime.setState({ open: state.open }); draw(); });
        }
        tree.appendChild(row);
        if (!child.file && opened) walk(child, key, level + 1);
      }
    };
    walk(data, "", 0);
    runtime.setHeight(Math.min(320, 24 + tree.childElementCount * rowPx));
  }

  async function load() {
    theme();
    const message = document.getElementById("message");
    try {
      const info = await call("info");
      const tree = await call("tree");
      const head = document.getElementById("head");
      head.textContent = `${info.format} · ${info.file_count} ${words().files} · ${human(info.size_bytes)}` +
        (info.has_encrypted || info.headers_encrypted ? ` · ${words().encrypted}` : "");
      data = build(tree.members);
      draw();
    } catch (error) {
      message.hidden = false;
      message.textContent = words()[error.code] || words().failed;
      runtime.setHeight(60);
    }
  }

  if (!runtime) return;
  runtime.on("restore", (saved) => { if (saved && saved.open) { state.open = saved.open; if (data) draw(); } });
  if (runtime.onTheme) runtime.onTheme(theme);
  if (runtime.onLang) runtime.onLang(() => { if (data) draw(); });
  load();
})();
