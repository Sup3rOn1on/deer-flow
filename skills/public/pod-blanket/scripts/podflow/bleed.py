"""设计出血（2026-12-04，feature-plans/pod-size-packs）。

规格图、定制成图改好比例以后、交付以前，四边各向外加 `temu.listed.sizes.bleed_cm` 厘米（0 = 不加），给工厂的
裁切公差和毛毯厚度留余量。做法是「镜像外扩」（2026-12-10 起；之前是「边框沿法线拉开」）：
- 每条边往外贴一条出血宽度的镜像：以边线为轴，把离边最近的那一圈像素翻过去；四角是两向都翻的角块。原图整张原样居中，一个像素不动。
- 厘米换像素按工厂尺寸表：1 英寸 = 2.5 cm（30x40 英寸成品 75x100 cm，加出血 83x108 cm）。原图是横的就把尺寸横过来。不放大。
"""

from __future__ import annotations

from typing import Any

from PIL import Image

from .context import Ctx
from .stages.common import StageError

CM_PER_INCH = 2.5
MAX_CM = 10.0


def cm(ctx: Ctx) -> float:
    """四边各加多少厘米（`temu.listed.sizes.bleed_cm`，缺省 0 = 不加）；写错的报错。"""
    raw = ctx.setting("temu.listed.sizes.bleed_cm", 0) or 0
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise StageError(f"temu.listed.sizes.bleed_cm 要写厘米数：{raw!r}") from exc
    if not 0 <= value <= MAX_CM:
        raise StageError(
            f"temu.listed.sizes.bleed_cm 要在 0–{MAX_CM:g} 之间：{value:g}"
        )
    return value


def pixels(
    width: int, height: int, inches: tuple[int, int], bleed_cm: float
) -> tuple[int, int]:
    """这张图按这个成品尺寸印时，出血折成（横向, 竖向）各多少像素。inches 是竖版（宽, 高）。"""
    short, long = sorted(inches)
    fin_w, fin_h = (long, short) if width > height else (short, long)
    return (
        max(1, round(width * bleed_cm / (fin_w * CM_PER_INCH))),
        max(1, round(height * bleed_cm / (fin_h * CM_PER_INCH))),
    )


def finished_cm(inches: tuple[int, int], bleed_cm: float) -> tuple[float, float]:
    """成品加出血以后的尺寸（厘米，竖版）：30x40 英寸 + 4 cm → (83, 108)。"""
    return (
        inches[0] * CM_PER_INCH + 2 * bleed_cm,
        inches[1] * CM_PER_INCH + 2 * bleed_cm,
    )


def extend(
    img: Image.Image, bleed_x: int, bleed_y: int
) -> tuple[Image.Image, dict[str, Any]]:
    """四边镜像外扩：返回（加了出血的图, {bleed_px}）。出血宽度不能超过原图那一向的边长。"""
    rgb = img.convert("RGB") if img.mode != "RGB" else img
    w, h = rgb.size
    if not (0 < bleed_x <= w and 0 < bleed_y <= h):
        raise ValueError(f"出血 {bleed_x}x{bleed_y} px 超出原图 {w}x{h}")
    flip_v, flip_h = Image.Transpose.FLIP_TOP_BOTTOM, Image.Transpose.FLIP_LEFT_RIGHT
    out_w, out_h = w + 2 * bleed_x, h + 2 * bleed_y
    out = Image.new("RGB", (out_w, out_h))
    out.paste(rgb, (bleed_x, bleed_y))
    out.paste(rgb.crop((0, 0, w, bleed_y)).transpose(flip_v), (bleed_x, 0))
    out.paste(
        rgb.crop((0, h - bleed_y, w, h)).transpose(flip_v), (bleed_x, bleed_y + h)
    )
    # 左右两条按整列高度从已贴好上下出血的图里取，四角因此是两向都翻的角块
    out.paste(out.crop((bleed_x, 0, 2 * bleed_x, out_h)).transpose(flip_h), (0, 0))
    out.paste(out.crop((w, 0, w + bleed_x, out_h)).transpose(flip_h), (bleed_x + w, 0))
    return out, {"bleed_px": [bleed_x, bleed_y]}


def apply(
    img: Image.Image, inches: tuple[int, int], bleed_cm: float
) -> tuple[Image.Image, dict[str, Any]]:
    """按成品尺寸加出血；bleed_cm 为 0 时原样返回（info 为空）。"""
    if not bleed_cm:
        return img, {}
    bleed_x, bleed_y = pixels(img.width, img.height, inches, bleed_cm)
    out, info = extend(img, bleed_x, bleed_y)
    return out, {**info, "bleed_cm": bleed_cm}


def text(bleed_cm: float) -> str:
    return f"四边各加 {bleed_cm:g} cm 出血（镜像外扩）"
