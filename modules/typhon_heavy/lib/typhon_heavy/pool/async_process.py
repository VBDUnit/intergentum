# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Процесс-исполнитель со стороны хозяина, поверх подставляемого интерфейса (слой 8).

## Чем отличается от `process.py`

Тот зовёт `subprocess.Popen` напрямую и работает синхронно, уводя ожидание в потоки. Этот
зовёт методы интерфейса и работает асинхронно — потому что процессы и трубы асинхронны по
природе, и синхронная реализация поверх них означает поток, который стоит.

**Порядок списаний серотонина повторён дословно.** Расхождение между синхронным и асинхронным
путём было бы худшим видом ошибки: оно проявилось бы только у того, кто использует один из
двух, и выглядело бы как «у меня почему-то другой расход».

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

Время, ожидание с пределом, сон и фоновые задачи — только через дверь (`host.get_host()`);
команду и окружение исполнителя собирает она же (`worker_launch` по `describe_worker()`).
"""

import asyncio

from ..host import get_host, describe_worker, has_method
from ..serotonin import Serotonin
from ..errors import TyphonError, ErrorKind, worker_crashed, timed_out, burnout
from ..evaluator import RunResult
from ..config import check_serotonin_transportable
from . import async_frame
from . import frame
from . import message
from . import process_io
from ..output_stream import (_МАРКЕР as _МАРКЕР_ПЕЧАТИ, _КОНЕЦ_ЗАГОЛОВКА,
                             МАКСИМУМ_КУСКА as _МАКСИМУМ_КУСКА_ПЕЧАТИ)

DEFAULT_TIMEOUT_SECONDS = 900                      # сторож: 15 минут на задачу
SPAWN_TIMEOUT_SECONDS = 60                         # граница на запуск: минута на готовность

_ДИАГНОСТИКА_ПРЕДЕЛ = 64 * 1024        # сколько последних байт диагностики хранить
_КУСОК_STDERR = 64 * 1024              # одно чтение stderr
_ДОЧИТКА_ТИШИНА = 0.05                 # дочитка без метки конца: столько тишины — значит всё
_ДОЧИТКА_ПРЕДЕЛ = 2.0                  # и не дольше этого всего: болтливый воркер не держит
_ОПРОС_STDERR = 0.02                   # пауза, если интерфейс отдал b"" живому процессу


def _начало_оборванного_маркера(поток, от):
    """Где начинается обрывок маркера кадра в самом конце потока (или конец потока)."""
    for длина in range(min(len(_МАРКЕР_ПЕЧАТИ) - 1, len(поток) - от), 0, -1):
        if поток.endswith(_МАРКЕР_ПЕЧАТИ[:длина]):
            return len(поток) - длина
    return len(поток)


def _разобрать_с_хвостом(поток):
    """Разделить прочитанное из stderr на печать, диагностику и недочитанный хвост.

    Возвращает `(куски_печати, диагностика, хвост, конец_задачи)`. Хвост — начало кадра
    (или обрывок маркера), который ещё не пришёл целиком: его надо приклеить к следующему
    чтению. `конец_задачи` — встретилась метка `process_io.КОНЕЦ_ЗАДАЧИ_STDERR`; сама метка
    ни в печать, ни в диагностику не попадает.

    ⚠ Было: `разобрать_поток` над накопленным и хвост выбрасывался, едва в чтении нашлось
    хоть что-то. Кадр, разрезанный границей чтения, уходил в никуда — в пробе на 3000
    печатях доходило 2280. Правила разбора те же, что у `output_stream.разобрать_поток`:
    читатель берёт ровно заявленное число байт и содержимое не разбирает.

    Кадр с заявленным размером больше `МАКСИМУМ_КУСКА` воркер не пишет никогда: такой
    «маркер» — случайное совпадение в диагностике, и ждать его тело значило бы держать в
    хвосте всё, что идёт следом.
    """
    печать = []
    диагностика = bytearray()
    конец = False
    поз = 0
    длина_заголовка = len(_МАРКЕР_ПЕЧАТИ) + 8 + len(_КОНЕЦ_ЗАГОЛОВКА)
    while поз < len(поток):
        начало = поток.find(_МАРКЕР_ПЕЧАТИ, поз)
        if начало < 0:
            обрыв = _начало_оборванного_маркера(поток, поз)
            диагностика.extend(поток[поз:обрыв])
            return печать, bytes(диагностика), поток[обрыв:], конец
        диагностика.extend(поток[поз:начало])
        заголовок = поток[начало:начало + длина_заголовка]
        if len(заголовок) < длина_заголовка:
            return печать, bytes(диагностика), поток[начало:], конец
        if заголовок == process_io.КОНЕЦ_ЗАДАЧИ_STDERR:
            конец = True
            поз = начало + длина_заголовка
            continue
        размер = None
        if заголовок[-1:] == _КОНЕЦ_ЗАГОЛОВКА:
            try:
                размер = int(заголовок[len(_МАРКЕР_ПЕЧАТИ):len(_МАРКЕР_ПЕЧАТИ) + 8], 16)
            except ValueError:
                размер = None
        if размер is None or размер < 0 or размер > _МАКСИМУМ_КУСКА_ПЕЧАТИ:
            # Не наш кадр: маркер совпал случайно. Отдаём байт и ищем дальше.
            диагностика.extend(поток[начало:начало + 1])
            поз = начало + 1
            continue
        тело_по = начало + длина_заголовка + размер
        if тело_по > len(поток):
            return печать, bytes(диагностика), поток[начало:], конец
        печать.append(поток[начало + длина_заголовка:тело_по])
        поз = тело_по
    return печать, bytes(диагностика), b"", конец


def _crashed(detail, diagnostics=b""):
    """Крах воркера. Диагностика из stderr подклеивается к сообщению — раньше она уходила
    в DEVNULL, и причина падения оставалась неизвестной."""
    if diagnostics:
        хвост = diagnostics.decode("utf-8", "replace").strip()
        if хвост:
            detail = "%s; воркер сказал: %s" % (detail, хвост[-500:])
    return RunResult(False, None, 0, worker_crashed(detail))


# ─────────────────────── ОТВЕТ НА ЗАПРОС ЯДРА ───────────────────────
#
# Первый байт ответа говорит, состоялся обмен или нет. Иначе ядро не отличит настоящий пустой
# ответ (законный) от отказа канала — и то, и другое пришло бы как b"".
#
# ⚠ Метка съедается транспортом и до ядра не доходит: ядро получает СВОИ байты, без нашей
# служебной приписки. Библиотека остаётся курьером — она добавляет метку только на время
# перевозки, как наклейку на посылку.
_CORE_OK = b"\x01"
_CORE_FAIL = b"\x00"


async def _дождаться_снятой(задача):
    """Дождаться конца фоновой задачи, которую только что сняли (`cancel()`).

    Ожидание снятой задачи поднимает `CancelledError` — это её штатный конец, и он гасится.
    Но так же выглядела бы отмена НАС САМИХ, пришедшая в эту же секунду: её гасить нельзя,
    иначе отмена `run_async` потерялась бы в уборке."""
    try:
        await задача
    except asyncio.CancelledError:
        текущая = asyncio.current_task()
        if текущая is not None and текущая.cancelling():
            raise
    except Exception:                                             # noqa: BLE001
        pass            # сборщик свои ошибки хранит сам (`_ошибка_хоста`), здесь им не место


def _асинхронный(обработчик):
    """Обработчик — корутинная функция (или объект с асинхронным `__call__`)."""
    return (asyncio.iscoroutinefunction(обработчик)
            or asyncio.iscoroutinefunction(getattr(обработчик, "__call__", None)))


class AsyncWorkerProcess(object):
    """Один процесс-исполнитель под управлением хозяина, поверх интерфейса запуска."""

    def __init__(self, io=None, command=None, env=None, host=None):
        self.alive = False
        self.handle = None
        self._host = host or get_host()
        self._io = io or process_io.get_process_io()
        if command is None or env is None:
            своя_команда, своё_окружение = self._host.worker_launch(describe_worker())
            command = своя_команда if command is None else command
            env = своё_окружение if env is None else env
        self._command = command
        self._env = env
        # Обработчик запросов ядра — на ЗАДАЧУ, а не на воркер: воркер переиспользуется, и
        # соответствие, державшееся бы на глобальном состоянии, дало бы второму прогону чужой
        # обработчик.
        self._core_handler = None
        self._core_timeout = 30.0
        # ⚠ Куда отдавать вывод скрипта ПО ХОДУ. Ставится на задачу.
        #
        # Без этого печать доезжала бы только в результате — то есть в конце, а смысл её в
        # том, чтобы видеть работу ПОКА она идёт. Поймано проверкой: кадр в stderr воркер
        # писал правильно, но асинхронный путь его не вычитывал вовсе.
        self._on_output = None
        self.last_diagnostics = b""
        # Сборщик stderr задачи и недочитанный хвост кадра печати между чтениями.
        self._сборщик = None
        self._хвост_stderr = b""
        self._конец_задачи_виден = False
        # ⚠ Исключение обработчика хоста (`on_output`) или двери при чтении stderr — НЕ
        # глотается. Было: любое такое исключение гасилось молча, и ошибка в обработчике хоста
        # — баг хоста — не была видна никому. Теперь первая запоминается и поднимается из
        # `run_task`, когда задача доведена до конца и исполнитель приведён в порядок.
        self._ошибка_хоста = None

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
        except asyncio.CancelledError:
            # До READY дескриптор уже наш, а пул ещё не получил исполнителя.
            await worker.kill()
            raise
        except TimeoutError:
            await worker.kill()
            raise worker_crashed("исполнитель не запустился за отведённое время")
        except Exception as e:                                    # noqa: BLE001
            try:
                диагностика = await worker._diagnostics()
            finally:
                await worker.kill()
            подробность = "исполнитель не подал сигнал готовности: %s" % e
            if диагностика:
                подробность += "; воркер сказал: %s" % диагностика.decode(
                    "utf-8", "replace").strip()[-500:]
            raise worker_crashed(подробность)
        return worker

    def is_alive(self):
        return self.alive and self.handle is not None and self._io.is_alive(self.handle)

    async def run_task(self, source, serotonin_amount, inputs=None,
                       timeout=DEFAULT_TIMEOUT_SECONDS, mode="run",
                       creates=None, options=None, on_core_request=None, on_output=None):
        """Прогнать одну задачу. Вернуть RunResult. Наружу не бросает — все исходы в конверте."""
        if not self.is_alive():
            return _crashed("исполнитель уже мёртв")
        check_serotonin_transportable(serotonin_amount)
        # ⚠ Ставится на КАЖДУЮ задачу и снимается после: иначе следующий прогон через тот же
        # воркер получил бы обработчик предыдущего.
        self._core_handler = on_core_request
        self._on_output = on_output
        # ⚠ Сборщик stderr работает ВСЕГДА, а не только при `on_output`.
        #
        # Было: без `on_output` stderr не читал никто. Скрипт, напечатавший больше буфера
        # трубы (3000 строк по 100 символов), вставал на записи, результата не присылал, а
        # таймаут задачи не спасал: снятие ждало процесс, чья труба не дочитана. Печать
        # нужна вызывающему в `RunResult.output` (она едет в кадре результата), а труба
        # обязана читаться, иначе этот кадр не придёт.
        #
        # Фоновой задачей, а не перед чтением заголовка: `read_header` блокирует до прихода
        # кадра, а скрипт может печатать минуту, не присылая ничего.
        self._конец_задачи_виден = False
        self._ошибка_хоста = None
        self._сборщик = self._host.start_background(self._собирать_stderr(),
                                                   "typhon-heavy: вывод исполнителя")
        доведена = False
        try:
            итог = await self._run_task_body(source, serotonin_amount, inputs, timeout,
                                             mode, creates, options)
            доведена = True
        finally:
            if not доведена:
                # ⚠ Задача прервана снаружи — отменой (`run_async` сняли по таймауту вызывающего
                # или удалили инструмент) или исключением. Исполнитель остался ПОСРЕДИ обмена:
                # в трубе может лежать недочитанный результат. Было: он возвращался в пул как
                # живой, и следующая задача прочитала бы чужой результат. Теперь — мёртв и
                # снят; пул освободит его место и не выдаст его больше никому.
                self._mark_dead()
                await self.kill()
            # ⚠ Сборщик снимается ВСЕГДА, включая таймаут и падение, — и после снятия
            # stderr дочитывается: то, что напечаталось перед самым концом, тоже нужно.
            await self._остановить_сборщик()
            self._core_handler = None
            self._on_output = None
        if self._ошибка_хоста is not None:
            ошибка, self._ошибка_хоста = self._ошибка_хоста, None
            raise ошибка
        return итог

    async def _run_task_body(self, source, serotonin_amount, inputs, timeout, mode,
                             creates, options):
        serotonin = Serotonin(serotonin_amount)

        # ── сторона хозяина: упаковка + передача ──
        try:
            # ⚠ Кадр задачи в Heavy — пятёрка, а не тройка: к режиму, исходнику и входам
            # добавились инструкции создать фасады и параметры прогона (множитель, потолок
            # кортизола, пути к фасадам и ядру ФС, правила доступа). У Light этого нет.
            body = message.pack_task(serotonin, source, inputs, mode, creates, options)
            serotonin.stress(max(1, len(body)))               # за передачу
        except TyphonError as e:
            # Упаковка отвергла вход (TYPE) или не хватило серотонина на перевозку (BURNOUT).
            # Исполнитель не тронут — остаётся пригодным. Отдаём РЕАЛЬНЫЙ вид ошибки, а не
            # всё подряд как выгорание.
            return RunResult(False, None, max(0, serotonin.remaining), e)

        sent = serotonin.remaining
        try:
            await async_frame.write_frame(self._io, self.handle, sent, body)
        except Exception:                                     # noqa: BLE001
            self._mark_dead()
            return _crashed("канал отправки закрыт — исполнитель, вероятно, погиб",
                            await self._diagnostics())

        # ── приём под сторожем ──
        try:
            return await self._host.wait_for(self._receive(sent), timeout)
        except TimeoutError:
            await self.kill()          # снять зависшего; читатель разблокируется закрытием
            return RunResult(False, None, 0, timed_out())

    async def _receive(self, sent):
        # заголовок — бесплатно
        try:
            amount, size = await self._read_header_serving_core(sent)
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
            # Кадр результата — семёрка: плюс записи trace (текст фасада и данные скрипта
            # раздельно), список тронутых файлов и вывод скрипта.
            ok, value, error, input_reads, trace, files_touched, output = message.unpack_result(
                recv, body)
        except TyphonError as e:
            if e.kind == ErrorKind.BURNOUT:
                # тело прочитано, синхронность цела — исполнитель пригоден, результат не влез
                return RunResult(False, None, max(0, recv.remaining), burnout())
            await self.kill(); self._mark_dead()              # порча формата — выбрасываем
            return RunResult(False, None, 0, e)
        return RunResult(ok, value, recv.remaining, error, input_reads, trace,
                         files_touched, output)

    # ───────────────────────── stderr: печать и диагностика ─────────────────────────

    def _копить_диагностику(self, байты):
        """Диагностика копится окном последних `_ДИАГНОСТИКА_ПРЕДЕЛ` байт: воркер в петле
        падения может писать бесконечно, и неограниченный накопитель стал бы новой бедой."""
        if байты:
            self.last_diagnostics = (self.last_diagnostics + байты)[-_ДИАГНОСТИКА_ПРЕДЕЛ:]

    def _принять_stderr(self, кусок):
        """Разобрать прочитанное: печать — вызывающему, диагностику — в окно, хвост — ждать."""
        печать, диагностика, self._хвост_stderr, конец = _разобрать_с_хвостом(
            self._хвост_stderr + кусок)
        if конец:
            self._конец_задачи_виден = True
        self._копить_диагностику(диагностика)
        на_вывод = self._on_output
        if на_вывод is None:
            return
        for кадр_данных in печать:
            if self._ошибка_хоста is not None:
                return            # обработчик уже упал: звать его снова — множить ту же ошибку
            try:
                на_вывод(кадр_данных)
            except Exception as e:                               # noqa: BLE001
                # Прогон и сбор не роняем — печать доедет в `RunResult.output`, — но ошибку
                # обработчика хоста запоминаем: `run_task` поднимет её в конце задачи.
                self._ошибка_хоста = e

    async def _собирать_stderr(self):
        """Пока идёт задача — вычитывать stderr.

        Пустое чтение у мёртвого процесса — конец потока. У живого — подставной интерфейс
        вправе отдать b"" вместо ожидания: тогда короткая пауза и снова.

        Исключение чтения у снятого или умершего процесса — конец потока: так дверь отвечает
        на дескриптор, которого больше нет. У ЖИВОГО процесса это ошибка двери, то есть хоста,
        и она запоминается — `run_task` поднимет её в конце задачи. Было: любое исключение
        гасилось молча.
        """
        try:
            while True:
                кусок = await self._io.read_stderr(self.handle, _КУСОК_STDERR)
                if кусок:
                    self._принять_stderr(кусок)
                    continue
                if not self._io.is_alive(self.handle):
                    return
                await self._host.sleep(_ОПРОС_STDERR)
        except asyncio.CancelledError:
            raise
        except Exception as e:                                   # noqa: BLE001
            if self.alive and self._io.is_alive(self.handle) and self._ошибка_хоста is None:
                self._ошибка_хоста = e
            return

    async def _остановить_сборщик(self):
        """Снять сборщик и дочитать stderr до пустоты.

        ⚠ Было: «последний глоток» — одно чтение в 64 КБ из отменённой задачи. Всё, что
        лежало в трубе сверх него, терялось. Теперь читаем до метки конца задачи (воркер
        пишет её перед результатом, так что всё напечатанное лежит до неё). Нет метки —
        процесс снят, упал или интерфейс её не передаёт — читаем до конца потока, пустого
        чтения или `_ДОЧИТКА_ТИШИНА` без новых байт. Общий предел — чтобы воркер, пишущий
        без остановки, не держал хозяина.

        Читатель stderr всегда один: два ожидающих чтения одной трубы asyncio не допускает.
        """
        сборщик, self._сборщик = self._сборщик, None
        if сборщик is not None:
            сборщик.cancel()
            await _дождаться_снятой(сборщик)
        if self.handle is None:
            return
        срок = self._host.monotonic() + _ДОЧИТКА_ПРЕДЕЛ
        while not self._конец_задачи_виден and self._host.monotonic() < срок:
            try:
                кусок = await self._host.wait_for(
                    self._io.read_stderr(self.handle, _КУСОК_STDERR), _ДОЧИТКА_ТИШИНА)
            except Exception:                                    # noqa: BLE001
                # Тишина, конец потока или снятый процесс — хватит. Здесь исключение двери не
                # запоминается: дочитка идёт и после снятия исполнителя, когда дескриптора
                # уже нет, и это её штатный конец.
                break
            if not кусок:
                break
            self._принять_stderr(кусок)
        # Задача кончилась, а кадр так и не дописан (процесс убит посреди записи) — гадать,
        # что там было, значит выдумывать вывод. Остаток уходит в диагностику.
        if self._хвост_stderr:
            self._копить_диагностику(self._хвост_stderr)
            self._хвост_stderr = b""

    async def _read_header_serving_core(self, sent):
        """Прочитать заголовок результата, обслужив по дороге запросы ядра.

        ⚠ **Кадры двух видов едут по ОДНОЙ трубе**, и запрос ядра приходит ПОСРЕДИ работы —
        между отправкой задачи и получением результата. Не обслужив его здесь, мы приняли бы
        запрос за результат и разобрали как чужие данные.

        Цикл, а не однократная проверка: запросов может быть сколько угодно подряд, и каждый
        обязан получить свой ответ, прежде чем придёт следующий кадр.

        ⚠ **В трубу пишет только библиотека.** Ответ уходит отсюда же, из единственного
        места, где идёт запись, — поэтому кадры не могут перемешаться: два писателя в один
        дескриптор дали бы чередование кусков.
        """
        while True:
            amount, size = await async_frame.read_header(self._io, self.handle)
            if amount != frame.CORE_REQUEST_MARK:
                return amount, size
            запрос = await async_frame.read_body(self._io, self.handle, size)
            ответ = await self._serve_core_request(запрос)
            await async_frame.write_frame(self._io, self.handle,
                                          frame.CORE_REPLY_MARK, ответ)

    async def _serve_core_request(self, запрос):
        """Позвать обработчик хозяина. Ответ — байты, всегда.

        Три случая из п. 9 ТЗ обрабатываются здесь, и все три дают ОТВЕТ, а не обрыв: воркер
        стоит и ждёт кадра, и не ответив ему, мы получили бы зависание вместо отказа.

        Отличать отказ от настоящего ответа умеет воркер: он смотрит на первый байт.
        """
        обработчик = self._core_handler
        if обработчик is None:
            return _CORE_FAIL + b"handler is not set"
        предел = self._core_timeout
        дверь = self._host
        срок = None if предел is None else дверь.monotonic() + предел
        try:
            if _асинхронный(обработчик):
                ответ = await дверь.wait_for(обработчик(запрос), предел)
            elif has_method(дверь, "call_blocking"):
                # ⚠ Синхронный обработчик — вне цикла событий (`call_blocking` двери), под тем
                # же пределом.
                #
                # Было: прямой вызов в цикле событий. Медленный обработчик стоял на цикле
                # целиком — все прочие задачи хоста замирали, — а предел ожидания на него не
                # действовал вовсе. Прервать чужую функцию нельзя, можно перестать её ждать:
                # не ответил за предел — отказ канала, его ответ никуда не пойдёт.
                ответ = await дверь.wait_for(дверь.call_blocking(обработчик, запрос), предел)
            else:
                # Дверь без `call_blocking`: звать вне цикла не на чем. Зовём прямо — медленный
                # обработчик постоит на цикле, предел на него не подействует (см. контракт).
                ответ = обработчик(запрос)
            if asyncio.iscoroutine(ответ):
                # Обычная функция, вернувшая корутину: ждём остаток того же предела.
                остаток = None if срок is None else max(0.0, срок - дверь.monotonic())
                ответ = await дверь.wait_for(ответ, остаток)
            if ответ is None:
                return _CORE_FAIL + b"handler returned nothing"
            if not isinstance(ответ, (bytes, bytearray, memoryview)):
                return _CORE_FAIL + (b"handler returned %s instead of bytes"
                                     % type(ответ).__name__.encode("ascii", "replace"))
            return _CORE_OK + bytes(ответ)
        except TimeoutError:                     # контракт `wait_for` двери — встроенный
            # Подождали и отказали. Полностью надёжного решения нет и не требуется: если
            # процесс, запустивший скрипт, завис — это поломка такого масштаба, что судьба
            # воркера не имеет значения.
            return _CORE_FAIL + b"handler did not answer in time"
        except Exception as e:                                   # noqa: BLE001
            # ⚠ Воркер НЕ падает, и хозяин тоже. Текст исключения доезжает, чтобы было видно
            # причину: она в чужом коде, который мы не видим.
            текст = ("%s: %s" % (type(e).__name__, e)).encode("utf-8", "replace")
            return _CORE_FAIL + текст

    async def _diagnostics(self):
        """Последние слова воркера. Сохраняются, чтобы вызывающий мог их прочесть.

        Читает через сборщик: он снимается и дочитывает stderr с пределом по времени. Было:
        отдельное чтение «пока даёт» — у живого процесса оно ждёт данных вечно, а рядом с
        работающим сборщиком было бы вторым читателем той же трубы."""
        await self._остановить_сборщик()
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
