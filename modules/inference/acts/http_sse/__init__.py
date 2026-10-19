# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Транспорт тел актов инференса и временных актов `net.http_client.*` (ТЗ 2.2 §2.1, §1.1 п.7; вердикты Н1, Н5):
HTTP/1.1 на `http.client` и `ssl` stdlib. Часть тел актов — выходит во внешний мир (линтер: `modules/<модуль>/acts/**`);
JSON не трогает — возит байты и строки потока. Переедет поставщику `net` без смены тел актов."""
