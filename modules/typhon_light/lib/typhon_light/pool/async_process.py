# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Процесс-исполнитель со стороны хозяина, поверх подставляемого интерфейса (слой 8).

## Откуда взялся

Рядом жил синхронный `process.py`: он звал `subprocess.Popen` напрямую и уводил ожидание в
потоки. Этот зовёт методы интерфейса и работает асинхронно — потому что процессы и трубы
асинхронны по природе, и синхронная реализация поверх них означает поток, который стоит.
Теперь `process.py` удалён: синхронный путь исполняет эту же работу через дверь хоста
(`run_blocking`), и исполнитель со стороны хозяина один.

**Порядок списаний серотонина повторён дословно** с прежнего синхронного пути. Расхождение
между путями было бы худшим видом ошибки: оно проявилось бы только у того, кто использует
один из двух, и выглядело бы как «у меня почему-то другой расход».

    отправка   упаковали задачу → потратили; списали за передачу → потратили; послали остаток
    приём      заголовок бесплатно
               → РАННИЙ СТРАЖ «остаток не больше посланного»
               → за поле размера и за приём тела, строго ДО чтения тела
               → читаем тело → распаковываем

## Что переводится в RunResult

    штатный результат                              как пришёл
    не упаковали / не оплатили / не приняли        BURNOUT
    канал закрылся или процесс умер                WORKER_CRASHED
    остаток больше посланного, формат битый        PROTOCOL_VIOLATION
    зависание дольше сторожа                       TIMEOUT

После краха, снятия или порчи исполнитель помечается мёртвым — пул его выбросит. После
штатной задачи и после «результат не влез» (тело прочитано, синхронность цела) остаётся
пригодным.

## Ограничение времени — снаружи

Внутри методов интерфейса таймаутов нет намеренно: ожидание ограничивает `wait_for` двери
хоста, и параметр внутри метода дублировал бы механизм, который и так есть.

## Дверь хоста

Время, ожидание с пределом и фоновые задачи — только через дверь (`host.get_host()`); команду и
окружение исполнителя собирает она же (`worker_launch`). Прямых обращений к стандартной
библиотеке здесь нет.
"""

import asyncio

from ..serotonin import Serotonin
from ..errors import TyphonError, ErrorKind, worker_crashed, timed_out, burnout
from ..evaluator import RunResult
from ..config import check_serotonin_transportable
from . import async_frame
from . import frame
from . import message
from . import output
from . import process_io
from ..host import get_host, describe_worker

DEFAULT_TIMEOUT_SECONDS = 300                      # сторож: 5 минут на задачу
SPAWN_TIMEOUT_SECONDS = 60                         # граница на запуск: минута на готовность
_ДИАГНОСТИКА_ПРЕДЕЛ = 64 * 1024                    # сколько последних байт диагностики хранить
_ДИАГНОСТИКА_ОЖИДАНИЕ = 1.0                        # сколько секунд ждать диагностику живого


async def _дождаться_снятой(задача):
    """Снять фоновую задачу и дождаться её конца.

    Её `CancelledError` гасится, но только если отменяют не нас самих: иначе ожидание
    проглотило бы отмену вызывающего, и `run_async` продолжал бы работу после `cancel()`."""
    задача.cancel()
    try:
        await задача
    except asyncio.CancelledError:
        текущая = asyncio.current_task()
        if текущая is not None and текущая.cancelling():
            raise
    except Exception:                                         # noqa: BLE001
        pass                       # слушатель вывода сам ничего не бросает; не наша забота здесь


def _crashed(detail, diagnostics=b""):
    """Крах воркера. Диагностика из stderr подклеивается к сообщению — раньше она уходила
    в DEVNULL, и причина падения оставалась неизвестной."""
    if diagnostics:
        хвост = diagnostics.decode("utf-8", "replace").strip()
        if хвост:
            detail = "%s; воркер сказал: %s" % (detail, хвост[-500:])
    return RunResult(False, None, 0, worker_crashed(detail))


class AsyncWorkerProcess(object):
    """Один процесс-исполнитель под управлением хозяина, поверх интерфейса запуска."""

    def __init__(self, io=None, command=None, env=None, host=None):
        self.alive = False
        self.handle = None
        self._host = host or get_host()
        self._io = io or process_io.get_process_io()
        if command is None or env is None:
            своя_команда, своё_окружение = self._host.worker_launch(describe_worker())
            command = command or своя_команда
            env = env if env is not None else своё_окружение
        self._command = command
        self._env = env
        self.last_diagnostics = b""
        self._ошибка_хоста = None          # первое исключение обработчика или двери за задачу
        self._конец_вывода_получен = False  # слушатель дочитал печать задачи до рамки конца

    @classmethod
    async def start(cls, io=None, command=None, env=None,
                    spawn_timeout=SPAWN_TIMEOUT_SECONDS, host=None):
        """Запустить исполнителя и дождаться его сигнала готовности.

        Ожидание готовности ограничено: оно ловит и зависший старт, и сломанный импорт, и
        просто медленный запуск. Не дождались — запуск не удался, исполнитель выбрасывается,
        а диагностика из stderr попадает в сообщение."""
        worker = cls(io, command, env, host)
        try:
            worker.handle = await worker._io.spawn(worker._command, worker._env)
        except Exception as e:                                    # noqa: BLE001
            raise worker_crashed("не удалось запустить исполнителя: %s" % e)
        worker.alive = True
        try:
            await worker._host.wait_for(
                async_frame.read_ready(worker._io, worker.handle), spawn_timeout)
        except TimeoutError:
            await worker.kill()
            raise worker_crashed("исполнитель не запустился за отведённое время")
        except Exception as e:                                    # noqa: BLE001
            диагностика = await worker._diagnostics()
            await worker.kill()
            подробность = "исполнитель не подал сигнал готовности: %s" % e
            if диагностика:
                подробность += "; воркер сказал: %s" % диагностика.decode(
                    "utf-8", "replace").strip()[-500:]
            raise worker_crashed(подробность)
        return worker

    def is_alive(self):
        return self.alive and self.handle is not None and self._io.is_alive(self.handle)

    async def _слушать_вывод(self, на_вывод):
        """Читать stderr, пока идёт задача, и отдавать печать скрипта немедленно.

        ⚠ Без постоянного чтения вывод копится в трубе и
        приезжает в конце — снаружи это неотличимо от накопления, пока не проверишь.

        Диагностика (настоящий stderr: трассировки, предупреждения) складывается отдельно и
        не смешивается с печатью скрипта: рамки в потоке для того и нужны."""
        # ⚠ ОШИБКИ ХОСТА НЕ ГЛОТАЮТСЯ. Упавший `на_вывод` или `read_stderr` двери у живого
        # процесса — баг хоста, и его надо видеть. Прогон из-за него не рвётся: первое
        # исключение запоминается, обработчик больше не зовётся, а `run_task` поднимает
        # исключение, когда задача доведена (печать всё равно есть в `RunResult.output`,
        # исполнитель цел). Как у TyphonHeavy.
        остаток = b""
        self._конец_вывода_получен = False
        while True:
            try:
                кусок = await self._io.read_stderr(self.handle, 4096)
            except Exception as сбой:                          # noqa: BLE001
                if self._ошибка_хоста is None and self._io.is_alive(self.handle):
                    self._ошибка_хоста = сбой      # у снятого процесса — штатный конец потока
                return
            if not кусок:
                return
            куски, диагностика, остаток, конец = output.разобрать_задачу(остаток + кусок)
            if диагностика:
                self.last_diagnostics = (self.last_diagnostics + диагностика)[-_ДИАГНОСТИКА_ПРЕДЕЛ:]
            for текст in куски:
                if на_вывод is not None and self._ошибка_хоста is None:
                    try:
                        на_вывод(текст)
                    except Exception as сбой:                  # noqa: BLE001
                        self._ошибка_хоста = сбой
            if конец:
                # Вся печать задачи отдана. Дальше в трубе — только диагностика между
                # задачами; её заберёт слушатель следующей задачи.
                self._конец_вывода_получен = True
                return

    async def run_task(self, source, serotonin_amount, inputs=None,
                       timeout=DEFAULT_TIMEOUT_SECONDS, mode="run", на_вывод=None):
        """Прогнать одну задачу. Вернуть RunResult. Исходы задачи — в конверте; наружу уходит
        только исключение кода хоста (обработчик `на_вывод`, `read_stderr` двери у живого
        процесса) — после того, как задача доведена."""
        if not self.is_alive():
            return _crashed("исполнитель уже мёртв")
        check_serotonin_transportable(serotonin_amount)
        serotonin = Serotonin(serotonin_amount)

        # ── сторона хозяина: упаковка + передача ──
        try:
            body = message.pack_task(serotonin, source, inputs, mode)
            serotonin.stress(max(1, len(body)))               # за передачу
        except TyphonError as e:
            # Упаковка отвергла вход (TYPE) или не хватило серотонина на перевозку (BURNOUT).
            # Исполнитель не тронут — остаётся пригодным. Отдаём РЕАЛЬНЫЙ вид ошибки, а не
            # всё подряд как выгорание.
            return RunResult(False, None, max(0, serotonin.remaining), e)

        sent = serotonin.remaining
        self._ошибка_хоста = None
        # ⚠ ЗАДАЧА ДОВЕДЕНА — только когда её кадр результата прочитан целиком (или исполнитель
        # уже признан мёртвым). Отмена вызывающего посреди задачи (`run_async` снят по своему
        # таймауту) оставляет в трубе недочитанный кадр: следующая задача на этом исполнителе
        # прочла бы ЧУЖОЙ результат. Поэтому любой выход без «доведено» — отмена или
        # исключение — снимает исполнителя до того, как пул его увидит. Найдено в TyphonHeavy.
        доведено = False
        слушатель = None
        try:
            try:
                await async_frame.write_frame(self._io, self.handle, sent, body)
            except Exception:                                 # noqa: BLE001
                self._mark_dead()
                доведено = True
                return _crashed("канал отправки закрыт — исполнитель, вероятно, погиб",
                                await self._diagnostics())

            # ── приём под сторожем ──
            # Слушатель вывода работает ПАРАЛЛЕЛЬНО ожиданию результата: иначе печать дошла бы
            # только вместе с ним, то есть перестала бы быть потоком.
            слушатель = self._host.start_background(self._слушать_вывод(на_вывод),
                                                    "typhon-light: вывод исполнителя")
            начало = self._host.monotonic()
            try:
                результат = await self._host.wait_for(self._receive(sent), timeout)
            except TimeoutError:
                await self.kill()      # снять зависшего; читатель разблокируется закрытием
                результат = RunResult(False, None, 0, timed_out())
            доведено = True
            if self.is_alive():
                await self._дочитать_вывод(слушатель, начало, timeout)
            return результат
        finally:
            if not доведено:
                self._mark_dead()
                await self.kill()
            if слушатель is not None:
                await _дождаться_снятой(слушатель)
            if доведено and self._ошибка_хоста is not None:
                сбой, self._ошибка_хоста = self._ошибка_хоста, None
                raise сбой

    async def _дочитать_вывод(self, слушатель, начало, timeout):
        """Дождаться, пока слушатель дочитает печать задачи до рамки конца.

        ⚠ Печать (stderr) и результат (stdout) — разные трубы. Результат часто приходит
        раньше печати: без этого ожидания слушателя снимали, и печать до обработчика не
        доходила (письмо модулей 12.11). Срок — остаток срока задачи.

        Рамки нет в срок — исполнитель снимается: недочитанная печать иначе досталась бы
        слушателю СЛЕДУЮЩЕЙ задачи. Результат при этом верен и отдаётся."""
        остаток_срока = None
        if timeout is not None:
            остаток_срока = max(0.0, timeout - (self._host.monotonic() - начало))
        try:
            await self._host.wait_for(asyncio.shield(слушатель), остаток_срока)
        except TimeoutError:
            pass
        if not self._конец_вывода_получен:
            self._mark_dead()
            await self.kill()

    async def _receive(self, sent):
        # заголовок — бесплатно
        try:
            amount, size = await async_frame.read_header(self._io, self.handle)
        except frame.ChannelClosed:
            self._mark_dead()
            return _crashed("исполнитель закрыл канал (вероятно, крах)",
                            await self._diagnostics())
        except TyphonError as e:
            await self.kill(); self._mark_dead()
            return RunResult(False, None, 0, e)               # порча заголовка
        except Exception:                                     # noqa: BLE001
            self._mark_dead()
            return _crashed("сбой чтения заголовка результата", await self._diagnostics())

        # ранний страж: остаток не может вырасти
        try:
            frame.guard_not_grown(amount, sent)
        except TyphonError as e:
            await self.kill(); self._mark_dead()
            return RunResult(False, None, 0, e)               # PROTOCOL_VIOLATION

        recv = Serotonin(amount)
        # за поле размера и за приём тела — строго ДО чтения тела
        try:
            frame.charge_receive(recv, size)
        except TyphonError:
            # не можем оплатить приём — телу не доверяем, не читаем; исполнителя выбрасываем
            await self.kill(); self._mark_dead()
            return RunResult(False, None, 0, burnout())

        try:
            body = await async_frame.read_body(self._io, self.handle, size)
        except TyphonError as e:
            await self.kill(); self._mark_dead()
            return RunResult(False, None, 0, e)               # обрыв посреди тела — порча
        except Exception:                                     # noqa: BLE001
            await self.kill(); self._mark_dead()
            return _crashed("обрыв тела результата", await self._diagnostics())

        # распаковка результата (вход недоверенный)
        try:
            ok, value, error, input_reads, output = message.unpack_result(recv, body)
        except TyphonError as e:
            if e.kind == ErrorKind.BURNOUT:
                # тело прочитано, синхронность цела — исполнитель пригоден, результат не влез
                return RunResult(False, None, max(0, recv.remaining), burnout())
            await self.kill(); self._mark_dead()              # порча формата — выбрасываем
            return RunResult(False, None, 0, e)
        return RunResult(ok, value, recv.remaining, error, input_reads, output)

    async def _diagnostics(self):
        """Последние слова воркера. Сохраняются, чтобы вызывающий мог их прочесть.

        Дописываются к уже накопленному: слушатель вывода читает тот же stderr параллельно и
        мог забрать диагностику раньше."""
        # У живого процесса чтение stderr ждёт данных — без предела ожидание было бы вечным
        # (например, когда исполнитель жив, но прислал мусор вместо сигнала готовности).
        собрано = bytearray()
        try:
            await self._host.wait_for(
                async_frame.drain_stderr(self._io, self.handle, собрано=собрано),
                _ДИАГНОСТИКА_ОЖИДАНИЕ)
        except TimeoutError:
            pass
        свежее = bytes(собрано)
        self.last_diagnostics = (self.last_diagnostics + свежее)[-_ДИАГНОСТИКА_ПРЕДЕЛ:]
        return self.last_diagnostics

    async def close(self):
        """Завершить исполнителя. Мягкого пути через закрытие входа у интерфейса нет —
        закрытие трубы не входит в контракт, поэтому снимаем жёстко."""
        await self.kill()

    async def kill(self):
        if self.handle is not None:
            try:
                await self._io.kill(self.handle)
            except Exception:                                 # noqa: BLE001
                pass
        self.alive = False

    def _mark_dead(self):
        self.alive = False
