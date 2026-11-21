# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восходящий поиск по лентам. Один порядок для живого реестра и подготовленной позиции."""


def trajectory(start, options, lookup):
    """Своя лента и живые предки в пределах комнаты. Неизвестность решает источник поиска."""
    if not options.skip_start:
        yield start
    if options.stop_at_start:
        return
    cards = reversed(start.lineage[-1:]) if options.stop_at_emitter else reversed(start.lineage)
    for card in cards:
        if card.room_id != start.room_id:
            return
        ancestor = lookup(card)
        if ancestor is not None:
            yield ancestor


def search_ascending(activities, predicate, options, *, messages, snapshot, first_only=False):
    seen = 0
    out = []
    for activity in activities:
        feed = messages(activity)
        for message in reversed(feed) if options.backwards else feed:
            if options.limit is not None and seen >= options.limit:
                return out
            seen += 1
            if predicate.matches(message):
                item = (activity.id, snapshot(message) if options.snapshot else message)
                if first_only:
                    return [item]
                out.append(item)
    return out
