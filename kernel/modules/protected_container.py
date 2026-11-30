# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Защищённые настройки и миры в контейнерах (ТЗ `TZ_kernel_protected_settings` §2.5; черновик архитектуры §8;
решение архитектора 26.10, вариант (а)). Разметка запросов — `protected_remote`; здесь — кто куда ходит.

**Где я.** Мир в контейнере — дочерний мир (корневая комната приехала по каналу: `--root_room=channel`), родитель
которого доложил «не на этой машине» (`same_machine` ложь в докладе по каналу вверх, арх 040 §5а). Без канала к
родителю-ядру и у соседа на этой машине — свой диск, обычный путь. Доклад родителя — первое, что приходит по каналу;
если двери позвали раньше, асинхронные ждут его в потоке пула не дольше срока запроса.

**Ребёнок.** Асинхронные двери идут запросами миру-родителю: сначала один раз открытый ключ родителя (в памяти
процесса), затем на каждый запрос — разовая пара X25519, конверт тела, конверт ответа. Синхронные двери —
`ProtectedSettingsUnavailableError` с подсказкой «зовите `_async`»: ожидание ответа мира — не синхронная работа.

**Родитель.** Обработчики видов `modules.protected_settings.*` (виды ядра: модулю их не позвать и не снять):
отвечает только прямому ребёнку не на этой машине и только при `protected_settings_containers`; тело исполняет
своими асинхронными дверями от имени того же модуля — и если сам в контейнере, они пересылают запрос выше тем же
способом, до мира с диском. Пара X25519 родителя — одна на процесс, только в памяти, рождается при первом запросе."""
from kernel import system_acts
from kernel.channels.kinds import SCOPE_WORLD
from kernel.channels.errors import ReplyError
from kernel.launch_config import ROOT_ROOM_CHANNEL
from kernel.lib.cipher import suite, x25519
from kernel.modules import protected_remote as remote
from kernel.modules.errors import ModuleNotLoadedError, ModuleSettingsError, ProtectedSettingsError, ProtectedSettingsUnavailableError
from sync.atomic import Atomic
from sync.base import deadline_sanity
from sync.threads import run_blocking

SYNC_HINT = ('мир в контейнере: защищённые настройки — у мира-родителя, ожидание его ответа — не синхронная работа; '
             'зовите двери _async')


class ProtectedContainerBridge:
    """Мост защищённых настроек между мирами; владелец — менеджер модулей (его асинхронные двери — `doors`)."""

    def __init__(self, kernel, doors):
        self._kernel = kernel
        self._doors = doors
        #: Пара X25519 этого процесса как родителя: `(закрытый, открытый)`; рождается при первом запросе.
        self._pair = Atomic(None)
        #: Открытый ключ мира-родителя: `(идентичность родителя, ключ)`; спрашивается один раз.
        self._parent_public = Atomic(None)

    def register(self):
        channels = self._kernel.channels
        for kind in remote.KINDS:
            channels.register_request_handler(kind, self._serve_async)

    def _deadline(self):
        return 3 * self._kernel.settings.protected_settings_lock_deadline_sec

    # --- где я ---

    def child_of_kernel(self):
        """Дочерний ли это мир: корневая комната приехала по каналу от родителя-ядра."""
        launch = self._kernel.launch_configuration
        return (launch is not None and launch.root_room == ROOT_ROOM_CHANNEL
                and self._kernel.channels.uplink is not None)

    def refuse_sync(self):
        """Синхронная дверь: в контейнере (или пока родитель не представился) — отказ с подсказкой."""
        if not self.child_of_kernel():
            return
        uplink = self._kernel.channels.uplink
        if uplink.peer_identity is not None and uplink.same_machine:
            return
        raise ProtectedSettingsUnavailableError(SYNC_HINT if uplink.peer_identity is not None
                                                else 'мир-родитель ещё не представился; зовите двери _async')

    async def in_container_async(self):
        """Асинхронная дверь: в контейнере ли этот мир; доклад родителя — дождаться (поток пула)."""
        if not self.child_of_kernel():
            return False
        channels = self._kernel.channels
        if channels.uplink.peer_identity is None:
            sanity = deadline_sanity(self._deadline(), system_acts.monotonic, alive=self._kernel.is_alive)
            if not await run_blocking(channels.wait_parent_known, sanity, sanity=self._kernel.is_alive):
                raise ProtectedSettingsUnavailableError(f'мир-родитель не представился за {self._deadline()} с: '
                                                        f'защищённые настройки контейнеру недоступны')
        return not channels.uplink.same_machine

    # --- ребёнок ---

    async def call_async(self, kind, body):
        """Запрос миру-родителю → результат его двери; отказ родителя — исключение его класса."""
        kernel = self._kernel
        parent = kernel.channels.uplink.peer_identity
        public = await self._parent_key_async(parent)
        private = kernel.kernel_random_bytes_atomic(x25519.KEY_BYTES)
        fresh = kernel.kernel_random_bytes_atomic(suite.FRESH_BYTES)
        payload, key = await run_blocking(remote.seal_request, kind, body, public, private, fresh,
                                          sanity=kernel.is_alive)
        sealed = await self._ask_async(kind, payload, parent)
        return await run_blocking(remote.open_reply, key, sealed, sanity=kernel.is_alive)

    async def _parent_key_async(self, parent):
        known = self._parent_public.get()
        if known is not None and known[0] == parent:
            return known[1]
        public = await self._ask_async(remote.KIND_KEY, None, parent)
        if not isinstance(public, bytes) or len(public) != x25519.KEY_BYTES:
            raise ProtectedSettingsUnavailableError('мир-родитель прислал не открытый ключ X25519')
        self._parent_public.set((parent, public))        # два первых запроса разом — оба кладут одно и то же
        return public

    async def _ask_async(self, kind, payload, parent):
        outcome = await self._kernel.channels.kernel_request_async(kind, payload, scope=SCOPE_WORLD, target=parent,
                                                                   deadline=self._deadline())
        if parent not in outcome.replies:
            raise ProtectedSettingsUnavailableError(f'мир-родитель не ответил на «{kind}» за {self._deadline()} с')
        result = outcome.replies[parent]
        if isinstance(result, ReplyError):
            raise ProtectedSettingsUnavailableError(f'мир-родитель отказал на «{kind}»: {result}')
        return result

    # --- родитель ---

    def _own_pair(self):
        pair = self._pair.get()
        if pair is None:
            private = self._kernel.kernel_random_bytes_atomic(x25519.KEY_BYTES)
            self._pair.compare_exchange(None, (private, x25519.public_key(private)))
            pair = self._pair.get()
        return pair

    def _check_requester(self, request, source):
        if not self._kernel.settings.protected_settings_containers:
            raise ProtectedSettingsUnavailableError('этот мир не отвечает контейнерам на защищённые настройки '
                                                    '(protected_settings_containers = false)')
        channel = self._kernel.channels.world_channel_of_source(source) if source is not None else None
        if channel is None or channel.same_machine:
            raise ProtectedSettingsUnavailableError('защищённые настройки по запросу — только миру в контейнере: '
                                                    'мир на этой машине читает свой диск')
        if channel.peer_identity != request.initiator:
            raise ProtectedSettingsUnavailableError('защищённые настройки по запросу отвечает только прямой ребёнок '
                                                    'этого мира, не мир глубже')

    async def _serve_async(self, request, source):
        self._check_requester(request, source)
        if request.kind == remote.KIND_KEY:
            return (await run_blocking(self._own_pair, sanity=self._kernel.is_alive))[1]
        private = (await run_blocking(self._own_pair, sanity=self._kernel.is_alive))[0]
        body, key = await run_blocking(remote.open_request, request.kind, request.payload, private,
                                       sanity=self._kernel.is_alive)
        try:
            outcome = remote.ok(await self._execute_async(request.kind, body))
        except (ProtectedSettingsError, ModuleNotLoadedError, ModuleSettingsError) as error:   # отказ хранилища — ребёнку своим классом
            outcome = remote.refusal(error)
        fresh = self._kernel.kernel_random_bytes_atomic(suite.FRESH_BYTES)
        return await run_blocking(remote.seal_reply, key, outcome, fresh, sanity=self._kernel.is_alive)

    async def _execute_async(self, kind, body):
        doors, module, path = self._doors, body['module'], body['path']
        if kind == remote.KIND_GET:
            if body.get('settings_status'):
                return await doors.secret_status_async(module)
            if body.get('settings_field'):
                return await doors.kernel_get_settings_secret_async(module, path, describe=body.get('describe', False),
                                                                   expected=body.get('expected'), destination=body.get('destination'))
            if body.get('listing'):
                return await doors.kernel_list_protected_settings_async(module, path)
            return await doors.kernel_get_protected_setting_async(module, path)
        if kind == remote.KIND_SET:
            if 'value' not in body:
                raise ProtectedSettingsUnavailableError('тело «положить» без значения')
            if body.get('settings_field'):
                return await doors.set_bound_secret_async(module, path, body['value'], body.get('expected'),
                                                          body.get('origin_guard'))
            return await doors.kernel_set_protected_setting_async(module, path, body['value'])
        if kind == remote.KIND_DELETE:
            return await doors.kernel_delete_protected_setting_async(module, path)
        return await doors.kernel_reset_protected_settings_async(module)
