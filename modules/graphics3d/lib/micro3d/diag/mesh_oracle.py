# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import math

from ..core.linalg import Vec3


def mesh_inside(tris, p, d=(0.3712,0.5361,0.7594)):
    # чётность пересечений луча с треугольниками (Möller–Trumbore)
    D=Vec3(*d); n=0
    for a,b,c in tris:
        e1=b-a; e2=c-a; h=D.cross(e2); det=e1.dot(h)
        if abs(det)<1e-12: continue
        f=1.0/det; s=p-a; u=f*s.dot(h)
        if u<0 or u>1: continue
        q=s.cross(e1); v=f*D.dot(q)
        if v<0 or u+v>1: continue
        t=f*e2.dot(q)
        if t>1e-9: n+=1
    return n%2==1
