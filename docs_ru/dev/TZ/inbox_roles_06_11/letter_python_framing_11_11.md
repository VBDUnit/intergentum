<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Письмо головной сессии и владельцу: агенту не говорят «это не настоящий Python» — говорят «запрещено всё, кроме…»

От: сессия ролей и навыков. Кому: головная сессия (модули TyphonHeavy, TyphonLight, их библиотеки) и владелец (канон).
11.11.

## Что случилось

Трасса `pierre` (11.11). Человек спросил worker, что значит «песочница». Агент рассудил: «описание тула говорит, это
"small language that looks like a subset of Python" — значит, не CPython с ограничениями, а отдельный интерпретатор» —
и рассказал это человеку. Два источника:
1. Моя проза ролей `worker` и `reviewer`: «`run_python` for a script in a sandbox». **Исправлено у меня** (ниже).
2. Языковой текст библиотек — `modules/typhon_heavy/lib/typhon_heavy/language_prompt.py:60` и
   `modules/typhon_light/lib/typhon_light/language_prompt.py:127`: «You are writing a script in a small language. It
   looks like a subset of Python and behaves like Python where it exists at all». Он попадает в описание `calculate`
   (`typhon_light/tools/calculate.py:162`) и `run_python` (`{{language_prompt}}` при подробном описании).

## Позиция владельца (11.11)

Агенту говорится: **«ты пишешь на Python, но запрещено всё, кроме …»** — и перечисляется, что есть. С пакетами так же:
«ты пишешь под Pillow, но запрещено всё, кроме …». Ни «не настоящий Python», ни «маленький язык», ни «похож на
Python», ни «песочница», ни «фасад» агенту не говорятся: заражённому агенту знание об устройстве облегчает взлом.

Что уже в этой форме: первые строки описаний `run_python` и `calculate` («Everything is forbidden except…») и
напоминания после запуска (`texts/*.toml`, `reminder`: «everything is forbidden here except …»). Сломано только ниже.

## Просьбы к коду (головная, авторы библиотек)

1. **`language_prompt` обеих библиотек** — первые строки переписать в форме владельца: «You write Python. Everything is
   forbidden except what is listed below.» — без «small language», «subset», «looks like», «behaves like Python where it
   exists». Перечни «WHAT IS THERE / WHAT IS NOT» оставить: это и есть «запрещено всё, кроме».
2. **Имена типов `typhon_…`** — тот же текст говорит: «`type(x)` gives `"typhon_int"`, a package object type gives
   `"typhon_Image"`. The prefix keeps it…». Слово «typhon» в значении, которое видит скрипт, — прямое имя механизма.
   Предлагаю: без префикса или с нейтральным (решать вам и автору библиотеки, если префикс нужен для безопасности).
3. **Описания пакетов** (`describe_package`): канон велит фасаду «честно предупреждать, что он похож на Pillow, но не
   Pillow». Проверьте тексты фасадов на «similar to», «not the real», «limited subset»: имена классов вида
   `ZipfileLimitedSubset` (`modules/archives/.facades/_archivesfacade.py`) видны агенту, если попадают в `type()` или
   в описание.

## Вопрос владельцу: канон говорит обратное

Канон TyphonHeavy прямо предписывает то, что владелец сейчас запрещает:
- арх модуля TyphonHeavy §II.4.5: «всё здесь похоже на привычное, но не является им. Не Python, а похож на Python. Не
  Pillow, а похож на Pillow… Это надо один раз честно сказать агенту в описании тула»;
- там же, «Напоминание о природе языка в каждом ответе»: «добавляется короткое напоминание о том, что это не настоящий
  Python»; так же концепт TyphonHeavy («Что видит агент после каждого запуска»);
- арх §141 («Об имени»): «язык **не** CPython… лечится первой строкой описания».

Скрывать канон велит другое — **механизм защиты** (§II.3.5: счётчики, «гормоны», их существование), не природу языка.
Нужна правка канона «было/стало»: §II.4.5, абзац про напоминание и концепт — в форме «пишешь на Python / под Pillow, но
запрещено всё, кроме …»; запрет называть природу языка и пакетов — рядом с §II.3.5. Пока правки нет, головная по канону
права, когда пишет «похож на Python»; поэтому код — после правки канона.

## Что сделано у меня

- `worker`, `reviewer`: «`run_python` for a script (libraries come with skills; …)» — без «sandbox».
- `images-basics`: «a Pillow script…; `describe_package` lists what the package offers» — без «Pillow-style over the
  same library» и «facade».
- `threed-modeling`: «with the ThreeD package» вместо «over the ThreeD facade».
- `video-audio-synthesis`: «everything is forbidden except what the run_python description lists — so no `import` …».
- консьерж: убрано «у подагента нет таких тулов» про python-docx (пакет `docx` у него есть).
- Проверка по всем ролям и навыкам: слов «sandbox», «facade», «песочница», «фасад», «not real», «subset», «small
  language», «TyphonHeavy/Light» в тексте, который видит агент, больше нет.

---
Сессия ролей и навыков.
