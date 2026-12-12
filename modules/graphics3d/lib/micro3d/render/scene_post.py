# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Native, portable effects that can be stored with a scene."""
from ..core.errors import MalformedError
from ..core.persist import persist_args_of
from .post_denoise import Denoise
from .post_grade import ChromaticAberration, Contrast, Grain, Levels, Saturation, Sharpen, WhiteBalance
from .post_light import Bloom, Glare


SCENE_POST_EFFECTS = {
    "bloom": Bloom,
    "chromatic_aberration": ChromaticAberration,
    "contrast": Contrast,
    "denoise": Denoise,
    "glare": Glare,
    "grain": Grain,
    "levels": Levels,
    "saturation": Saturation,
    "sharpen": Sharpen,
    "white_balance": WhiteBalance,
}
SCENE_POST_NAMES = {cls: name for name, cls in SCENE_POST_EFFECTS.items()}
MAX_SCENE_POST_EFFECTS = 64


def scene_post_spec(effect):
    """Portable name and constructor parameters, without adding a scene object type."""
    arguments, _ = persist_args_of(effect)
    return dict(effect=SCENE_POST_NAMES[type(effect)], **arguments)


def scene_post_from_specs(specs):
    if not isinstance(specs, (list, tuple)) or len(specs) > MAX_SCENE_POST_EFFECTS:
        raise MalformedError(f"scene postprocess: expected up to {MAX_SCENE_POST_EFFECTS} effects")
    effects = []
    for spec in specs:
        if not isinstance(spec, dict) or not isinstance(spec.get("effect"), str):
            raise MalformedError("scene postprocess: expected an effect name and its parameters")
        name = spec["effect"]
        effect = SCENE_POST_EFFECTS.get(name)
        if effect is None:
            raise MalformedError(f"scene postprocess: unknown effect {name!r}")
        try:
            effects.append(effect(**{k: v for k, v in spec.items() if k != "effect"}))
        except TypeError as error:
            raise MalformedError(f"scene postprocess: invalid parameters for {name!r}") from error
    return effects
