# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Мешок загрузок (ТЗ gui §14; `protocol.md` §5): вложение из поля ввода приходит в бекенд частями до того, как человек
нажал «отправить», и становится бинарным чанком.

- `upload_start {name, hint, size}` → `{upload: id}`: id — 16 случайных байт (актом), загрузка привязана к сессии
  окна; больше `[limits].chunk_upload_max` — отказ сразу (`upload_too_large`, WARNING `gui.chunk_upload_rejected`);
  всё, что ждёт отправки у окна, вместе с новой — больше `[limits].window_uploads_max` — тот же отказ с текстом
  `window`.
- `upload_part {upload, offset, bytes}` — части строго по порядку: не тот `offset` — `upload_offset`; больше
  объявленного — `upload_too_large`. Последняя часть превращает накопленные байты в бинарный чанк
  (`kernel_create_binary_chunk_from_bytes_atomic`, подсказка типа и расширение — из `hint` и имени), байты отпускаются.
- `upload_discard {upload}` — выбросить.
- Команда-тул с вложением `{kind:'upload', upload}` забирает чанк (`take`): незаконченную загрузку ждёт
  `[uploads].wait_s`, не дождалась — `upload_incomplete`; нет загрузки или она чужой сессии — `upload_missing`.
  Забранная загрузка из мешка уходит: чанк живёт дальше в ленте как вложение вызова.
- Окно ушло (у сессии нет потока) — его загрузки живут ещё `[uploads].keep_s` и выбрасываются тактом трансляции;
  бекенд перезапущен — мешка нет (`upload_missing`).

Сроки — внешней среды (браузер паузе мира не подчинён): настоящие часы актом, как у пароля.

Конкурентность: все команды одного сервера — задачи одного цикла; проверка смещения и дописывание части идут без
`await` между ними, поэтому две части одной загрузки не перемешаются. Таблица загрузок — коллекция слоя 006."""
from kernel.notifications import SEVERITY_WARNING
from sync.async_floor import AsyncManualResetEvent
from sync.collections_concurrent import ConcurrentDict

from modules.gui import state
from modules.gui.server import auth
from modules.gui.server.commands import FUNCTION, Refused

#: Расширение вложения — из имени файла: латиница и цифры, не длиннее этого.
EXTENSION_MAX = 10
DEFAULT_EXTENSION = 'bin'
#: Квант ожидания незаконченной загрузки (между проверками срока и жизни сервера), секунды.
WAIT_QUANTUM = 0.25


def extension_of(name):
    """Расширение из имени файла (`photo.PNG` → `png`); нет или странное — `bin`."""
    if not isinstance(name, str) or '.' not in name:
        return DEFAULT_EXTENSION
    tail = name.rsplit('.', 1)[1].lower()
    if 0 < len(tail) <= EXTENSION_MAX and tail.isascii() and tail.isalnum():
        return tail
    return DEFAULT_EXTENSION


class Upload:
    """Одна загрузка: сессия-хозяйка, объявленный размер, накопленные байты; по готовности — чанк."""

    __slots__ = ('id', 'session_id', 'name', 'hint', 'size', 'data', 'chunk', 'ready', 'gone', 'orphan_since')

    def __init__(self, upload_id, session_id, name, hint, size):
        self.id = upload_id
        self.session_id = session_id
        self.name = name
        self.hint = hint
        self.size = size
        self.data = bytearray()
        self.chunk = None
        #: Взводится, когда загрузка кончилась: чанк готов или загрузка выброшена (`gone`).
        self.ready = AsyncManualResetEvent(name=f'gui-upload:{upload_id}')
        self.gone = False
        #: Когда впервые замечено, что у сессии нет потока (часы актом); `None` — окно на месте.
        self.orphan_since = None


class Uploads:
    def __init__(self, ctx, server, settings):
        self._ctx = ctx
        self._server = server
        #: Потолок вложения — предел живого сервера (как все `[limits]`): новые значения возьмёт следующий запуск.
        self._ceiling = settings.limits.chunk_upload_max
        self._window_max = settings.limits.window_uploads_max
        #: id загрузки → `Upload`.
        self._uploads = ConcurrentDict(name='gui-uploads')

    def register(self, commands):
        commands.add('upload_start', FUNCTION, self.start)
        commands.add('upload_part', FUNCTION, self.part)
        commands.add('upload_discard', FUNCTION, self.discard)

    def _now(self):
        # Срок внешней среды: настоящие часы законны (навык `modules` §11а).
        return self._ctx.kernel_get_act_atomic(auth.CLOCK_ACT).run().value

    def _own(self, upload_id, session):
        """Загрузка этой сессии или `upload_missing` (чужая сессия неотличима от отсутствующей)."""
        found, upload = self._uploads.try_get(upload_id) if isinstance(upload_id, str) else (False, None)
        if not found or upload.session_id != session.id or upload.gone:
            raise Refused('upload_missing')
        return upload

    def check(self, upload_id, session):
        """Есть ли такая загрузка у этой сессии (до приёма команды-тула): нет — `upload_missing`."""
        self._own(upload_id, session)

    def _drop(self, upload):
        if self._uploads.try_remove(upload.id)[0]:
            upload.gone = True
            upload.data = bytearray()
            upload.ready.set()                               # ждущая команда проснётся и откажет

    # --- команды ---

    async def start(self, args, command):
        size = args.get('size')
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise Refused('bad_command', 'size')
        ceiling = self._ceiling
        if size > ceiling:
            self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.chunk_upload_rejected',
                                           {'size': size, 'ceiling': ceiling, 'user': command.user})
            raise Refused('upload_too_large')
        held = sum(upload.size for _, upload in self._uploads.snapshot() if upload.session_id == command.session.id)
        if held + size > self._window_max:
            self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.chunk_upload_rejected',
                                           {'size': held + size, 'ceiling': self._window_max, 'user': command.user,
                                            'window': True})
            raise Refused('upload_too_large', 'window')
        name = args.get('name') if isinstance(args.get('name'), str) else ''
        hint = args.get('hint') if isinstance(args.get('hint'), str) and args.get('hint') else None
        upload = Upload(auth.random_hex(self._ctx, 16), command.session.id, name, hint, size)
        self._uploads.set(upload.id, upload)
        if size == 0:
            self._finish(upload)
        return {'upload': upload.id}

    async def part(self, args, command):
        upload = self._own(args.get('upload'), command.session)
        offset, data = args.get('offset'), args.get('bytes')
        if not isinstance(data, bytes):
            raise Refused('bad_command', 'bytes')
        if upload.chunk is not None or offset != len(upload.data):
            raise Refused('upload_offset', str(len(upload.data)))
        if len(upload.data) + len(data) > upload.size:
            self._drop(upload)
            self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.chunk_upload_rejected',
                                           {'size': len(upload.data) + len(data), 'ceiling': upload.size,
                                            'user': command.user})
            raise Refused('upload_too_large')
        upload.data += data
        if len(upload.data) == upload.size:
            self._finish(upload)
        return {}

    async def discard(self, args, command):
        found, upload = self._uploads.try_get(args.get('upload')) if isinstance(args.get('upload'), str) else (False, None)
        if found and upload.session_id == command.session.id:
            self._drop(upload)
        return {}

    def _finish(self, upload):
        upload.chunk = self._ctx.kernel_create_binary_chunk_from_bytes_atomic(
            bytes(upload.data), type_hint=upload.hint, extension=extension_of(upload.name))
        upload.data = bytearray()
        upload.ready.set()

    # --- вложения команд-тулов ---

    async def take(self, upload_id, session):
        """Чанк загрузки этой сессии; незаконченную — ждать `[uploads].wait_s`. Забранная уходит из мешка."""
        upload = self._own(upload_id, session)
        # Срок внешней среды (части шлёт браузер, паузе мира он не подчинён): подсказка линтера
        # `module_deadline_by_hand` здесь ожидаема, как у пароля (навык `modules` §11а).
        deadline = self._now() + state.SETTINGS.uploads.wait_s
        while not upload.ready.is_set():
            if not self._server.is_alive() or self._now() >= deadline:
                raise Refused('upload_incomplete')
            await upload.ready.try_wait_for(WAIT_QUANTUM)
        if upload.gone or upload.chunk is None or not self._uploads.try_remove(upload.id)[0]:
            raise Refused('upload_missing')                  # выброшена или её уже забрала другая команда
        return upload.chunk

    # --- такт ---

    def sweep(self):
        """Такт трансляции: загрузки окон без потока дольше `[uploads].keep_s` — выбросить."""
        if self._uploads.size() == 0:
            return
        now = self._now()
        keep = state.SETTINGS.uploads.keep_s
        sessions = self._server.broadcaster.sessions
        for _, upload in self._uploads.snapshot():
            found, session = sessions.try_get(upload.session_id)
            if found and session.outbox is not None:
                upload.orphan_since = None
                continue
            if upload.orphan_since is None:
                upload.orphan_since = now
            elif now - upload.orphan_since >= keep:
                self._drop(upload)
