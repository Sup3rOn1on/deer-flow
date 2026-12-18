# 进度：POD 地毯（pod-rug）

[Last Updated: 2026-12-18]

## 当前阶段

- 三路落码已合并、全量测试过（worktree `/work/deerflow/deer-flow-rug`，分支 `feat/pod-rug-category-willthefabulous-20261218`）；待推分支开 PR，等 mooya 先上 5175 后再上线。
- 线上主目录就在 `main` 的 `eac6d1d3`（= 本分支基线，pod-blanket 和 fork 目录没有未提交改动）：上线 = 合 PR 后主目录 `git pull --ff-only`，代码不用三方合并；线上 `podflow.yaml` 仍要手工合并，记进 `.pod-temu-NOTE.md`。

## 已完成

- 2026-12-17 用户定口径（见 README「目标」）。
- 2026-12-18 飞书探针（应用自己的临时多维表格，跑完删表）：三种公式写法（`NOT(ISBLANK())` / `!=""` / 枚举选项）都给出正确店铺键，空选款结果的行为空；v3 画册筛选 `contains` 生效，读回 `intersects`，筛出的行正确。应用没有删整本多维表格的权限（要 `drive:drive`），程序自己空间里留了一本空的「POD 公式探针（可删）」。
- 2026-12-18 用户定：扩图摆法 fit（mooya test-run `20261218-rug-outpaint-probe` 两种摆法留白合规都是 7/8）；前缀 DTA…DTF；2–6 店借 1 店地毯样板（mooya `shop_entry_from`）、申报价与发货天数同 1 店。
- 2026-12-18 核心（`7a4faddd`）：新表、店铺品类、`rug.py`、裂变侧排除地毯素材。
- 2026-12-18 三路并行落码：地毯候选表与地毯选款（`rug_tables.py` 等，新测试 10 条）、扩图后台与地毯款落地（`rug_canvas.py` 等，15 条）、下游（「选中的款」「已上架的款」品类、规格图 / 定制兜底、查款、仪表盘、称呼，17 条）；网关「加地毯表」与毛毯 / 地毯两个选款表链接。
- 2026-12-18 合并时定 / 改（README 已同步）：扩图端点回 502 + JSON 错误记次数（网关层 502 仍不记）；去掉没有调用方的 `rug_canvas.dismiss` 与「已清出」结论；交付包带地毯款（以合并后的 `scenes.approved_assets` 为准，下游那一路在隔离副本里看不到这处改动）；「已上架的款」人改地毯标题改用 `title_sync.save_human_title`；对话里要地毯货号的规格图当场拒（`cli._require_listed`）；`listing` / `ui.originals` / 套图压缩包设计图名改用 `labels.asset`（带「（地毯）」）。
- 2026-12-18 验证：
  - SQLite 全量：4 路并行，338 + 286 + 299 + 297 = **1220 passed**，退出码都是 0（约 34 分钟）。
  - Postgres 模式（`pod_blanket_test`；网关镜像一次性容器，代码只读挂载、借网关网络、`flock` 防并发、连接串不是测试库就不跑）：3 个地毯测试文件 + `test_maintenance_purge` / `test_job_redo` / `test_tasks` / `test_shelf` / `test_dashboard` / `test_feishu_table` / `test_store_boards` / `test_scenes`，**168 passed**（42 分 47 秒）。
  - 网关 `backend/tests/test_channels_fork_pod.py`：**162 passed**（新加 `test_rug_add_*` 与两段链接断言；宿主机 venv 的 langgraph 太旧，用网关镜像起一次性容器、网关 venv 只读挂载、断网跑）。
  - ruff：全部改过的 Python 文件 `All checks passed!`；`pod_cards.py` 与网关测试 `ruff format --check` 干净。

## 下一步

1. 推分支、按模板开 PR（不合并）。
2. mooya PR #17 合并后上 5175（`deploy.sh internal hot`）；`ai_temu_deerflow` 写地毯店铺行 `s1rug`…`s6rug`（生产库，等用户确认）。
3. 线上 `podflow.yaml`：`temu.stores` 加 6 家地毯店、`mooya.preset_rug`、`table.book_limits.day_blocks: 220`，先不开 `rug.enabled`；合 PR、主目录 pull；`podctl doctor` 看「POD 地毯」几项。
4. 打开 `rug.enabled`；每家地毯店先 `publish=box` 上一款、在妙手核对，再改全自动。

## 阻塞项

- 用户：确认 mooya 生产库店铺行与 5175 部署时间；确认 deer-flow 上线时间（`skills/` 改动对线上立刻生效）。
- mooya：PR #17 合并、上 5175。

## 待手测

- 新任务两张表；两张表的「N店已选」带另一品类的标签；勾地毯店 5 分钟后扩图 → 地毯款进「选中的款」（品类列、「地毯」视图）→ 地毯套图 → 1 店 box 进采集箱核对（地毯标题规则、样板商品资料、店铺入口是本店的）。
- 老任务「加地毯表」按钮 / `table rug-add`；地毯表「选款完成」；取消地毯店勾的三种情况（犹豫期里、去掉一家、一家不剩）；扩图在途挡归档、调出。
- 「地毯候选表模板」画册封面设一次（`podctl table galleries` 列着）。
- 对话里「规格图 DTA0001」当场回不支持；新动销卡片写「地毯规格图暂不支持」；定制遇到地毯货号回提示。
- 仪表盘「地毯选中」「地毯自动化上架」两列；「已上架的款」品类列；交付包里地毯款的文件夹带「（地毯）」。
