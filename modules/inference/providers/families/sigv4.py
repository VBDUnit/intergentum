# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подпись запроса AWS Signature Version 4 (семейство `BEDROCK`, ТЗ семейств Э6; решение владельца 02.11 — своими
руками, stdlib `hmac` + `hashlib`). Чистая функция: время — аргументом (секунды эпохи, их даёт тело акта), сети и часов
здесь нет.

Порядок — по спецификации SigV4: канонический запрос (метод, путь — каждый сегмент кодируется дважды у всех служб,
кроме S3; запрос — пары, отсортированные по ключу; заголовки `host`, `x-amz-date` и, если есть,
`x-amz-content-sha256` / `x-amz-security-token` — строчными, отсортированными; SHA-256 тела) → строка подписи
(`AWS4-HMAC-SHA256`, время, область `дата/регион/служба/aws4_request`, SHA-256 канонического запроса) → ключ подписи
цепочкой HMAC (`AWS4`+секрет → дата → регион → служба → `aws4_request`) → подпись HMAC-SHA256 в hex."""
import hashlib
import hmac

ALGORITHM = 'AWS4-HMAC-SHA256'
_UNRESERVED = frozenset(b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~')


def encode(text):
    """URI-кодирование по правилам SigV4: всё, кроме незарезервированных символов RFC 3986, — `%XX` заглавными."""
    return ''.join(chr(byte) if byte in _UNRESERVED else f'%{byte:02X}' for byte in text.encode('utf-8'))


def canonical_path(path):
    """Путь канонического запроса: сегменты пути, как они ушли на провод (уже закодированные), кодируются ещё раз."""
    return '/'.join(encode(segment) for segment in (path or '/').split('/')) or '/'


def _split(url):
    rest = url.split('://', 1)[1]
    host, _, path = rest.partition('/')
    path, _, query = ('/' + path).partition('?')
    return host, path, query


def _canonical_query(query):
    pairs = []
    for item in query.split('&') if query else ():
        key, _, value = item.partition('=')
        pairs.append((encode(_unquote(key)), encode(_unquote(value))))
    return '&'.join(f'{key}={value}' for key, value in sorted(pairs))


def _unquote(text):
    """Раскодировать `%XX` в строке запроса (ключи и значения кодируются заново, единообразно); не `%XX` — как есть."""
    raw = text.encode('utf-8')
    out = bytearray()
    i = 0
    while i < len(raw):
        piece = raw[i + 1:i + 3]
        if raw[i] == 0x25 and len(piece) == 2 and all(byte in b'0123456789abcdefABCDEF' for byte in piece):
            out.append(int(piece, 16))
            i += 3
        else:
            out.append(raw[i])
            i += 1
    return out.decode('utf-8', errors='replace')


def _civil(days):
    """Дни от 1970-01-01 → `(год, месяц, день)` (алгоритм civil_from_days, григорианский календарь)."""
    days += 719468
    era = (days if days >= 0 else days - 146096) // 146097
    doe = days - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    year = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    day = doy - (153 * mp + 2) // 5 + 1
    month = mp + 3 if mp < 10 else mp - 9
    return year + (month <= 2), month, day


def amz_date(now):
    """Секунды эпохи → `ГГГГММДДTччммссZ` (UTC)."""
    seconds = int(now)
    days, rest = divmod(seconds, 86400)
    year, month, day = _civil(days)
    hour, rest = divmod(rest, 3600)
    minute, second = divmod(rest, 60)
    return f'{year:04d}{month:02d}{day:02d}T{hour:02d}{minute:02d}{second:02d}Z'


def _hmac(key, text):
    return hmac.new(key, text.encode('utf-8'), hashlib.sha256).digest()


def sign(method, url, body, region, service, access_key, secret_key, session_token, now, *, sign_payload_header=True):
    """Заголовки подписи запроса: `X-Amz-Date`, `Authorization` и, где нужно, `X-Amz-Security-Token`,
    `x-amz-content-sha256`. `body` — байты, которые уйдут на провод."""
    host, path, query = _split(url)
    stamp = amz_date(now)
    date = stamp[:8]
    payload_hash = hashlib.sha256(body).hexdigest()
    headers = {'host': host, 'x-amz-date': stamp}
    if sign_payload_header:
        headers['x-amz-content-sha256'] = payload_hash
    if session_token:
        headers['x-amz-security-token'] = session_token
    names = sorted(headers)
    canonical = '\n'.join((method, canonical_path(path), _canonical_query(query),
                           ''.join(f'{name}:{headers[name].strip()}\n' for name in names), ';'.join(names),
                           payload_hash))
    scope = f'{date}/{region}/{service}/aws4_request'
    to_sign = '\n'.join((ALGORITHM, stamp, scope, hashlib.sha256(canonical.encode('utf-8')).hexdigest()))
    key = _hmac(_hmac(_hmac(_hmac(('AWS4' + secret_key).encode('utf-8'), date), region), service), 'aws4_request')
    signature = hmac.new(key, to_sign.encode('utf-8'), hashlib.sha256).hexdigest()
    out = {'X-Amz-Date': stamp,
           'Authorization': f'{ALGORITHM} Credential={access_key}/{scope}, SignedHeaders={";".join(names)}, '
                            f'Signature={signature}'}
    if sign_payload_header:
        out['x-amz-content-sha256'] = payload_hash
    if session_token:
        out['X-Amz-Security-Token'] = session_token
    return out
