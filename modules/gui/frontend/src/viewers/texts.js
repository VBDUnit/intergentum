// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

import { defineTexts } from '../core/lang/index.js';

export const embeddedViewerTexts = defineTexts('embeddedViewer', {
  unavailable: { en: 'Viewer unavailable. {reason}', ru: 'Просмотрщик недоступен. {reason}' },
});

export const previewTexts = defineTexts('preview', {
  loadLarger: { en: 'Load with a higher limit', ru: 'Загрузить с увеличенным лимитом' },
});

export const viewerDocumentTexts = defineTexts('viewerDocument', {
  unregistered: { en: 'viewer is not registered', ru: 'просмотрщик не зарегистрирован' },
  'not_embedded': { en: 'the viewer cannot be embedded', ru: 'просмотрщик не поддерживает встраивание' },
  'missing_files': { en: 'viewer files are missing', ru: 'файлы просмотрщика отсутствуют' },
  'unreadable_files': { en: 'viewer files could not be read', ru: 'не удалось прочитать файлы просмотрщика' },
  encoding: { en: 'viewer files are not valid UTF-8', ru: 'файлы просмотрщика не в UTF-8' },
  'window_changed': { en: 'the window connection changed. Reopen the viewer.', ru: 'окно переподключилось. Откройте просмотрщик снова.' },
});
