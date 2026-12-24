# Changelog

本文件格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [5.8.0] - 2026-12-24

### Added

- **总览图缩放/平移交互**（`MultiLineChart`）：在图上点一下激活后，滚轮以光标所在日期为锚点缩放横轴范围
  （大区间曲线被压成一团时用于展开查看；最少 6 个点，放大到全量自动复位），按住左键拖动平移，双击复位；
  缩放窗口按日期保存，快照刷新（日期不变）时保持不跳回全量；激活/缩放时图内右上角显示状态与操作提示；
  点数不足 3 个（单日等）不显示缩放提示。
- **「比较」模式与单选切换**（价格变化窗口）：模型筹码默认单选——点击模型直接切换为该模型（替换而非叠加）；
  模型后的「比较」按钮点亮后进入比较模式，点击模型为多选叠加（最多 6 个，再点取消；逐个取消到空自动退出）；
  关闭「比较」时多选折叠为最先选中的单模型；点「全部模型」清空选择并退出比较模式；
  模型曲线颜色按可比模型列表固定，与排名条一致；少于 2 个可比模型时「比较」按钮禁用。
- **趋势拟合曲线**：`compute_trend()`（LOWESS 风格局部加权线性回归，tricube 权重、窗口取最近
  `max(5, ceil(有效点数×28%))` 个有效点、至少 4 个有效点、只在首末有效日之间取值不外推、常数序列不抖、
  非负输入截断为非负）；最近点用单调滑窗选择，跨度超过 240 天时等距抽 240 个锚点拟合后线性插值，
  约 9860 天区间 0.2s 级返回，并按序列数值缓存趋势结果（同一数据刷新快照不重复拟合）；总览图右上角「趋势」按钮，点亮后叠加虚线趋势（可跨过内部无数据日，
  缩放到纯缺口的可见窗口时趋势仍绘制），有效日不足 4 天时按钮禁用并说明；图例显示「┄ 趋势（拟合）」，
  悬停气泡追加「趋势 · 模型」数值。
- **使用报告（仅手动生成、生成后冻结）**：`build_usage_report(snap, keys)` 纯函数与 `UsageReportWindow`：
  价格变化窗口工具栏新增「生成使用报告」按钮，按当前总览日期范围立即统计并打开独立子窗口——
  结论句 + 6 张 KPI（活跃天数 / 总请求 / 总 Tokens / 总积分 / 平台折算金额 / 最长连续使用）、
  8 张奖项卡（最常用模型、单日最高积分、单日最低积分（有积分日，0 积分活跃日不参与）、单日最多 Tokens、
  单日最贵、单日最长使用跨度、最活跃时段（有积分按积分峰值；全区间无积分时如实改为按请求并标注）、
  最长连续使用）、模型偏好请求份额条、单日积分 Top 3、0–23 时时段分布柱状图（同上按积分/按请求）、
  最早/最晚请求时刻；估算模式（`--all-models`）生成的金额在报告头部显示「含估算 N 次」角标；
  报告冻结于点击时刻，不随看板刷新变化，再次点击按最新数据重新生成；空区间只提示不打开；
  关闭价格窗口时报告窗口一并关闭。
- **核心每日时间边界留档**：`Snapshot.day_bounds`（日期 → `first_ts/last_ts/requests/tokens`，全部记录含未定价/本地部署），
  供单日使用跨度、最早/最晚请求、连续使用天数等统计。
- 测试：`tests/test_model_view.py` 新增 7 项（day_bounds 与使用报告统计逐项核对、趋势拟合/抗过拟合/非负截断/
  长区间性能、纯缺口窗口只绘趋势、图表缩放/平移/复位/按日期保持、趋势按钮与单选/比较逻辑、
  报告冻结与生命周期、零积分活跃日与按请求回退），合计 132 项。

### Changed

- 价格变化窗口提示文案与图例区分「单选模式 / 比较模式」；趋势开启时悬停提示追加趋势行；
  底部模型对比排名条在未选中模型的颜色统一为 `DIM_BAR`。
- 版本号 5.8.0（`VERSION`、`pyproject.toml`、`version_info.txt`、安装器与文档同步）；重拍/新增文档截图
  （`price-change-trend.png`、`price-change-zoom.png`、`usage-report.png` 等）。

### Fixed

- 价格变化窗口 `reject()` 以 `close()` 实现会与 `QDialog.closeEvent` 默认调用 `reject()` 递归，
  Esc 后窗口引用已清理但界面仍可见；改为统一 `_notify_closed()` + `_close_children()` 后走
  `super().reject()` / `super().closeEvent()`，Esc 与关闭按钮均真正隐藏并清理报告窗口与日期弹层。
- 使用报告模型偏好条在行数较少时按固定高度绘制，4 个模型不再被折叠成「… 另有 N 个」。
- 趋势拟合在长区间由逐日全量排序（约 9860 天 16s）改为滑窗 + 240 锚点抽样后即时返回；
  陡降末端不再拟合出负金额（非负截断 + 绘图裁剪）；缩放到纯缺口窗口（真实值全空但趋势有拟合值）不再显示空态。
- 全区间无积分记录时「最活跃时段」不再把请求峰值标成积分峰值：`peak_hour_credit` 置空，奖项与时段图
  如实改为「按请求」展示；「单日最低积分（有使用日）」更名「有积分日」与统计口径、文档一致；
  移除报告测算了但未使用的死字段；`UsageReportWindow` 时段索引补 `< 24` 防御。
- 使用报告补充「含估算 N 次」角标（`estimated_requests`），估算模式下不再无标注展示估算金额。

## [5.7.0] - 2026-12-24

### Added

- **模型视图（全部模型 / 单模型）**：主界面工具栏新增「模型视图」下拉，可在「全部模型」与单个规范模型间切换；
  选中单模型后 KPI 六卡、主图、任务表、近 7 日迷你柱、任务详情窗口与导出全部只统计该模型，无需重扫日志。
  别名归并到同一规范模型（`deepseek-v4.1-flash` / `deepseek-flash` / `fast-model` → `deepseek-flash`，
  `hy4-free` / `hy4-flash-free` → `hy4-flash`）；未定价与本地部署模型同样可单独查看：
  单模型视图的用量（请求、输入/输出/总 Token、命中率、峰谷、积分）按该模型全部记录统计，
  费用仍只折算已定价记录（未定价模型费用列「未定价」、每 100 积分平台金额 `—`；本地部署 ¥0、
  仅统计 `tokens_local`；开启「未定价按 Flash 估算」时显示估算费用并保留 estimated 计数）。
- **价格变化窗口**：主界面「日期范围」旁新增「价格变化」入口，打开独立窗口：
  - 主图（占据最大版区、最醒目）：按日展示 **100 积分折算金额（元/日）= 当日平台折算金额 ÷ 当日积分 × 100**
    （仅平台口径；当日无积分记录留空为断点、不补零）；横轴日期、纵轴元/日，单序列带渐变面积、多模型多折线；
  - 配套图表：每日积分消耗、每日平台折算金额、模型对比（区间平均 100 积分折算金额排名条）；
  - KPI：区间平均 / 最高单日 / 最低单日 / 区间平台折算金额；可切换时间预设与自定义日期范围（双月日历），
    可点选「全部模型」或最多 6 个可比模型对比（需同时有平台积分与平台折算金额、且非估算；`--all-models`
    估算出的条目与未定价/本地部署模型不参与，并在筹码提示中列明），随主看板实时刷新。
- **核心单模型留档**：`Snapshot` 新增 `model_daily_total`、`model_daily_by_session`、
  `model_hourly_by_day`、`model_hourly_by_session_day`、`sub_model_daily`（单模型日/小时/会话/子 agent 桶），
  按规范模型名预聚合；计费字段与 `daily_total` 逐字段可求和还原，另记 `all_*`（全部记录的真实用量）与
  `estimated`；`new_model_bucket()`、`credit_value_per_100()`（零/负/非有限平台金额返回 `None`）统一口径。
- **导出、CLI 与报表**：`collect()` 支持 `args.model_filter`（规范模型过滤，别名自动归一，占用 messageId 前过滤），
  CLI 新增 `--model-filter MODEL`；过滤为未定价模型时，报表/CSV/JSON 的用量字段（请求、输入/输出/总 Token、
  命中率、峰谷）按全部记录统计、费用不折算，与 GUI 模型视图一致；GUI 导出按当前模型视图重新采集
  （CSV 仅该模型会话、JSON 新增 `model_filter`）；指定过滤时 CLI 报表输出「模型视图」行。
- **GUI 基础组件**：多序列折线图 `MultiLineChart`（断点、孤立有效日绘为圆点、悬停逐序列气泡、单日多序列错行标值）、
  横向排名条 `RankBars`、自动换行筹码布局 `FlowLayout`/`FlowHost`；GUI 参数解析抽为 `build_parser()`。
- 测试：新增 `tests/test_model_view.py` 15 项（模型留档与全量一致、过滤器/别名/重复 messageId/CLI 与导出、
  未定价模型过滤与导出/GUI 同口径及 JSON 各聚合层一致、模型视图 KPI/图表/表格/迷你柱与未定价/本地/估算分支、
  详情窗口跟随与子 agent 单模型明细、导出过滤、价格变化窗口聚合/多模型对比/自定义与单日/空区间/无数据日断点/
  无 eligible 模型/混合日无有效值/实时推送/上限/生命周期与 Esc、折线图像素级孤立点/单日多序列/悬停映射），合计 125 项。

### Fixed

- `MultiLineChart` 长区间（>48 点）孤立有效日因不连线而不可见、单日多序列标值重叠、点数多于像素时悬停索引错位。
- 价格变化窗口：区间总额同时有金额与积分、但没有任何一天两者兼备时 `max([])` 崩溃（改为按无数据处理，展示 `—`）。
- 价格变化窗口 Esc（`reject()`）不走 `closeEvent` 导致 `closed` 未发出、主窗口持有隐藏实例；改为 `reject()` 走 `close()` 并每次打开重新推快照。
- 价格变化窗口在没有任何可比模型时首次不创建「全部模型」筹码（`_chip_sig` 初值与空元组相等）；初值改 `None`。
- 估算模式（未定价按 Flash 估算）条目被误纳入价格对比；`eligible` 增加 `estimated == 0` 条件，并在筹码提示写明「非 Flash 估算」。
- 未定价模型在 `--model-filter`/导出中的请求与 Token 曾为 0（与界面模型视图不一致）；过滤时用量按全部记录统计、费用不折算，
  且 `daily` / `daily_by_session` / `hourly_by_day` / `hourly_by_session_day` 同步补齐流量（费用 0），
  JSON 的 `total` / `sessions` / `daily` / `hourly_by_day` 各聚合层一致；报表头改「纳入统计」。
- `credit_value_per_100` 对 NaN/Inf 与 `cost_wb <= 0` 返回 `None`，避免把未定价当成 0 元或让 `axis_scale` 崩溃。
- 详情窗口子 agent 明细的「模型」列改用 `all_models`（未定价模型子 agent 不再显示 `—`）；详情空态与表格提示去重；
  模型视图下子 agent/详情对旧快照缺字段访问统一加 `getattr` 兜底。

### Changed

- 模型简称补全并对易混淆模型区分（`GLM-5.3` 与 `GLM-5.3 Flash`、`GLM-5.4`、`Kimi K3.2`、`MiniMax M4`、
  `Hy4 Flash`、`Hy4.1 Flash（未定价）` 等）。
- 版本号 5.7.0（`VERSION`、`pyproject.toml`、`version_info.txt`、安装器与文档同步）。

## [5.6.0] - 2026-12-24

### Added

- **多厂商动态计价**：按每条记录的实际模型取对应厂商官方价（缓存命中 / 未命中 / 输出，元/百万 tokens），
  取代原「只按 DeepSeek Flash 价、其余模型不计费」的写死口径。内置价表覆盖 DeepSeek（`deepseek-flash`、
  `deepseek-v4-pro`）、智谱（`glm-5.3-flash` 等）、Kimi（`kimi-k3.2-flash`）、MiniMax（M4 / M3.1-Flash）、
  腾讯混元（`hy4-flash`、`hy4`、`hy3`）。仅 DeepSeek 分峰谷价，仅 Kimi 含缓存写入（5min/1h）。
- **手动「更新定价」按钮 / CLI `--update-pricing`**：并发拉取 DeepSeek、智谱、Kimi、MiniMax、腾讯混元
  官方定价页，逐家校验后成功厂商整体替换价表、失败厂商沿用旧值；缓存写入
  `%LOCALAPPDATA%\WorkBuddyTokenCost\pricing_cache.json`，不写入 `~/.workbuddy`。仅手动触发，
  移除 GUI/CLI 的自动定时拉价；`--offline` 禁用更新按钮并只用内置价表。
- **平台 / 自付 API / 本地部署三口径**：读取 `~/.workbuddy/models.json`（不读取 apiKey），公网自定义端点
  按自付 API 计入 `cost_api`，回环/私网端点识别为本地部署（成本 ¥0、仅统计 `tokens_local`）。消费金额卡
  开关扩为「全部调用 / 仅平台 / 自付 API」三态，主图、任务表、详情窗口同步。
- **中途换模型逐条计价**：同会话混用模型、子 agent 使用其他模型均按各记录自身模型与时间戳计费，
  日/时/会话桶与子 agent 按日桶全部新增 `cost_api`、`tokens_api`、`tokens_local`。
- **导出与报表**：CSV 末尾新增 `cost_api_cny`、`tokens_api`、`tokens_local`；JSON 新增
  `price_book_cny_per_million`、`unpriced_models`、`estimated_models`、`cost_api` 等字段；
  CLI 报表分别列出平台调用、自付 API、本地部署 tokens 与未定价模型。
- 测试：新增 `tests/test_pricing.py`（动态计价、混用模型、本机/自付分离、五家解析器夹具、缓存刷新回退、CLI）
  与 `tests/test_pricing_gui.py`（更新定价按钮、离线禁用、三态口径与详情联动）。

### Changed

- 模型别名归一：`deepseek-v4.1-flash` / `deepseek-v4-flash` / `fast-model` → `deepseek-flash`；
  `hy4-free`、`hy4-flash-free` → `hy4-flash`；`hy4.1-flash-free` 因官方页暂无独立报价保持未定价并标注。
- `--all-models`（GUI「未定价模型按 Flash 估算」）仅作为未定价模型的兜底估算；`--include-pro` 与
  `--price-refresh` 保留参数兼容但不再生效。
- GUI 顶部第二行「模型范围」改为「计价范围」（按模型动态计价 / 未定价模型按 Flash 估算）；状态栏与右上角
  显示价表来源、更新时间与模型数。

### Fixed

- 修复 `test_historical_single_day_shows_hourly_chart` 依赖「今天减 5 天必为工作日」的日期脆弱断言
  （周末全闲时导致金额阈值失败），改为金额下限 + 请求数断言。
- GUI 测试中仅未定价模型的场景改用未知模型，金额口径断言适配三态切换。

## [5.5.0] - 2026-12-21

### Added

- **任意单日分时视图**：在日期范围选择器中选中任意单日（含历史日期，或 `--since`/`--until`
  为同一天）时，主看板主图自动切换为该日 00:00–23:59 的 24 小时柱状图，指标切换、配色、
  坐标轴、悬停气泡、金额口径与「今天」维度完全一致；多日区间与「全部」仍按天/周/月/年展示。
- **全量分时留档**（`Snapshot.hourly_total_by_day` / `hourly_by_session_day` /
  `all_hourly_by_session_day`）：扫描时为每个自然日保留小时桶，单日视图直接读取，无需重扫；
  当天视图字段 `hourly_total` / `hourly_by_session` / `all_hourly_by_session` 继续保留并
  引用当日留档，保持兼容。
- 任务详情窗口同步支持单日分时：主图、请求/Tokens 子图、`分时明细` 表、KPI 平均值与子 agent
  明细全部按该日 24 小时口径计算；明细/子 agent 切换标签在单日时显示「分时明细」。
- 导出 JSON 新增 `hourly_by_day`（按自然日、24 小时桶，小时键为字符串），单日导出即含该日
  完整分时数据；`hourly_today` 保留。

### Changed

- 区间提示与明细标题在单日时标注「按小时」：工具栏当前区间提示、日期范围按钮悬停、日历弹层
  摘要「共 1 天 · 按小时」、任务表提示与详情窗口区间提示同步更新。
- 版本号 5.5.0（`VERSION`、`pyproject.toml`、`version_info.txt`、安装器与文档同步）。

## [5.4.0] - 2026-12-19

### Added

- **任意日期范围**：时间维度新增「日期范围」按钮与双月日历弹层，可任选起止日期
  （含首尾、北京时间自然日，2000-01-01 至今天）；支持「近 14 天 / 本月 / 上月 / 今年」
  快捷跨度、翻月、区间悬停预览、置灰未来日期、Enter 应用 / Esc 取消。自定义生效时
  按钮高亮显示起止日期，KPI、主图、任务表、任务详情窗口、子 agent 明细与导出全部联动。
  超长区间（>120 天）主图/详情图自动按周→月→年聚合（点数封顶约 120），KPI 与明细仍按
  完整区间统计。
- **子 agent 按日留档**（`Snapshot.sub_daily`）：详情窗口「子 agent」明细、主表子 agent
  数量与悬停明细按所选区间精确聚合，不再借用子 agent 全期累计。
- GUI 新增 `--since` / `--until` 启动参数（须成对提供，格式错误或起始晚于结束返回码 2）。
- 导出 JSON 新增 `since` / `until` 边界；CLI 报表新增「统计区间」行与起止顺序校验
  （`parse_date_bounds()`）。

### Changed

- 顶部筛选条改为两行布局，容纳日期范围按钮与「当前区间 / 天数」提示；最小窗口高度 740。
- GUI 导出 CSV/JSON 改为按当前所选时间区间重新采集，导出内容与界面口径一致；
  菜单文案明确为「导出当前范围…」。
- 跨年区间的主图/详情 X 轴标签自动带年份（`YY/MM/DD`）；子 agent 明细费用列跟随
  「全部调用 / 仅 WB」金额口径。
- 版本号 5.4.0（`VERSION`、`pyproject.toml`、`version_info.txt`、安装器与文档同步）。

### Fixed

- 详情窗口继承主看板范围时，若当前区间（含旧的自定义区间）内该任务有数据，不再被
  自动切换到近 30 天 / 全部。
- 自定义单日区间与「今天」预设的按小时展示区分明确；无数据日期在图上补零，在明细表
  与 JSON 日桶中不生成空记录。

## [5.3.0] - 2026-12-03

### Added

- **金额双口径**：消费金额卡（主界面与任务详情）新增口径开关，在「全部调用」与
  「仅 WorkBuddy」之间切换。前者含 `custom-local:` 自付 API 的折算金额，后者只算平台
  计费调用，与积分同源；切换会同步主图、任务表费用列与详情窗口。
- **积分效率卡**：KPI 行新增第六格，显示当前区间「每 100 积分换到的 token」与
  「对应的平台金额」，随区间和刷新实时更新。
- 导出与报表：CSV 增加 `cost_wb_cny`；CLI 合计行给出「其中平台调用」金额与自付 API 差额。

### Changed

- 主界面 KPI 行从 5 张卡扩到 6 张（消费/请求/Tokens/命中率/积分/每 100 积分）。

## [5.2.1] - 2026-12-02

### Docs

- 说明「没有积分记录」的真实来源：`requestModelId` 以 `custom-local:` 开头的自定义端点请求
  不经过平台计费，因此没有 `credit` 字段；并提示这类请求仍会按模型名折算进费用列。

### Fixed

- 积分在主页面看不到：KPI 行从 4 张卡扩到 5 张，新增固定的「积分」卡（与详情页一致），
  不再依赖切换图表指标才能看到；第一张卡恢复为固定的「消费金额」。
- KPI 说明行改为自绘省略标签，5 张卡并排时超长文案不再溢出卡片边界（悬停可看全文）。

## [5.2.0] - 2026-12-02

### Added

- **积分口径**：读取 `providerData.rawUsage.credit`，按会话/日/小时统计平台实际扣减的积分；
  主图新增第四个指标「积分」，第一张 KPI 卡随指标在「消费金额 / 积分消耗」之间切换，
  任务表与详情明细新增「积分」列。积分含全部模型的实际扣减（与只计 Flash 的费用口径不同）。
- 缺少 `credit` 字段的历史记录（2026-10 之前的 `deepseek-flash`）：表格显示 `—`，
  部分缺失显示 `数字*` 并在悬停提示条数，不参与合计。
- CSV/JSON 导出新增 `credits`、`credit_records`、`no_credit_records`；CLI 报表新增积分列与合计行。

### Changed

- 版本号 5.2.0（`VERSION`、`pyproject.toml`、`version_info.txt`、安装器与文档同步）。

## [5.1.0] - 2026-11-28

### Added

- **子 agent 用量归集**：会话自己拉起的团队成员（`<会话>/subagents/agent-*.jsonl`）
  的 token 与费用并入所属会话，修复了此前子 agent 用量完全不计入统计的问题。
  主表新增“子 agent”列，详情窗口可在“逐日明细 / 子 agent”之间切换。
- **模型标注**：每个会话记录实际使用过的全部模型及各自请求数、token 数；出现
  hy3 / hy4-free / glm-5.3-flash / v4-pro 等非 Flash 模型时在表格里高亮标注，
  只标注、不单独计费。CLI 报表增加 * 标记与“其他模型”汇总行。
- 文件级扫描缓存：按 (mtime, size) 复用解析结果，全量重扫从 3.9s 降到 0.22s，
  子 agent 数据量翻倍后仍能保持 3 秒刷新。
- CSV / JSON 导出新增 `sub_agents`、`sub_requests`、`sub_tokens`、`sub_cost_cny`、
  `all_models`、`subagents_detail` 字段。

### Changed

- 只使用非 Flash 模型的会话不再从列表里消失，而是以 0 元 + 模型标注的形式展示；
  详情页的三个图表在"全为未计费用量"时给出明确说明，不再画空坐标轴。
- README 明确：非 Flash 模型默认只统计用量、不折算金额；`--all-models` 才是估算模式。

### Fixed

- `--list` 在只有未计费模型的会话上 `IndexError` 崩溃（5.1.0 引入）。
- `--since/--until` 过滤时，区间外记录会先占用 `messageId`，导致区间内同 id 的子 agent
  用量被静默丢弃。
- 子 agent 计数按区间过滤、明细却展示全量，两者口径不一致；现在表格 tooltip、详情
  子 agent 表与页脚统计统一按区间过滤。
- 主线程切换筛选条件时，扫描线程可能读到半更新的 `args`；改为每轮扫描使用参数快照。
- 缓存键未区分"是否读取子 agent 标签"，极端情况下可能复用错误的解析结果。

## [5.0.1] - 2026-11-25

开源前的整理与加固版本。功能与 5.0.0 一致，不改变计价口径。

### Added

- `installer/`：按用户安装的 PowerShell 安装/卸载程序，含快捷方式、卸载注册项、
  可选 PATH、SHA256 校验与路径安全护栏。
- `tests/`：23 项单元测试，覆盖记录解析、峰谷判定、聚合、导出与资源路径。
- `docs/AUDIT.md`、`docs/SECURITY-AUDIT.md`、`docs/REPOSITORY.md`、`docs/INSTALL.md`。
- `scripts/make_demo_data.py`：生成合成数据，用于截图与手工测试。
- `pyproject.toml`、`requirements*.txt`、`.gitignore`、`.gitattributes`、CI/Release 工作流。
- `build.cmd`：绕过执行策略的构建包装，双击即可。
- Windows 版本资源（`version_info.txt`），资源管理器可显示文件版本。

### Changed

- 版本号改为单一来源：GUI 直接读取 `token_cost.VERSION`。
- 图标与预览图移入 `assets/`，打包配置同步更新。
- `build.ps1` 统一构建、校验和与 Release zip。
- 关闭 UPX 压缩，降低杀毒软件误报概率。

### Fixed

- 相对路径 `--root demo-data` 时 SQLite URI 构造失败（`as_uri()` 不接受相对路径），
  导致会话标题回退到 jsonl；现在统一 `resolve()`。
- 定价页请求增加状态码、Content-Type 与 4 MiB 响应上限校验；UA 改为标识应用自身。
- 删除未使用的方法与赋值：`ElidedLabel.fullText`、`Segmented.value`、重复的
  `empty_text` 赋值；`pause_btn` 补上 `setCheckable(True)`，暂停状态可见。
- 删除 `icon_concepts.py` 中未使用的 `math` 导入。
- 图标脚本不再硬编码 `C:/Windows/Fonts/...`，增加跨平台字体回退。
- 移除指向 `dist/` 的 `watch.cmd`，替换为可用的 `scripts/run-dev.cmd`。

### Security

- 仓库不再包含带真实会话标题的截图；文档截图由合成数据生成。
- `.workbuddy/`、`assets/design/`、`dist/`、`build*/` 等加入忽略清单。
- 依赖审计：PySide6-Essentials 6.12.0 及其 13 个构建期依赖未发现已知漏洞。

## [5.0.0] - 2026-11-13

### Added

- 深色数据看板：4 张 KPI 卡、可切换指标的柱状/面积图、任务明细表。
- 点击任务行打开独立图表窗口（今天按小时、历史按天）。
- 时间维度（今天/近 7 天/近 30 天/全部）、模型范围、峰谷模式、标题搜索。
- CSV / JSON 导出，JSON 含每日与当天分时聚合。

### Changed

- 数据层新增 `today`、`hourly_total`、`hourly_by_session` 桶；日桶补齐命中/峰谷字段。
- 界面不再依赖第三方图表库，图表由 QPainter 自绘。

## [4.0.0] - 2026-11-13

### Added

- 首个 Qt6 图形界面版本，替代命令行窗口作为默认交互方式。
- 后台线程扫描、实时刷新、置顶、暂停、导出菜单。

## [3.0.0] - 2026-11-12

### Changed

- 命令行版默认进入实时刷新模式，`--once` 保留一次性报表。

## [2.0.0] - 2026-11-12

### Added

- 应用图标与打包配置；GUI/CLI 双可执行文件。

## [1.0.0] - 2026-11-12

### Added

- 首个版本：扫描 `~/.workbuddy` 会话日志，按 DeepSeek 峰谷价统计 token 费用。
