# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Восстановление мира по кадрам записи (сырые записи 078) и летопись изменений.

Мир — активности `{id: Act}`; у активности мета `{(область, имя, владелец): значение}` и лента `[Msg]`. I-кадр
задаёт мир целиком, P-кадры применяются по порядку. Умершие активности сохраняются (`dead` — время) с лентой на
момент смерти. Раскладка полей записей — по формату кадра этой сборки (`labels.py`)."""
import sys

import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import labels as L  # noqa: E402
from frames import frames, records  # noqa: E402
from serialization078.record import Record  # noqa: E402


def mkey(entry):
    area, name, owner, value = entry
    return (area, name, owner), value


def meta_dict(meta_record):
    if meta_record is None:
        return {}
    return dict(mkey(e) for e in meta_record.fields[1])


def keyname(k):
    area, name, owner = k
    return f'{owner + "." if owner else ""}{name}' + ('' if area in ('global', None) else f'[{area}]')


class Chunk:
    def __init__(self, rec):
        self.label = rec.label
        f = rec.fields
        self.id, self.hint, self.ext = f[1], f[2], f[3]
        if rec.label == L.TEXT_CHUNK:
            self.text, self.meta = f[4], meta_dict(f[5])
            self.size = len(self.text)
        else:
            self.text = None
            self.size = f[4]
            self.meta = meta_dict(f[-1])
            self.body = f[5] if rec.label == L.BINARY_REF else None

    def short(self, n=None):
        if self.text is not None:
            t = self.text
            return t if n is None or len(t) <= n else t[:n] + f'…(+{len(t) - n})'
        return f'<BIN {self.hint} .{self.ext} {self.size}B body#{self.body} meta={ {keyname(k): v for k, v in self.meta.items()} }>'


class Msg:
    def __init__(self, rec):
        f = rec.fields
        self.id, self.author_kind, self.author, self.time = f[1], f[2], f[3], f[4]
        self.meta = meta_dict(f[6])
        self.chunks = [Chunk(c) for c in f[7]]

    def text(self, n=None):
        return ' ‖ '.join(c.short(n) for c in self.chunks)


class Act:
    def __init__(self, rec):
        f = rec.fields
        (self.id, self.kind, self.emitter, self.room, self.tool, self.owner, self.args, self.checked,
         self.created) = f[1:10]
        self.is_root = f[11]
        self.meta = meta_dict(f[12])
        feed = f[13]
        self.feed = [Msg(m) for m in feed.fields[2]] if feed is not None else []
        self.root_id = f[14]
        self.dead = None


class World:
    def __init__(self, log):
        self.acts = {}
        self.dead = {}
        self.log = log
        self.globals = {}
        self.alias = {}

    def name(self, ident):
        if ident is None:
            return '-'
        ident = str(ident)
        if ident not in self.alias:
            a = self.acts.get(ident) or self.dead.get(ident)
            parts = ident.split('_')
            tag = (a.tool if a is not None and a.tool else parts[0]) + ':' + (parts[1] if len(parts) > 1 else ident)
            self.alias[ident] = tag
        return self.alias[ident]

    def find_msg(self, act, mid):
        for i, m in enumerate(act.feed):
            if m.id == mid:
                return i, m
        return None, None

    def load_i(self, recs, t):
        fresh = {}
        for r in recs:
            if isinstance(r, Record) and r.label == L.ACTIVITY:
                a = Act(r)
                fresh[a.id] = a
            elif isinstance(r, Record) and r.label == L.GLOBAL_VAR:
                self.globals[r.fields[1]] = r.fields[2]
        if not self.acts:
            for a in fresh.values():
                self.log(t, 'I', f'activity {self.desc(a)}')
        self.acts = fresh

    def desc(self, a):
        return (f'{a.kind} {self.name(a.id)} id={a.id} emitter={self.name(a.emitter)} room={self.name(a.room)}'
                + (f' tool={a.tool} args={a.args!r}' if a.tool else ''))

    def apply(self, r, t):
        lab = r.label
        f = r.fields
        if lab == L.ACTIVITY_CREATED:
            a = Act(f[1])
            self.acts[a.id] = a
            self.log(t, '+ACT', self.desc(a) + f' meta={ {keyname(k): v for k, v in a.meta.items()} }')
            for m in a.feed:
                self.log(t, '  feed', self.mdesc(a, m))
        elif lab == L.ACTIVITY_REMOVED:
            a = self.acts.pop(f[1], None)
            if a is not None:
                a.dead = t
                self.dead[a.id] = a
            last = a.feed[-1].text(200) if a and a.feed else ''
            self.log(t, '-ACT', f'{self.name(f[1])} ({f[2]}) last: {last!r}')
        elif lab in (L.MESSAGE_ADDED, L.MESSAGE_INSERTED, L.MESSAGE_CHANGED):
            act = self.acts.get(f[1])
            m = Msg(r.fields[3] if lab == L.MESSAGE_INSERTED else r.fields[2])
            if act is None:
                self.log(t, '??', f'message into unknown {f[1]}')
                return
            if lab == L.MESSAGE_ADDED:
                act.feed.append(m)
                tag = 'MSG+'
            elif lab == L.MESSAGE_INSERTED:
                act.feed.insert(f[2], m)
                tag = f'MSG@{f[2]}'
            else:
                i, old = self.find_msg(act, m.id)
                if i is None:
                    act.feed.append(m)
                else:
                    act.feed[i] = m
                tag = 'MSG~'
            self.log(t, tag, self.mdesc(act, m))
        elif lab == L.MESSAGE_REMOVED:
            act = self.acts.get(f[1])
            i, m = self.find_msg(act, f[2]) if act else (None, None)
            if i is not None:
                del act.feed[i]
            self.log(t, 'MSG-', f'{self.name(f[1])} {f[2]} {m.text(80) if m else ""!r}')
        elif lab == L.MESSAGE_APPENDED:
            act = self.acts.get(f[1])
            i, m = self.find_msg(act, f[2]) if act else (None, None)
            chunks = [Chunk(c) for c in f[3]]
            if m:
                m.chunks.extend(chunks)
            self.log(t, 'MSG+c', f'{self.name(f[1])} {f[2]} +{[c.short(120) for c in chunks]}')
        elif lab == L.MESSAGE_TEXT_EXTENDED:
            act = self.acts.get(f[1])
            i, m = self.find_msg(act, f[2]) if act else (None, None)
            if m:
                c = m.chunks[f[3]]
                c.text += f[5]
                if f[4] is not None:
                    c.id = f[4]
                m.chunks.extend(Chunk(x) for x in f[7])
                m.extended = getattr(m, 'extended', 0) + 1
        elif lab in (L.META_SET, L.META_DELETED):
            ck, cid, area, name, owner = f[1:6]
            value = f[6] if lab == L.META_SET else '<deleted>'
            carrier = None
            if ck == 'activity':
                carrier = self.acts.get(cid)
                where = self.name(cid)
            elif ck == 'message':
                where = f'msg {cid}'
                for a in self.acts.values():
                    _, mm = self.find_msg(a, cid)
                    if mm:
                        carrier, where = mm, f'{self.name(a.id)}/msg {cid}'
                        break
            else:
                where = f'{ck} {cid}'
            if carrier is not None:
                if lab == L.META_SET:
                    carrier.meta[(area, name, owner)] = value
                else:
                    carrier.meta.pop((area, name, owner), None)
            self.log(t, 'META', f'{where} {keyname((area, name, owner))} = {value!r:.200}')
        elif lab == L.NOTIFICATION:
            _, time, sev, code, source, payload, ctx = f
            self.log(t, 'NOTE', f'{sev} {code} src={source} {payload!r:.600}')
        elif lab == L.GLOBAL_SET:
            self.log(t, 'GLOB', f'{f[1]} = {f[2]!r:.120}')

    def mdesc(self, act, m):
        meta = {keyname(k): v for k, v in m.meta.items()}
        return (f'{self.name(act.id)} msg={m.id} author={m.author_kind}:{self.name(m.author)} meta={meta!r:.400}\n'
                f'        {m.text(400)!r}')


def run(folder, out_log, out_feeds, upto=None):
    lines = []

    def log(t, tag, text):
        lines.append(f'{t[9:11]}:{t[11:13]}:{t[13:15]}.{t[16:]} {tag:6} {text}')

    w = World(log)
    for fr in frames(folder):
        if upto and fr.number > upto:
            break
        head, recs = records(fr)
        if fr.kind == 'I':
            w.load_i(recs, fr.time)
        else:
            for r in recs:
                if isinstance(r, Record):
                    w.apply(r, fr.time)
    with open(out_log, 'w') as f:
        f.write('\n'.join(lines))
    with open(out_feeds, 'w') as f:
        for a in list(w.acts.values()) + list(w.dead.values()):
            f.write(f'\n===== {w.desc(a)}  {"DEAD " + a.dead if a.dead else "ALIVE"}\n')
            f.write(f'   meta: { {keyname(k): v for k, v in a.meta.items()} !r}\n')
            for m in a.feed:
                f.write(f'--- msg {m.id} author={m.author_kind}:{w.name(m.author)} {m.time} '
                        f'meta={ {keyname(k): v for k, v in m.meta.items()} !r}\n')
                for c in m.chunks:
                    if c.meta:
                        f.write(f'    [chunk meta { {keyname(k): v for k, v in c.meta.items()} }]\n')
                    f.write(('    ' + c.short()).replace('\n', '\n    ') + '\n')
    return w


def build(folder, upto=None, log=None):
    """Мир после кадра `upto` (по умолчанию — после последнего)."""
    world = World(log or (lambda *a: None))
    for frame in frames(folder):
        if upto and frame.number > upto:
            break
        _head, recs = records(frame)
        if frame.kind == 'I':
            world.load_i(recs, frame.time)
        else:
            for record in recs:
                if isinstance(record, Record):
                    world.apply(record, frame.time)
    return world


if __name__ == '__main__':
    if len(sys.argv) < 4:
        sys.exit('usage: python3 world.py <recording folder> <timeline.txt> <feeds.txt> [up to frame]')
    run(sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else None)
