<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт захода: защищённые настройки модулей (`TZ_kernel_protected_settings`)

Заход ядра, 24–26.10.2026. ТЗ — `docs_ru/dev/TZ/TZ_phase2/TZ_kernel_protected_settings.md`; черновики канона —
`docs_ru/design/draft_concept_protected_settings.md`, `draft_architecture_protected_settings.md`. Правки канона
выданы архитектору списком (вносит архитектор): новые разделы концепта и архитектуры 060, строки в 060, 040 §6.3,
041_builtin.

## Сделано

| узел | что |
|---|---|
| `kernel/lib/cipher/aes.py` | AES-128/192/256 (FIPS-197, табличный раунд), поток ключа режима счётчика (SP 800-38A, счётчик 128 бит) |
| `kernel/lib/cipher/chacha.py` | ChaCha20 (RFC 8439): блок и поток ключа |
| `kernel/lib/cipher/kdf.py` | HKDF-SHA256 (RFC 5869) на `hmac` stdlib |
| `kernel/lib/cipher/suite.py` | набор 1: каскад AES-256-CTR ⊕ ChaCha20 с независимыми ключами, подпись HMAC-SHA256, конверт `19 92 09 05` |
| `kernel/lib/cipher/x25519.py` | обмен ключами X25519 (RFC 7748); секрет из одних нулей — отказ |
| `kernel/lib/dbus.py` | разметка сообщений D-Bus по спецификации (без сокета) — для Secret Service |
| `kernel/acts/builtin/protected/__init__.py` | приватные акты `protected.read`, `read_generation`, `commit`, `reset`, `key_read`, `key_write` (+ `_async`), `lock` / `unlock` |
| `kernel/acts/builtin/protected/keystore.py` | приватные акты `protected.keystore.dpapi.*`, `keychain.*`, `secret_service.*` |
| `kernel/acts/names.py`, `kernel/acts/providers.py` | имена и регистрация домена `protected` |
| `kernel/modules/protected.py` | `ProtectedStore`: словарь модуля → 078 → конверт; поколения и восстановление; лимиты; главный ключ и способы его хранения; сброс |
| `kernel/modules/protected_remote.py` | разметка запросов мира в контейнере миру-родителю (X25519 + конверты набора 1) |
| `kernel/modules/protected_container.py` | `ProtectedContainerBridge`: «я в контейнере», запросы вверх, ответы детям, пересылка выше |
| `kernel/modules/manager.py` | двери `kernel_get/set/delete/list_protected_setting(s)_non_atomic/_async`, `kernel_reset_protected_settings_async`, `kernel_check_protected_file_atomic`; развилка «в контейнере» |
| `kernel/modules/context.py`, `protocol.py` | двери контекста (имя модуля подставляет контекст) |
| `kernel/modules/errors.py` | `ProtectedSettingsError` и наследники: `Limit`, `Corrupted`, `Key`, `Unavailable`, `File` |
| `kernel/blocks/manager.py` | общая дверь `kernel_check_file_access_atomic` спрашивает и менеджер модулей: публичные `fs.*` на файлах хранилища — отказ |
| `kernel/channels/manager.py` | событие «родитель представился» (`wait_parent_known`) |
| `kernel/settings.py` | `PROTECTED_SETTING_SPECS` — десять настроек `protected_settings_*` |
| `kernel/lib/module_hash.py` | файлы хранилища вне хеша модуля всегда |
| `tools/check_ignored.py` | проверка репозитория: строки `.gitignore` на месте, ни одного файла хранилища в git |
| `.gitignore` | `modules/*/settings.bin*`, `modules/*/settings.lock`, файл главного ключа |

Проверено на Linux (этот стенд) и на Windows 11, Python 3.12.7: набор тестов защищённых настроек плюс разовые
проверки DPAPI (обёртка туда и обратно, испорченный блоб — отказ; главный ключ в файле обёрнут DPAPI, открытого ключа
в файле нет, испорченный блоб — ключ потерян, новый поверх не создан) — 95 тестов, все зелёные. Разовые проверки DPAPI
и связки ключей в репозиторий не положены (решение архитектора 26.10): архив-проверка собирался отдельно.

## Не сделано

- **macOS не проверена на живой машине.** Акты связки ключей написаны; разовая проверка к ним готова в том же
  архиве-проверке, нужен прогон на Mac.
- **Secret Service вживую не проверен:** только через настоящий `dbus-daemon` с поддельной службой секретов.
- **Стенд с Docker** (контейнер в настоящем процессе) — здесь Docker не запускается; контейнерный путь проверен
  contract-тестами, где второй мир изображает собеседник в памяти той же разметкой ядра.
- **Класс `ProtectedSettingsFormatError` и настройка `protected_settings_suite`** из черновика — не заведены по
  решению архитектора 26.10, вариант (а): набор шифров один, неизвестный набор — та же порча.
- **Перевод токенов инференса и MCP** — не этот заход; следующий заход ядра — секретные поля файлов настроек (решение
  архитектора 26.10, вариант (б)).

## Вопросы архитектору

Нет открытых. Закрыты по ходу: дыра «агент читает `settings.bin`» (решение 26.10 — свой приватный контур на диске);
ключ сеанса с контейнером (26.10, вариант (а) — обмен X25519); формат и набор шифров (26.10, вариант (а)).

## Что нашёл в канонах

- В каноне защищённых настроек нет вовсе — правки выданы списком (`060` концепт и архитектура, `040` §6.3,
  `041_builtin`).
- Черновик архитектуры называл акты хранилища ключей `sys.keystore.*` и вызовы macOS `SecItem*`; в коде —
  `protected.keystore.*` (приватный контур защищённых настроек, как `block.*`) и `SecKeychain*` (не требуют
  собирать словари CoreFoundation через `ctypes`). В правках канона — как в коде.

## Новые имена

- Двери менеджера модулей и контекста: `kernel_get_protected_setting_non_atomic/_async`,
  `kernel_set_protected_setting_non_atomic/_async`, `kernel_delete_protected_setting_non_atomic/_async`,
  `kernel_list_protected_settings_non_atomic/_async`, `kernel_reset_protected_settings_async`; внутренняя дверь
  ядра `kernel_check_protected_file_atomic`.
- Акты: домен `protected.*` и `protected.keystore.*` (список — в «Сделано»).
- Виды запросов ядра: `modules.protected_settings.key/get/set/delete/reset`.
- Настройки: `protected_settings_max_file_bytes`, `_max_depth`, `_max_keys`, `_max_name_chars`,
  `_sync_value_chars`, `_sync_value_bytes`, `_sync_file_bytes`, `_generations`, `_lock_deadline_sec`,
  `_containers`, `_key_path`.
- Классы: `ProtectedStore`, `ProtectedContainerBridge`, `ProtectedSettings*Error`.
- Оповещения: `modules.protected_settings_key_created`, `_recovered`, `_corrupted`, `_key_lost`, `_reset`,
  `_key_unprotected`.
- Файлы: `settings.bin`, `settings.bin.<n>`, `settings.bin.tmp`, `settings.lock`, `local.bin` (+ `.tmp`, `.lock`).

## Тесты

- `tests/unit/kernel/test_cipher.py`, `test_cipher_x25519.py` — векторы FIPS-197, SP 800-38A, RFC 8439, RFC 5869,
  RFC 7748 бит в бит; каскад, подпись, порча каждого бита.
- `tests/unit/kernel/test_dbus_wire.py` — разметка D-Bus по байтам спецификации.
- `tests/contract/kernel/acts_manager/test_protected_domain.py` — акты контура на диске.
- `tests/contract/kernel/acts_manager/test_protected_keystore.py` — приватность актов, Secret Service через
  `dbus-daemon`, отказ «не та ОС» у DPAPI и связки ключей.
- `tests/contract/kernel/modules_manager/test_protected_files.py` — публичные `fs.*` на файлах хранилища — отказ.
- `tests/contract/kernel/modules_manager/test_protected_settings.py` — туда-обратно, лимиты, поколения, порча,
  сброс, потеря ключа, параллельные писатели, ключ в Secret Service, запасной путь.
- `tests/contract/kernel/modules_manager/test_protected_containers.py` — родитель, ребёнок, средний контейнер,
  ничего открытым текстом по каналу, подмена байтов, сосед на этой машине, отключённые ответы.
- `tests/lint/test_check_ignored.py` — проверка `.gitignore`.
- Падавший до правки: значение второго вектора RFC 7748 §5.2 в тесте было переписано по памяти неверно — сверено с
  копией векторов (набор pyca), исправлен тест, не код.

## Чеклист §10

1. ✓ Линтеры зелёные (на Python 3.12: на 3.11 разбор репозитория падает на файле модуля gui `viewers.py`, не здесь).
2. ✓ Contract- и unit-тесты зелёные.
3. ✓ Имена — из ТЗ и черновиков; новые — выше.
4. ✓ Нет `except: pass`, `print`, `logging`, сторонних импортов; время и ОС — актами.
5. ✓ Голых примитивов нет; `ctypes`, сокеты и файлы — только в телах актов `kernel/acts/builtin/protected/`.
6. ✓ Разделяемое состояние — `Atomic` слоя `sync/`.
7. ✓ Атомарных дверей у хранилища нет.
8. ✓ Константы с физикой (замеры каскада, лимиты) — комментариями у `PROTECTED_SETTING_SPECS`.
9. ✓ `concept/` и `architecture/` не тронуты.
10. ✓ Ядро о модулях-потребителях не знает; ролей, прав, GUI в коде нет.
11. ✓ Отчёт приложен.
12. ✓ Готовое: замок файла и талоны — слой `sync/`; обёртка потоков — `run_blocking`; слой запросов между мирами —
    `kernel_request_async` и внутренние обработчики `register_request_handler`; дверь проверки файловых актов —
    менеджера блоков; сериализация — 078. Новое — шифры и D-Bus (в stdlib нет), событие «родитель представился» (в
    каналах не было сигнала о докладе родителя; модуль глобальных проверяет признак на тактах таймера — для дверей,
    которым надо ждать, это не годится).
13. ✓ После `update_registries` дерево чистое.

## Готовые механизмы

См. п. 12 чеклиста.

## Дополнение 26.10: секретные поля файлов настроек (ТЗ §2.8; решение архитектора 26.10, вариант (б))

**Сделано.** `kernel/lib/settings_markup/` — сканер мест значений и блоков разметки `#@` (копия либы модуля gui) и
поиск секретных полей; `kernel/modules/settings_secrets.py` — преобразования текста (пусто, маска); менеджер модулей:
забрать вписанное при загрузке (до `init`), при изменении файла и при чтении текста — только корневым миром; маска в
двери чтения, «маска — не менять / `""` — стереть / иное — в хранилище» в двери записи и в замене по месту; копия
настроек модуля — без секретов; двери `kernel_get_settings_secret_non_atomic/_async`; `TomlFileUpdater.replace_bytes_at_load`.
Модуль инференса берёт токен провайдера дверью секрета; оснастка тестов кладёт главный ключ во временный каталог.

**Тесты.** `tests/contract/kernel/modules_manager/test_settings_secrets.py` (10): забрать при загрузке, копия без
секретов, маска, запись (маска, `""`, новое, маска у незаданного — отказ), не-секрет по-прежнему `pending`, замена по
месту, наблюдатель, ребёнок не забирает; стенд инференса — токен ушёл из файла, запрос несёт его заголовком.

**Что нашёл в ядре (не правил).** `kernel/lib/toml_update.update_values` не умеет секции с точкой в имени
(`[providers.alpha]`): самопроверка ищет ключ `'providers.alpha'` как один ключ и отказывает «результат не совпал с
ожидаемой структурой». Замена по месту в таких секциях через `kernel_update_module_settings_async` не работает и без
секретов. Секреты эту дверь обходят (в файле у секрета всегда `""`, писать нечего). Баг ядра — с архитектором.

**Правки канона** — выданы списком (восемь мест: концепт и архитектура 060, приложение о разметке настроек gui §7,
базовые тулы `read_settings` / `write_settings`, настройки инференса).
