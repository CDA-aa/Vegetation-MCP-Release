import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Vec = tuple[float, float, float]


class Anchor(Strict):
    point: Vec
    direction: Vec
    length: float | None = Field(default=None, gt=0)
    radius: float | None = Field(default=None, gt=0)


class Recipe(Strict):
    trunk: str
    material: str | None = None
    up: Literal["Z", "Y"] = "Z"
    bark: str | None = None
    branch_bark: str | None = None
    foliage: str | None = None
    anchors: list[Anchor] = Field(default_factory=list, max_length=48)
    count: int = Field(14, ge=1, le=48)
    start: float = Field(0.34, ge=0, lt=1)
    end: float = Field(0.98, gt=0, le=1)
    seed: int = Field(21, ge=0, le=999999)
    levels: int = Field(3, ge=2, le=4)
    density: int = Field(6, ge=1, le=12)
    leaf_scale: float = Field(1, ge=0.2, le=3)
    spread: float = Field(1, ge=0.35, le=1.7)
    budget: int = Field(90000, ge=100, le=500000)
    detail: Literal["full", "medium"] = "full"
    views: list[int] = Field(default_factory=lambda: [0, 45, 90, 180], min_length=1, max_length=8)


def load(path):
    path = Path(path).resolve(strict=True)
    if path.suffix.lower() != ".json" or path.stat().st_size > 131072:
        raise ValueError("Expected small JSON recipe")
    cfg = Recipe.model_validate(json.loads(path.read_text(encoding="utf-8-sig")))
    for attr in ("trunk", "bark", "branch_bark", "foliage"):
        value = getattr(cfg, attr)
        if value:
            setattr(cfg, attr, str((path.parent / value).resolve(strict=True)))
    if (
        cfg.start >= cfg.end
        or any(not 0 <= a < 360 for a in cfg.views)
        or len(set(cfg.views)) != len(cfg.views)
    ):
        raise ValueError("Invalid height interval or views")
    return cfg
