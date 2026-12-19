"""POD 地毯的下游（2026-12-18，feature-plans/pod-rug，D 路）：地毯款 R（扩成 2:3 的地毯素材，status rug）进「选中的款」、
「已上架的款」、查款、仪表盘、汇总，毛毯专属的规格图 / 定制对它兜住。

地毯素材按 impl-notes 的不变式直接造（_make_rug：job / variant 同原图 S、slot rug@S、human_decision approved，rug_items 记
rug_asset_id），不依赖扩图后台。两个品类的店都叫「1店」：毛毯 s1「1店 毛毯pod」、地毯 s1rug「1店 地毯」。
"""

from __future__ import annotations

import datetime as dt

import pytest

from conftest import card_buttons, card_text, make_png, reopen, set_config
from podflow import (
    cli,
    custom_orders,
    dashboard,
    db as dbmod,
    digest,
    feishu_table,
    labels,
    listed_table,
    lookup,
    rug,
    size_packs,
    store,
    stores,
)
from podflow.stages.common import StageError
from podflow.util import dumps, iso, now_iso, sha256_bytes, utcnow
from podflow.worker import Worker
from test_feishu_table import _approve
from test_pipeline import bootstrap
from test_scenes import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_storage import _enable_oss
from test_ui import _enable_feishu

pytestmark = pytest.mark.usefixtures("spawned")

BY = "feishu:ou_tester"
STORES = [
    {"key": "s1", "label": "1店", "name": "毛毯pod", "prefix": "FLRP", "shop_id": "17356855", "template_detail_id": "8003"},
    {
        "key": "s1rug",
        "category": "rug",
        "label": "1店",
        "name": "地毯",
        "prefix": "DTA",
        "shop_id": "17356855",
        "template_detail_id": "3526944751",
    },
]
COL_BLANKET = "1店 毛毯pod"
COL_RUG = "1店 地毯"
SELECTED_VIEWS = ["全部", "看图", "待上架", "上架中", "已上架"]


def _home(home, *, rug_on: bool = True, temu: bool = True, views: bool = True) -> None:
    """飞书 + OSS + 「选中的款」（上架状态三列、默认视图）；temu 时配上毛毯 / 地毯两家「1店」。"""
    _enable_feishu(home)
    _enable_oss(home)
    set_config(home, "table.enabled", True)
    set_config(home, "table.views", views)
    set_config(home, "listing.enabled", True)
    if temu:
        set_config(home, "temu", {"enabled": True, "stores": STORES})
    set_config(home, "rug.enabled", rug_on)


def _designs(home, seed_image, count: int = 1):
    """出一批图、聊天框里选中前 count 张（毛毯的选中款 S）。"""
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    Worker(ctx, max_minutes=5).run()
    store.sync(ctx)
    return ctx, _approve(ctx, count, by=BY)


def _make_rug(ctx, source: str, *, keys: tuple[str, ...] = ("s1rug",), code: str | None = "DTA0001") -> str:
    """按不变式造一张地毯素材 R（2:3 画布，自己的文件、传上 OSS），keys 是定下的地毯店（code 是第一家的货号）。"""
    src = ctx.db.q1("SELECT * FROM assets WHERE asset_id = ?", (source,))
    seed_id = labels.seed_of(ctx, source)
    now = now_iso()
    with ctx.db.tx() as conn:
        rug_id = dbmod.next_id(conn, "asset")
        # 每张画布内容不同（assets.sha256 唯一）
        data = make_png(int(rug_id.removeprefix("IMG")), size=(400, 600))
        rel = f"assets/rug/{source}/{rug_id}.png"
        store.save(ctx, conn, ctx.home / rel, data)
        conn.execute(
            "INSERT INTO assets(asset_id, job_id, variant_id, slot_id, model, path, sha256, width, height, bytes, format,"
            " status, human_decision, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, 400, 600, ?, 'png', ?, 'approved', ?, ?)",
            (
                rug_id,
                src["job_id"],
                src["variant_id"],
                f"{rug.SLOT_PREFIX}{source}",
                "outpaint",
                rel,
                sha256_bytes(data),
                len(data),
                rug.RUG_STATUS,
                now,
                now,
            ),
        )
        conn.execute(
            "INSERT INTO rug_items(asset_id, seed_id, decision, decided_by, decided_at, stores_json, picked_by, picked_at,"
            " canvas_state, rug_asset_id, created_at, updated_at) VALUES(?, ?, 'approved', ?, ?, ?, ?, ?, 'done', ?, ?, ?)",
            (source, seed_id, BY, now, dumps(list(keys)), BY, now, rug_id, now, now),
        )
    if keys:
        stores.choose(ctx, rug_id, list(keys), by=BY)
        if code:
            _set_code(ctx, rug_id, keys[0], code)
    store.sync(ctx)
    return rug_id


def _set_code(ctx, asset_id: str, store_key: str, code: str) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE store_listings SET code = ?, code_at = ?, updated_at = ? WHERE asset_id = ? AND store_key = ?",
            (code, now_iso(), now_iso(), asset_id, store_key),
        )


def _views(fake, table_id: str) -> dict[str, dict]:
    return {v["view_name"]: v for v in fake.bitable_views[table_id]}


def _field(fake, table_id: str, name: str) -> dict:
    fields = fake.bitable_tables[table_id]["fields"]
    index = [f["field_name"] for f in fields].index(name)
    return fake._field_view(index, fields[index])


def _record(ctx, asset_id: str) -> str:
    return ctx.db.scalar("SELECT record_id FROM table_rows WHERE asset_id = ?", (asset_id,))


def _view_calls(fake, since: int, table_id: str) -> list[tuple]:
    return [c for c in fake.bitable_calls[since:] if f"/tables/{table_id}/views" in c[1]]


# ---------------------------------------------------------------- 称呼


def test_rug_label_has_suffix_and_finds_its_task(home, fake, seed_image) -> None:
    _home(home, temu=False)
    ctx, (source,) = _designs(home, seed_image)
    rug_id = _make_rug(ctx, source, keys=())
    blanket = labels.asset(ctx, source)
    # 方向短语和原图一样（同一个方向），后面带「（地毯）」；批量查、按编号查都一样
    assert labels.asset(ctx, rug_id) == f"{rug_id}{blanket.removeprefix(source)}{rug.LABEL_SUFFIX}"
    assert labels.asset(ctx, rug_id).endswith("（地毯）") and not blanket.endswith("（地毯）")
    found = labels.assets(ctx, [source, rug_id])
    assert found[rug_id]["label"] == labels.asset(ctx, rug_id) == labels.ref(ctx, rug_id)
    assert found[source]["label"] == blanket
    # 能找到原图那个任务
    assert labels.task(ctx, rug_id) == labels.task(ctx, source) == found[rug_id]["task"]
    assert labels.seed_of(ctx, rug_id) == labels.seed_of(ctx, source) == "S01"


# ---------------------------------------------------------------- 「选中的款」


def test_selected_has_rug_row_with_category_and_two_views(home, fake, seed_image) -> None:
    _home(home)
    ctx, (source,) = _designs(home, seed_image)
    rug_id = _make_rug(ctx, source)
    out = feishu_table.sync(ctx)
    assert out["failed"] == 0, out["errors"]
    info = feishu_table.base(ctx)
    table_id = info["table_id"]
    # 开着地毯建的表：带「品类」列（毛毯 / 地毯），新表不用回填
    category = _field(fake, table_id, feishu_table.CATEGORY_FIELD)
    assert [o["name"] for o in category["property"]["options"]] == ["毛毯", "地毯"]
    assert feishu_table.category_ready(info) and info["category_backfilled"]
    # R 是选中的款：一款一个品类一行
    blanket_row = fake.bitable_records[_record(ctx, source)]
    rug_row = fake.bitable_records[_record(ctx, rug_id)]
    assert (blanket_row["品类"], rug_row["品类"]) == ("毛毯", "地毯")
    assert rug_row["素材"] == labels.asset(ctx, rug_id) and rug_row["素材"].endswith("（地毯）")
    # 方向、模型、出图方式沿用原图；尺寸、缩略图、下载图案是 R 自己的 2:3 画布
    for name in ("方向", "改了什么", "不变", "模型", "出图方式", "批次", "系列", "原图编号"):
        assert rug_row.get(name) == blanket_row.get(name), name
    assert rug_row["尺寸"] == "400×600" and rug_row["尺寸"] != blanket_row["尺寸"]
    thumb = fake.bitable_files[rug_row["缩略图"][0]["file_token"]]
    assert thumb["file_name"] == f"{rug_row['素材']}.jpg"
    rug_path = ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (rug_id,))
    link = rug_row[feishu_table.PATTERN_FIELD]["link"]
    assert rug_path.startswith(f"assets/rug/{source}/") and rug_path in link
    # 选中人是地毯选中的人；店铺列写地毯店，货号是地毯货号
    assert rug_row["选中人"] == [{"id": "ou_tester"}]
    assert rug_row["店铺"] == [COL_RUG] and rug_row["货号"] == "DTA0001"
    store_options = [o["name"] for o in _field(fake, table_id, "店铺")["property"]["options"]]
    assert store_options == [COL_BLANKET, COL_RUG]
    # 视图版本 3：五个之后是「毛毯」「地毯」两个表格视图，按品类筛，列照「全部」
    named = _views(fake, table_id)
    assert list(named) == [*SELECTED_VIEWS, "毛毯", "地毯"]
    assert [named[n]["view_type"] for n in ("毛毯", "地毯")] == ["grid", "grid"]
    assert fake.view_records(table_id, "毛毯") == [_record(ctx, source)]
    assert fake.view_records(table_id, "地毯") == [_record(ctx, rug_id)]
    assert fake.visible_names(table_id, "毛毯") == fake.visible_names(table_id, "全部")
    assert fake.visible_names(table_id, "地毯") == fake.visible_names(table_id, "全部")
    assert info["views"]["blanket"] == named["毛毯"]["view_id"] and info["views"]["rug"] == named["地毯"]["view_id"]
    assert info["views_version"] == feishu_table.SELECTED_VIEWS_VERSION == 3
    # 再同步：不重复建列、建视图
    calls = len(fake.bitable_calls)
    feishu_table.sync(ctx)
    assert [c for c in _view_calls(fake, calls, table_id) if c[0] in ("POST", "PATCH")] == []
    assert [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]].count("品类") == 1
    # R 撤掉（human_decision rejected）：这一行删掉，毛毯那一行不动
    with ctx.db.tx() as conn:
        conn.execute("UPDATE assets SET human_decision = 'rejected' WHERE asset_id = ?", (rug_id,))
    feishu_table.sync(ctx)
    assert _record(ctx, rug_id) is None and _record(ctx, source)
    assert fake.view_records(table_id, "地毯") == []


def test_v2_selected_table_upgrades_in_place_when_rug_turns_on(home, fake, seed_image) -> None:
    _home(home, rug_on=False)
    ctx, picked = _designs(home, seed_image, 2)
    feishu_table.sync(ctx)
    info = feishu_table.base(ctx)
    table_id = info["table_id"]
    # 地毯关着：和之前一样，没有「品类」列、只有五个视图
    assert "品类" not in [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]]
    assert list(_views(fake, table_id)) == SELECTED_VIEWS
    assert not feishu_table._views_work(ctx, info)
    # 装成版本 2（地毯上线前建的），再打开地毯、有了一款地毯
    info["views_version"] = 2
    feishu_table._save_base(ctx, info)
    old = dict(info["views"])
    set_config(home, "rug.enabled", True)
    ctx = reopen(home)
    rug_id = _make_rug(ctx, picked[0])
    assert feishu_table._has_work(ctx)
    out = feishu_table.sync(ctx)
    assert out["failed"] == 0, out["errors"]
    info = feishu_table.base(ctx)
    # 「品类」列补上；旧行一次性补「毛毯」，新进的地毯行写「地毯」
    assert out["category"] == {"fields_added": ["品类"], "backfilled": 2}
    for asset_id in picked:
        assert fake.bitable_records[_record(ctx, asset_id)]["品类"] == "毛毯"
    assert fake.bitable_records[_record(ctx, rug_id)]["品类"] == "地毯"
    # 就地升级：五个视图 id 不变，后面新建「毛毯」「地毯」
    assert list(_views(fake, table_id)) == [*SELECTED_VIEWS, "毛毯", "地毯"]
    assert {k: info["views"][k] for k in old} == old
    assert info["views_version"] == 3 and feishu_table.category_views_ready(info)
    assert sorted(fake.view_records(table_id, "毛毯")) == sorted(_record(ctx, a) for a in picked)
    assert fake.view_records(table_id, "地毯") == [_record(ctx, rug_id)]
    assert fake.visible_names(table_id, "毛毯") == fake.visible_names(table_id, "全部")
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE event = 'category_backfilled'") == 1
    assert not feishu_table._has_work(ctx)


def test_v3_table_built_with_rug_off_only_gets_the_two_views(home, fake, seed_image) -> None:
    _home(home, rug_on=False)
    ctx, picked = _designs(home, seed_image, 1)
    feishu_table.sync(ctx)
    info = feishu_table.base(ctx)
    table_id = info["table_id"]
    assert info["views_version"] == 3 and not feishu_table.category_views_ready(info)
    five = dict(info["views"])
    set_config(home, "rug.enabled", True)
    ctx = reopen(home)
    calls = len(fake.bitable_calls)
    feishu_table.sync(ctx)
    info = feishu_table.base(ctx)
    # 只建这两个、只改这两个的筛选：原来五个视图不动
    made = _view_calls(fake, calls, table_id)
    patched = {c[1].rsplit("/", 1)[-1] for c in made if c[0] == "PATCH"}
    assert patched == {info["views"]["blanket"], info["views"]["rug"]}
    assert not patched & set(five.values())
    assert list(_views(fake, table_id)) == [*SELECTED_VIEWS, "毛毯", "地毯"]
    assert fake.bitable_records[_record(ctx, picked[0])]["品类"] == "毛毯"
    assert not feishu_table._has_work(ctx)


def test_weekly_selected_template_and_day_get_category_views(home, fake, seed_image) -> None:
    from podflow import books, feishu
    from test_weekly_books import _template_with_fit, _weekly

    ctx, (source,) = _weekly(home, seed_image, **{"listing.enabled": True, "rug.enabled": True})
    tpl = _template_with_fit(ctx, fake)
    selected = tpl["tables"]["selected"]
    template_id = selected["table_id"]
    # 开着地毯建的「选中的款模板」：七个视图、带「品类」列
    assert list(_views(fake, template_id)) == [*SELECTED_VIEWS, "毛毯", "地毯"]
    assert {"blanket", "rug"} <= set(selected["views"]) and selected["views_version"] == 3
    rug_id = _make_rug(ctx, source, keys=())
    out = feishu_table.sync(ctx)
    assert out["failed"] == 0, out["errors"]
    # 那一天的「选中的款」从这本周表格的模板复制：两个视图、「品类」都在，R 归到原图那个任务的那一天
    day = books.day_info(ctx, "2026-10-27")
    day_id = day["table_id"]
    assert list(_views(fake, day_id)) == [*SELECTED_VIEWS, "毛毯", "地毯"]
    assert feishu_table.category_views_ready(day) and feishu_table.category_ready(day)
    assert fake.bitable_records[_record(ctx, rug_id)]["品类"] == "地毯"
    assert fake.bitable_records[_record(ctx, source)]["品类"] == "毛毯"
    assert fake.view_records(day_id, "地毯") == [_record(ctx, rug_id)]
    assert not feishu_table._views_work(ctx, day)
    # 装成地毯上线前的版本 2（模板表格和这本周表格里的「选中的款模板」都没有这两个视图和「品类」列）：就地升上来
    tpl = books.template(ctx)
    book = books.book(ctx, "2026-W44")
    for meta in (tpl["tables"]["selected"], book["templates"]["selected"]):
        table_id = meta["table_id"]
        fake.bitable_views[table_id] = [v for v in fake.bitable_views[table_id] if v["view_name"] not in ("毛毯", "地毯")]
        assert fake.bitable_tables[table_id]["fields"].pop()["field_name"] == "品类"
        meta["views"] = {k: v for k, v in meta["views"].items() if k not in ("blanket", "rug")}
        meta["views_version"] = 2
    books._save_template(ctx, tpl)
    books.save_book(ctx, book)
    ctx = reopen(home)
    errors: list[dict] = []
    with feishu.Client(ctx) as api:
        done = books.prepare(ctx, api, errors)
    assert errors == [] and done["selected_templates"] == ["template", "2026-W44"]
    for meta in (books.template(ctx)["tables"]["selected"], books.book(ctx, "2026-W44")["templates"]["selected"]):
        table_id = meta["table_id"]
        assert list(_views(fake, table_id)) == [*SELECTED_VIEWS, "毛毯", "地毯"]
        assert meta["views_version"] == 3 and {"blanket", "rug"} <= set(meta["views"])
        assert "品类" in [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]]


# ---------------------------------------------------------------- 「已上架的款」


def _listed_row(ctx, code: str, asset_id: str, store_key: str, *, title: str | None = None) -> None:
    """本机底账（listed_products）记一条已上架的款。"""
    seed_id = labels.seed_of(ctx, asset_id)
    snapshot = {
        "label": labels.asset(ctx, asset_id),
        "task": labels.task(ctx, seed_id) or seed_id,
        "store": stores.get(ctx, store_key).column,
        "images": [],
    }
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO listed_products(code, asset_id, store_key, seed_id, title, listed_at, snapshot_json, attempts,"
            " created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
            (code, asset_id, store_key, seed_id, title or f"{code} title", now, dumps(snapshot), now, now),
        )


def _listed_records(fake, ctx) -> dict[str, dict]:
    table_id = listed_table._meta(ctx)["table_id"]
    return {
        cells["货号"]: {"record_id": record_id, **cells}
        for record_id, cells in fake.bitable_records.items()
        if fake.bitable_record_tables.get(record_id) == table_id and cells.get("货号")
    }


def test_listed_table_has_category_by_store(home, fake, seed_image) -> None:
    _home(home)
    ctx, (source,) = _designs(home, seed_image)
    rug_id = _make_rug(ctx, source)
    _listed_row(ctx, "FLRP0001", source, "s1")
    _listed_row(ctx, "DTA0001", rug_id, "s1rug")
    out = feishu_table.sync(ctx)
    assert out["failed"] == 0, out["errors"]
    meta = listed_table._meta(ctx)
    table_id = meta["table_id"]
    names = [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]]
    # 开着地毯建的表：店铺后面就是「品类」
    assert names[names.index("店铺") + 1] == "品类" and meta["kind_field"]
    records = _listed_records(fake, ctx)
    assert (records["FLRP0001"]["品类"], records["DTA0001"]["品类"]) == ("毛毯", "地毯")
    assert (records["FLRP0001"]["店铺"], records["DTA0001"]["店铺"]) == (COL_BLANKET, COL_RUG)
    assert records["DTA0001"]["素材"] == labels.asset(ctx, rug_id)
    # 两家「1店」各一个店铺选项、各一个视图
    assert [o["name"] for o in _field(fake, table_id, "店铺")["property"]["options"]] == [COL_BLANKET, COL_RUG]
    assert fake.view_records(table_id, COL_RUG) == [records["DTA0001"]["record_id"]]
    assert fake.view_records(table_id, COL_BLANKET) == [records["FLRP0001"]["record_id"]]
    # 下载图案：地毯货号签 R 自己的 2:3 画布
    rug_path = ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (rug_id,))
    source_path = ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (source,))
    targets = listed_table._pattern_targets(ctx, listed_table.rows(ctx))
    assert targets == {"FLRP0001": source_path, "DTA0001": rug_path}
    assert rug_path in records["DTA0001"][listed_table.F_PATTERN]["link"]


def test_old_listed_table_gets_category_and_reverts_edits(home, fake, seed_image) -> None:
    _home(home, rug_on=False)
    ctx, (source,) = _designs(home, seed_image)
    _listed_row(ctx, "FLRP0001", source, "s1")
    feishu_table.sync(ctx)
    meta = listed_table._meta(ctx)
    table_id = meta["table_id"]
    assert "品类" not in [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]]
    assert "品类" not in _listed_records(fake, ctx)["FLRP0001"]
    # 打开地毯：已经建好的表补「品类」列（不升列版本），已有的行重写带上品类
    set_config(home, "rug.enabled", True)
    ctx = reopen(home)
    rug_id = _make_rug(ctx, source)
    _listed_row(ctx, "DTA0001", rug_id, "s1rug")
    assert listed_table.has_work(ctx)
    out = feishu_table.sync(ctx)
    assert out["failed"] == 0, out["errors"]
    meta = listed_table._meta(ctx)
    assert meta["kind_field"] and meta["fields_version"] == listed_table.FIELDS_VERSION
    assert [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]][-1] == "品类"
    records = _listed_records(fake, ctx)
    assert (records["FLRP0001"]["品类"], records["DTA0001"]["品类"]) == ("毛毯", "地毯")
    # 人改了「品类」：回读时认出是程序列被改，下次同步改回来
    fake.bitable_records[records["FLRP0001"]["record_id"]]["品类"] = "地毯"
    read = listed_table.read_back(ctx)
    assert "FLRP0001" in read["rewrite"]
    feishu_table.sync(ctx)
    assert _listed_records(fake, ctx)["FLRP0001"]["品类"] == "毛毯"


def test_category_of_ledger_rows(home, fake) -> None:
    set_config(home, "temu", {"enabled": True, "stores": STORES})
    ctx = reopen(home)
    reported = {
        "ai_temu": {
            "s9": {"key": "s9", "category": "rug"},
            "s8": {"key": "s8", "titleRules": "blanket"},
            "s7": {"key": "s7", "column": "7店 别家"},
        }
    }
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, listed_table.STORES_META_KEY, dumps(reported))
    of = listed_table.category_of
    # 本机配的店：key 对上，或快照里的店铺列名对上
    assert of(ctx, {"store_key": "s1"}) == "blanket" and of(ctx, {"store_key": "s1rug"}) == "rug"
    assert of(ctx, {"store_key": "other", "snapshot": {"store": COL_RUG}}) == "rug"
    # 底账里别的客户端的店：按 mooya 报的 category / titleRules；认不出为 None（「品类」空着）
    assert of(ctx, {"client": "ai_temu", "store_key": "s9"}) == "rug"
    assert of(ctx, {"client": "ai_temu", "store_key": "s8"}) == "blanket"
    assert of(ctx, {"client": "ai_temu", "store_key": "s7"}) is None
    assert listed_table.code_category(ctx, "NOPE0001") is None


def _mooya_ledger(home, fake) -> None:
    """「已上架的款」读 mooya 底账（deerflow 客户端，租户 ai_temu_deerflow）。"""
    with open(home / "secrets.env", "a", encoding="utf-8") as fh:
        fh.write("MOOYA_SERVICE_TOKEN_DEERFLOW=test-mooya-deerflow\n")
    set_config(home, "mooya.clients", {"deerflow": {"token_name": "MOOYA_SERVICE_TOKEN_DEERFLOW"}})
    set_config(home, "mooya.submit_client", "deerflow")
    set_config(home, "temu.listed.source", "mooya")
    set_config(home, "temu.listed.clients", ["deerflow"])
    fake.temu_stores["ai_temu_deerflow"] = [
        {"key": s["key"], "label": s["label"], "name": s["name"], "column": f"{s['label']} {s['name']}", "prefix": s["prefix"],
         "enabled": True, "ui": False}
        for s in STORES
    ]


def test_rug_title_edit_goes_to_mooya_without_blanket_rules(home, fake, seed_image) -> None:
    from podflow import temu_title

    _home(home)
    _mooya_ledger(home, fake)
    ctx, (source,) = _designs(home, seed_image)
    rug_id = _make_rug(ctx, source)
    by_key = {s["key"]: s for s in fake.temu_stores["ai_temu_deerflow"]}
    for code, asset_id, key in (("FLRP0001", source, "s1"), ("DTA0001", rug_id, "s1rug")):
        fake.temu_add_listed(
            "ai_temu_deerflow",
            code,
            by_key[key],
            snapshot={"store": by_key[key]["column"], "images": [{"n": 1}],
                      "origin": {"kind": "deerflow", "asset_id": asset_id, "seed_id": "S01"}},
        )
    listed_table.pull(ctx)
    rows = {r["code"]: r for r in listed_table.rows(ctx)}
    assert listed_table.category_of(ctx, rows["DTA0001"]) == "rug"
    # 地毯标题（首 5 词没有 Flannel Blanket，本机毛毯规则不合规）：原样交 mooya，收下后本机原样存
    text = "Washable Area Rug Non Slip 280GSM Soft Floor Carpet for Living Room"
    assert temu_title.check_title(text)
    result = listed_table._title_to_mooya(ctx, rows["DTA0001"], text, by=BY)
    assert result["saved"] and not result.get("rejected")
    assert temu_title.get(ctx, rug_id)["title"] == text
    assert [v["check_ok"] for v in temu_title.versions(ctx, rug_id)] == [1]
    # 毛毯款同一句：mooya 收下了，本机照旧按毛毯规则查，不合规不存（记一个不合规的版本）
    listed_table._title_to_mooya(ctx, rows["FLRP0001"], text, by=BY)
    assert temu_title.get(ctx, source) is None
    assert [v["check_ok"] for v in temu_title.versions(ctx, source)] == [0]
    # mooya 不收（假 mooya 要 280GSM）：原因带回来，本机标题不动
    refused = listed_table._title_to_mooya(ctx, rows["DTA0001"], "Washable Area Rug", by=BY)
    assert refused["rejected"] == "缺 280GSM" and temu_title.get(ctx, rug_id)["title"] == text


# ---------------------------------------------------------------- 规格图、新动销、定制


def test_rug_code_has_no_size_pack_and_first_sale_card_says_so(home, fake, seed_image, spawned, capsys) -> None:  # noqa: F811
    _home(home)
    set_config(home, "temu.listed.sizes.enabled", True)
    set_config(home, "notify.style", "brief")
    ctx, (source,) = _designs(home, seed_image)
    rug_id = _make_rug(ctx, source)
    _listed_row(ctx, "FLRP0001", source, "s1")
    _listed_row(ctx, "DTA0001", rug_id, "s1rug")
    assert listed_table.is_rug_code(ctx, "DTA0001") and not listed_table.is_rug_code(ctx, "FLRP0001")
    # 进队：毛毯货号照常排，地毯货号记一次 skipped
    assert size_packs.enqueue(ctx, ["DTA0001", "FLRP0001"]) == ["FLRP0001"]
    pack = size_packs.get(ctx, "DTA0001")
    assert (pack["state"], pack["last_error"]) == ("skipped", "地毯规格图暂不支持")
    stamp = pack["updated_at"]
    assert size_packs.enqueue(ctx, ["DTA0001"], force=True) == []
    assert size_packs.enqueue(ctx, ["DTA0001"], retry_failed=True) == []
    assert size_packs.get(ctx, "DTA0001")["updated_at"] == stamp
    assert size_packs.due(ctx) == ["FLRP0001"]
    # 手动要：不判定、不出图（不问大模型、不调 mooya）
    calls = len(fake.mooya_calls)
    assert size_packs.build(ctx, "DTA0001") == {"code": "DTA0001", "state": "skipped", "reason": "地毯规格图暂不支持"}
    assert size_packs.build(ctx, "DTA0001", dry_run=True)["state"] == "skipped"
    assert len(fake.mooya_calls) == calls and not fake.stage_counts.get("P17")
    assert size_packs.refusal(ctx, "DTA0001") == "DTA0001 是地毯款：地毯规格图暂不支持"
    assert size_packs.refusal(ctx, "FLRP0001") is None
    assert size_packs.status(ctx)["states"]["skipped"] == 1
    # 对话框里要地毯货号的规格图：当场回不支持，不拉后台、不先回「在做」
    before = len(spawned)
    assert cli.main(["temu", "listed", "sizes", "dta0001", "--deliver", "ou_asker", "--detach"]) != 0
    assert "DTA0001 是地毯款：地毯规格图暂不支持" in capsys.readouterr().out
    assert len(spawned) == before
    # 新动销：卡片不等包、照发，规格图那一行写不支持，没有「规格图案」按钮，也不发压缩包
    when = iso(utcnow() - dt.timedelta(hours=1))
    event = {"code": "DTA0001", "store": COL_RUG, "firstOrderAt": when, "lastOrderAt": when, "saleDays": 1, "units": 1}
    digest.queue_first_sales(ctx, [event])
    fake.feishu_cards.clear()
    out = digest.flush_first_sales(ctx)
    card = next(c for c in fake.feishu_cards if c["header"]["title"]["content"] == "新动销｜DTA0001")
    assert "地毯规格图暂不支持" in card_text(card)
    assert "规格图案" not in {b["text"]["content"] for b in card_buttons(card)}
    assert (out["count"], out["packs"]) == (1, 0)
    # 对话框里要这一款：一张说明卡（是地毯款、不支持），不发压缩包
    sent = digest.send_pack(ctx, "DTA0001", targets=[{"key": "me", "to": ("open_id", "ou_me"), "name": ""}])
    assert sent["sent"] and sent["receivers"] == 1
    pack_card = fake.feishu_cards[-1]
    assert pack_card["header"]["title"]["content"] == "规格图案｜DTA0001"
    assert "是地毯款：地毯规格图暂不支持" in card_text(pack_card)


def test_custom_order_refuses_rug_code(home, fake, seed_image) -> None:
    _home(home)
    ctx, (source,) = _designs(home, seed_image)
    rug_id = _make_rug(ctx, source)
    # 领了号还没上架的地毯货号（store_listings）、上了架的都一样：直接回提示，不记单、不调 mooya
    with pytest.raises(StageError, match="DTA0001 是地毯款：地毯定制暂不支持"):
        custom_orders.make(ctx, "dta0001", "50x60", text="Emma", deliver_to="ou_me")
    _listed_row(ctx, "DTA0001", rug_id, "s1rug")
    with pytest.raises(StageError, match="地毯定制暂不支持"):
        custom_orders.make(ctx, "DTA0001", "40x50", text="Emma", deliver_to="ou_me")
    assert ctx.db.scalar("SELECT COUNT(*) FROM custom_orders") == 0
    assert not fake.mooya_edit_requests and not fake.mooya_fit_requests


# ---------------------------------------------------------------- 查款


def _scene_set(ctx, set_id: str, asset_id: str, *, preset: str = "pod_blanket") -> None:
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO scene_sets(set_id, asset_id, seed_id, status, preset, expected, actual, created_at, finished_at,"
            " updated_at) VALUES(?, ?, ?, 'done', ?, 10, 10, ?, ?, ?)",
            (set_id, asset_id, labels.seed_of(ctx, asset_id), preset, now, now, now),
        )


def test_lookup_knows_rug_codes(home, fake, seed_image) -> None:
    _home(home)
    ctx, (source,) = _designs(home, seed_image)
    rug_id = _make_rug(ctx, source)
    _listed_row(ctx, "DTA0001", rug_id, "s1rug")
    _scene_set(ctx, "SS0001", source)
    _scene_set(ctx, "SS0002", rug_id, preset="pod_rug")
    # 地毯货号（前缀纯字母）照样认、不分大小写
    assert lookup.is_token("DTA0001") and lookup.resolve(ctx, "查 dta0001") == {"kind": "code", "id": "DTA0001"}
    view = lookup.find(ctx, "dta0001")
    assert view["found"] and view["title"] == f"DTA0001｜{COL_RUG}"
    lines = view["lines"]
    assert "- 品类：地毯" in lines and "- 规格图：地毯规格图暂不支持" in lines
    assert f"- 素材：{labels.asset(ctx, rug_id)}（{labels.task(ctx, source)}）" in lines
    # 套图是 R 那一套，不是原图那一套
    (scene,) = [line for line in lines if line.startswith("- 套图：")]
    assert "SS0002" in scene and "SS0001" not in scene
    assert "规格图案" not in {label for label, _url, _kind in view["links"]}
    # 素材卡：原图写它扩出来的地毯款；地毯款写从哪张原图扩的
    assert f"- 地毯款：{labels.asset(ctx, rug_id)}（发 {rug_id} 看）" in lookup.find(ctx, source)["lines"]
    focus = lookup.asset_view(ctx, rug_id, focus="DTA0001")
    assert f"- 品类：地毯（从 {labels.asset(ctx, source)} 扩成 2:3）" in focus["lines"]
    assert any(line == f"- {COL_RUG}：DTA0001，订单没同步" for line in focus["lines"])


# ---------------------------------------------------------------- 仪表盘、汇总、下载确认


def test_dashboard_keeps_both_1st_stores_apart(home, fake, seed_image) -> None:
    _home(home)
    ctx, (listed_one, failed_one) = _designs(home, seed_image, 2)
    rug_listed = _make_rug(ctx, listed_one, code="DTA0001")
    rug_failed = _make_rug(ctx, failed_one, code="DTA0002")
    for asset_id, code in ((listed_one, "FLRP0001"), (failed_one, "FLRP0002")):
        stores.choose(ctx, asset_id, ["s1"], by=BY)
        _set_code(ctx, asset_id, "s1", code)
    now = now_iso()
    with ctx.db.tx() as conn:
        for asset_id in (listed_one, rug_listed):
            conn.execute("UPDATE store_listings SET state = 'listed', listed_at = ? WHERE asset_id = ?", (now, asset_id))
        for asset_id in (failed_one, rug_failed):
            conn.execute("UPDATE store_listings SET state = 'failed', last_error = '妙手报错' WHERE asset_id = ?", (asset_id,))
    rows = {(r["dim"], r["key"]): r for r in dashboard.metrics(ctx, dashboard.today(ctx))["rows"]}
    overall = rows[(dashboard.DIM_OVERALL, dashboard.KEY_ALL)]["values"]
    # 整体：毛毯计数不含地毯素材，地毯另记
    assert (overall["picked"], overall["rug_picked"]) == (2, 2)
    assert (overall["listed"], overall["rug_listed"]) == (1, 1)
    assert (overall["week_listed"], overall["total_listed"]) == (1, 1)
    # 店铺按 key 各一行：两家「1店」不互相覆盖（要人看那一条只带「1店」也对得回各自的店）
    blanket = rows[(dashboard.DIM_STORE, "s1")]
    carpet = rows[(dashboard.DIM_STORE, "s1rug")]
    assert (blanket["name"], carpet["name"]) == (COL_BLANKET, COL_RUG)
    for values in (blanket["values"], carpet["values"]):
        assert (values["picked"], values["listed"], values["total_listed"], values["alerts"]) == (2, 1, 1, 1)
        assert "rug_picked" not in values
    # 人员口径不变：毛毯、地毯都算给勾的人
    person = rows[(dashboard.DIM_PERSON, "ou_tester")]["values"]
    assert (person["picked"], person["listed"]) == (4, 2) and "rug_picked" not in person
    # 仪表盘：地毯店的选中卡叫「1店地毯选中」，合计分毛毯、地毯两张，上架段多一张地毯卡；组件不重叠
    blocks = dashboard.blocks(ctx)
    names = [b.name for b in blocks]
    assert names[1:5] == ["1店选中", "1店地毯选中", "今天毛毯选中（款）", "今天地毯选中（款）"]
    assert "地毯自动化上架（按选中日）" in names and len(names) == len(set(names))
    cells: set[tuple[int, int]] = set()
    for block in blocks:
        x, y, w, h = block.position
        assert x + w <= 12
        for cx in range(x, x + w):
            for cy in range(y, y + h):
                assert (cx, cy) not in cells, block.name
                cells.add((cx, cy))
    assert {"地毯选中", "地毯自动化上架（按选中日）"} <= set(dashboard.visible_for("overall"))
    assert "地毯选中" not in dashboard.visible_for("stores")


def test_dashboard_without_rug_stores_keeps_its_cards(home, fake) -> None:
    set_config(home, "temu", {"enabled": True, "stores": STORES[:1]})
    ctx = reopen(home)
    names = [b.name for b in dashboard.blocks(ctx)]
    assert names[1:3] == ["1店选中", "今天选中（款，交去做套图）"] and not [n for n in names if "地毯" in n]


def test_rug_row_download_can_be_confirmed(home, fake, seed_image) -> None:
    from podflow import downloads

    _home(home, temu=False)
    ctx, (source,) = _designs(home, seed_image)
    rug_id = _make_rug(ctx, source, keys=())
    _scene_set(ctx, "SS0009", rug_id, preset="pod_rug")
    found = downloads.items(ctx, [rug_id])
    assert found[rug_id]["ready"] and found[rug_id]["set"]["set_id"] == "SS0009"
    assert found[rug_id]["seed_id"] == "S01"
    out = downloads.confirm(ctx, [rug_id], by=BY, source="chat", roll=False)
    assert out["confirmed"] == [rug_id] and out["rejected"] == []
    assert downloads.items(ctx, [rug_id])[rug_id]["confirmed"]


def test_daily_sales_merges_rug_store_into_its_shop(home, fake) -> None:
    from podflow import daily_sales
    from test_daily_sales import _setup as _sales_setup

    _sales_setup(home, fake)
    set_config(home, "temu.enabled", True)
    set_config(home, "temu.stores", STORES)
    ctx = reopen(home)
    day = "2026-11-13"

    def store_item(key: str, label: str, column: str, units: int) -> dict:
        return {"key": key, "label": label, "column": column, "shopId": "17356855", "units": units, "orders": units,
                "activeCodes": 1, "newCodes": 0, "unmatchedUnits": 0, "unmatchedOrders": 0}

    fake.temu_sales[("ai_temu_deerflow", day)] = {
        "date": day,
        "ordersSyncedAt": f"{day}T23:59:00Z",
        "complete": True,
        # 先到的是地毯店：合成的那一行仍用毛毯店的名字
        "stores": [store_item("s1rug", "1店", COL_RUG, 2), store_item("s1", "1店", COL_BLANKET, 3)],
        "codes": [
            {"code": "FLRP0001", "store": "s1", "label": "1店", "units": 3, "orders": 3, "isNew": False, "unitsTotal": 9},
            {"code": "DTA0001", "store": "s1rug", "label": "1店", "units": 2, "orders": 2, "isNew": True, "unitsTotal": 2},
        ],
    }
    fake.temu_sales[("ai_temu", day)] = {"date": day, "ordersSyncedAt": f"{day}T23:59:00Z", "complete": True, "stores": [], "codes": []}
    data = daily_sales.fetch(ctx, day)
    (shop,) = data["stores"]
    assert (shop["label"], shop["name"], shop["units"]) == ("1店", f"{COL_BLANKET}（含地毯）", 5)
    codes = {c["code"]: c for c in data["codes"]}
    assert codes["DTA0001"].get("rug") and not codes["FLRP0001"].get("rug")
    assert "DTA0001 1店 地毯" in daily_sales._code_line(1, codes["DTA0001"])
    assert "FLRP0001 1店：" in daily_sales._code_line(2, codes["FLRP0001"])


def test_todo_lists_rug_pending_apart(ctx) -> None:
    from podflow.util import canonical_json, sha256_text

    tasks = [
        {"seed_id": "S01", "name": "森林", "counts": {"pending_selection": 3, "rug_pending": 2}},
        {"seed_id": "S02", "name": "", "counts": {"pending_selection": 0, "rug_pending": 4}},
    ]
    todo = digest.todo_items(ctx, kinds=["pick"], task_list=tasks)
    # 待挑选只算毛毯候选表；地毯候选表的待选另起一段
    assert [(p["seed_id"], p["pending"]) for p in todo["pick"]] == [("S01", 3)]
    assert [(p["seed_id"], p["pending"]) for p in todo["rug_pick"]] == [("S02", 4), ("S01", 2)]
    assert todo["count"] == 3
    lines = digest._todo_lines(todo, bold=False)
    assert "待挑选 1 个任务 · 3 张" in lines and "地毯待挑选 2 个任务 · 6 张" in lines
    assert "- S02：4 张" in lines
    # 没有地毯待选：和以前一样（不多一段，签名也不变）
    plain = digest.todo_items(ctx, kinds=["pick"], task_list=[{**tasks[0], "counts": {"pending_selection": 3}}])
    assert plain["rug_pick"] == [] and not [line for line in digest._todo_lines(plain) if "地毯" in line]
    old = sha256_text(
        canonical_json({"pick": [["S01", 3]], "download": [], "parked": [], "listing": []})
    )[:16]
    assert plain["signature"] == old
