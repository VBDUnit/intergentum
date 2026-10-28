<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# Отчёт захода: настройки в папке пользователя, объект настроек, остановка таймеров

Ветка `claude/zen-albattani-djtg2t`, маркер `area = "kernel"`, `tz = "kernel_settings_storage_and_timers"`. ТЗ —
`docs_ru/dev/TZ/TZ_phase3/TZ_kernel_settings_storage_and_timers.md`, решения архитектора 28.10 — там же, §0 и §8.

## Сделано

### Таймеры (§5) — отдельный коммит

- **Диагноз тестами до правки.** Сторож настроек: такт, застрявший до остановки, после неё всё равно отреагировал
  на изменение файла и упал на снятых актах (`modules.settings_watch_failed`) — тест
  `tests/unit/kernel/test_settings_watch_shutdown.py` падал. Своп блоков: такт переживал завершение ядра (вред гасили
  проверки «акты сняты» внутри менеджера, но такт шёл на мёртвом ядре) — тест
  `tests/contract/kernel/block_manager/test_shutdown_tick.py` падал.
- **Один метод в слое**: `AsyncPeriodicTimer.stop_async(*, within, clock, alive=None, quantum=None)` — остановить,
  отменить идущий вызов, дождаться квантами не дольше срока; не свернулся — `WaitExhaustedError`; отмена самой
  остановки — наверх. Тесты слоя — в `tests/contract/sync/test_timers.py` (6 новых).
- **Ядро**: `stop_kernel_timer_async(kernel, timer)` в `kernel/tasks.py`; `_shutdown_async` у сторожа настроек
  (через менеджер модулей), свопа блоков, часов, тулов, глобальных переменных (оба таймера), мирового лока, сборщика
  фактов снимков; ручной код наблюдателя файлов заменён общим методом. Синхронный `stop()` остался для
  `Kernel.shutdown()` без цикла.

### Настройки (§1–§4)

- **Папка настроек по ОС** — `kernel/lib/settings_dir.py` (`settings_dir_for`, имя `Intergentum`; неизвестная ОС —
  текущая папка). Аргумент запуска `--settings_dir` вместо `--settings`; точка входа кладёт папку по ОС в
  конфигурацию запуска, дети получают её в argv.
- **Умолчания ядра** — `kernel/settings.toml`: 145 настроек, у каждой подпись ru/en и группа; ключи без значения
  (`None`) — разметкой «про запас». Тест сверяет значения с `KernelSettings`. Точка входа сливает умолчания ядра и
  текущий файл ядра (`launch/main.py`).
- **Слияние** — `kernel/lib/settings_merge.py`: умолчания, поверх — текущий файл; набор сущностей целиком; устаревший
  ключ и неподходящий тип — в отчёт слияния; для полной копии — недостающие ключи.
- **Настройка ядра `settings_storage`** (`changes` по умолчанию / `full_copy`).
- **Объект `Settings`** — `kernel/modules/settings_model.py`: значение-копия; `nodes()`, `sections()`, `header`,
  `values()`, `get`, `set` / `reset` / `clear_secret` с проверкой по разметке (`SettingsValueError`),
  `pending_changes()`, `copy()`; значений секрета нет.
- **Хранилище текущих файлов** — `kernel/modules/settings_store.py`: пути, чтение с откатом на `.1`, запись без порчи
  (межпроцессный замок `protected.lock`, сверка штампа, битый файл — в `.broken`, `protected.commit` с одним
  поколением).
- **Пять дверей** у менеджера модулей и контекста: `kernel_read_settings_async`, `kernel_write_settings_async`,
  `kernel_set_settings_secret_async`, `kernel_read_default_settings_async`, `kernel_get_settings_dir_atomic`.
  Снесены: `kernel_read_settings_text_async`, `kernel_write_settings_text_async`,
  `kernel_update_module_settings_async`, `kernel_config_async` у контекста (у `KernelConfig` — внутренняя, её зовёт
  дверь записи с `target=None` через новый `KernelConfig.write_settings_async`).
- **Секреты**: хранилище модуля и главный ключ — в папке настроек; вписанное в текущий файл забирается при загрузке,
  чтении и наблюдателем; вписанное в умолчания — ERROR `modules.settings_secret_in_defaults`, не используется.
- **Наблюдатель настроек** следит за обоими файлами каждой цели; изменение — слияние заново и событие; ядру —
  только изменившиеся имена.
- **Хеш модуля** теперь включает `settings.toml`.
- **Удалено**: `kernel/toml_file.py` (писатель по месту) — больше не нужен; его тест.
- **Навыки**: `modules` (раздел настроек, секреты, как сменить настройку ядра), `kernel` (`KernelConfig`),
  `sync-primitives` (`stop_async`), `modules/pitfalls.md`, `modules/viewers.md`.

## Не сделано

- **Модули** (второй заход): базовые тулы `read_settings` / `write_settings` / `write_secret_setting` и тул языка
  (`kernel_config_async`), safe_shell и typhon_heavy (`kernel_read_settings_text_async`), mcp_tools
  (`kernel_update_module_settings_async`). **До второго захода эти модули падают на снесённых дверях** — вливать в
  `main` вместе со вторым заходом.
- **Контейнеры**: папка настроек родителя контейнеру только на чтение — не сверял с 030 и `protected_container.py`
  (ТЗ §1 «сверить при заходе»); дочерний процесс на той же машине получает `--settings_dir`.
- **Подсказки (`help`) к настройкам ядра** — только подписи `title`; физика чисел — в комментариях `kernel/settings.py`.
- Проверка `pattern` из разметки — нет: шаблон из разметки модуля — регулярка, а регулярки не из кода ядра идут через
  TyphonRegex (модуль); остальные ограничения разметки проверяются.

## Вопросы архитектору

1. **Отключить модуль человеком.** Раньше человек отключал модуль, вписав `disabled = true` в секцию `[module]`
   своего `settings.toml`. Теперь `[module]` — паспорт: действует только из файла поставки, в текущем файле
   пользователя — предупреждение и не действует. Значит, отключить модуль можно только правкой файла поставки (а он в
   хеше) или табелем.
   - (а) Разрешить в текущем файле ровно один ключ паспорта — `[module].disabled`.
   - (б) Отключение — только табелем модулей.
   - (в) Оставить как сейчас.
   Рекомендую (а): отключение — выбор человека, а не паспорт модуля.
2. **Поле `readonly`.** Разметка `readonly = true` — «показать, не править». Ядро сейчас разрешает писать такое
   поле только самому модулю-владельцу (состояния серверов MCP пишет сам модуль), остальным — отказ. Так задумано?
   Рекомендую оставить.
3. **Повтор предупреждений слияния.** Предупреждения «ключ устарел / тип не тот / ключа нет в копии» ядро выдаёт при
   загрузке и при изменении файла, а не при каждом чтении двери (иначе окно настроек засыпало бы кольцо). Подтвердить.

**Решения архитектора 28.10:** 1 — (а), сделано: `[module].disabled` в текущем файле действует (модуль отключается
при загрузке; дверь записи его пишет, прочий паспорт — отказ); 2 — оставить; 3 — оставить.

## Что нашёл в канонах

- Канон 006 не описывает `AsyncPeriodicTimer` вовсе (он только в навыке) — предложена строка в правках канона.
- Канон 060 §2 и 070 §7 говорят «`settings.toml` не входит в хеш» — по В7 теперь входит (правка в файле правок).

## Новые имена

- Двери: `kernel_read_settings_async`, `kernel_write_settings_async`, `kernel_read_default_settings_async`,
  `kernel_get_settings_dir_atomic`.
- Классы: `Settings`, `SettingsNode`, `SettingsSection` (`kernel/modules/settings_model.py`), `SettingsStore`
  (`kernel/modules/settings_store.py`), `SettingsValueError`; `SettingsStamp` — новые поля `current`, `defaults`
  (было `size/modified/bom/newline`); `SettingsText` снят.
- Либы: `kernel/lib/settings_dir.py`, `kernel/lib/settings_merge.py`; в `toml_update` — `remove_values`,
  `replace_table`, `remove_table`; в `toml_writer` — `dumps_at`; в разметке — `matches_secret`, `ANY` наружу.
- Настройка ядра `settings_storage`; константы `SETTINGS_STORAGE_CHANGES`, `SETTINGS_STORAGE_FULL_COPY`,
  `KERNEL_DEFAULTS_PATH`; файл `kernel/settings.toml`.
- Таймер: `AsyncPeriodicTimer.stop_async`, `stop_kernel_timer_async`.
- Оповещения: `modules.settings_file_broken`, `modules.settings_file_set_aside`, `modules.settings_key_obsolete`,
  `modules.settings_type_mismatch`, `modules.settings_key_missing`, `modules.settings_passport_in_current`,
  `modules.settings_secret_in_defaults`.
- Новых актов нет: запись без порчи — существующими `protected.lock` / `protected.unlock` / `protected.commit`.

## Тесты

- Новые: `tests/unit/kernel/test_lib_settings_dir.py` (9), `test_lib_settings_merge.py` (9),
  `test_lib_toml_update_tables.py` (11), `test_settings_model.py` (13), `test_settings_watch_shutdown.py`,
  `tests/contract/kernel/modules_manager/test_settings_doors.py` (16), `tests/contract/kernel/block_manager/
  test_shutdown_tick.py`, 6 тестов `stop_async` в `tests/contract/sync/test_timers.py`.
- Переписаны под новую схему: `test_settings.py`, `test_settings_live.py`, `test_settings_secrets.py`,
  `kernel_config/test_config.py`, `process_rooms/test_launch_config.py`, `test_integrity.py`.
- Удалены: `test_settings_text.py`, `test_settings_lost_update.py` (их двери и класс сняты; случаи — в новых тестах).
- Полный контракт: 2617 тестов, падение одно — `test_builtin_catalog` (каталог 042 ждёт утверждения
  `activity.is_ancestor_of_caller` / `is_descendant_of_caller` по канону v26.128 — следующий заход ядра, к этому не
  относится). Модульные тесты: падение одно — `test_lib_yaml_errors_limits.test_depth`, было до захода.

## Чеклист

- Линтер: нарушений в изменённых областях нет (108 прежних — microimg).
- Заголовки лицензии — все на месте.
- Реестры и таблица хешей ядра пересчитаны; табель модулей — пересчитан (хеш теперь включает `settings.toml`).
- Каноны не правились: правки — файлом «было/стало».
