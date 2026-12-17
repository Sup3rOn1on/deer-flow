"""设计出血（2026-12-04，feature-plans/pod-size-packs）：规格图 / 定制成图改好比例后四边各加 bleed_cm 厘米。

- 厘米按工厂尺寸表 1 英寸 = 2.5 cm 折像素：768x1024 的 3:4 图印 30x40 英寸加 4 cm 是四边各 41 px，印 60x80 是 20 px。
- 镜像外扩（2026-12-10 起）：原图整张原样居中；每条边外是以边线为轴翻过去的那一圈，四角两向都翻。
- 配置写错报错，0 = 不加。
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from conftest import reopen, set_config
from podflow import bleed, doctor
from podflow.stages.common import StageError


def _noise(width: int = 768, height: int = 1024, seed: int = 3) -> Image.Image:
    rng = np.random.default_rng(seed)
    return Image.fromarray(rng.integers(0, 256, (height, width, 3), dtype=np.uint8))


def test_pixels_follow_the_factory_size_table() -> None:
    assert bleed.pixels(768, 1024, (30, 40), 4) == (41, 41)
    assert bleed.pixels(768, 1024, (60, 80), 4) == (20, 20)
    assert bleed.pixels(819, 1024, (40, 50), 4) == (33, 33)
    assert bleed.pixels(819, 983, (50, 60), 4) == (26, 26)
    # 横图把尺寸横过来
    assert bleed.pixels(1024, 768, (30, 40), 4) == (41, 41)
    assert bleed.pixels(2048, 768, (30, 40), 4) == (82, 41)
    assert bleed.finished_cm((30, 40), 4) == (83, 108)
    assert bleed.finished_cm((60, 80), 4) == (158, 208)
    # 3 cm：1728x2304 的 3:4 印 30x40 是四边各 69 px，印 60x80 是 35 px
    assert bleed.pixels(1728, 2304, (30, 40), 3) == (69, 69)
    assert bleed.pixels(1728, 2304, (60, 80), 3) == (35, 35)
    assert bleed.finished_cm((30, 40), 3) == (81, 106)


def test_extend_mirrors_each_edge_and_keeps_the_source() -> None:
    src = _noise()
    out, info = bleed.extend(src, 41, 30)
    assert out.size == (768 + 82, 1024 + 60) and info == {"bleed_px": [41, 30]}
    a, b = np.asarray(out), np.asarray(src)
    # 原图整张原样居中
    assert np.array_equal(a[30:-30, 41:-41], b)
    # 每条边外是离边最近那一圈以边线为轴翻过去
    assert np.array_equal(a[:30, 41:-41], b[:30][::-1])
    assert np.array_equal(a[-30:, 41:-41], b[-30:][::-1])
    assert np.array_equal(a[30:-30, :41], b[:, :41][:, ::-1])
    assert np.array_equal(a[30:-30, -41:], b[:, -41:][:, ::-1])
    # 四角两向都翻
    assert np.array_equal(a[:30, :41], b[:30, :41][::-1, ::-1])
    assert np.array_equal(a[:30, -41:], b[:30, -41:][::-1, ::-1])
    assert np.array_equal(a[-30:, :41], b[-30:, :41][::-1, ::-1])
    assert np.array_equal(a[-30:, -41:], b[-30:, -41:][::-1, ::-1])


def test_extend_matches_numpy_symmetric_pad_on_a_landscape() -> None:
    src = _noise(width=900, height=500, seed=7)
    out, _info = bleed.extend(src, 55, 17)
    want = np.pad(np.asarray(src), ((17, 17), (55, 55), (0, 0)), mode="symmetric")
    assert np.array_equal(np.asarray(out), want)


def test_extend_converts_to_rgb_and_rejects_bleed_wider_than_the_image() -> None:
    out, _info = bleed.extend(_noise(64, 48).convert("RGBA"), 5, 5)
    assert out.mode == "RGB" and out.size == (74, 58)
    with pytest.raises(ValueError, match="超出原图"):
        bleed.extend(_noise(64, 48), 65, 5)
    with pytest.raises(ValueError, match="超出原图"):
        bleed.extend(_noise(64, 48), 5, 0)


def test_apply_zero_cm_returns_the_same_image() -> None:
    src = _noise()
    out, info = bleed.apply(src, (30, 40), 0)
    assert out is src and info == {}
    out, info = bleed.apply(src, (30, 40), 4)
    assert out.size == (850, 1106) and info == {"bleed_px": [41, 41], "bleed_cm": 4}
    assert bleed.text(4) == "四边各加 4 cm 出血（镜像外扩）"


def test_config_and_doctor(home) -> None:
    assert bleed.cm(reopen(home)) == 0
    assert "不加出血" in doctor._size_bleed_check(reopen(home))["detail"]
    set_config(home, "temu.listed.sizes", {"enabled": True, "bleed_cm": 4})
    assert bleed.cm(reopen(home)) == 4
    line = doctor._size_bleed_check(reopen(home))
    assert line["ok"] and "四边各加 4 cm（镜像外扩）" in line["detail"]
    names = {c["check"] for c in doctor.run(reopen(home))["checks"]}
    assert "设计出血（temu.listed.sizes.bleed_cm）" in names
    for bad in ("四厘米", -1, 12):
        set_config(home, "temu.listed.sizes", {"enabled": True, "bleed_cm": bad})
        with pytest.raises(StageError, match="bleed_cm"):
            bleed.cm(reopen(home))
        assert not doctor._size_bleed_check(reopen(home))["ok"]
