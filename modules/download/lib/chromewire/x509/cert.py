# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор сертификатов X.509 v3 (RFC 5280) и проверка их подписей."""

from .der import (CLASS_CONTEXT, DERError, DERReader, TAG_BMP, TAG_IA5, TAG_OID, TAG_PRINTABLE, TAG_SEQUENCE,
                  TAG_T61, TAG_UNIVERSAL_STR, TAG_UTF8, decode_oid)
from .._const import FrozenMap
from ..crypto.ec import CURVES_BY_OID, ecdsa_verify, decode_der_signature
from ..crypto.ed25519 import ed25519_verify
from ..crypto.errors import InvalidSignature, UnsupportedAlgorithm
from ..crypto.rsa import rsa_verify_pkcs1, rsa_verify_pss

__all__ = ['ALG_NAMES', 'Certificate', 'CertParseError', 'Name', 'parse_certificates_pkcs7', 'OID', 'KNOWN_EXTENSIONS',
           'verify_signature_with_key', 'KU_KEY_CERT_SIGN', 'KU_DIGITAL_SIGNATURE', 'peek_subject']

OID = FrozenMap({
    'rsaEncryption': '1.2.840.113549.1.1.1',
    'rsassaPss': '1.2.840.113549.1.1.10',
    'sha1WithRSA': '1.2.840.113549.1.1.5',
    'sha256WithRSA': '1.2.840.113549.1.1.11',
    'sha384WithRSA': '1.2.840.113549.1.1.12',
    'sha512WithRSA': '1.2.840.113549.1.1.13',
    'ecPublicKey': '1.2.840.10045.2.1',
    'ecdsaSha256': '1.2.840.10045.4.3.2',
    'ecdsaSha384': '1.2.840.10045.4.3.3',
    'ecdsaSha512': '1.2.840.10045.4.3.4',
    'ed25519': '1.3.101.112',
    'mgf1': '1.2.840.113549.1.1.8',
    'sha256': '2.16.840.1.101.3.4.2.1',
    'sha384': '2.16.840.1.101.3.4.2.2',
    'sha512': '2.16.840.1.101.3.4.2.3',
    'sha1': '1.3.14.3.2.26',
    'subjectKeyIdentifier': '2.5.29.14',
    'keyUsage': '2.5.29.15',
    'subjectAltName': '2.5.29.17',
    'issuerAltName': '2.5.29.18',
    'basicConstraints': '2.5.29.19',
    'nameConstraints': '2.5.29.30',
    'crlDistributionPoints': '2.5.29.31',
    'certificatePolicies': '2.5.29.32',
    'policyMappings': '2.5.29.33',
    'authorityKeyIdentifier': '2.5.29.35',
    'policyConstraints': '2.5.29.36',
    'extKeyUsage': '2.5.29.37',
    'inhibitAnyPolicy': '2.5.29.54',
    'authorityInfoAccess': '1.3.6.1.5.5.7.1.1',
    'tlsFeature': '1.3.6.1.5.5.7.1.24',
    'sctList': '1.3.6.1.4.1.11129.2.4.2',
    'ctPoison': '1.3.6.1.4.1.11129.2.4.3',
    'caIssuers': '1.3.6.1.5.5.7.48.2',
    'ocsp': '1.3.6.1.5.5.7.48.1',
    'serverAuth': '1.3.6.1.5.5.7.3.1',
    'anyExtendedKeyUsage': '2.5.29.37.0',
    'commonName': '2.5.4.3',
    'organizationName': '2.5.4.10',
    'signedData': '1.2.840.113549.1.7.2',
})

# Расширения, смысл которых мы понимаем (или сознательно не применяем, как Chrome), — их критичность не повод
# для отказа. ctPoison — признак пред-сертификата: такой сертификат в TLS недопустим, он в списке нарочно нет.
KNOWN_EXTENSIONS = frozenset(OID[k] for k in (
    'subjectKeyIdentifier', 'keyUsage', 'subjectAltName', 'issuerAltName', 'basicConstraints', 'nameConstraints',
    'crlDistributionPoints', 'certificatePolicies', 'policyMappings', 'authorityKeyIdentifier',
    'policyConstraints', 'extKeyUsage', 'inhibitAnyPolicy', 'authorityInfoAccess', 'tlsFeature', 'sctList'))

# keyUsage: номера бит (RFC 5280 §4.2.1.3)
KU_DIGITAL_SIGNATURE = 0
KU_KEY_CERT_SIGN = 5

_SIG_ALGS = FrozenMap({
    OID['sha256WithRSA']: ('rsa', 'sha256'),
    OID['sha384WithRSA']: ('rsa', 'sha384'),
    OID['sha512WithRSA']: ('rsa', 'sha512'),
    OID['ecdsaSha256']: ('ecdsa', 'sha256'),
    OID['ecdsaSha384']: ('ecdsa', 'sha384'),
    OID['ecdsaSha512']: ('ecdsa', 'sha512'),
    OID['ed25519']: ('ed25519', None),
    OID['rsassaPss']: ('rsa-pss', None),
})
# Имена того, что мы знаем, но не умеем (для понятного UnsupportedError; ключи — OID).
ALG_NAMES = FrozenMap({
    '1.3.132.0.35': 'P-521', '1.3.132.0.10': 'secp256k1',
    '1.3.36.3.3.2.8.1.1.7': 'brainpoolP256r1', '1.3.36.3.3.2.8.1.1.11': 'brainpoolP384r1',
    '1.3.36.3.3.2.8.1.1.13': 'brainpoolP512r1',
    '1.3.101.113': 'Ed448', '1.3.101.111': 'X448', '1.3.101.110': 'X25519',
    '1.2.840.10040.4.1': 'DSA', '1.2.840.10040.4.3': 'DSA-SHA1', '2.16.840.1.101.3.4.3.2': 'DSA-SHA256',
    '2.16.840.1.101.3.4.3.17': 'ML-DSA-44', '2.16.840.1.101.3.4.3.18': 'ML-DSA-65',
    '2.16.840.1.101.3.4.3.19': 'ML-DSA-87', '1.2.643.7.1.1.1.1': 'GOST R 34.10-2012 256',
    '1.2.643.7.1.1.3.2': 'GOST R 34.10-2012 256 signature', '1.2.156.10197.1.501': 'SM2 signature',
    '1.2.840.10045.4.3.1': 'ecdsa-with-SHA224', '1.2.840.113549.1.1.14': 'sha224WithRSA',
})
_HASH_OIDS = FrozenMap({OID['sha256']: 'sha256', OID['sha384']: 'sha384', OID['sha512']: 'sha512'})


class CertParseError(ValueError):
    """Сертификат не разбирается (битый DER, неизвестная структура)."""


def _str_value(tlv) -> str:
    c = tlv.content
    try:
        if tlv.tag in (TAG_UTF8, TAG_PRINTABLE, TAG_IA5):
            return c.decode('utf-8')
        if tlv.tag == TAG_T61:
            return c.decode('latin-1')
        if tlv.tag == TAG_BMP:
            return c.decode('utf-16-be')
        if tlv.tag == TAG_UNIVERSAL_STR:
            return c.decode('utf-32-be')
    except UnicodeDecodeError:
        raise CertParseError('строка имени в неверной кодировке') from None
    return c.hex()


class Name:
    """Различимое имя: сырой DER и нормализованный вид для сравнения (RFC 5280 §7.1, упрощённо)."""

    __slots__ = ('raw', 'rdns', 'normalized')

    def __init__(self, raw: bytes, content: bytes):
        self.raw = raw
        rdns = []
        rd = DERReader(content)
        while not rd.at_end():
            st = rd.read_set()
            attrs = []
            while not st.at_end():
                a = st.read_sequence()
                oid = a.read_oid()
                v = a.read()
                a.end()
                attrs.append((oid, v.tag, _str_value(v)))
            rdns.append(tuple(attrs))
        self.rdns = tuple(rdns)
        self.normalized = tuple(tuple(sorted((oid, ' '.join(val.lower().split())) for oid, _, val in rdn))
                                for rdn in self.rdns)

    def __eq__(self, other):
        return isinstance(other, Name) and (self.raw == other.raw or self.normalized == other.normalized)

    def __hash__(self):
        return hash(self.normalized)

    def __str__(self):
        parts = []
        short = {OID['commonName']: 'CN', OID['organizationName']: 'O', '2.5.4.6': 'C', '2.5.4.11': 'OU'}
        for rdn in self.rdns:
            for oid, _, val in rdn:
                parts.append(f'{short.get(oid, oid)}={val}')
        return ', '.join(parts) or '(пустое имя)'


class Certificate:
    """Разобранный сертификат."""

    def __init__(self, der: bytes):
        if not isinstance(der, (bytes, bytearray)):
            raise TypeError('сертификат — bytes (DER)')
        self.der = bytes(der)
        try:
            self._parse()
        except DERError as e:
            raise CertParseError(f'сертификат не разбирается: {e}') from None

    def _parse(self):
        rd = DERReader(self.der)
        cert = rd.read_sequence()
        rd.end()
        tbs_tlv = cert.read_expect(TAG_SEQUENCE, constructed=True)
        self.tbs_der = tbs_tlv.raw
        self.sig_alg_oid, self.sig_alg_params = _read_alg_id(cert)
        unused, self.signature = cert.read_bit_string()
        if unused:
            raise CertParseError('подпись сертификата: неполный последний байт')
        cert.end()

        tbs = DERReader(tbs_tlv.content)
        v = tbs.read_optional_context(0, constructed=True)
        if v is not None:
            vr = v.reader()
            self.version = vr.read_integer() + 1
            vr.end()
            if self.version not in (2, 3):
                raise CertParseError(f'неизвестная версия сертификата: {self.version}')
        else:
            self.version = 1
        self.serial = tbs.read_integer()
        inner_oid, inner_params = _read_alg_id(tbs)
        if inner_oid != self.sig_alg_oid or inner_params != self.sig_alg_params:
            raise CertParseError('алгоритм подписи внутри и снаружи сертификата различается')
        iss = tbs.read_expect(TAG_SEQUENCE, constructed=True)
        self.issuer = Name(iss.raw, iss.content)
        val = tbs.read_sequence()
        self.not_before = val.read_time()
        self.not_after = val.read_time()
        val.end()
        sub = tbs.read_expect(TAG_SEQUENCE, constructed=True)
        self.subject = Name(sub.raw, sub.content)
        spki = tbs.read_expect(TAG_SEQUENCE, constructed=True)
        self.spki_der = spki.raw
        self.key_type, self.public_key = _parse_spki(spki.content)
        tbs.read_optional_context(1)
        tbs.read_optional_context(2)
        exts = tbs.read_optional_context(3, constructed=True)
        tbs.end()
        self.extensions = {}
        if exts is not None:
            if self.version != 3:
                raise CertParseError('расширения в сертификате не v3')
            er = exts.reader()
            seq = er.read_sequence()
            er.end()
            if seq.at_end():
                raise CertParseError('пустой список расширений')
            while not seq.at_end():
                e = seq.read_sequence()
                oid = e.read_oid()
                p = e.peek()
                critical = False
                if p is not None and p[2] == 1 and p[0] == 0:
                    critical = e.read_boolean()
                    if not critical:
                        raise CertParseError('critical=FALSE записан явно (не DER)')
                value = e.read_octet_string()
                e.end()
                if oid in self.extensions:
                    raise CertParseError(f'расширение {oid} повторяется')
                self.extensions[oid] = (critical, value)
        self._parse_extensions()

    def _parse_extensions(self):
        ex = self.extensions
        self.unknown_critical = [o for o, (c, _) in ex.items() if c and o not in KNOWN_EXTENSIONS]
        # basicConstraints
        self.is_ca = False
        self.path_len = None
        if OID['basicConstraints'] in ex:
            r = DERReader(ex[OID['basicConstraints']][1])
            s = r.read_sequence()
            r.end()
            p = s.peek()
            if p is not None and p[2] == 1 and p[0] == 0:
                self.is_ca = s.read_boolean()
                if not self.is_ca:
                    raise CertParseError('cA=FALSE записан явно (не DER)')
            if not s.at_end():
                self.path_len = s.read_integer()
                if self.path_len < 0:
                    raise CertParseError('pathLenConstraint отрицательный')
            s.end()
        # keyUsage
        self.key_usage = None
        if OID['keyUsage'] in ex:
            r = DERReader(ex[OID['keyUsage']][1])
            unused, bits = r.read_bit_string()
            r.end()
            v = int.from_bytes(bits, 'big') if bits else 0
            nbits = len(bits) * 8
            self.key_usage = frozenset(i for i in range(nbits) if (v >> (nbits - 1 - i)) & 1)
        # extKeyUsage
        self.ext_key_usage = None
        if OID['extKeyUsage'] in ex:
            r = DERReader(ex[OID['extKeyUsage']][1])
            s = r.read_sequence()
            r.end()
            ekus = []
            while not s.at_end():
                ekus.append(s.read_oid())
            if not ekus:
                raise CertParseError('пустой extKeyUsage')
            self.ext_key_usage = frozenset(ekus)
        # subjectAltName
        self.san_dns = []
        self.san_ip = []
        self.san_present = OID['subjectAltName'] in ex
        if self.san_present:
            self.san_dns, self.san_ip = _parse_general_names(ex[OID['subjectAltName']][1])
        # SKI / AKI
        self.ski = None
        if OID['subjectKeyIdentifier'] in ex:
            r = DERReader(ex[OID['subjectKeyIdentifier']][1])
            self.ski = r.read_octet_string()
            r.end()
        self.aki = None
        if OID['authorityKeyIdentifier'] in ex:
            r = DERReader(ex[OID['authorityKeyIdentifier']][1])
            s = r.read_sequence()
            r.end()
            k = s.read_optional_context(0, constructed=False)
            if k is not None:
                self.aki = k.content
        # nameConstraints
        self.name_constraints = None
        if OID['nameConstraints'] in ex:
            self.name_constraints = _parse_name_constraints(ex[OID['nameConstraints']][1])
        # AIA caIssuers
        self.ca_issuers = []
        if OID['authorityInfoAccess'] in ex:
            r = DERReader(ex[OID['authorityInfoAccess']][1])
            s = r.read_sequence()
            r.end()
            while not s.at_end():
                ad = s.read_sequence()
                method = ad.read_oid()
                loc = ad.read()
                ad.end()
                if method == OID['caIssuers'] and loc.cls == CLASS_CONTEXT and loc.tag == 6:
                    try:
                        self.ca_issuers.append(loc.content.decode('ascii'))
                    except UnicodeDecodeError:
                        pass  # не-ASCII адрес просто не используем
        self.is_precert = OID['ctPoison'] in ex

    @property
    def self_issued(self) -> bool:
        return self.subject == self.issuer

    def describe(self) -> str:
        return str(self.subject)

    def signature_algorithm(self):
        """(вид ключа, хеш, параметры PSS) для подписи этого сертификата."""
        alg = _SIG_ALGS.get(self.sig_alg_oid)
        if alg is None:
            if self.sig_alg_oid == OID['sha1WithRSA']:
                raise InvalidSignature('подпись SHA-1 не принимается')  # отказ по существу, как у Chrome
            name = ALG_NAMES.get(self.sig_alg_oid, self.sig_alg_oid)
            raise UnsupportedAlgorithm(f'certificate signature {name}',
                                       f'алгоритм подписи сертификата {name} не поддержан')
        kind, h = alg
        if kind == 'rsa':
            if self.sig_alg_params not in (None, b'\x05\x00'):
                raise InvalidSignature('у RSA PKCS#1 параметры должны быть NULL')
            return kind, h, None
        if kind in ('ecdsa', 'ed25519'):
            if self.sig_alg_params is not None:
                raise InvalidSignature('у ECDSA/Ed25519 параметров быть не должно')
            return kind, h, None
        h, mgf_h, salt = _parse_pss_params(self.sig_alg_params)
        return 'rsa-pss', h, (mgf_h, salt)

    def verify_signed_by(self, issuer: 'Certificate', creature=None) -> None:
        """Проверить подпись этого сертификата ключом issuer. Неверно — InvalidSignature."""
        kind, h, extra = self.signature_algorithm()
        verify_signature_with_key(issuer.key_type, issuer.public_key, kind, h, extra, self.tbs_der, self.signature,
                                  creature)


def verify_signature_with_key(key_type, key, kind, h, extra, msg, sig, creature=None):
    if key_type in ('ec-unsupported', 'unsupported'):
        name = ALG_NAMES.get(key, key)
        raise UnsupportedAlgorithm(f'certificate key {name}', f'ключ издателя {name} не поддержан')
    if kind in ('rsa', 'rsa-pss'):
        if key_type != 'rsa':
            raise InvalidSignature('подпись RSA, а ключ издателя не RSA')
        n, e = key
        if kind == 'rsa':
            rsa_verify_pkcs1(n, e, sig, msg, h, creature=creature)
        else:
            mgf_h, salt = extra
            rsa_verify_pss(n, e, sig, msg, h, salt, mgf_h, creature=creature)
    elif kind == 'ecdsa':
        if key_type != 'ec':
            raise InvalidSignature('подпись ECDSA, а ключ издателя не EC')
        curve, point = key
        r, s = decode_der_signature(sig)
        ecdsa_verify(curve, point, msg, r, s, h, creature=creature)
    elif kind == 'ed25519':
        if key_type != 'ed25519':
            raise InvalidSignature('подпись Ed25519, а ключ издателя не Ed25519')
        ed25519_verify(key, msg, sig, creature=creature)
    else:
        raise UnsupportedAlgorithm(f'certificate signature {kind}', f'алгоритм подписи {kind} не поддержан')


def _read_alg_id(rd):
    s = rd.read_sequence()
    oid = s.read_oid()
    params = None if s.at_end() else s.read().raw
    s.end()
    return oid, params


def _parse_spki(content: bytes):
    rd = DERReader(content)
    alg = rd.read_sequence()
    oid = alg.read_oid()
    params = None if alg.at_end() else alg.read()
    alg.end()
    unused, key = rd.read_bit_string()
    rd.end()
    if unused:
        raise CertParseError('открытый ключ: неполный последний байт')
    if oid == OID['rsaEncryption']:
        if params is not None and params.raw != b'\x05\x00':
            raise CertParseError('ключ RSA: параметры должны быть NULL')
        kr = DERReader(key)
        s = kr.read_sequence()
        kr.end()
        n = s.read_integer()
        e = s.read_integer()
        s.end()
        if n <= 0 or e <= 0:
            raise CertParseError('ключ RSA: отрицательные параметры')
        return 'rsa', (n, e)
    if oid == OID['ecPublicKey']:
        if params is None or params.tag != TAG_OID:
            raise CertParseError('ключ EC: нужна именованная кривая')
        curve_oid = decode_oid(params.content)
        curve = dict(CURVES_BY_OID).get(curve_oid)
        if curve is None:
            return 'ec-unsupported', curve_oid
        return 'ec', (curve, key)
    if oid == OID['ed25519']:
        if params is not None or len(key) != 32:
            raise CertParseError('ключ Ed25519 неверного вида')
        return 'ed25519', key
    return 'unsupported', oid


def _parse_pss_params(raw):
    """RSASSA-PSS-params (RFC 4055). Поддержаны SHA-256/384/512 с MGF1 тем же хешем."""
    if raw is None:
        raise InvalidSignature('RSA-PSS без параметров (SHA-1 по умолчанию) не принимается')
    try:
        rd = DERReader(raw)
        s = rd.read_sequence()
        rd.end()
        h, mgf_h, salt = 'sha1', 'sha1', 20
        t = s.read_optional_context(0, constructed=True)
        if t is not None:
            r = t.reader()
            oid, _ = _read_alg_id(r)
            r.end()
            h = _HASH_OIDS.get(oid, oid)
        t = s.read_optional_context(1, constructed=True)
        if t is not None:
            r = t.reader()
            m = r.read_sequence()
            r.end()
            if m.read_oid() != OID['mgf1']:
                raise InvalidSignature('RSA-PSS: функция маски не MGF1')
            oid, _ = _read_alg_id(m)
            m.end()
            mgf_h = _HASH_OIDS.get(oid, oid)
        t = s.read_optional_context(2, constructed=True)
        if t is not None:
            r = t.reader()
            salt = r.read_integer()
            r.end()
        t = s.read_optional_context(3, constructed=True)
        if t is not None:
            r = t.reader()
            if r.read_integer() != 1:
                raise InvalidSignature('RSA-PSS: trailerField ≠ 1')
            r.end()
        s.end()
    except DERError as e:
        raise InvalidSignature(f'RSA-PSS: параметры не разбираются ({e})') from None
    if h not in ('sha256', 'sha384', 'sha512') or mgf_h != h:
        raise InvalidSignature(f'RSA-PSS: хеш {h}/MGF1-{mgf_h} не поддержан')
    if not 0 <= salt <= 64:
        raise InvalidSignature(f'RSA-PSS: длина соли {salt}')
    return h, mgf_h, salt


def _parse_general_names(data: bytes):
    rd = DERReader(data)
    s = rd.read_sequence()
    rd.end()
    dns, ips = [], []
    if s.at_end():
        raise CertParseError('пустой subjectAltName')
    while not s.at_end():
        t = s.read()
        if t.cls != CLASS_CONTEXT:
            raise CertParseError('subjectAltName: элемент не GeneralName')
        if t.tag == 2 and not t.constructed:
            try:
                dns.append(t.content.decode('ascii'))
            except UnicodeDecodeError:
                raise CertParseError('dNSName не ASCII') from None
        elif t.tag == 7 and not t.constructed:
            if len(t.content) not in (4, 16):
                raise CertParseError('iPAddress неверной длины')
            ips.append(t.content)
    return dns, ips


def _parse_name_constraints(data: bytes):
    rd = DERReader(data)
    s = rd.read_sequence()
    rd.end()
    out = {'permitted_dns': [], 'excluded_dns': [], 'permitted_ip': [], 'excluded_ip': [],
           'has_permitted': set()}
    for tag, kind in ((0, 'permitted'), (1, 'excluded')):
        t = s.read_optional_context(tag, constructed=True)
        if t is None:
            continue
        subs = t.reader()
        while not subs.at_end():
            st = subs.read_sequence()
            base = st.read()
            if base.cls != CLASS_CONTEXT:
                raise CertParseError('nameConstraints: base не GeneralName')
            if base.tag == 2:
                out[f'{kind}_dns'].append(base.content.decode('ascii', 'replace').lower())
                if kind == 'permitted':
                    out['has_permitted'].add('dns')
            elif base.tag == 7:
                c = base.content
                if len(c) not in (8, 32):
                    raise CertParseError('nameConstraints: iPAddress неверной длины')
                h = len(c) // 2
                out[f'{kind}_ip'].append((c[:h], c[h:]))
                if kind == 'permitted':
                    out['has_permitted'].add('ip')
            # прочие виды имён (email, DN, URI) к TLS-серверу не применяются
            while not st.at_end():
                st.read()  # minimum/maximum — по RFC 5280 не используются
    s.end()
    out['has_permitted'] = frozenset(out['has_permitted'])
    return out


def peek_subject(der: bytes):
    """Только имя субъекта (без разбора остального) — для быстрого отбора корней. Не разбирается — None."""
    try:
        rd = DERReader(bytes(der))
        cert = rd.read_sequence()
        tbs = cert.read_sequence()
        tbs.read_optional_context(0, constructed=True)
        tbs.read_integer()
        tbs.read_sequence()
        tbs.read_sequence()
        tbs.read_sequence()
        sub = tbs.read_expect(TAG_SEQUENCE, constructed=True)
        return Name(sub.raw, sub.content)
    except (DERError, CertParseError):
        return None


def parse_certificates_pkcs7(data: bytes):
    """PKCS#7 / CMS «certs-only» (SignedData без подписантов) → список DER сертификатов."""
    try:
        rd = DERReader(data)
        ci = rd.read_sequence()
        rd.end()
        if ci.read_oid() != OID['signedData']:
            raise CertParseError('PKCS#7: не SignedData')
        content = ci.read_optional_context(0, constructed=True)
        if content is None:
            raise CertParseError('PKCS#7: нет содержимого')
        sr = content.reader()
        sd = sr.read_sequence()
        sd.read_integer()
        sd.read_set()
        sd.read_sequence()
        certs = sd.read_optional_context(0, constructed=True)
        out = []
        if certs is not None:
            cr = certs.reader()
            while not cr.at_end():
                t = cr.read()
                if t.is_universal(TAG_SEQUENCE):
                    out.append(t.raw)
        return out
    except DERError as e:
        raise CertParseError(f'PKCS#7 не разбирается: {e}') from None

