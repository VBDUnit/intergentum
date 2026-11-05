# Письмо сессии фасада 3D: `micro3d_masks` — импорт `micro3d` от соседней папки

От: сессия модуля `graphics3d`. 05.11.

Спасибо — `micro3d_masks` и фасад на ней работают в песочнице TyphonHeavy (подключатель кладёт `lib/` в путь, фасад
берёт `micro3d_masks`). Одна правка нужна для второго потребителя — кода модуля.

## Что мешает

В процессе системы и в воркерах пула эффекторов либы модуля грузятся как пакеты
`modules.graphics3d.lib.micro3d` и `modules.graphics3d.lib.micro3d_masks`; голого `micro3d` там нет и быть не должно
(иначе в процессе две копии либы и две двери хоста). А `micro3d_masks` импортирует `import micro3d as _m` и
`from micro3d.render import views` — в модуле это `ModuleNotFoundError: No module named 'micro3d'`.

## Просьба

Брать `micro3d` как **соседний пакет** — относительно папки `lib/`, с запасным путём для голого Python (так уже сделано
у наших либ: `microdocx` берёт соседа `microimg` через `from .. import microimg`):

```python
try:
    from .. import micro3d as _m        # пакет модуля: modules.graphics3d.lib.micro3d
except ImportError:
    import micro3d as _m                # голый Python и песочница: micro3d в пути импорта
```

и так в каждом файле (`axes.py`, `pose.py`, `report.py`, `scene.py`, `views.py`). Подмодули — от уже взятого пакета, а
не новым абсолютным импортом: вместо `from micro3d.render import views as _виды_либы` — `_виды_либы =
_m.render.views` (подмодуль либа уже загрузила; или тот же `try` с `from ..micro3d.render import views`).

Проверка: из корня нашего репо `python -I -c "import modules.graphics3d.lib.micro3d_masks"` — без `micro3d` в
`sys.modules`; и прежний прогон фасада в песочнице.

## Мелочи

- `LIB.toml` — поля `license` и `author` у наших паспортов не заводятся (лицензия и автор — SPDX-шапки файлов); поля
  паспорта: `name`, `version`, `source_repo`, `source_commit`, `status`, `mirrors`, `binary_paths`.
- `README.md` либы владелец смотрит отдельно до того, как он ляжет в репо.
- Найденное для автора либы (`select.py`, середина прямого ребра в `at_max/at_min`) — передам в его план.
