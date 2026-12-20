# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Oriented profile boundaries, shared by linear and circular sweeps."""
from ..brep.analytic import _link_loop, _new_coedge
from ..brep.topology import BEdge, BFace, BShell, BSolid
from ..core.errors import UnsupportedError
from ..geom.curve import Line


def line(a, b):
    d = b.point-a.point
    if d.length() <= 1e-12:
        raise UnsupportedError("sweep collapsed a profile edge", code="PROFILE_DEGENERATE")
    return BEdge(Line(a.point,d),a,b,t1=d.length())


def wire(edges, forward=True, outer=True):
    """Use a directed edge chain. A missing edge is a collapsed pole."""
    chain = []
    for edge, sense in edges:
        if edge is None:
            continue
        direct = sense == forward
        prior = edge.coedges
        if prior and (len(prior) != 1 or prior[0].orientation == direct):
            raise UnsupportedError("inconsistent edge use in swept profile",code="SWEEP_TOPOLOGY")
        ce = _new_coedge(edge, direct)
        if len(prior)==2:
            ce.mate = prior[0]
            ce.mate.mate = ce
        chain.append(ce)
    if not forward:
        chain.reverse()
    if not chain:
        raise UnsupportedError("empty swept boundary",code="SWEEP_TOPOLOGY")
    return _link_loop(chain,outer)


def cap(surface, edges, forward, parent=None):
    loop = wire(((e,True) for e in edges),forward,parent is None)
    if parent is None:
        return BFace(surface,[loop])
    parent.loops.append(loop)
    loop.face = parent
    return parent


def append_faces(brep, faces, host=None):
    if host is None:
        brep.solids.append(BSolid([BShell(faces)]))
    else:
        for f in faces:
            f.shell = host.shell
            host.shell.faces.append(f)


def tag(tags, face, label):
    if tags is not None and label:
        tags.setdefault(id(face),set()).add(label)
