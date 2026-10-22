# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля gui — только то, чего в сущностях ядра нет (арх gui §4, §16): контекст, настройки, имена своих
регистраций. Реестр просмотрщиков, память ожиданий и кеш смысла тулов придут с их шагами; в снимок из этого едет
только реестр просмотрщиков (`get_i_state`)."""

CTX = None
SETTINGS = None
#: Имена своих актов — `unload` снимает их в обратном порядке.
ACTS = ()


def reset():
    global CTX, SETTINGS, ACTS
    CTX = None
    SETTINGS = None
    ACTS = ()
