# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Converting other 3D coordinate systems into Cartesian points.

The projector turns Cartesian (x, y, z) into screen. Every 3D plot type is just
Cartesian points fed to it. So spherical and cylindrical data are handled one
level up: convert to Cartesian here, then hand the ordinary surface artist the
grid. This is exactly how matplotlib does an antenna pattern -- there is no
spherical surface function; the standard recipe is sph2cart then plot_surface.
Doing the conversion in the library, not asking the caller to do trigonometry,
is the point.
"""

import math

from ._organism import _mx_org


def _mx_sph2cart(r, theta, phi):
    """Spherical to Cartesian.

    theta is the polar angle from the +z axis, phi the azimuth in the xy-plane,
    both in radians. This is the physics convention, which is what antenna and
    field patterns use.
    """
    sin_t = math.sin(theta)
    return (r * sin_t * math.cos(phi),
            r * sin_t * math.sin(phi),
            r * math.cos(theta))


def _mx_spherical_grid(radii, thetas, phis, organism=None):
    """A Cartesian x/y/z grid from a radius field r[i][j] over theta, phi.

    `radii` is a 2D array indexed [theta][phi]; `thetas` and `phis` are the
    angle values in radians. Returns three 2D arrays (xs, ys, zs) the surface
    artist can draw. The radius becomes distance from the origin, so a lobe of
    high gain bulges outward -- the shape of a radiation pattern.
    """
    org = _mx_org(organism)
    org.stress(1)
    org.stress(len(thetas) * len(phis) // 64 + 1)
    xs = []
    ys = []
    zs = []
    for i, theta in enumerate(thetas):
        xrow = []
        yrow = []
        zrow = []
        for j, phi in enumerate(phis):
            r = radii[i][j]
            x, y, z = _mx_sph2cart(r, theta, phi)
            xrow.append(x)
            yrow.append(y)
            zrow.append(z)
        xs.append(xrow)
        ys.append(yrow)
        zs.append(zrow)
    return xs, ys, zs
