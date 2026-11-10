# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Профиль браузера: всё, что определяет вид ClientHello и начала HTTP/2 (§13.3 ТЗ).

Профиль — неизменяемые данные. В словарь и обратно — без потерь (числа, строки, списки, словари),
чтобы заказчик хранил профили в своих настройках.

В списках шифров, групп, подписей и версий слово 'GREASE' означает место для случайного значения GREASE.
Расширения описываются по одному:
  {'type': 11, 'data': '0100'}                — постоянное содержимое (hex);
  {'type': 51, 'build': 'key_share'}          — содержимое строится из других полей профиля;
  {'type': 'GREASE', 'slot': 'ext1', 'data': ''} — расширение GREASE (тип случайный, слот задаёт какой).
"""

from dataclasses import dataclass, fields

__all__ = ['Profile', 'TLSProfile', 'H2Profile', 'ExtensionSpec', 'PROFILE_CHROME', 'load_profile',
           'profile_to_dict', 'GREASE', 'BUILDERS', 'GREASE_SLOTS']

GREASE = 'GREASE'
BUILDERS = ('server_name', 'supported_groups', 'signature_algorithms', 'supported_versions', 'key_share',
            'alpn', 'alps', 'ech_grease', 'padding')
GREASE_SLOTS = ('cipher', 'group', 'ext1', 'ext2', 'version', 'sigalg')


@dataclass(frozen=True)
class ExtensionSpec:
    type: object            # int или 'GREASE'
    data: str = ''          # постоянное содержимое, hex
    build: str = ''         # имя построителя содержимого (см. BUILDERS)
    slot: str = ''          # для GREASE: какой слот значений


@dataclass(frozen=True)
class TLSProfile:
    record_version: int
    legacy_version: int
    session_id_length: int
    ciphers: tuple
    compression_methods: tuple
    extensions: tuple               # из ExtensionSpec
    permute_extensions: bool        # перемешивать расширения (кроме GREASE) на каждое соединение
    groups: tuple                   # supported_groups
    key_share_groups: tuple         # для каких групп сразу слать ключи
    grease_key_share_data: str      # содержимое ключа GREASE (hex)
    signature_algorithms: tuple
    versions: tuple                 # supported_versions
    alpn: tuple
    alps: tuple                     # протоколы, для которых предлагается ALPS
    alps_codepoint: int
    ech_grease: tuple               # () — не слать; иначе пары (ключ, значение) параметров пустышки
    padding: tuple                  # () — не слать; иначе пары (ключ, значение) правил
    client_alps_h2: str             # что клиент кладёт в ALPS для h2 (hex), если сервер согласовал ALPS


@dataclass(frozen=True)
class H2Profile:
    settings: tuple                 # ((id, значение), …) — по порядку
    connection_window_update: int   # прибавка к окну соединения сразу после SETTINGS
    pseudo_header_order: tuple      # ('method', 'authority', 'scheme', 'path')
    priority_exclusive: bool
    priority_depends_on: int
    urgency_weights: tuple          # вес PRIORITY по срочности u=0..7 из заголовка priority
    default_weight: int             # вес, если заголовка priority нет
    hpack_index_policy: str         # 'chrome'
    hpack_huffman: str              # 'shorter'
    window_update_ratio: float      # слать WINDOW_UPDATE, когда потреблено столько окна


@dataclass(frozen=True)
class Profile:
    name: str
    tls: TLSProfile
    h2: H2Profile


# --- Профиль Chrome -----------------------------------------------------------------------------
# ClientHello — по финальному снимку заказчика: Google Chrome на Windows, 09.11.2026, 7 соединений
# (tests/vectors/chrome_win). Начало HTTP/2 — по рабочему снимку Chrome for Testing 153 (tests/vectors/chrome_cft153):
# h2 снимок заказчика не содержит, а сетевой стек HTTP/2 у сборок один.

_TRUST_ANCHORS = (
    '00b80582df1302010582df1302060582df13020d0582df13020e0582df13020f0582df1302120582df1302130582df13021408839a'
    '648c9b2d010708839a648c9b2d010808839a648c9b2d010908839a648c9b2d010a08839a648c9b2d010b08839a648c9b2d010c0883'
    '9a648c9b2d010d08839a648c9b2d011208839a648c9b2d011304d679090104d679090404d679090504d679090604d679090704d679'
    '090804d679090a04d679090b04d679090c04d679090d04d679090f'
)


def _chrome() -> dict:
    return {
        'name': 'chrome-156-windows',
        'tls': {
            'record_version': 0x0301,
            'legacy_version': 0x0303,
            'session_id_length': 32,
            'ciphers': [GREASE, 0x1301, 0x1302, 0x1303, 0xC02B, 0xC02F, 0xC02C, 0xC030, 0xCCA9, 0xCCA8, 0xC013,
                        0xC014, 0x009C, 0x009D, 0x002F, 0x0035],
            'compression_methods': [0],
            'extensions': [
                {'type': GREASE, 'slot': 'ext1', 'data': ''},
                {'type': 0x0000, 'build': 'server_name'},
                {'type': 0x0017, 'data': ''},                    # extended_master_secret
                {'type': 0xFF01, 'data': '00'},                  # renegotiation_info
                {'type': 0x000A, 'build': 'supported_groups'},
                {'type': 0x000B, 'data': '0100'},                # ec_point_formats: uncompressed
                {'type': 0x0023, 'data': ''},                    # session_ticket
                {'type': 0x0010, 'build': 'alpn'},
                {'type': 0x0005, 'data': '0100000000'},          # status_request (OCSP)
                {'type': 0x000D, 'build': 'signature_algorithms'},
                {'type': 0x0012, 'data': ''},                    # signed_certificate_timestamp
                {'type': 0x0033, 'build': 'key_share'},
                {'type': 0x002D, 'data': '0101'},                # psk_key_exchange_modes: psk_dhe_ke
                {'type': 0x002B, 'build': 'supported_versions'},
                {'type': 0x001B, 'data': '020002'},              # compress_certificate: brotli
                {'type': 0x44CD, 'build': 'alps'},               # application_settings (новая кодовая точка)
                {'type': 0xCA34, 'data': _TRUST_ANCHORS},        # trust anchor IDs (список Chrome Root Store)
                {'type': 0xFE0D, 'build': 'ech_grease'},         # encrypted_client_hello: GREASE-пустышка
                {'type': GREASE, 'slot': 'ext2', 'data': '00'},
            ],
            'permute_extensions': True,
            'groups': [GREASE, 0x11EC, 0x001D, 0x0017, 0x0018],
            'key_share_groups': [GREASE, 0x11EC, 0x001D],
            'grease_key_share_data': '00',
            'signature_algorithms': [GREASE, 0x0904, 0x0905, 0x0906, 0x0403, 0x0804, 0x0401, 0x0503, 0x0805, 0x0501,
                                     0x0806, 0x0601],
            'versions': [GREASE, 0x0304, 0x0303],
            'alpn': ['h2', 'http/1.1'],
            'alps': ['h2'],
            'alps_codepoint': 0x44CD,
            'ech_grease': {'kdf': 1, 'aead': 1, 'enc_len': 32, 'payload_lens': [144, 176, 208, 240]},
            'padding': {},
            # Содержимое ALPS клиента для h2 — полезная нагрузка SETTINGS (как в начале h2). По снимку не проверено:
            # Python-сервер ALPS не поддерживает (см. отчёт).
            'client_alps_h2': '',
        },
        'h2': {
            'settings': [[1, 65536], [2, 0], [4, 6291456], [6, 262144]],
            'connection_window_update': 15663105,
            'pseudo_header_order': ['method', 'authority', 'scheme', 'path'],
            'priority_exclusive': True,
            'priority_depends_on': 0,
            # снимок: u=0 → 256 (байт 255), u=1 → 220 (байт 219); остальные — по шкале приоритетов Chrome
            'urgency_weights': [256, 220, 183, 147, 110, 110, 110, 110],
            'default_weight': 256,
            'hpack_index_policy': 'chrome',
            'hpack_huffman': 'shorter',
            'window_update_ratio': 0.5,
        },
    }


# --- Проверка и преобразование ------------------------------------------------------------------

def _int(v, what, lo=0, hi=0xFFFF):
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f'профиль: {what} — ожидалось целое {lo}..{hi}, пришло {v!r}')
    return v


def _codes(lst, what):
    if not isinstance(lst, (list, tuple)):
        raise TypeError(f'профиль: {what} — ожидался список, пришло {type(lst).__name__}')
    return tuple(GREASE if v == GREASE else _int(v, what) for v in lst)


def _hex(s, what):
    if not isinstance(s, str):
        raise TypeError(f'профиль: {what} — ожидалась hex-строка')
    try:
        bytes.fromhex(s)
    except ValueError:
        raise ValueError(f'профиль: {what} — не hex: {s[:40]!r}') from None
    return s.lower()


def _strs(lst, what):
    if not isinstance(lst, (list, tuple)) or not all(isinstance(x, str) and x for x in lst):
        raise ValueError(f'профиль: {what} — ожидался список непустых строк')
    return tuple(lst)


def _frozen_dict(d, what):
    """Словарь параметров → неизменяемый кортеж пар (значения — числа, строки или списки чисел)."""
    out = []
    for k, v in sorted(d.items()):
        if not isinstance(k, str):
            raise TypeError(f'профиль: {what} — ключи строками')
        if isinstance(v, list):
            v = tuple(_int(x, f'{what}.{k}', 0, 0xFFFFFFFF) for x in v)
        elif not isinstance(v, (int, str)) or isinstance(v, bool):
            raise TypeError(f'профиль: {what}.{k} — число, строка или список чисел')
        out.append((k, v))
    return tuple(out)


def _ext(d):
    if not isinstance(d, dict):
        raise TypeError('профиль: расширение — ожидался словарь')
    unknown = set(d) - {'type', 'data', 'build', 'slot'}
    if unknown:
        raise ValueError(f'профиль: у расширения лишние ключи {sorted(unknown)}')
    t = d.get('type')
    build = d.get('build', '')
    slot = d.get('slot', '')
    if t == GREASE:
        if slot not in ('ext1', 'ext2'):
            raise ValueError(f'профиль: у GREASE-расширения слот должен быть ext1 или ext2, а не {slot!r}')
    else:
        _int(t, 'тип расширения')
        if slot:
            raise ValueError('профиль: слот бывает только у GREASE-расширения')
    if build and build not in BUILDERS:
        raise ValueError(f'профиль: неизвестный построитель расширения {build!r}')
    if build and 'data' in d:
        raise ValueError('профиль: у расширения одновременно data и build')
    return ExtensionSpec(type=t, data=_hex(d.get('data', ''), 'data расширения'), build=build, slot=slot)


def load_profile(data: dict) -> Profile:
    """Профиль из словаря (формат — как у profile_to_dict)."""
    if not isinstance(data, dict):
        raise TypeError('профиль: ожидался словарь')
    name = data.get('name')
    if not isinstance(name, str) or not name:
        raise ValueError('профиль: нужно непустое поле name')
    t = data.get('tls')
    h = data.get('h2')
    if not isinstance(t, dict) or not isinstance(h, dict):
        raise ValueError('профиль: нужны разделы tls и h2')
    need_t = {f.name for f in fields(TLSProfile)}
    need_h = {f.name for f in fields(H2Profile)}
    for sect, need, nm in ((t, need_t, 'tls'), (h, need_h, 'h2')):
        miss, extra = need - set(sect), set(sect) - need
        if miss or extra:
            raise ValueError(f'профиль: раздел {nm}: не хватает {sorted(miss)}, лишние {sorted(extra)}')
    exts = tuple(_ext(e) for e in t['extensions'])
    types = [e.type for e in exts if e.type != GREASE]
    if len(types) != len(set(types)):
        raise ValueError('профиль: расширение повторяется')
    for key in ('ech_grease', 'padding'):
        if not isinstance(t[key], dict):
            raise TypeError(f'профиль: {key} — ожидался словарь')
    if not isinstance(t['permute_extensions'], bool):
        raise TypeError('профиль: permute_extensions — ожидалось True/False')
    tls = TLSProfile(
        record_version=_int(t['record_version'], 'record_version'),
        legacy_version=_int(t['legacy_version'], 'legacy_version'),
        session_id_length=_int(t['session_id_length'], 'session_id_length', 0, 32),
        ciphers=_codes(t['ciphers'], 'ciphers'),
        compression_methods=tuple(_int(c, 'compression_methods', 0, 255) for c in t['compression_methods']),
        extensions=exts,
        permute_extensions=t['permute_extensions'],
        groups=_codes(t['groups'], 'groups'),
        key_share_groups=_codes(t['key_share_groups'], 'key_share_groups'),
        grease_key_share_data=_hex(t['grease_key_share_data'], 'grease_key_share_data'),
        signature_algorithms=_codes(t['signature_algorithms'], 'signature_algorithms'),
        versions=_codes(t['versions'], 'versions'),
        alpn=_strs(t['alpn'], 'alpn'),
        alps=tuple(t['alps']) if not t['alps'] else _strs(t['alps'], 'alps'),
        alps_codepoint=_int(t['alps_codepoint'], 'alps_codepoint'),
        ech_grease=_frozen_dict(t['ech_grease'], 'ech_grease'),
        padding=_frozen_dict(t['padding'], 'padding'),
        client_alps_h2=_hex(t['client_alps_h2'], 'client_alps_h2'),
    )
    for g in tls.key_share_groups:
        if g not in tls.groups:
            raise ValueError(f'профиль: группа key_share {g!r} не входит в supported_groups')
    settings = []
    for pair in h['settings']:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError('профиль: h2.settings — пары [id, значение]')
        settings.append((_int(pair[0], 'id SETTINGS'), _int(pair[1], 'значение SETTINGS', 0, 0xFFFFFFFF)))
    order = _strs(h['pseudo_header_order'], 'pseudo_header_order')
    if sorted(order) != ['authority', 'method', 'path', 'scheme']:
        raise ValueError('профиль: pseudo_header_order — перестановка method, authority, scheme, path')
    weights = tuple(_int(w, 'urgency_weights', 1, 256) for w in h['urgency_weights'])
    if len(weights) != 8:
        raise ValueError('профиль: urgency_weights — 8 значений (u=0..7)')
    ratio = h['window_update_ratio']
    if not isinstance(ratio, (int, float)) or not 0 < ratio <= 1:
        raise ValueError('профиль: window_update_ratio — число в (0, 1]')
    if h['hpack_index_policy'] not in ('chrome', 'none'):
        raise ValueError('профиль: hpack_index_policy — chrome или none')
    if h['hpack_huffman'] not in ('shorter', 'always', 'never'):
        raise ValueError('профиль: hpack_huffman — shorter, always или never')
    if not isinstance(h['priority_exclusive'], bool):
        raise TypeError('профиль: priority_exclusive — True/False')
    h2 = H2Profile(
        settings=tuple(settings),
        connection_window_update=_int(h['connection_window_update'], 'connection_window_update', 0, 0x7FFFFFFF),
        pseudo_header_order=order,
        priority_exclusive=h['priority_exclusive'],
        priority_depends_on=_int(h['priority_depends_on'], 'priority_depends_on', 0, 0x7FFFFFFF),
        urgency_weights=weights,
        default_weight=_int(h['default_weight'], 'default_weight', 1, 256),
        hpack_index_policy=h['hpack_index_policy'],
        hpack_huffman=h['hpack_huffman'],
        window_update_ratio=float(ratio),
    )
    return Profile(name=name, tls=tls, h2=h2)


def _plain(v):
    if isinstance(v, ExtensionSpec):
        d = {'type': v.type}
        if v.build:
            d['build'] = v.build
        else:
            d['data'] = v.data
        if v.slot:
            d['slot'] = v.slot
        return d
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    return v


def profile_to_dict(profile: Profile) -> dict:
    """Профиль в словарь из чисел, строк, списков и словарей."""
    if not isinstance(profile, Profile):
        raise TypeError('ожидался Profile')
    tls = {f.name: _plain(getattr(profile.tls, f.name)) for f in fields(TLSProfile)}
    for key in ('ech_grease', 'padding'):
        tls[key] = {k: _plain(v) for k, v in getattr(profile.tls, key)}
    return {
        'name': profile.name,
        'tls': tls,
        'h2': {f.name: _plain(getattr(profile.h2, f.name)) for f in fields(H2Profile)},
    }


PROFILE_CHROME = load_profile(_chrome())
