import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Vec = tuple[float, float, float]


class Anchor(Strict):
    point: Vec
    direction: Vec
    length: float | None = Field(default=None, gt=0)
    radius: float | None = Field(default=None, gt=0)


class FanMap(Strict):
    color: str = Field(min_length=1)
    pivot: tuple[float, float] = Field((0.5, 0.05), description="Attachment UV, bottom left origin")
    gain: Vec = Field((1, 1, 1), description="RGB multipliers on atlas color only")

    @model_validator(mode="after")
    def valid(self):
        u, v = self.pivot
        if not 0 < u < 1 or not 0 <= v < 1:
            raise ValueError("Fan pivot must be inside the texture")
        if not all(0 < g <= 3 for g in self.gain):
            raise ValueError("Use positive RGB gains up to 3")
        return self


class PalmLayer(Strict):
    name: str = Field(min_length=1, max_length=48)
    leaves: list[str] = Field(min_length=1, max_length=32, description="Palette keys, repeat for weight")
    count: int = Field(ge=1, le=64)
    heights: tuple[float, float] = Field(description="Ordered trunk height fractions")
    stem: float = Field(gt=0, description="Petiole length in imported units")
    length: float = Field(gt=0, description="Full card length in imported units")
    width: float = Field(gt=0, description="Full card width in imported units")
    pitch: float = Field(ge=-90, le=90, description="Petiole elevation in degrees")
    tilt: float = Field(ge=-110, le=90, description="Fan base elevation in degrees")
    bend: float = Field(0, ge=-90, le=160, description="Downward arc in degrees")
    fold: float = Field(0, ge=-0.8, le=0.8, description="Signed cupping across the fan")
    twist: float = Field(0, ge=0, le=85, description="Max absolute roll change in degrees")
    phase: float = Field(0, ge=-360, le=360)
    droop: float = Field(0, ge=0, le=0.6, description="Extra outer tip drop relative to length")
    thickness: float = Field(0.028, ge=0.005, le=0.08, description="Stem radius relative to length")
    variation: float = Field(0.14, ge=0, le=0.4)


class Palm(Strict):
    palette: dict[str, FanMap] = Field(min_length=1, max_length=16)
    layers: list[PalmLayer] = Field(min_length=1, max_length=16)
    stem_uv: tuple[float, float, float, float] = (0, 0, 1, 1)
    tile: Literal[512, 1024, 2048] = 1024

    @model_validator(mode="after")
    def valid(self):
        names = set()
        for layer in self.layers:
            lo, hi = layer.heights
            if not 0 <= lo <= hi <= 1 or layer.name in names:
                raise ValueError("Expected unique layers with 0 <= min height <= max <= 1")
            names.add(layer.name)
            if set(layer.leaves) - self.palette.keys():
                raise ValueError(f"Unknown leaf in layer {layer.name}")
        if sum(x.count for x in self.layers) > 256:
            raise ValueError("Use at most 256 palm fronds")
        u, v, x, y = self.stem_uv
        if not (0 <= u < x <= 1 and 0 <= v < y <= 1):
            raise ValueError("Invalid stem UV rectangle")
        return self


class Recipe(Strict):
    trunk: str
    material: str | None = None
    up: Literal["Z", "Y"] = "Z"
    bark: str | None = None
    branch_bark: str | None = None
    foliage: str | None = None
    palm: Palm | None = None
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

    @model_validator(mode="after")
    def mode(self):
        if self.palm and (self.foliage is not None or self.anchors):
            raise ValueError("Palm layers replace foliage and manual anchors")
        return self


def load(path):
    path = Path(path).resolve(strict=True)
    if path.suffix.lower() != ".json" or path.stat().st_size > 131072:
        raise ValueError("Expected small JSON recipe")
    cfg = Recipe.model_validate(json.loads(path.read_text(encoding="utf-8-sig")))
    for attr in ("trunk", "bark", "branch_bark", "foliage"):
        value = getattr(cfg, attr)
        if value:
            setattr(cfg, attr, str((path.parent / value).resolve(strict=True)))
    if cfg.palm:
        for fan in cfg.palm.palette.values():
            fan.color = str((path.parent / fan.color).resolve(strict=True))
    if (
        cfg.start >= cfg.end
        or any(not 0 <= a < 360 for a in cfg.views)
        or len(set(cfg.views)) != len(cfg.views)
    ):
        raise ValueError("Invalid height interval or views")
    return cfg
