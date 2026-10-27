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


def read_configs(ctx, registry, files):
    """→ список пар (путь как в настройках, `ServerConfig`) в порядке файлов и записей."""
    entries = []
    reader = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME)
    for path in files:
        full = resolve(path)
        try:
            raw = reader.run(full, hints=HINTS).value
            text = raw.decode('utf-8-sig')
            _, servers = parse_config(registry, text, os.path.basename(full), path)
        except OSError as error:
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'mcp_tools.config_error', f'{path}: не прочитан ({type(error).__name__})')
            continue
        except UnicodeDecodeError:
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'mcp_tools.config_error', f'{path}: не UTF-8')
            continue
        except ConfigError as error:
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'mcp_tools.config_error', str(error))
            continue
        for server in servers:
            if server.unknown:
                ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.config_unknown_fields',
                                         f'{path} / {server.name}: незнакомые поля {", ".join(server.unknown)} '
                                         f'сохранены как есть')
            entries.append((path, server))
    return entries
