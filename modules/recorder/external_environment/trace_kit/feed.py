# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Компактная лента активности: `python3 feed.py <папка записи> <часть id> [длина текста] [до кадра]`."""
import sys

import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from world import build, keyname  # noqa: E402

#: Ключи меты, которые в компактном виде только шумят (сборка роли).
SKIP = ('roles.roles.params', 'roles.role_filepath', 'roles.roles.additional', 'roles.roles.lod')


def meta_short(meta):
    out = {}
    for key, value in meta.items():
        name = keyname(key)
        if any(name.startswith(prefix) for prefix in SKIP):
            continue
        out[name] = value if not isinstance(value, str) or len(value) < 80 else value[:80] + '…'
    return out


def main(argv):
    if len(argv) < 3:
        sys.exit('usage: python3 feed.py <recording folder> <part of activity id> [text length] [up to frame]')
    folder, part = argv[1], argv[2]
    length = int(argv[3]) if len(argv) > 3 else 300
    upto = int(argv[4]) if len(argv) > 4 else None
    world = build(folder, upto)
    for activity in list(world.acts.values()) + list(world.dead.values()):
        if part not in activity.id:
            continue
        print(f'===== {world.desc(activity)} dead={activity.dead}\n  meta: {meta_short(activity.meta)}')
        for index, message in enumerate(activity.feed):
            print(f'[{index}] {message.time:%H:%M:%S} {world.name(message.author)} {message.id} '
                  f'{meta_short(message.meta)}')
            for chunk in message.chunks:
                chunk_meta = (f' {{{", ".join(keyname(k) + "=" + repr(v)[:60] for k, v in chunk.meta.items())}}}'
                              if chunk.meta else '')
                print('      ' + chunk.short(length).replace('\n', '\n      ') + chunk_meta)


if __name__ == '__main__':
    main(sys.argv)
