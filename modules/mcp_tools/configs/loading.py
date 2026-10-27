# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чтение конфигов из настроек (`[configs].files`): файл — синхронным актом `fs.file.read` (из `init`, вне замка),
формат — реестром адаптеров. Путь без папки — в папке модуля. Файл, который не прочитан или не узнан, — ошибка
конфига (`mcp_tools.config_error`, ERROR) и пропуск: остальные файлы работают. Неизвестные поля записей —
`mcp_tools.config_unknown_fields` (WARNING): они сохранены в записи, не потеряны молча."""
import os

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from modules.mcp_tools.configs.adapters import parse_config
from modules.mcp_tools.configs.model import ConfigError
from modules.mcp_tools.transports.base import HINTS

#: Папка модуля: пакет грузится по абсолютному пути (навык `modules`, ямы: `os.path.abspath` читает текущий каталог).
MODULE_DIR = os.path.dirname(os.path.dirname(__file__))


def resolve(path):
    return path if os.path.isabs(path) else os.path.join(MODULE_DIR, path)


def config_files(settings):
    """Файлы конфигов по порядку приоритета: свои (`[configs].files`), затем включённые импорты чужих клиентов в
    порядке реестра источников (Р4: чужой файл читается, только если человек включил его сущность)."""
    from modules.mcp_tools.sources import SOURCES
    files = list(settings.configs.files)
    order = {source.name: index for index, source in enumerate(SOURCES)}
    for name, entry in sorted(settings.imports.items(), key=lambda item: (order.get(item[0], len(order)), item[0])):
        if entry.enabled and entry.path and entry.path not in files:
            files.append(entry.path)
    return files


def read_configs(ctx, registry, files, errors=None):
    """→ список пар (путь как в настройках, `ServerConfig`) в порядке файлов и записей; `errors` — словарь, куда
    положить причину по каждому непрочитанному файлу (статус импорта)."""
    errors = {} if errors is None else errors
    entries = []
    reader = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME)
    for path in files:
        full = resolve(path)
        try:
            raw = reader.run(full, hints=HINTS).value
            text = raw.decode('utf-8-sig')
            _, servers = parse_config(registry, text, os.path.basename(full), path)
        except OSError as error:
            errors[path] = f'не прочитан ({type(error).__name__})'
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'mcp_tools.config_error', f'{path}: {errors[path]}')
            continue
        except UnicodeDecodeError:
            errors[path] = 'не UTF-8'
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'mcp_tools.config_error', f'{path}: не UTF-8')
            continue
        except ConfigError as error:
            errors[path] = error.reason
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'mcp_tools.config_error', str(error))
            continue
        for server in servers:
            if server.unknown:
                ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.config_unknown_fields',
                                         f'{path} / {server.name}: незнакомые поля {", ".join(server.unknown)} '
                                         f'сохранены как есть')
            entries.append((path, server))
    return entries
