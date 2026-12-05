# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля gui (арх gui §13) — типы проверяет валидатор ядра (`kernel_get_module_settings_atomic(schema)`),
диапазоны — `check` модуля: у валидатора ядра диапазонов нет, а таблица §13 их задаёт."""
import dataclasses
import math

#: Первое сообщение агенту, созданному без задачи (арх gui §13 `[create_agent].empty_task`): язык — условием по
#: глобальной `kernel_language`, разнообразие — вариантами. Совпадает с `#@ default` в `settings.toml`.
EMPTY_TASK = ('{{#iif global.kernel_language\nassert = "str.value_in"\nvalues = ["ru"]\n}}'
              '{Привет!|Ку!|Как дела?}{{else}}{Hi!|Hey!|How are you?}{{/iif}}')


@dataclasses.dataclass
class UserSettings:
    name: str = ''
    token: str = ''


@dataclasses.dataclass
class ServerSettings:
    bind: str = '127.0.0.1'
    port: int = 8080
    tls_cert: str = ''
    tls_key: str = ''
    #: Умолчание «да» — решение владельца 22.10 (арх gui §13 пишет «нет»): запустил — сразу увидел интерфейс.
    open_browser: bool = True
    users: list[UserSettings] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class StreamSettings:
    fps: int = 10
    ring_size: int = 512
    session_buffer_max: int = 8 * 1024 * 1024
    write_timeout_s: int = 5
    #: Окно без потока дольше — ушло (модулям — `gui.window_gone`, решение владельца 30.10).
    window_gone_s: int = 30


@dataclasses.dataclass
class LimitsSettings:
    command_body_max: int = 1024 * 1024
    chunk_upload_max: int = 64 * 1024 * 1024
    #: Сколько вложений всего (по объявленным размерам) может лежать в мешке одного окна (решение архитектора 24.10).
    window_uploads_max: int = 4 * 64 * 1024 * 1024


@dataclasses.dataclass
class UploadsSettings:
    """Мешок загрузок (ТЗ gui §14; ответ архитектора на В12): сколько живёт мешок ушедшей сессии и сколько команда
    ждёт незаконченную загрузку."""
    keep_s: int = 300
    wait_s: int = 60


@dataclasses.dataclass
class DownloadsSettings:
    """Файл из вкладки модуля (письмо рекордера 02.11): сколько живёт одноразовая ссылка на скачивание."""
    keep_s: int = 60


@dataclasses.dataclass
class WorldViewSettings:
    """Подмена мира окна модулем (решение владельца 30.10): как часто окно, стоящее на месте, спрашивает модуль
    «источник жив?», и потолок ответа модуля с кадрами."""
    check_s: int = 2
    frames_max: int = 16 * 1024 * 1024


@dataclasses.dataclass
class ViewerSettings:
    """Бекенд-части просмотрщиков (арх gui §13): срок одного вызова и общий кеш ответов."""
    call_timeout_s: int = 60
    cache_bytes: int = 256 * 1024 * 1024
    #: Файлов, открытых одним окном для просмотрщиков (`view_file_open`); сверх — самый давний отпускается.
    open_files_max: int = 16
    #: Типы, которые просмотрщик показывает прямо в ленте, если манифест не сказал (`inline`): маски «вид/*» или тип.
    inline_types: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class FeedSettings:
    keep_last: int = 200
    message_editor_rich: bool = True


@dataclasses.dataclass
class AttachmentsSettings:
    pending_limit: int = 128


@dataclasses.dataclass
class ContentSettings:
    """Ленивое распознавание по спросу и независимый бюджет представлений (ТЗ GUI 17.11)."""
    window_active: int = 4
    window_queue: int = 64
    server_active: int = 16
    server_queue: int = 256
    timeout_s: int = 5
    auto_bytes: int = 16 * 1024 * 1024
    manual_bytes: int = 64 * 1024 * 1024
    transfers: int = 4
    window_bytes: int = 128 * 1024 * 1024
    decoded_bytes: int = 256 * 1024 * 1024
    stream_part_bytes: int = 1024 * 1024
    stream_bytes_per_s: int = 4 * 1024 * 1024


@dataclasses.dataclass
class MenuSettings:
    state_timeout_s: int = 3


@dataclasses.dataclass
class JournalSettings:
    keep: int = 256


@dataclasses.dataclass
class CreateAgentSettings:
    empty_task: str = EMPTY_TASK
    empty_max: int = 3
    #: Роль агента, которого создаёт кнопка «Создать агента» (замысел 23.10: консьерж — встречает задачу человека и
    #: раздаёт указания субагентам; роль — земля модуля ролей).
    role: str = 'concierge'


#: Тулы, которые gui зовёт сам, — на них GUI-активность выдаёт себе права при старте (арх gui §13, v26.83).
OWN_TOOLS = ['send_message', 'send_message_interroom', 'send_to_all', 'send_to_all_interroom', 'cancel_wait',
             'change_language', 'create_agent', 'edit_message', 'edit_message_interroom', 'delete_message',
             'delete_message_interroom']
STRENGTHS = ('strong', 'weak', 'room_root')


@dataclasses.dataclass
class RightsSettings:
    tools: list[str] = dataclasses.field(default_factory=lambda: list(OWN_TOOLS))
    #: Сила прав, которые gui выдаёт себе сам (арх gui §13, v26.82): по умолчанию — по положению GUI-активности.
    strength: str = 'room_root'


ACTION_MODES = ('interroom', 'plain')


@dataclasses.dataclass
class ActionsSettings:
    """Каким из пары тулов действует GUI (решение архитектора 23.10): `interroom` — межкомнатный близнец, `plain` —
    обычный (чужие комнаты GUI-активности не видны: горизонт комнаты закрывает их сам). GUI, которая не корень своей
    комнаты, всегда зовёт обычный (решение 24.10)."""
    send_message: str = 'interroom'
    send_to_all: str = 'interroom'
    #: Правка и удаление сообщения из окна (решение владельца 12.11): тулы `edit_message` / `delete_message` модуля
    #: базовых тулов, права на них — свои тулы окна (`[rights].tools`).
    edit_message: str = 'interroom'
    delete_message: str = 'interroom'


@dataclasses.dataclass
class NodesSettings:
    agent_w: int = 336
    agent_h: int = 485
    tool_w: int = 220
    tool_h: int = 293
    name_max_chars: int = 30


@dataclasses.dataclass
class CanvasSettings:
    #: Подсказка навигации в углу холста графа (масштаб, панорама, перелёт).
    nav_hint: bool = True
    #: Множитель желаемой дистанции для укладки по связям (решение владельца).
    link_len_mul: float = 1.2


@dataclasses.dataclass
class ClockSettings:
    header: bool = True
    plate: bool = False
    format: str = 'auto'
    flash: bool = True


@dataclasses.dataclass
class ViewsSettings:
    #: Модули, чьи виды (вид ноды тула, просмотрщик контента) окно поднимает прямо в своей странице, без песочницы
    #: (решение владельца 28.10): своё — быстрее и с нашими контролами; остальные — в песочнице.
    trusted: list[str] = dataclasses.field(default_factory=lambda: ['gui', 'recorder'])


@dataclasses.dataclass
class AskUserSettings:
    #: Сколько тул `ask_user` ждёт ответа человека (вечного ожидания не бывает): дольше — честный ответ «не ответил».
    timeout_s: int = 1800
    max_variants_chars: int = 16384


@dataclasses.dataclass
class OperatorSettings:
    allow_meta_edit: bool = True


@dataclasses.dataclass
class GuiSettings:
    server: ServerSettings = dataclasses.field(default_factory=ServerSettings)
    stream: StreamSettings = dataclasses.field(default_factory=StreamSettings)
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    uploads: UploadsSettings = dataclasses.field(default_factory=UploadsSettings)
    downloads: DownloadsSettings = dataclasses.field(default_factory=DownloadsSettings)
    viewer: ViewerSettings = dataclasses.field(default_factory=ViewerSettings)
    world_view: WorldViewSettings = dataclasses.field(default_factory=WorldViewSettings)
    feed: FeedSettings = dataclasses.field(default_factory=FeedSettings)
    attachments: AttachmentsSettings = dataclasses.field(default_factory=AttachmentsSettings)
    content: ContentSettings = dataclasses.field(default_factory=ContentSettings)
    menu: MenuSettings = dataclasses.field(default_factory=MenuSettings)
    journal: JournalSettings = dataclasses.field(default_factory=JournalSettings)
    create_agent: CreateAgentSettings = dataclasses.field(default_factory=CreateAgentSettings)
    nodes: NodesSettings = dataclasses.field(default_factory=NodesSettings)
    canvas: CanvasSettings = dataclasses.field(default_factory=CanvasSettings)
    clock: ClockSettings = dataclasses.field(default_factory=ClockSettings)
    views: ViewsSettings = dataclasses.field(default_factory=ViewsSettings)
    ask_user: AskUserSettings = dataclasses.field(default_factory=AskUserSettings)
    operator: OperatorSettings = dataclasses.field(default_factory=OperatorSettings)
    rights: RightsSettings = dataclasses.field(default_factory=RightsSettings)
    actions: ActionsSettings = dataclasses.field(default_factory=ActionsSettings)


#: Нижние (и верхние) границы таблицы §13: путь → (минимум, максимум | None).
RANGES = (
    ('attachments.pending_limit', 1, 4096),
    ('content.window_active', 1, 64),
    ('content.window_queue', 1, 4096),
    ('content.server_active', 1, 256),
    ('content.server_queue', 1, 16384),
    ('content.timeout_s', 1, 300),
    ('content.auto_bytes', 1024, None),
    ('content.manual_bytes', 1024, None),
    ('content.transfers', 1, 64),
    ('content.window_bytes', 1024, None),
    ('content.decoded_bytes', 1024, None),
    ('content.stream_part_bytes', 1, None),
    ('content.stream_bytes_per_s', 1, None),
    ('server.port', 1, 65535),
    ('stream.fps', 1, 20),
    ('stream.ring_size', 16, None),
    ('stream.session_buffer_max', 64 * 1024, None),
    ('stream.write_timeout_s', 1, None),
    ('stream.window_gone_s', 1, None),
    ('world_view.check_s', 1, None),
    ('journal.keep', 0, 4096),
    ('world_view.frames_max', 64 * 1024, None),
    ('limits.command_body_max', 4 * 1024, None),
    ('limits.chunk_upload_max', 64 * 1024, None),
    ('uploads.keep_s', 1, None),
    ('uploads.wait_s', 1, None),
    ('downloads.keep_s', 1, None),
    ('viewer.call_timeout_s', 1, None),
    ('viewer.cache_bytes', 0, None),
    ('viewer.open_files_max', 1, None),
    ('feed.keep_last', 0, None),
    ('menu.state_timeout_s', 1, None),
    ('create_agent.empty_max', 0, None),
    ('nodes.agent_w', 1, None),
    ('nodes.agent_h', 1, None),
    ('nodes.tool_w', 1, None),
    ('nodes.tool_h', 1, None),
    ('nodes.name_max_chars', 1, NodesSettings.name_max_chars),
    ('ask_user.max_variants_chars', 1, 65536),
    ('ask_user.timeout_s', 10, 7 * 24 * 3600),
)


def check(settings):
    """Диапазоны таблицы §13 и форма списка пользователей; не по таблице — `ValueError` с путём ключа."""
    for path, low, high in RANGES:
        section, key = path.split('.')
        value = getattr(getattr(settings, section), key)
        if value < low or (high is not None and value > high):
            bound = f'{low}–{high}' if high is not None else f'не меньше {low}'
            raise ValueError(f'настройка [{section}].{key} = {value}: допустимо {bound}')
    link_len_mul = settings.canvas.link_len_mul
    if not math.isfinite(link_len_mul) or link_len_mul <= 0:
        raise ValueError('настройка [canvas].link_len_mul: требуется положительное конечное число')
    if settings.clock.format not in ('auto', '24h', '12h'):
        raise ValueError('настройка [clock].format: допустимы auto, 24h и 12h')
    if not settings.content.auto_bytes <= settings.content.manual_bytes <= settings.content.window_bytes:
        raise ValueError('content: auto_bytes <= manual_bytes <= window_bytes')
    if bool(settings.server.tls_cert) != bool(settings.server.tls_key):
        raise ValueError('настройки [server].tls_cert и [server].tls_key задаются парой: HTTPS нужен и сертификат, и ключ')
    for name in ('send_message', 'send_to_all', 'edit_message', 'delete_message'):
        if getattr(settings.actions, name) not in ACTION_MODES:
            raise ValueError(f'настройка [actions].{name}: одно из {ACTION_MODES}')
    if settings.limits.window_uploads_max < settings.limits.chunk_upload_max:
        raise ValueError('настройка [limits].window_uploads_max: не меньше [limits].chunk_upload_max')
    if settings.rights.strength not in STRENGTHS:
        raise ValueError(f'настройка [rights].strength: одно из {STRENGTHS}')
    if not settings.create_agent.role:
        raise ValueError('настройка [create_agent].role: имя роли не пустое')
    names = set()
    for index, user in enumerate(settings.server.users):
        if not user.name or not user.token:
            raise ValueError(f'настройка [[server.users]] №{index + 1}: нужны и имя, и токен')
        if user.name in names:
            raise ValueError(f'настройка [[server.users]]: имя «{user.name}» повторяется')
        names.add(user.name)
    return settings
