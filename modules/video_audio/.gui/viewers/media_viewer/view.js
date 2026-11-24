// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Просмотрщик звука и видео (арх video_audio §6). Что играет браузер — из байтов чанка (`gui.body`); чего не играет —
// бекенд-частью: `info` (что за медиа и играет ли браузер), `wav` (сырой PCM как wav), `storyboard` (раскадровка png).
"use strict";

(() => {
  const TEXT = {
    ru: { failed: "не удалось показать", not_media: "это не звук и не видео", broken: "файл повреждён",
          no_frames: "кадры этого видео не читаются", storyboard: "раскадровка: браузер это видео не играет" },
    en: { failed: "cannot show this", not_media: "this is neither audio nor video", broken: "the file is broken",
          no_frames: "the frames of this video cannot be decoded",
          storyboard: "storyboard: the browser cannot play this video" },
  };
  const stage = document.getElementById("stage");
  const caption = document.getElementById("caption");
  const message = document.getElementById("message");
  const options = ViewerBridge.options();
  const say = (key) => (TEXT[ViewerBridge.lang()] || TEXT.en)[key] || key;

  function blobUrl(bytes, type) {
    return URL.createObjectURL(new Blob([bytes], { type: type || "application/octet-stream" }));
  }

  function fail(code) {
    stage.textContent = "";
    message.hidden = false;
    message.textContent = say(code || "failed");
  }

  async function show() {
    const info = (await ViewerBridge.call("info", {})).payload || {};
    if (info.kind === "audio") {
      const source = info.playable ? await ViewerBridge.body() : await ViewerBridge.call("wav", {});
      const player = document.createElement("audio");
      player.controls = true;
      player.src = blobUrl(source.bytes, source.contentType || "audio/wav");
      stage.appendChild(player);
      ViewerBridge.setHeight(Number(options.audio_height) || 64);
    } else if (info.playable) {
      const source = await ViewerBridge.body();
      const player = document.createElement("video");
      player.controls = true;
      player.src = blobUrl(source.bytes, source.contentType);
      stage.appendChild(player);
      if (info.width_px && info.height_px) ViewerBridge.setAspectRatio(info.width_px / info.height_px);
    } else {
      const sheet = await ViewerBridge.call("storyboard", { count: Number(options.storyboard_count) || 9 });
      const img = document.createElement("img");
      img.addEventListener("load", () => ViewerBridge.setAspectRatio(img.naturalWidth / img.naturalHeight), { once: true });
      img.src = blobUrl(sheet.bytes, sheet.contentType || "image/png");
      stage.appendChild(img);
      caption.textContent = say("storyboard");
    }
    if (info.caption) caption.textContent = (caption.textContent ? caption.textContent + " · " : "") + info.caption;
  }

  document.body.classList.add((window.viewer && window.viewer.theme) || "light");
  show().catch((error) => fail(error && error.code));
})();
