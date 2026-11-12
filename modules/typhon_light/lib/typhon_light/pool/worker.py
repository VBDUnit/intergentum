# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment

"""
Процесс-исполнитель (слой 8). Запускается как `python -m typhon_light.pool.worker`.

Что делает: в цикле читает из своего входного канала кадр-задачу, прогоняет её через внутрипроцессное
ядро интерпретатора, пишет в выходной канал кадр-результат, и так до закрытия входного канала.

Серотонин на стороне исполнителя: остаток приезжает в заголовке кадра-задачи; за распаковку задачи,
за саму работу и за упаковку результата он тратится; за отправку результата — тоже. Поэтому в отдельном
процессе серотонина уходит больше, чем в текущем, — это правильно. Если результат не влезает в остаток
(или случился внутренний сбой), отдаём готовый кадр-выгорание/ошибку и остаток 0.

Завершение:
  • вход закрыт (хозяин ушёл или больше нет задач) → выходим спокойно;
  • раз в 5 секунд проверяем, жив ли процесс-родитель (его номер приходит в переменной окружения);
    родитель мёртв → немедленно завершаемся, не доделывая (потеря незавершённой задачи допустима). Это страховка на
    случай, если закрытие канала по какой-то причине не сработало.

Канал двоичный. На Windows обязательно переводим stdin/stdout в двоичный режим, иначе перевод строк
испортит байты кадра.
"""

import os
import sys
import threading
import time

from ..serotonin import Serotonin
from ..errors import TyphonError
from . import frame
from . import message
from . import output
from . import limits
from ..evaluator import __run_internal as _run_internal   # внутрипроцессное ядро
from ..analyze import _analyze_to_runresult               # ядро статического анализа

_PARENT_CHECK_SECONDS = 5


def parent_alive(pid):
    """Жив ли процесс с номером pid. Кроссплатформенно (POSIX и Windows)."""
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        if not ok:
            return False
        return code.value == STILL_ACTIVE
    # POSIX: сигнал 0 ничего не шлёт, только проверяет существование процесса.
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True            # процесс есть, просто нет прав слать ему сигнал


def _watch_parent(pid):
    """Фоновый сторож: родитель умер → немедленно завершаем процесс."""
    while True:
        time.sleep(_PARENT_CHECK_SECONDS)
        if not parent_alive(pid):
            os._exit(0)


def _run_task(serotonin, body):
    """Выполнить одну задачу из тела `body`. Вернуть (остаток_серотонина, тело_результата).

    Любая наша ошибка или неожиданный сбой превращается в готовый кадр-результат — исполнитель остаётся
    живым и пригодным для следующих задач (настоящий крах рантайма мы поймать не можем, и тогда процесс
    просто умрёт, а хозяин это заметит)."""
    try:
        mode, source, inputs = message.unpack_task(serotonin, body)
        if mode == "analyze":
            result = _analyze_to_runresult(source, serotonin.remaining)   # стата едет как value
        else:
            # Канал вывода — ЖИВОЙ stderr: печать скрипта уходит наружу немедленно, а не
            # копится до конца прогона. Вызывающий показывает её человеку, ПОКА скрипт ещё
            # работает; накопленное всё равно приедет в результате.
            result = _run_internal(source, serotonin.remaining, inputs,
                                   output_sink=output.Вывод(sys.stderr.buffer))
        out = Serotonin(result.serotonin_remaining)
        out_body = message.pack_result(out, result.ok, result.value, result.error,
                                       result.input_reads, result.output)
        out.stress(max(1, len(out_body)))                  # за отправку
        return out.remaining, out_body
    except TyphonError:
        # не приняли/не упаковали/не отправили в рамках остатка → отдаём выгорание, остаток 0
        return 0, message.BURNOUT_BODY
    except Exception:
        # неожиданный внутренний сбой → чистая внутренняя ошибка, не утечка диагностики
        return 0, message.INTERNAL_BODY


def process_one(stdin, stdout):
    """Принять одну задачу и отправить один результат. ChannelClosed пробрасывается наверх (выход)."""
    sent_amount, size = frame.read_header(stdin)           # бесплатно; ChannelClosed = хозяин ушёл
    body = frame.read_body(stdin, size)                    # хозяин доверенный — читаем, держим синхронность
    serotonin = Serotonin(sent_amount)
    remaining, out_body = _run_task(serotonin, body)
    _конец_вывода()
    frame.write_frame(stdout, remaining, out_body)


def _конец_вывода():
    """Рамка «конец вывода задачи» в stderr — СТРОГО до кадра результата в stdout.

    Печать и результат идут по разным трубам, порядка между ними нет. Хозяин дочитывает
    stderr до этой рамки и только потом снимает слушателя — иначе печать, лежавшая в трубе,
    терялась (письмо модулей 12.11). Сначала сбрасывается текстовый слой: `sys.stdout`
    подменён на `sys.stderr`, и случайная печать оттуда должна лечь ДО рамки."""
    try:
        sys.stderr.flush()
        sys.stderr.buffer.write(output.КОНЕЦ_ЗАДАЧИ)
        sys.stderr.buffer.flush()
    except Exception:                       # noqa: BLE001
        pass          # stderr недоступен — хозяин дождётся срока и снимет исполнителя


def _claim_protocol_channel():
    """Забрать stdout ИСКЛЮЧИТЕЛЬНО под протокол, а печать увести в stderr.

    ⚠ ЗАЧЕМ. Протокол едет кадрами по stdout, и `print()` пишет туда же. Любой посторонний
    вывод — из нашего кода, из отладки, из библиотеки, которую кто-то однажды заимпортит, —
    вклинивается в поток и СДВИГАЕТ ВСЕ ПОСЛЕДУЮЩИЕ КАДРЫ. Хозяин читает заголовок не с той
    позиции, получает мусорную длину и либо валится, либо ждёт вечно.

    Воспроизведено: `print("SERVICE NOISE")` перед кадром даёт хозяину `b'SERVICE '` вместо
    заголовка. Отладочная печать, добавленная в воркер «на минуту», ломает весь транспорт —
    и ломает не сразу, а на следующем кадре, что делает поиск причины крайне неприятным.

    Приём стандартный для процессов с протоколом на stdout (так делают языковые серверы и
    отладчики): труба забирается по дескриптору, а `sys.stdout` подменяется на `sys.stderr`.
    После этого печатать в протокол физически нечем: даже `sys.__stdout__` уже не ведёт
    туда, куда идут кадры.

    stderr остаётся диагностическим каналом — вызывающий читает его через `read_stderr`."""
    канал = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    try:
        sys.stdout.flush()
    except Exception:                       # noqa: BLE001
        pass
    sys.stdout = sys.stderr                 # печать уходит в диагностику, не в протокол
    return канал


def main():
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)

    pid_env = os.environ.get("TYPHON_PARENT_PID")
    if pid_env:
        try:
            parent_pid = int(pid_env)
        except ValueError:
            parent_pid = None
        if parent_pid is not None:
            threading.Thread(target=_watch_parent, args=(parent_pid,), daemon=True).start()

    stdin = sys.stdin.buffer
    stdout = _claim_protocol_channel()
    limits.install_in_worker()       # потолок памяти (жёсткая стена + мягкий монитор) ДО любых задач
    frame.write_ready(stdout)        # импорты прошли, мы готовы — сообщаем хозяину
    while True:
        try:
            process_one(stdin, stdout)
        except frame.ChannelClosed:
            return                  # вход закрыт — спокойно выходим
        except (BrokenPipeError, OSError):
            return                  # канал сломан — выходим
        except Exception:
            return                  # неожиданное на уровне канала — выходим, хозяин увидит как крах


if __name__ == "__main__":
    main()
