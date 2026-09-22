# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Грязный стенд линтеров: все нарушения сразу, в одном файле-модуле (навык `linters` §7).

Проверяет не отдельное правило, а прогон целиком: ровно N нарушений, каждое со своим адресом канона.
Файл намеренно невозможен как настоящий модуль — это данные тестов, линтер по нему в прогоне не ходит.
"""
import threading  # НАРУШЕНИЕ
import requests  # НАРУШЕНИЕ
import json  # НАРУШЕНИЕ
from modules.roles.public.api import check_rights  # НАРУШЕНИЕ


class DemoModule:  # НАРУШЕНИЕ
    pass


def init(ctx):
    ctx.kernel_register_act_atomic('fs.file.read', lambda path: None)  # НАРУШЕНИЕ
    print('модуль загружен')  # НАРУШЕНИЕ
    lock = threading.Lock()  # НАРУШЕНИЕ
    data = json.dumps({'rights': check_rights})  # пометки нет: нарушение — сам импорт json выше
    return open('/etc/hosts'), lock, data, requests  # НАРУШЕНИЕ


def kernel_apply_rights_atomic(ctx):  # НАРУШЕНИЕ
    return None
