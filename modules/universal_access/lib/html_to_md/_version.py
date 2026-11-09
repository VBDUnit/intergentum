# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_version — версия библиотеки для внутренних модулей (User-Agent, front matter).

Та же строка явно присвоена в `__init__.py` (`__version__ = "…"`) и записана в `LIB.toml`;
совпадение всех трёх проверяет tests/test_host.py::TestVersion. Версия КОНТРАКТА — отдельно,
`_contract.__version__` (= `html_to_md.CONTRACT_VERSION`)."""

LIB_VERSION = "0.5.0"
