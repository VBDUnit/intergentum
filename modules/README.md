<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Модули

Здесь живут модули системы — по папке на модуль (`modules/<имя>/`). Пока пусто: модули появляются с фазы 2
генерального плана (`docs_ru/dev/master_plan.md` §4). Раскладка папки модуля — навык `modules` §3:

```
modules/<имя>/
  settings.toml   # [module] + настройки модуля с дефолтами
  main.py         # ТОЛЬКО восемь функций протокола + регистрации; тел здесь нет
  state.py        # приватные переменные состояния
  tools/ acts/ assertions/ effectors/ handlers/ public/   # тела сущностей, по файлу на сущность/группу
  lib/            # наши либы модуля (без сторонних зависимостей)
  .roles/ .skills/ .compress/ ...                          # субкаталоги ДЛЯ ДРУГИХ модулей
  tests/          # тесты модуля
```

Образец формата (ничего не делающий) — `tests/_dummies/dummy_module/`.
