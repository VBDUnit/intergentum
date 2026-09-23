# Реестр либ (генерируется `tools/registries/libs.py`; руками не править)

| Либа | Носитель | Версия | Репо | Статус | Паспорт | Расхождение копий |
|---|---|---|---|---|---|---|
| __pycache__ | kernel | — | — | — | НЕТ |  |
| archivelib | archives |  |  | ready | да |  |
| microbarcode | documents | 1.0 |  | ready | да |  |
| microdoc | documents |  |  | in_progress | да |  |
| microimg | documents |  |  | ready | да |  |
| microplotlib | documents |  |  | ready | да |  |
| microqrdetect | documents | 0.1 |  | checking | да |  |
| microimg | images |  |  | ready | да |  |
| safeshell | safe_shell |  |  | checking | да |  |
| typhon_heavy | typhon_heavy | 0.6.0 |  | ready | да |  |
| typhon_light | typhon_light | 0.6.0 |  | ready | да |  |
| typhon_regex | typhon_light |  |  | ready | да |  |

## Ожидаемые либы (план; переезжают в таблицу по мере появления папок)

- `kernel/lib/`: валидатор TOML и мини-писатель TOML. Сериализации 078 здесь НЕТ: вердикт архитектора (ревизия захода 04) — 078 не либа, а формат ядра (снимки, слоты глобальных, рамки stdio, протокол пула, состояние модулей); её код живёт компонентом `kernel/serialization/`, заход 1.7 фазы 1. Код Typhon-сессии для safe_shell — зеркало safe_shell и источник для переноса при 1.7; зеркало JS — фаза 6; тест-набор канона один на все зеркала.
- Typhon: FAT32 виртуальных дисков (files), safe_shell / виртуальная командная строка, TyphonRegex, TyphonLight, TyphonHeavy.
- Контент: изображения; документы (рендеринг docx/xlsx/pptx — docx добивается); архивы (zip/rar3/rar5, непрерывные, многотомные); аудио (mp3/flac/aac); h264 (пилится); 3D (3ds max + SolidWorks-подобное, CAD — близко к завершению); matplotlib-подобные графики + TeX-формулы; QR (распознавание + рендеринг); html→md (`extractor_text_html` для universal_access — готова).
- Заморожено: моделирование электрических схем.

Правило копий: одна либа в нескольких модулях — одинаковый код одной версии; правится в репо либы и вливается механически; расхождение версий — столбец справа.
