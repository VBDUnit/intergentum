# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""База лечений (П2 канона; ТЗ §2). Лечение — один примитив такта: что сделать с агентом. Не решает, когда
применяться (это политика), и не знает детекторов: прицел берёт из вердикта.

`needs` — без чего лечение не работает (модуль инференса); нет нужного — исполнитель такта берёт `fallback` (`None` —
шаг пропускается) и пишет об этом INFO `loop_guard.treatment_fallback`. `badge` — как лечение выглядит в окне
(стадия `treating`, ТЗ §9); пустое — шаг служебный, на картинку не влияет."""
import dataclasses

INFERENCE = 'inference'


@dataclasses.dataclass
class Cure:
    """Ход одного такта: кто, по какому вердикту, какой такт; `used` — номера текстов, взятых в этом такте."""
    ctx: object
    agent_id: object
    verdict: object
    number: int
    tact: int
    policy: object = None
    used_before: tuple = ()
    used: list = dataclasses.field(default_factory=list)
    stopped: bool = False
    armed: bool = False          # сверло ударило на потолке силы политики
    cat_choices: tuple = ()      # подходящие модели картинки, отобранные перед шагом fill_image


class Treatment:
    name = ''
    needs = ()
    fallback = None
    badge = ''

    def available(self, ctx):
        """Есть ли всё нужное (модуль загружен) — первая проверка обязательной процедуры; функции проверяются на месте
        вызова."""
        return all(ctx.kernel_module_exists_atomic(module) for module in self.needs)

    def missing(self, cure):
        """Чего не хватает лечению здесь и сейчас — строка для журнала; `''` — применимо. По умолчанию — модулей из
        `needs`; лечение с условиями на агента (умеет ли модель продолжать) дополняет проверку."""
        absent = [module for module in self.needs if not cure.ctx.kernel_module_exists_atomic(module)]
        return ', '.join(absent)

    async def apply(self, cure, step):
        raise NotImplementedError

