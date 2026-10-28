# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Statistics seaborn does for you: a deterministic PRNG, bootstrap, KDE, bins.

seaborn aggregates repeated observations and draws a confidence interval by
bootstrapping. Bootstrap needs random resampling, and we need determinism, so
the randomness comes from a small PRNG seeded with a constant rather than from
the OS. The interval then matches seaborn statistically but not bit for bit,
which is stated where it surfaces.

The binning rules also differ from matplotlib on purpose: seaborn's histplot
defaults to 'auto' (the max of the Sturges and Freedman-Diaconis rules), where
plt.hist uses ten. Both are provided so each caller gets the default its own
API implies.
"""

import math

from ._organism import _mx_org

# A xorshift64* generator: short, deterministic, good enough for resampling.
# Seeded from a constant so every run bootstraps the same interval.
_MX_SEED = 0x9E3779B97F4A7C15


class _mx_Random:
    __slots__ = ("state",)

    def __init__(self, seed=_MX_SEED):
        self.state = seed & 0xFFFFFFFFFFFFFFFF or 1

    def next_u64(self):
        x = self.state
        x ^= (x >> 12) & 0xFFFFFFFFFFFFFFFF
        x ^= (x << 25) & 0xFFFFFFFFFFFFFFFF
        x ^= (x >> 27) & 0xFFFFFFFFFFFFFFFF
        self.state = x & 0xFFFFFFFFFFFFFFFF
        return (self.state * 0x2545F4914F6CDD1D) & 0xFFFFFFFFFFFFFFFF

    def randint(self, n):
        """An int in [0, n)."""
        return self.next_u64() % n


def _mx_mean(values):
    if not values:
        return 0.0
    return sum(values) / len(values)


def _mx_std(values):
    if len(values) < 2:
        return 0.0
    m = _mx_mean(values)
    total = 0.0
    for v in values:
        d = v - m
        total += d * d
    return math.sqrt(total / (len(values) - 1))


def _mx_percentile(sorted_values, fraction):
    """Linear-interpolated percentile of an already-sorted list."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = fraction * (len(sorted_values) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_values[lo]
    weight = pos - lo
    return sorted_values[lo] * (1 - weight) + sorted_values[hi] * weight


def _mx_bootstrap_ci(values, n_boot=1000, ci=95, organism=None):
    """A confidence interval for the mean by bootstrap resampling.

    Draws n_boot resamples with replacement, takes each one's mean, and returns
    the central ci% of that distribution. Deterministic: the PRNG is seeded
    from a constant, so the interval is reproducible but not identical to
    seaborn's, which seeds its own generator.
    """
    org = _mx_org(organism)
    with org.scope():
        org.stress(1)
        org.stress(len(values))
        if len(values) < 2:
            m = _mx_mean(values)
            return (m, m)
        org.stress(n_boot)
        org.charge(n_boot * 32)
        org.stress(n_boot * len(values) * 3 // 4)
        rng = _mx_Random()
        n = len(values)
        means = []
        for _ in range(n_boot):
            total = 0.0
            for _ in range(n):
                total += values[rng.randint(n)]
            means.append(total / n)
        means.sort()
        tail = (100 - ci) / 200.0
        return (_mx_percentile(means, tail), _mx_percentile(means, 1 - tail))


def _mx_bins_auto(values, organism):
    """seaborn's 'auto': max of the Sturges and Freedman-Diaconis bin counts.

    Sturges suits small samples, Freedman-Diaconis large or skewed ones; the
    larger count wins so neither under-bins. Freedman-Diaconis over data with
    a few far outliers asks for an enormous count; the caller pays for that
    count before any bin is made.
    """
    org = _mx_org(organism)
    with org.scope():
        n = len(values)
        org.stress(n * max(n.bit_length(), 1) // 4 + 1)
        org.charge(n * 8)
        if n < 2:
            return 1
        sturges = int(math.ceil(math.log2(n) + 1))
        ordered = sorted(values)
        q1 = _mx_percentile(ordered, 0.25)
        q3 = _mx_percentile(ordered, 0.75)
        iqr = q3 - q1
        spread = ordered[-1] - ordered[0]
        if iqr <= 0 or spread <= 0:
            return max(1, sturges)
        fd_width = 2.0 * iqr / (n ** (1.0 / 3.0))
        ratio = spread / fd_width
        if not math.isfinite(ratio):
            org.stress(math.inf)
        org.stress_magnitude(ratio, 24)
        fd = int(math.ceil(ratio))
        return max(1, max(sturges, fd))


def _mx_kde(values, gridsize=200, cut=3, bw_adjust=1.0, organism=None):
    """A Gaussian kernel density estimate on an even grid.

    Bandwidth by Scott's rule, the seaborn default: h = std * n^(-1/5). The grid
    runs `cut` bandwidths past the data on each side so the tails are not
    clipped. Returns (xs, densities).
    """
    org = _mx_org(organism)
    with org.scope():
        org.stress(1)
        org.stress(len(values))
        if len(values) < 2:
            return ([], [])
        n = len(values)
        org.stress(gridsize * n // 8)
        org.charge(gridsize * 64)
        std = _mx_std(values)
        if std <= 0:
            return ([], [])
        bandwidth = std * (n ** (-1.0 / 5.0)) * bw_adjust
        lo = min(values) - cut * bandwidth
        hi = max(values) + cut * bandwidth
        if not (math.isfinite(lo) and math.isfinite(hi)):
            return ([], [])
        step = (hi - lo) / (gridsize - 1)
        norm = 1.0 / (n * bandwidth * math.sqrt(2.0 * math.pi))
        xs = []
        densities = []
        for i in range(gridsize):
            x = lo + step * i
            total = 0.0
            for v in values:
                z = (x - v) / bandwidth
                total += math.exp(-0.5 * z * z)
            xs.append(x)
            densities.append(total * norm)
        return (xs, densities)


def _mx_aggregate(x_values, y_values, organism):
    """Group y by identical x and return (unique_x, means, value_lists).

    seaborn's core move: from repeated observations at the same x, plot the
    mean and an interval. This splits the y values by their x so a caller can
    take the mean and bootstrap each group.
    """
    org = _mx_org(organism)
    with org.scope():
        org.stress(len(x_values))
        org.charge(len(x_values) * 64)
        groups = {}
        order = []
        for x, y in zip(x_values, y_values):
            if x not in groups:
                groups[x] = []
                order.append(x)
            groups[x].append(y)
        org.stress(len(order) * max(len(order).bit_length(), 1) // 4 + 1)
        unique = sorted(order)
        means = [_mx_mean(groups[x]) for x in unique]
        lists = [groups[x] for x in unique]
        return (unique, means, lists)
