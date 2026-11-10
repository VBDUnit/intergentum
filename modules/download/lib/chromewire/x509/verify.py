# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка сертификата сервера как у браузера (§16 ТЗ): имя, сроки, цепочка до доверенного корня.

Выключить проверку нельзя: у функций нет ни флагов, ни «режимов».
"""

from .cert import (ALG_NAMES, Certificate, CertParseError, KU_KEY_CERT_SIGN, OID, parse_certificates_pkcs7,
                   peek_subject)
from ..crypto.errors import InvalidSignature, UnsupportedAlgorithm
from ..errors import CertificateError, UnsupportedError
from ..veg import own_process

__all__ = ['verify_server_chain', 'match_hostname', 'parse_ip']

# Защитных потолков (длина пути, число и размер докачек) здесь нет: их заменяют страхи процесса —
# экспонента глубины (descend), местные страхи 'sigcheck' и 'aia' и цена каждого разбора и каждой подписи.


def parse_ip(host: str):
    """IPv4/IPv6 литерал → bytes (4 или 16), иначе None."""
    h = host
    if h.startswith('[') and h.endswith(']'):
        h = h[1:-1]
    parts = h.split('.')
    if len(parts) == 4 and all(p.isdigit() and p.isascii() and len(p) <= 3 for p in parts):
        vals = [int(p) for p in parts]
        if all(v <= 255 for v in vals) and all(p == '0' or not p.startswith('0') for p in parts):
            return bytes(vals)
        return None
    if ':' not in h:
        return None
    if '%' in h:
        h = h.split('%', 1)[0]
    tail4 = None
    if '.' in h:
        head, _, last = h.rpartition(':')
        tail4 = parse_ip(last)
        if tail4 is None:
            return None
        h = head + ':0:0'
    if h.count('::') > 1:
        return None
    if '::' in h:
        left, right = h.split('::')
        lp = left.split(':') if left else []
        rp = right.split(':') if right else []
        missing = 8 - len(lp) - len(rp)
        if missing < 1:
            return None
        groups = lp + ['0'] * missing + rp
    else:
        groups = h.split(':')
    if len(groups) != 8:
        return None
    out = bytearray()
    for g in groups:
        if not 1 <= len(g) <= 4 or any(c not in '0123456789abcdefABCDEF' for c in g):
            return None
        out += int(g, 16).to_bytes(2, 'big')
    if tail4 is not None:
        out[12:16] = tail4
    return bytes(out)


def _ip_text(b: bytes) -> str:
    if len(b) == 4:
        return '.'.join(str(x) for x in b)
    return ':'.join(b[i:i + 2].hex() for i in range(0, 16, 2))


def _dns_match(pattern: str, host: str) -> bool:
    """Шаблон из SAN против имени хоста (оба — ASCII, A-метки)."""
    p = pattern.lower().rstrip('.')
    h = host.lower().rstrip('.')
    if not p or not h:
        return False
    if '*' not in p:
        return p == h
    pl = p.split('.')
    hl = h.split('.')
    # '*' — только весь самый левый ярлык, и после него не меньше двух ярлыков (не '*.com')
    if pl[0] != '*' or any('*' in x for x in pl[1:]) or len(pl) < 3:
        return False
    if len(hl) != len(pl) or not hl[0]:
        return False
    return hl[1:] == pl[1:]


def match_hostname(cert: Certificate, host: str, proc=None) -> None:
    """Имя хоста — только по subjectAltName (CN не смотрим, как Chrome)."""
    own_process(proc, 'проверка имени').stress(1 + ((len(cert.san_dns) + len(cert.san_ip)) >> 4), 'проверка имени')
    ip = parse_ip(host)
    if ip is not None:
        if ip in cert.san_ip:
            return
        have = ', '.join(_ip_text(x) for x in cert.san_ip) or 'нет IP-адресов'
        raise CertificateError(f'IP-адрес не совпал: {host} против {have}')
    try:
        host_ascii = host.encode('idna').decode('ascii') if not host.isascii() else host
    except UnicodeError:
        raise CertificateError(f'имя хоста не переводится в IDNA: {host!r}') from None
    for name in cert.san_dns:
        if _dns_match(name, host_ascii):
            return
    if not cert.san_present:
        raise CertificateError(f'в сертификате нет subjectAltName (имя по CN не принимается): {cert.describe()}')
    have = ', '.join(cert.san_dns[:8]) + (' …' if len(cert.san_dns) > 8 else '') or 'нет DNS-имён'
    raise CertificateError(f'имя не совпало: {host} против {have}')


def _fmt_time(t: int) -> str:
    days, rem = divmod(int(t), 86400)
    z = days + 719468
    era = (z if z >= 0 else z - 146096) // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    d = doy - (153 * mp + 2) // 5 + 1
    m = mp + 3 if mp < 10 else mp - 9
    y += m <= 2
    return f'{y:04d}-{m:02d}-{d:02d} {rem // 3600:02d}:{rem % 3600 // 60:02d}'


def _check_validity(cert: Certificate, now: int, role: str):
    if now < cert.not_before:
        raise CertificateError(f'{role} ещё не действует: с {_fmt_time(cert.not_before)} UTC ({cert.describe()})')
    if now > cert.not_after:
        raise CertificateError(f'срок {role} истёк {_fmt_time(cert.not_after)} UTC ({cert.describe()})')


def _check_common(cert: Certificate, role: str):
    if cert.unknown_critical:
        raise CertificateError(f'{role}: неизвестное критическое расширение {cert.unknown_critical[0]} '
                               f'({cert.describe()})')
    if cert.is_precert:
        raise CertificateError(f'{role}: это пред-сертификат CT, он не для TLS ({cert.describe()})')


def _dns_in_subtree(name: str, base: str) -> bool:
    name = name.lower().rstrip('.')
    base = base.lower().rstrip('.')
    if base.startswith('.'):
        return name.endswith(base)
    return name == base or name.endswith('.' + base)


def _check_name_constraints(ca: Certificate, below: list, proc):
    nc = ca.name_constraints
    if nc is None:
        return
    rules = sum(len(nc[k]) for k in ('permitted_dns', 'excluded_dns', 'permitted_ip', 'excluded_ip'))
    for c in below:
        proc.stress(1 + (((len(c.san_dns) + len(c.san_ip)) * rules) >> 4), 'ограничения имён')
        dns_names = list(c.san_dns)
        for d in dns_names:
            d2 = d[2:] if d.startswith('*.') else d
            if 'dns' in nc['has_permitted'] and not any(_dns_in_subtree(d2, b) for b in nc['permitted_dns']):
                raise CertificateError(f'имя {d} вне разрешённых ограничениями имён издателя {ca.describe()}')
            if any(_dns_in_subtree(d2, b) for b in nc['excluded_dns']):
                raise CertificateError(f'имя {d} запрещено ограничениями имён издателя {ca.describe()}')
        for ip in c.san_ip:
            def inside(rng, ip=ip):
                addr, mask = rng
                return len(addr) == len(ip) and all((a & m) == (b & m) for a, b, m in zip(addr, ip, mask))
            if 'ip' in nc['has_permitted'] and not any(inside(r) for r in nc['permitted_ip']):
                raise CertificateError(f'IP {_ip_text(ip)} вне разрешённых ограничениями имён {ca.describe()}')
            if any(inside(r) for r in nc['excluded_ip']):
                raise CertificateError(f'IP {_ip_text(ip)} запрещён ограничениями имён {ca.describe()}')


def _check_issuer_cert(ca: Certificate, depth_below: int, below: list, is_anchor: bool, proc):
    """Проверки звена-издателя. depth_below — число не самовыпущенных промежуточных под ним."""
    role = 'корневой сертификат' if is_anchor else 'промежуточный сертификат'
    if is_anchor and ca.version == 1:
        # корни v1 бывают; ограничения берём из того, что есть
        pass
    else:
        if not ca.is_ca:
            raise CertificateError(f'{role} не УЦ (нет basicConstraints CA:TRUE): {ca.describe()}')
        if ca.key_usage is not None and KU_KEY_CERT_SIGN not in ca.key_usage:
            raise CertificateError(f'{role} без keyCertSign в keyUsage: {ca.describe()}')
        if ca.path_len is not None and depth_below > ca.path_len:
            raise CertificateError(f'нарушен pathLenConstraint={ca.path_len} у {ca.describe()} '
                                   f'(под ним {depth_below} промежуточных)')
    if ca.ext_key_usage is not None and not is_anchor:
        if OID['serverAuth'] not in ca.ext_key_usage and OID['anyExtendedKeyUsage'] not in ca.ext_key_usage:
            raise CertificateError(f'{role} ограничен extKeyUsage без serverAuth: {ca.describe()}')
    _check_name_constraints(ca, below, proc)


def _parse(der, proc, what):
    proc.stress(1 + (len(der) >> 6), what)
    return Certificate(der)


class _Builder:
    def __init__(self, leaf, pool, anchors, now, fetch, timeout, proc):
        self.proc = proc
        self.leaf = leaf
        self.pool = pool          # промежуточные-кандидаты (Certificate)
        self.anchors = anchors    # доверенные корни: _Anchors (разбираются лениво)
        self.anchor_ders = anchors.ders
        self.now = now
        self.fetch = fetch
        self.timeout = timeout
        self.fetches = 0
        self.fetched_urls = set()
        self.errors = []          # (глубина, текст)
        self.unsupported = []     # UnsupportedAlgorithm: пути, отвергнутые не «по существу», а по нашему неумению

    def _issuers(self, cert):
        cands = []
        for is_anchor, c in [(True, a) for a in self.anchors.by_subject(cert.issuer)] + \
                [(False, p) for p in self.pool]:
            if c.subject == cert.issuer:
                score = 0
                if cert.aki is not None and c.ski is not None:
                    if cert.aki != c.ski:
                        continue
                    score = 1
                cands.append((is_anchor or c.der in self.anchor_ders, score, c))
        # сначала корни, затем совпавшие по AKI/SKI
        cands.sort(key=lambda x: (not x[0], -x[1]))
        return [(c, is_anchor) for is_anchor, _, c in cands]

    def _try_aia(self, cert) -> bool:
        if self.fetch is None:
            return False
        added = False
        for url in cert.ca_issuers:
            self.proc.stress(1 + (len(url) >> 6), 'ссылка AIA')
            if not (url.startswith('http://') or url.startswith('https://')) or url in self.fetched_urls:
                continue
            self.fetched_urls.add(url)
            self.fetches += 1
            self.proc.fear('aia', 'докачка AIA')
            self.proc.stress(10000, 'докачка AIA')       # сетевой запрос — дорогое удовольствие
            data = self.fetch(url, self.timeout)  # OSError — пропускаем наверх как есть
            if not isinstance(data, (bytes, bytearray)):
                raise TypeError('дверь fetch_intermediate вернула не bytes')
            self.proc.stress(1 + (len(data) >> 10), 'ответ AIA')
            ders = []
            try:
                ders = [bytes(data)] if data[:1] == b'\x30' and not _looks_pkcs7(data) else []
                if not ders:
                    ders = parse_certificates_pkcs7(bytes(data))
                for d in ders:
                    c = _parse(d, self.proc, 'сертификат AIA')
                    if all(p.der != c.der for p in self.pool):
                        self.pool.append(c)
                        added = True
            except CertParseError as e:
                self.errors.append((0, f'скачанный по AIA сертификат не разбирается ({url}): {e}'))
        return added

    def build(self):
        path = self._extend([self.leaf], 0)
        if path is not None:
            return path
        if self.unsupported:
            # Проверенного пути нет, но есть путь до доверенного корня, на котором всё прошло, кроме подписи,
            # которую мы не умеем проверить: это не приговор сертификату — повтор другим стеком проверит сам.
            u = self.unsupported[0]
            raise UnsupportedError(u.what, f'цепочка не проверена: {u}', alert=43)
        if self.errors:
            self.errors.sort(key=lambda x: -x[0])
            raise CertificateError(self.errors[0][1])
        raise CertificateError('цепочка не построена')

    def _extend(self, path, nonself_inter, gap=None):
        self.proc.descend('построение цепочки')
        try:
            return self._extend_inner(path, nonself_inter, gap)
        finally:
            self.proc.ascend()

    def _extend_inner(self, path, nonself_inter, gap):
        # gap — UnsupportedAlgorithm на пройденном участке: путь строим дальше (вдруг он всё равно плох по
        # существу — тогда это CertificateError), но вернуть его как проверенный нельзя.
        cur = path[-1]
        if len(path) > 1 and cur.der in self.anchor_ders:
            if gap is None:
                return path
            self.unsupported.append(gap)
            return None
        in_path = {p.der for p in path}
        cands = [x for x in self._issuers(cur) if x[0].der not in in_path]
        if not cands and self._try_aia(cur):
            cands = [x for x in self._issuers(cur) if x[0].der not in in_path]
        if not cands:
            if cur.self_issued:
                msg = (f'самоподписанный сертификат, которому нет доверия: {cur.describe()}' if len(path) == 1 else
                       f'неизвестный корень: «{cur.describe()}» нет среди доверенных')
            elif self.fetch is None and cur.ca_issuers and cur.der not in self.anchor_ders:
                msg = (f'неполная цепочка: не найден издатель «{cur.issuer}» (есть ссылка AIA, но двери '
                       f'fetch_intermediate нет)')
            else:
                msg = f'неизвестный корень: не найден доверенный издатель «{cur.issuer}» для {cur.describe()}'
            self.errors.append((len(path), msg))
            return None
        for ca, is_anchor in cands:
            self.proc.fear('sigcheck', 'проверка подписи в цепочке')
            try:
                cur.verify_signed_by(ca, self.proc.creature)
            except UnsupportedAlgorithm as e:
                link_gap = e
            except InvalidSignature as e:
                self.errors.append((len(path), f'подпись сертификата {cur.describe()} не прошла проверку '
                                               f'ключом {ca.describe()}: {e}'))
                continue
            else:
                link_gap = None
            try:
                _check_common(ca, 'издатель')
                _check_validity(ca, self.now, 'корневого сертификата' if is_anchor else
                                'промежуточного сертификата')
                _check_issuer_cert(ca, nonself_inter, path, is_anchor, self.proc)
            except CertificateError as e:
                self.errors.append((len(path) + 1, e.reason))
                continue
            g = gap or link_gap
            if is_anchor:
                if g is None:
                    return path + [ca]
                self.unsupported.append(g)   # дошли до корня, но не всё смогли проверить
                continue
            res = self._extend(path + [ca], nonself_inter + (0 if ca.self_issued else 1), g)
            if res is not None:
                return res
        return None


class _Anchors:
    """Доверенные корни: имя субъекта читается сразу, сертификат целиком — только для кандидатов."""

    def __init__(self, roots, proc):
        self.index = {}
        self.ders = set()
        self._parsed = {}
        self.proc = proc
        for d in roots:
            d = bytes(d)
            proc.stress(1 + (len(d) >> 10), 'доверенный корень')
            name = peek_subject(d)
            if name is None:
                continue  # корень, который мы не разбираем, просто не участвует
            self.ders.add(d)
            self.index.setdefault(name.normalized, []).append(d)

    def by_subject(self, name):
        out = []
        for d in self.index.get(name.normalized, ()):
            c = self._parsed.get(d)
            if c is None:
                try:
                    c = _parse(d, self.proc, 'доверенный корень')
                except CertParseError:
                    continue
                self._parsed[d] = c
            out.append(c)
        return out


def _looks_pkcs7(data: bytes) -> bool:
    # PKCS#7 начинается с SEQUENCE, внутри первым — OID signedData
    return b'\x06\x09\x2a\x86\x48\x86\xf7\x0d\x01\x07\x02' in data[:24]


def verify_server_chain(cert_ders, host: str, roots, now: float, fetch_intermediate=None,
                        timeout: float = 30.0, proc=None):
    """Проверить цепочку сервера. cert_ders — DER от сервера (лист первым). Возвращает путь [лист, …, корень].

    Неудача по существу — CertificateError с понятной причиной; то, чего мы не умеем (ключ P-521,
    подпись Ed448 в цепочке…), — UnsupportedError; ресурсная тревога — VegetativePanic.
    proc — процесс (veg.Process); не задан — свой (самовооружённость).
    """
    proc = own_process(proc, 'проверка цепочки')
    proc.stress(1 + len(cert_ders), 'проверка цепочки')
    if not cert_ders:
        raise CertificateError('сервер не прислал сертификат')
    try:
        leaf = _parse(cert_ders[0], proc, 'сертификат сервера')
    except CertParseError as e:
        raise CertificateError(f'сертификат сервера не разбирается: {e}') from None
    pool = []
    for d in cert_ders[1:]:
        try:
            pool.append(_parse(d, proc, 'сертификат из присланных'))
        except CertParseError:
            continue  # лишний битый сертификат в присланном — не повод отказывать, если путь найдётся без него
    anchors = _Anchors(roots, proc)
    now = int(now)
    _check_common(leaf, 'сертификат сервера')
    match_hostname(leaf, host, proc)
    _check_validity(leaf, now, 'сертификата сервера')
    if leaf.ext_key_usage is not None and OID['serverAuth'] not in leaf.ext_key_usage and \
            OID['anyExtendedKeyUsage'] not in leaf.ext_key_usage:
        raise CertificateError(f'в extKeyUsage сертификата сервера нет serverAuth: {leaf.describe()}')
    if leaf.key_type not in ('rsa', 'ec', 'ed25519'):
        name = ALG_NAMES.get(leaf.public_key, leaf.public_key)
        raise UnsupportedError(f'certificate key {name}', f'ключ сертификата сервера {name} не поддержан', alert=43)
    if leaf.der in anchors.ders:
        return [leaf]
    return _Builder(leaf, pool, anchors, now, fetch_intermediate, timeout, proc).build()
