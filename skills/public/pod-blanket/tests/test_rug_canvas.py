"""POD 地毯 C 路（2026-12-18，feature-plans/pod-rug）：地毯选中排扩图（假 mooya /outpaint 在 conftest
FakeProvider._mooya_outpaint）、扩完建地毯素材 R、领地毯货号 / 地毯套图 / 全自动确认上架；出错分类、撤掉、
地毯套图自愈、地毯标题交 mooya 复核、裂变侧不把 R 当裂变图、巡检与命令、doctor。"""

from __future__ import annotations

import datetime as dt
import json
import sys
import types

import pytest

import podflow
from conftest import reopen, set_config
from podflow import (
    bg,
    cli,
    doctor,
    maintenance,
    mooya,
    report,
    review,
    rug,
    rug_canvas,
    scenes,
    store,
    stores,
    temu,
    temu_assets,
    temu_title,
    title_sync,
)
from podflow.stages import feedback as feedbackmod
from podflow.stages import job as jobmod
from podflow.stages import plan as planmod
from podflow.stages.common import StageError, get_job
from podflow.util import iso, now_iso, utcnow
from podflow.worker import Worker
from test_pipeline import bootstrap
from test_temu import STORES, _temu_home, spawned  # noqa: F401 — spawned 是夹具
from test_ui import run

pytestmark = pytest.mark.usefixtures("spawned")

RUG1 = {
    "key": "s1rug",
    "category": "rug",
    "label": "1店",
    "name": "地毯",
    "prefix": "DTA",
    "shop_id": "v2_rug1",
    "template_detail_id": "8101",
}
RUG2 = {**RUG1, "key": "s2rug", "label": "2店", "prefix": "DTB", "shop_id": "v2_rug2", "template_detail_id": "8102"}
BY = "feishu:ou_tester"
RUG_TITLE = "Washable Area Rug Non Slip Floral Print Rug for Living Room Bedroom Kitchen Decor"


def _spec(item: dict, *, rules: str) -> dict:
    """mooya /temu/stores 里的一家店（ai_temu_deerflow）。"""
    column = f"{item['label']} {item['name']}"
    return {
        "key": item["key"],
        "label": item["label"],
        "name": item["name"],
        "column": column,
        "prefix": item["prefix"],
        "enabled": True,
        "ui": False,
        "titleRules": rules,
    }


def _config(home, fake, *, auto: bool = True) -> None:
    """毛毯两家店 + 地毯两家店、上架交 mooya、开着地毯；mooya 那边店铺行和预设都在。"""
    _temu_home(home, fake)
    set_config(home, "temu.stores", [*STORES, RUG1, RUG2])
    set_config(home, "temu.engine", "mooya")
    set_config(home, "temu.auto", {"enabled": auto})
    set_config(home, "rug.enabled", True)
    fake.temu_stores["ai_temu_deerflow"] = [
        *(_spec(s, rules="blanket") for s in STORES),
        _spec(RUG1, rules="rug"),
        _spec(RUG2, rules="rug"),
    ]
    fake.mooya_presets.append("pod_rug")


def _ready(home, fake, seed_image, *, auto: bool = True):
    """出一批图（都进了选款、毛毯还没选）。返回 (ctx, 一张原图)。"""
    _config(home, fake, auto=auto)
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    Worker(ctx, max_minutes=5).run()
    store.sync(ctx)
    return ctx, review.list_reviews(ctx, types=["asset_selection"])[0]["subject_id"]


def _built(ctx, source: str, keys=("s1rug",)) -> str:
    rug_canvas.queue(ctx, source, keys=list(keys), by=BY)
    out = rug_canvas.sync(ctx)
    assert len(out["built"]) == 1, out
    return out["built"][0]


def _ago(minutes: float) -> str:
    return iso(utcnow() - dt.timedelta(minutes=minutes))


def _idle(ctx) -> None:
    """假 Popen 的 pid 是测试进程自己、一直算活着：把拉起的后台都记成跑完了。"""
    with ctx.db.tx() as conn:
        conn.execute("UPDATE bg_tasks SET status = 'done' WHERE status IN ('starting', 'running')")


def _due_now(ctx, source: str) -> None:
    """跳过「隔一阵再领」：下次时间清掉。"""
    with ctx.db.tx() as conn:
        conn.execute("UPDATE rug_items SET canvas_next_at = NULL WHERE asset_id = ?", (source,))


# ---------------------------------------------------------------- 排队与建地毯素材


def test_queue_records_rug_pick_only_with_rug_stores(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, source = _ready(home, fake, seed_image)
    first = _ago(4)
    out = rug_canvas.queue(ctx, source, keys=["s1rug", "s3"], by=BY, at=first, note="地毯表勾了店铺")
    assert out == {"source_id": source, "rug_asset_id": None, "queued": True, "applied": None}
    item = rug.item(ctx, source)
    assert item["decision"] == "approved" and item["decided_by"] == BY and item["note"] == "地毯表勾了店铺"
    # 毛毯店 s3 不收
    assert rug.picked_keys(item) == ["s1rug"]
    assert item["picked_by"] == BY and item["picked_at"] == first
    assert item["canvas_state"] == "queued" and item["canvas_attempts"] == 0
    assert ["rug", "canvases"] in [argv[2:4] for argv in spawned]
    # 再勾一家：并进去；picked_* 只记第一次，排着的不重复排
    again = rug_canvas.queue(ctx, source, keys=["s2rug"], by="feishu:ou_other", at=_ago(1))
    assert again["queued"] is False and again["rug_asset_id"] is None
    item = rug.item(ctx, source)
    assert rug.picked_keys(item) == ["s1rug", "s2rug"]
    assert (item["picked_by"], item["picked_at"], item["decided_by"]) == (BY, first, BY)
    # 毛毯的选款结论不动
    assert ctx.db.scalar("SELECT human_decision FROM assets WHERE asset_id = ?", (source,)) == "pending"
    assert review.find_review(ctx, "asset_selection", source)
    # 地毯素材自己不能拿来当原图
    rug_id = rug_canvas.sync(ctx)["built"][0]
    with pytest.raises(StageError):
        rug_canvas.queue(ctx, rug_id, keys=["s1rug"], by=BY)


def test_sync_builds_rug_asset_then_codes_scenes_and_auto_confirm(home, fake, seed_image) -> None:
    ctx, source = _ready(home, fake, seed_image)
    # 勾了折叠店、记着 2D 标签也不影响地毯套图的预设
    set_config(home, "mooya.fold_stores", ["s1rug"])
    ctx = reopen(home)
    picked = _ago(3)
    rug_canvas.queue(ctx, source, keys=["s1rug"], by=BY, at=picked)
    out = rug_canvas.sync(ctx)
    assert len(out["built"]) == 1 and not out["failed"] and not out["errors"] and out["left"] == 0
    rug_id = out["built"][0]
    src = dict(ctx.db.q1("SELECT * FROM assets WHERE asset_id = ?", (source,)))
    made = dict(ctx.db.q1("SELECT * FROM assets WHERE asset_id = ?", (rug_id,)))
    assert made["status"] == rug.RUG_STATUS and made["slot_id"] == f"rug@{source}" and made["parent_asset_id"] is None
    assert (made["job_id"], made["variant_id"]) == (src["job_id"], src["variant_id"])
    assert made["human_decision"] == "approved" and (made["width"], made["height"]) == (200, 300)
    assert made["path"] == f"assets/rug/{source}/{rug_id}.png"
    assert made["thumb_path"] == f"assets/rug/{source}/{rug_id}.thumb.jpg"
    assert (home / made["path"]).is_file() and (home / made["thumb_path"]).is_file()
    # 开着 OSS：画布和缩略图都登记待上传
    registered = {
        r["path"] for r in ctx.db.q("SELECT path FROM storage_objects WHERE path LIKE ?", (f"assets/rug/{source}/%",))
    }
    assert registered == {made["path"], made["thumb_path"]}
    # 交 mooya 的扩图参数（rug.outpaint 缺省）、用交套图的客户端
    request = fake.mooya_outpaint_requests[-1]
    assert request["meta"] == {"aspect": "2:3", "rules": "rug", "placement": "fit", "client_ref": source}
    assert request["client"] == "pod-blanket-deerflow"
    item = rug.item(ctx, source)
    assert item["rug_asset_id"] == rug_id and item["canvas_state"] == "done"
    assert json.loads(item["canvas_meta_json"])["historyId"] and rug.source_of(ctx, rug_id) == source
    # 只上地毯店、选中时刻是人第一次勾的、领到地毯货号
    rows = stores.rows(ctx, asset_ids=[rug_id])
    assert [r["store_key"] for r in rows] == ["s1rug"]
    assert rows[0]["chosen_at"] == picked and rows[0]["code"] == "DTA0001"
    # 地毯套图用 pod_rug（不折叠）、全自动确认上架
    latest = scenes.latest_sets(ctx, [rug_id])[rug_id]
    assert latest["preset"] == "pod_rug" and latest["status"] == "queued"
    assert rows[0]["state"] == temu.STATE_QUEUED and rows[0]["confirmed_by"] == temu.BY_AUTO
    assert out["applied"][rug_id]["chosen"] == {rug_id: ["s1rug"]}
    # 地毯素材是出套图的对象；毛毯侧的查询可以只要毛毯的款
    assert rug_id in {a["asset_id"] for a in scenes.approved_assets(ctx)}
    assert rug_id not in {a["asset_id"] for a in scenes.approved_assets(ctx, rug_assets=False)}
    # 毛毯那边不动
    assert stores.rows(ctx, asset_ids=[source]) == []
    assert ctx.db.scalar("SELECT human_decision FROM assets WHERE asset_id = ?", (source,)) == "pending"
    # 已有地毯素材再勾一家：直接定店，不再扩
    calls = len(fake.mooya_outpaint_requests)
    again = rug_canvas.queue(ctx, source, keys=["s2rug"], by=BY)
    assert again["rug_asset_id"] == rug_id and again["queued"] is False
    assert again["applied"]["chosen"] == {rug_id: ["s2rug"]} and len(fake.mooya_outpaint_requests) == calls
    assert [r["store_key"] for r in stores.rows(ctx, asset_ids=[rug_id])] == ["s1rug", "s2rug"]
    assert bg.summarize("rug", out) == {"built": 1, "failed": 0, "cancelled": 0, "left": 0, "stopped": None, "skipped": None}


# ---------------------------------------------------------------- 出错分类


def test_token_errors_back_off_globally_without_counting(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, source = _ready(home, fake, seed_image)
    rug_canvas.queue(ctx, source, keys=["s1rug"], by=BY)
    fake.mooya_fail["outpaint"] = 401
    out = rug_canvas.sync(ctx)
    assert "令牌" in out["stopped"] and not out["built"]
    item = rug.item(ctx, source)
    assert item["canvas_state"] == "queued" and item["canvas_attempts"] == 0 and "401" in item["canvas_error"]
    assert ctx.db.get_meta(rug_canvas.SERVICE_ERROR_META_KEY)
    # 退避期间不拉起、不扩
    _idle(ctx)
    before = len(spawned)
    assert rug_canvas.kick(ctx) is False and len(spawned) == before
    assert rug_canvas.sync(ctx)["skipped"] is True
    # 修好、过了退避：接着扩，退避记录清掉
    fake.mooya_fail.pop("outpaint")
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, rug_canvas.SERVICE_ERROR_META_KEY, json.dumps({"at": _ago(31), "error": "old"}))
    assert rug_canvas.kick(ctx) is True
    assert rug_canvas.sync(ctx)["built"] and not ctx.db.get_meta(rug_canvas.SERVICE_ERROR_META_KEY)


def test_transient_errors_end_the_round_without_counting(home, fake, seed_image) -> None:
    ctx, source = _ready(home, fake, seed_image)
    rug_canvas.queue(ctx, source, keys=["s1rug"], by=BY)
    # 502 只有网关层（回的不是 JSON）才算暂时性的；端点自己回 502 + JSON 是这张扩图没成，见下一条
    for failure in ((502, "<html>502 Bad Gateway</html>"), 503, 429, "timeout"):
        if failure == "timeout":
            fake.mooya_outpaint_timeout = True
        else:
            fake.mooya_fail["outpaint"] = failure
        out = rug_canvas.sync(ctx)
        assert "暂时不通" in out["stopped"] and not out["built"] and not out["failed"], failure
        item = rug.item(ctx, source)
        assert item["canvas_state"] == "queued" and item["canvas_attempts"] == 0, failure
        assert item["canvas_next_at"] > now_iso() and item["canvas_error"], failure
        assert not ctx.db.get_meta(rug_canvas.SERVICE_ERROR_META_KEY)
        # 隔一阵再领：没到点不拉起
        _idle(ctx)
        assert rug_canvas.kick(ctx) is False
        fake.mooya_fail.pop("outpaint", None)
        fake.mooya_outpaint_timeout = False
        _due_now(ctx, source)
    assert rug_canvas.sync(ctx)["built"]


def test_item_errors_count_then_fail_into_todo(home, fake, seed_image) -> None:
    ctx, source = _ready(home, fake, seed_image)
    set_config(home, "rug.outpaint.max_attempts", 2)
    ctx = reopen(home)
    rug_canvas.queue(ctx, source, keys=["s1rug"], by=BY)
    fake.mooya_fail["outpaint"] = 422
    first = rug_canvas.sync(ctx)
    assert [f["asset_id"] for f in first["retry"]] == [source] and not first.get("stopped")
    item = rug.item(ctx, source)
    assert item["canvas_state"] == "queued" and item["canvas_attempts"] == 1 and "422" in item["canvas_error"]
    assert item["canvas_next_at"] > now_iso()
    _due_now(ctx, source)
    second = rug_canvas.sync(ctx)
    assert [f["asset_id"] for f in second["failed"]] == [source]
    item = rug.item(ctx, source)
    assert item["canvas_state"] == "failed" and item["canvas_attempts"] == 2
    assert ctx.db.scalar(
        "SELECT COUNT(*) FROM events WHERE scope = ? AND event = 'rug_canvas_failed'", (source,)
    ) == 1
    # 进「POD 待办」的「上架要你看」、doctor 报出来
    alerts = [a for a in temu.alerts(ctx) if a["kind"] == "rug_canvas"]
    assert [(a["asset_id"], a["store"], a["store_key"]) for a in alerts] == [(source, "1店 地毯", "s1rug")]
    assert "地毯扩图没成" in alerts[0]["text"]
    checks = {c["check"]: c for c in doctor._rug_checks(ctx)}
    assert checks["地毯扩图没有没扩成的"]["ok"] is False
    # 回来的图不是 2:3 也算这一张的错
    fake.mooya_fail.pop("outpaint")
    fake.mooya_outpaint_size = (300, 300)
    assert rug_canvas.retry(ctx) == [source]
    bad = rug_canvas.sync(ctx)
    assert "不是 2:3" in bad["retry"][0]["error"] and rug.item(ctx, source)["canvas_attempts"] == 1
    # 好了：--retry 清零接着扩，待办里没有了
    fake.mooya_outpaint_size = (200, 300)
    _due_now(ctx, source)
    assert rug_canvas.sync(ctx)["built"]
    assert not [a for a in temu.alerts(ctx) if a["kind"] == "rug_canvas"]


def test_endpoint_502_counts_so_a_bad_image_does_not_retry_forever(home, fake, seed_image) -> None:
    """mooya /outpaint 自己判扩图没成回 502 + JSON：同一张图一直这样就一直花钱，要记次数、满了进待办。"""
    ctx, source = _ready(home, fake, seed_image)
    set_config(home, "rug.outpaint.max_attempts", 2)
    ctx = reopen(home)
    rug_canvas.queue(ctx, source, keys=["s1rug"], by=BY)
    fake.mooya_fail["outpaint"] = 502
    first = rug_canvas.sync(ctx)
    assert [f["asset_id"] for f in first["retry"]] == [source] and not first.get("stopped")
    assert rug.item(ctx, source)["canvas_attempts"] == 1
    _due_now(ctx, source)
    second = rug_canvas.sync(ctx)
    assert [f["asset_id"] for f in second["failed"]] == [source]
    assert rug.item(ctx, source)["canvas_state"] == "failed"


# ---------------------------------------------------------------- 撤掉


def test_cancel_while_outpainting_discards_the_canvas(home, fake, seed_image, monkeypatch) -> None:
    ctx, source = _ready(home, fake, seed_image)
    rug_canvas.queue(ctx, source, keys=["s1rug"], by=BY)
    original = rug_canvas._call

    def call_then_cancel(api, data, filename, source_id, settings):
        reply = original(api, data, filename, source_id, settings)
        # 扩图期间人在地毯表取消了：后台扩完不建地毯素材
        rug_canvas.cancel(ctx, source_id, by=BY, reason="地毯表取消了勾")
        return reply

    monkeypatch.setattr(rug_canvas, "_call", call_then_cancel)
    out = rug_canvas.sync(ctx)
    assert out["cancelled"] == [source] and not out["built"]
    item = rug.item(ctx, source)
    assert (item["decision"], item["canvas_state"], item["rug_asset_id"]) == ("rejected", "cancelled", None)
    assert item["note"] == "地毯表取消了勾"
    assert ctx.db.scalar("SELECT COUNT(*) FROM assets WHERE status = ?", (rug.RUG_STATUS,)) == 0
    assert not ctx.db.scalar("SELECT COUNT(*) FROM store_listings")
    # 排着的取消：后台领不到
    monkeypatch.setattr(rug_canvas, "_call", original)
    rug_canvas.queue(ctx, source, keys=["s1rug"], by=BY)
    rug_canvas.cancel(ctx, source, by=BY, reason="又取消了")
    assert rug_canvas.sync(ctx)["passes"] == 0
    # 又选中：重新排队，扩成
    assert rug_canvas.queue(ctx, source, keys=["s1rug"], by=BY)["queued"] is True
    assert rug_canvas.sync(ctx)["built"]


def test_cancel_after_rug_asset_retires_it_and_stops_scenes(home, fake, seed_image) -> None:
    ctx, source = _ready(home, fake, seed_image)
    rug_id = _built(ctx, source)
    set_id = scenes.latest_sets(ctx, [rug_id])[rug_id]["set_id"]
    out = rug_canvas.cancel(ctx, source, by=BY, reason="地毯店都取消了")
    assert out["decision"] == "rejected" and out["rug_asset_id"] == rug_id and out["scenes_cancelled"] == [set_id]
    assert ctx.db.scalar("SELECT human_decision FROM assets WHERE asset_id = ?", (rug_id,)) == "rejected"
    assert scenes.get_set(ctx, set_id)["status"] == "cancelled"
    assert rug.item(ctx, source)["decision"] == "rejected"
    # 店铺记录不动（取消勾由地毯表按规则先撤）；毛毯那边不动
    assert [r["store_key"] for r in stores.rows(ctx, asset_ids=[rug_id])] == ["s1rug"]
    assert ctx.db.scalar("SELECT human_decision FROM assets WHERE asset_id = ?", (source,)) == "pending"
    # 撤掉的地毯素材不是出套图的对象，也不再定店
    assert rug_id not in {a["asset_id"] for a in scenes.approved_assets(ctx)}
    assert rug_canvas.apply_stores(ctx, rug_id, ["s2rug"], by=BY)["refused"]
    # 又选中：地毯素材改回在用，停掉的那套重出
    again = rug_canvas.queue(ctx, source, keys=["s1rug"], by=BY)
    assert again["rug_asset_id"] == rug_id and again["applied"]["scenes"]["queued"] == 1
    assert ctx.db.scalar("SELECT human_decision FROM assets WHERE asset_id = ?", (rug_id,)) == "approved"
    latest = scenes.latest_sets(ctx, [rug_id])[rug_id]
    assert latest["set_id"] != set_id and latest["preset"] == "pod_rug" and latest["status"] == "queued"


# ---------------------------------------------------------------- 地毯套图与上架


def test_rug_sets_heal_by_mooya_counts_not_blanket_slots(home, fake, seed_image) -> None:
    ctx, source = _ready(home, fake, seed_image)
    rug_id = _built(ctx, source)
    row = scenes.latest_sets(ctx, [rug_id])[rug_id]
    # 地毯套图不跑毛毯图位校验（交付清单不是毛毯的 10 张也过）
    assert temu_assets.is_rug_set(ctx, row["set_id"]) and temu_assets.slot_check(ctx, row["set_id"]) == []
    partial = {**row, "status": "partial", "expected": 9, "actual": 9}
    assert scenes._heal_plan(ctx, partial) is None
    assert scenes._heal_plan(ctx, {**partial, "actual": 8}) == mooya.ACTION_REGENERATE_MISSING
    # 毛毯照旧按图位校验：mooya 说齐了、图位对不上也补
    blanket = {**partial, "set_id": "SS9999", "asset_id": source}
    assert temu_assets.slot_check(ctx, "SS9999") and scenes._heal_plan(ctx, blanket) == mooya.ACTION_REGENERATE_MISSING
    # 自愈对地毯套图一视同仁（定了地毯店、还没进采集箱）
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE scene_sets SET status = 'partial', expected = 9, actual = 8 WHERE set_id = ?", (row["set_id"],)
        )
    assert [(r["set_id"], plan) for r, plan in scenes.heal_targets(ctx)] == [
        (row["set_id"], mooya.ACTION_REGENERATE_MISSING)
    ]


def test_human_rug_title_skips_blanket_rules_and_mooya_reason_comes_back(home, fake, seed_image) -> None:
    ctx, source = _ready(home, fake, seed_image)
    rug_id = _built(ctx, source)
    scenes.sync(ctx)
    assert scenes.latest_sets(ctx, [rug_id])[rug_id]["status"] == "done"
    temu.sync(ctx)
    body = [c[2] for c in fake.temu_calls if c[0] == "POST" and c[1] == "/temu/listings"][-1]
    # 地毯店不带本机标题（mooya 按地毯规则写）
    assert body["store"] == "s1rug" and body["code"] == "DTA0001" and "title" not in body
    # 毛毯的款照旧按本机毛毯规则复核
    assert temu_title.check_title(RUG_TITLE)
    with pytest.raises(StageError):
        title_sync.save_human_title(ctx, source, RUG_TITLE, by=BY, via="selected")
    # 地毯款人改的标题原样存下、交 mooya
    out = title_sync.handle_edit(ctx, rug_id, RUG_TITLE, by=BY, via="selected")
    assert out.get("saved") and not out.get("rejected")
    saved = temu_title.get(ctx, rug_id)
    assert saved["title"] == RUG_TITLE and saved["source"] == "human"
    assert temu_title.latest_version(ctx, rug_id, ok_only=False)["check_ok"] == 1
    temu.sync(ctx)
    # mooya 退回（409）：原因写回「标题同步」
    item = title_sync.status(ctx, rug_id)[0]
    assert item["state"] == title_sync.STATE_INVALID and "280GSM" in item["last_error"]
    assert "280GSM" in title_sync.cell_text(ctx, rug_id)


def test_confirm_with_edited_rug_title_and_local_engine_guard(home, fake, seed_image) -> None:
    ctx, source = _ready(home, fake, seed_image, auto=False)
    rug_id = _built(ctx, source)
    assert stores.rows(ctx, asset_ids=[rug_id])[0]["state"] == temu.STATE_CHOSEN
    out = temu.confirm(ctx, [rug_id], by=BY, source="table", titles={rug_id: RUG_TITLE})
    assert out["queued"] == [rug_id] and not out["rejected"]
    assert temu_title.get(ctx, rug_id)["title"] == RUG_TITLE
    # 本机引擎不上地毯：不准备上架图、不写标题，备注写清楚
    set_config(home, "temu.engine", "local")
    ctx = reopen(home)
    row = stores.rows(ctx, asset_ids=[rug_id])[0]
    assert temu.blocker(ctx, row) == temu.RUG_LOCAL_NOTE
    assert rug_id not in temu._prepare_targets(ctx)


# ---------------------------------------------------------------- 裂变侧不把地毯素材当裂变图


def test_fission_side_ignores_rug_assets(home, fake, seed_image) -> None:
    ctx, source = _ready(home, fake, seed_image)
    src = dict(ctx.db.q1("SELECT * FROM assets WHERE asset_id = ?", (source,)))
    batch_id = ctx.db.scalar("SELECT batch_id FROM jobs WHERE job_id = ?", (src["job_id"],))
    family_id = ctx.db.scalar("SELECT family_id FROM variants WHERE variant_id = ?", (src["variant_id"],))

    def directions():
        return {r["variant_id"]: (r["images"], r["approved"]) for r in planmod.direction_records(ctx, family_id)}

    before = directions()
    metrics = feedbackmod.batch_metrics(ctx, batch_id)
    qc = report.qc_report(ctx)["by_kind"]
    rug_id = _built(ctx, source)
    # 出图进度：这个任务早出完了，地毯素材不让它再往下走
    assert jobmod.next_step(ctx, get_job(ctx, src["job_id"])) is None
    # 方向记录的出图数、选中数，批次指标，质检报表都不数地毯素材
    assert directions() == before
    after = feedbackmod.batch_metrics(ctx, batch_id)
    assert after["assets_total"] == metrics["assets_total"] and after["final_assets"] == metrics["final_assets"]
    assert rug.RUG_STATUS not in after["status_counts"]
    assert all(a["asset_id"] != rug_id for v in feedbackmod._variant_summaries(ctx, batch_id) for a in v["assets"])
    assert report.qc_report(ctx)["by_kind"] == qc
    # 二次大变化选底图：同一方向的裂变图都判了「不要」，在用的地毯素材也不当底图
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE assets SET human_decision = 'rejected' WHERE variant_id = ? AND status <> ?",
            (src["variant_id"], rug.RUG_STATUS),
        )
    assert planmod.choose_base_asset(ctx, src["variant_id"]) is None
    # 方向重出：在用的地毯素材挡住；撤掉以后也不跟着标取代
    with pytest.raises(StageError, match=rug_id):
        maintenance.redo_jobs(ctx, [src["job_id"]], by=BY, dry_run=True)
    rug_canvas.cancel(ctx, source, by=BY, reason="不要了")
    plan = maintenance.redo_jobs(ctx, [src["job_id"]], by=BY, dry_run=True)
    assert source in plan["assets"] and rug_id not in plan["assets"]


# ---------------------------------------------------------------- 巡检、命令、doctor


def test_auto_tick_wants_rug_tables_and_kicks_canvases(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, source = _ready(home, fake, seed_image)
    set_config(home, "rug.since", "2020-01-01T00:00:00+00:00")
    ctx = reopen(home)
    rug_canvas.queue(ctx, source, keys=["s1rug"], by=BY)
    _idle(ctx)
    spawned.clear()
    out = cli._auto_tick(ctx)
    assert out["rug_tables"] == ["S01"] and out["rug_canvases"] is True and not out.get("rug_error")
    assert ["rug", "canvases"] in [argv[2:4] for argv in spawned] and rug.wanted(ctx, "S01")
    # 关着地毯：不要地毯表、不拉扩图
    set_config(home, "rug.enabled", False)
    ctx = reopen(home)
    _idle(ctx)
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, "last_auto_tick_at")
    out = cli._auto_tick(ctx)
    assert "rug_tables" not in out and "rug_canvases" not in out


def test_cli_rug_commands_and_table_rug_add(home, fake, seed_image, spawned, capsys, monkeypatch) -> None:  # noqa: F811
    ctx, source = _ready(home, fake, seed_image)
    calls: list[tuple[str, str]] = []
    # 地毯候选表模块是另一路落的：这里换成假的，只看命令怎么调它
    stub = types.ModuleType("podflow.rug_tables")
    stub.add_table = lambda ctx_, seed_id, *, by: calls.append((seed_id, by)) or {"seed_id": seed_id, "wanted": True}
    monkeypatch.setitem(sys.modules, "podflow.rug_tables", stub)
    monkeypatch.setattr(podflow, "rug_tables", stub, raising=False)
    capsys.readouterr()
    assert run(capsys, "table", "rug-add", "--seed", "S01", "--by", "feishu:ou_x") == {"seed_id": "S01", "wanted": True}
    run(capsys, "table", "rug-add", "--seed", "S01")
    assert calls == [("S01", "feishu:ou_x"), ("S01", cli.RUG_ADD_BY)]
    assert cli.main(["table", "rug-add", "--seed", "IMG1"]) == 2
    capsys.readouterr()
    rug_canvas.queue(ctx, source, keys=["s1rug"], by=BY)
    status = run(capsys, "rug", "status")
    assert status["enabled"] and status["ready"] and status["preset"] == "pod_rug"
    assert status["canvas"] == {"queued": 1} and status["items"][0]["source_id"] == source
    assert status["stores"] == ["s1rug", "s2rug"] and status["outpaint"]["placement"] == "fit"
    # 已经有扩图后台在跑：--detach 不再拉
    assert cli.main(["rug", "canvases", "--detach"]) == 2
    capsys.readouterr()
    _idle(ctx)
    detached = run(capsys, "rug", "canvases", "--detach")
    assert detached["task_id"] and spawned[-1][2:] == ["rug", "canvases"]
    _idle(ctx)
    done = run(capsys, "rug", "canvases", "--once")
    assert len(done["built"]) == 1 and done["left"] == 0
    assert run(capsys, "rug", "status")["rug_assets"] == 1


def test_doctor_checks_rug_setup(home, fake) -> None:
    _config(home, fake)
    ctx = reopen(home)
    checks = {c["check"]: c for c in doctor._rug_checks(ctx)}
    assert all(c["ok"] for c in checks.values()), checks
    # mooya 那边：地毯店按毛毯规则写标题、前缀不一样、少了预设
    fake.temu_stores["ai_temu_deerflow"][-1]["titleRules"] = "blanket"
    fake.temu_stores["ai_temu_deerflow"][-2]["prefix"] = "DTX"
    fake.mooya_presets.remove("pod_rug")
    checks = {c["check"]: c for c in doctor._rug_checks(ctx)}
    same = next(c for name, c in checks.items() if name.startswith("地毯店两边一致"))
    assert same["ok"] is False and "'blanket'，要是 rug" in same["detail"] and "DTX" in same["detail"]
    assert checks["mooya 有地毯套图预设（mooya.preset_rug）"]["ok"] is False
    # 本机：扩图配置写错、上架没交 mooya、开了地毯却没配地毯店
    set_config(home, "rug.outpaint.placement", 0.3)
    set_config(home, "temu.engine", "local")
    set_config(home, "temu.stores", STORES)
    ctx = reopen(home)
    checks = {c["check"]: c for c in doctor._rug_checks(ctx)}
    assert checks["地毯扩图配置（rug.outpaint）"]["ok"] is False
    assert checks["地毯款交 mooya 上架（temu.engine: mooya）"]["ok"] is False
    no_store = next(c for name, c in checks.items() if name.startswith("开了地毯要配地毯店"))
    assert no_store["ok"] is False and no_store["level"] == "error"
    # 关着地毯：一项 ok
    set_config(home, "rug.enabled", False)
    assert [c["ok"] for c in doctor._rug_checks(reopen(home))] == [True]
