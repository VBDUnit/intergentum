// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
const TOKEN = 'fmaos.token';
const CAMERA = 'fmaos.window.camera';

// Ссылка запуска отдаёт токен текущему окну. При перезагрузке он берётся из хранилища этого окна.
export function takeToken() {
  const url = new URL(location.href);
  const fromUrl = url.searchParams.get('token');
  if (fromUrl) {
    try { sessionStorage.setItem(TOKEN, fromUrl); } catch { /* токен живёт до перезагрузки */ }
    url.searchParams.delete('token');
    history.replaceState(history.state, '', url.pathname + url.search + url.hash);
    return fromUrl;
  }
  try { return sessionStorage.getItem(TOKEN); } catch { return null; }
}

export function takeWindowCamera() {
  try {
    const raw = sessionStorage.getItem(CAMERA);
    if (raw === null) return null;
    sessionStorage.removeItem(CAMERA);
    const camera = JSON.parse(raw);
    if (typeof camera?.gui === 'string' && Number.isFinite(camera.k) && camera.k > 0 &&
        Array.isArray(camera.anchors) && camera.anchors.length > 0 && camera.anchors.length <= 2 &&
        camera.anchors.every(a => typeof a?.id === 'string' && Number.isFinite(a.dx) && Number.isFinite(a.dy))) return camera;
  } catch { /* повреждённый или недоступный снимок камеры */ }
  return null;
}

export function openBrowserWindow(backend, camera) {
  const child = window.open('about:blank', '_blank', 'popup');
  if (!child) return false;
  try {
    // У пустого окна тот же origin. Передаём токен в его хранилище, затем отсоединяем opener до загрузки приложения.
    child.sessionStorage.setItem(TOKEN, backend.token);
    if (camera) child.sessionStorage.setItem(CAMERA, JSON.stringify(camera));
    else child.sessionStorage.removeItem(CAMERA);
    child.opener = null;
    child.location.replace(new URL('/', backend.origin).href);
    return true;
  } catch {
    child.close();
    return false;
  }
}
