"""地毯扩图后台与地毯款落地（2026-12-18，feature-plans/pod-rug）。

地毯候选表上定下来的地毯选中（犹豫期过了 / 选款完成 / 只勾了「选中」）交到这里：没有地毯素材的排队扩图（mooya
`/outpaint`，4:5 → 2:3），扩完另建一张地毯素材 R（`rug.RUG_STATUS`），再按勾的地毯店领号、交 `mooya.preset_rug`
出地毯套图、全自动确认上架；已有 R 的直接定店（apply_stores）。接口契约见 feature-plans/pod-rug/impl-notes.md。
"""

from __future__ import annotations

from typing import Any

from .context import Ctx

LEASE_KEY = "rug_canvases"


def queue(ctx: Ctx, source_id: str, *, keys: list[str], by: str, at: str | None = None, note: str | None = None) -> dict[str, Any]:
    """地毯选中定下来时调（地毯候选表）：记 approved、并入勾的地毯店；没有地毯素材排扩图并 kick，已有的 apply_stores。"""
    raise NotImplementedError


def apply_stores(ctx: Ctx, rug_asset_id: str, keys: list[str], *, by: str, at: str | None = None) -> dict[str, Any]:
    """地毯素材定店：选店、领号、交地毯套图、全自动确认上架、写「选中的款」（同毛毯 candidate_stores._apply 的后几步）。"""
    raise NotImplementedError


def cancel(ctx: Ctx, source_id: str, *, by: str, reason: str) -> dict[str, Any]:
    """地毯改没选中：decision rejected；还没出地毯素材的停扩图，有的把地毯素材改 rejected、停没出完的地毯套图。"""
    raise NotImplementedError


def dismiss(ctx: Ctx, source_id: str, *, by: str) -> dict[str, Any]:
    """归档强清：decision dismissed（不算没选中），扩图停掉。"""
    raise NotImplementedError


def kick(ctx: Ctx) -> bool:
    """有排着的扩图时拉起后台 `podctl rug canvases`（已经在跑不重复拉）。"""
    raise NotImplementedError


def sync(ctx: Ctx, *, once: bool = False) -> dict[str, Any]:
    """后台扩图：持租约，按 rug.outpaint.max_in_flight 并发调 mooya，成功建地毯素材并 apply_stores。"""
    raise NotImplementedError


def status(ctx: Ctx) -> dict[str, Any]:
    raise NotImplementedError
