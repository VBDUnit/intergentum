# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Certified modular gcd for integer coefficient lists in ascending order.

The reductions provide an upper bound on the rational gcd degree. Only
exact division of both inputs provides the matching lower bound. No
probabilistic test, persistent collection of primes or unsigned Sturm step.
"""
from math import gcd


def _primes(ar):
    # The first prime is normally enough for coprime inputs. Sieve the
    # remaining 16-bit range lazily in fixed blocks. sqrt(65521) < 256.
    ar.batch(1, 16)
    yield 65521
    for end in range(65521, 32768, -512):
        ar.batch(4096, 32, slots=64)
        start = end-512
        marked = bytearray(512)
        for k in range(2, 256):
            for i in range(-start % k, 512, k):
                marked[i] = 1
        for i in range(511, -1, -1):
            if not marked[i]:
                yield start+i


def _image(ar, a, b, p):
    """Euclid in F_p. Both original leading terms survived reduction."""
    while b:
        m, n = len(a), len(b)
        if n == 1:
            return [1]
        ar.batch(32+2*n*max(0, m-n+1), 32, slots=4*(m+n))
        inv = pow(b[-1], -1, p)
        while len(a) >= n:
            q = a.pop()*inv % p
            if q:
                offset = len(a)-n+1
                for j in range(n-1):
                    a[offset+j] = (a[offset+j]-q*b[j]) % p
            while a and not a[-1]:
                a.pop()
        a, b = b, a
    return a


def recover(ar, a, b, bits, quotient):
    """Return a certified primitive divisor or None to request exact PRS."""
    ar.batch(len(a)+len(b), bits)
    lead = gcd(a[-1], b[-1])
    best = min(len(a), len(b))
    residues = None
    modulus = 1
    for p in _primes(ar):
        ar.batch(len(a)+len(b)+2, bits)
        if a[-1] % p == 0 or b[-1] % p == 0:
            continue
        row = _image(ar, [c % p for c in a], [c % p for c in b], p)
        n = len(row)
        if n == 1:
            return (1,)
        if n > best:
            continue
        if n < best or residues is None:
            # An extra common factor in an unlucky image is harmless.
            best, modulus, residues = n, 1, [0]*n
        # The true primitive gcd leading coefficient divides lead. Use
        # this common multiple to lift one consistent integer polynomial.
        ar.batch(64+3*n, 48, slots=6*n)
        ar.batch(4*n+3, modulus.bit_length()+17)
        scale = lead % p * pow(row[-1], -1, p) % p
        inv = pow(modulus, -1, p)
        new = [c+modulus*(((d*scale-c % p)*inv) % p)
               for c, d in zip(residues, row)]
        modulus *= p
        half = modulus//2
        new = [c-modulus if c > half else c for c in new]
        if new == residues or (new[-1] == lead and modulus == p):
            candidate = ar.primitive(new)
            if quotient(a, candidate) is not None and quotient(b, candidate) is not None:
                return candidate
        residues = new
    return None
