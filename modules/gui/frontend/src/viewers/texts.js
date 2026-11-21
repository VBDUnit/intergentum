// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

import { defineTexts } from '../core/lang/index.js';

export const embeddedViewerTexts = defineTexts('embeddedViewer', {
  unavailable: { en: 'Viewer unavailable. {reason}', ru: 'Просмотрщик недоступен. {reason}' },
});

export const previewTexts = defineTexts('preview', {
  loadLarger: { en: 'Load with a higher limit', ru: 'Загрузить с увеличенным лимитом' },
});
