# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""D5 — кружение в размышлениях (П1 канона; приложение 2, §8.4–§8.6). Поле `thinking` текущего ответа: маркеры
переключения мысли («wait», «подожди», «alternatively»…) и финализации («the answer is», «итак, ответ»…) из банка
`banks/markers.toml`. Считаются по порции, инкрементально: новая часть поля просматривается один раз (с запасом в
длину самого длинного маркера, чтобы маркер на стыке порций не потерялся и не посчитался дважды).

Три признака (пороги — политика; умолчания — §8.6.1 приложения, гипотезы под калибровку):
- переключений много и они часты — средний интервал (токенов поля на переключение) короче нормы (в норме ~356–517
  токенов [замер TIP]);
- «пришёл к ответу и передумал» — финализация, за которой снова переключение (откат);
- тяжёлого уровня нет: «нет конца размышления при 90 % бюджета» требует бюджета размышления, которого у агента нет.

Неточный детектор: включается после порога анализа и по решению владельца (12.11, В1 «в») только пишет в журнал —
модель, кружащая мыслью, обычно выходит к ответу сама. Лечить велит политика (`treat: true`), и тогда петля идёт
веткой `think` лестницы. Вердикт — только когда уровень поднялся (журнал не засыпается на каждой порции)."""
from modules.loop_guard import state
from modules.loop_guard.detectors.base import (BRANCH_THINK, CHARS_PER_TOKEN, FIELD_THINKING, StreamDetector,
                                               StreamTarget, flag, only, positive)
from modules.loop_guard.lib import guardkit
from modules.loop_guard.markers import FINALIZE, SWITCH
from modules.loop_guard.memory import fingerprint

KEYS = ('switch_suspect', 'switch_confirm', 'interval_suspect', 'interval_confirm', 'rollback_suspect',
        'rollback_confirm', 'treat')


class ThinkDetector(StreamDetector):
    name = 'think'
    exact = False
    fields = (FIELD_THINKING,)

    def check(self, params):
        only(params, KEYS)
        checked = {'switch_suspect': positive(params, 'switch_suspect', 4),
                   'switch_confirm': positive(params, 'switch_confirm', 6),
                   'interval_suspect': positive(params, 'interval_suspect', 200),
                   'interval_confirm': positive(params, 'interval_confirm', 150),
                   'rollback_suspect': positive(params, 'rollback_suspect', 2),
                   'rollback_confirm': positive(params, 'rollback_confirm', 3),
                   'treat': flag(params, 'treat', False)}
        if checked['switch_confirm'] < checked['switch_suspect'] \
                or checked['rollback_confirm'] < checked['rollback_suspect'] \
                or checked['interval_confirm'] > checked['interval_suspect']:
            raise ValueError('подтверждение не слабее подозрения: switch и rollback — не меньше, interval — не больше')
        return checked

    def portion(self, ctx, text, start, params, message_id, field, window, notes):
        markers = state.MARKERS
        scanned = notes.get('scanned', 0)
        cutoff = len(text) - markers.longest            # дальше маркер может быть ещё не дописан
        if cutoff > scanned:
            begin = max(0, scanned - 1)                  # символ до — для границы слова
            for _start, _end, kind in markers.events(text[begin:], scanned - begin, cutoff - begin):
                if kind == FINALIZE:
                    notes['pending'] = True
                elif kind == SWITCH:
                    notes['switches'] = notes.get('switches', 0) + 1
                    if notes.get('pending'):
                        notes['rollbacks'] = notes.get('rollbacks', 0) + 1
                        notes['pending'] = False
            notes['scanned'] = cutoff
        switches = notes.get('switches', 0)
        rollbacks = notes.get('rollbacks', 0)
        interval = len(text) / CHARS_PER_TOKEN / switches if switches else None
        level = guardkit.NONE
        if (switches >= params['switch_confirm'] and interval < params['interval_confirm']) \
                or rollbacks >= params['rollback_confirm']:
            level = guardkit.CONFIRMED
        elif (switches >= params['switch_suspect'] and interval < params['interval_suspect']) \
                or rollbacks >= params['rollback_suspect']:
            level = guardkit.SUSPECT
        if level <= notes.get('level', guardkit.NONE):
            return None
        notes['level'] = level
        return guardkit.Verdict(self.name, level, self.scope, key=fingerprint(f'{self.name}:{message_id}'),
                                repeats=rollbacks, target=StreamTarget(message_id, field, 0), source=self.name,
                                advisory=not params['treat'], branch=BRANCH_THINK,
                                note=f'переключений {switches}, откатов после финализации {rollbacks}, интервал ~'
                                     f'{interval:.0f} токенов' if interval else f'откатов {rollbacks}')
