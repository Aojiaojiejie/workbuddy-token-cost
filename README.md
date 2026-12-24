# WorkBuddy Token 费用看板

读取本机 WorkBuddy 的会话日志，按每条记录实际使用的模型与对应厂商官方定价，把 token 用量折算成人民币费用，
提供深色图形看板与命令行报表。**只读本地文件，不登录、不上传、不修改任何 WorkBuddy 数据。**

![费用看板](docs/images/dashboard.png)

![日期范围选择](docs/images/date-range-picker.png)

![单日分时视图](docs/images/dashboard-single-day.png)

![模型视图](docs/images/model-view.png)

![价格变化窗口](docs/images/price-change.png)

![价格变化窗口 · 多模型对比](docs/images/price-change-compare.png)

![价格变化窗口 · 趋势拟合](docs/images/price-change-trend.png)

![使用报告](docs/images/usage-report.png)

> 非官方工具，与 WorkBuddy、DeepSeek 无隶属或背书关系。费用为估算值，最终以官方账单为准。
>
> **适用范围与计价口径**：价表只取模型厂商官方定价页（DeepSeek、智谱、Kimi、MiniMax、腾讯混元），
> 不采用第三方部署商或聚合平台的价格。内置价表覆盖日志中常见的 Flash / Pro / GLM / Kimi / Hy 模型；
> 可在界面点击「更新定价」或 CLI 传 `--update-pricing` 手动联网拉取最新官方价格（不会自动联网）。
> 官方页暂未覆盖的型号（如 `hy4.1-flash-free`）仍照常统计 token 与积分并明确标注为未定价，不折算金额；
> 需要估算时可选用「未定价模型按 Flash 估算」。
>
> WorkBuddy 本身按**积分**计费，并不直接按 API 单价扣费。这里的人民币数字是把 token
> 折算成等效 API 成本，用于横向比较和用量感知，不是你的实际支出，也不对应任何账单。
> 定价与用量数据仅供参考。

## 功能特性

- **只读采集**：解析 `~/.workbuddy/projects/*/*.jsonl` 的 `providerData.rawUsage`，
  会话标题取自 `workbuddy.db` 的 `sessions` 表，数据库以 `mode=ro` 打开。
- **子 agent 归集**：会话自己拉起的团队成员（`<会话>/subagents/agent-*.jsonl`）的用量
  会并入所属会话统计，主看板显示子 agent 数量，详情窗口可切换查看每个子 agent 的明细；
  子 agent 按日留档，详情里的子 agent 明细与合计随所选时间区间精确汇总。
- **按模型动态计价**：每条请求按自己的模型取对应厂商官方价（缓存命中 / 未命中 / 输出，元/百万 tokens）；
  同一任务中途换模型、子 agent 使用其他模型都会按记录分别计价。仅 DeepSeek 分峰谷（工作日的
  9:00–12:00、14:00–18:00 北京时间按高峰价，其余时段、周末与 `--holidays` 按闲时价；也可强制全高峰 / 全闲时）；
  Kimi 另含缓存写入（5min / 1h）；其他厂商按固定单价。
- **手动更新定价**：工具栏「更新定价」按钮并发拉取 5 家厂商官方定价页，逐家校验后成功厂商整体替换价表，
  失败厂商沿用旧价并在提示中列出；缓存写入 `%LOCALAPPDATA%\WorkBuddyTokenCost\pricing_cache.json`。
  仅手动触发，不自动联网；`--offline` 模式按钮禁用并使用内置价表。
- **平台 / 自付 API / 本地部署分开**：读取 `~/.workbuddy/models.json`（不读取 apiKey），公网自定义端点
  按自付 API 计入 `cost_api`（按对应厂商官方价），回环/私网地址识别为本地部署（成本 ¥0，仅统计 token）；
  平台路由模型计入 `cost_wb`，与积分对应。
- **图形看板**：KPI 卡片、消费/请求/Tokens/积分 四指标切换、按小时或按天的柱状/面积图、
  任务明细表与近 7 日迷你柱。
- **任意日期范围**：时间维度除「今天 / 近 7 天 / 近 30 天 / 全部」外，可打开双月日历
  自选起止日期（含首尾，北京时间自然日），支持「近 14 天 / 本月 / 上月 / 今年」快捷跨度；
  KPI、主图、任务表、任务详情窗口与导出全部按该区间联动。
- **任意单日分时**：在日期范围中选中任意单日（含历史日期，或 `--since`/`--until` 为同一天），
  主看板与任务详情自动切换为该日 00:00–23:59 的 24 小时柱状图，界面与「今天」维度完全一致
  （同一指标切换、同一配色与悬停格式、同一金额口径）；纯本地留档，不重扫日志。
- **任务下钻**：点击任意任务行，打开该任务独立图表窗口（今天或自定义单日按小时、其余按天；
  同样支持自定义日期范围，并默认继承主看板当前区间）。
- **积分口径**：直接读取 `providerData.rawUsage.credit`，按日/小时/任务统计平台实际扣减的
  积分；只有 `custom-local:` 自定义端点的请求不带该字段（平台未计费），留空并标注，
  不做猜测。
- **金额三口径**：消费金额卡右上角的开关在「全部调用」「仅平台」「自付 API」之间循环。
  「全部调用」含平台 + 自付 API（本地部署始终 ¥0）；「仅平台」只算平台计费调用，与积分对应；
  「自付 API」只算公网自定义端点。切换会同步主图、任务表费用列与详情窗口。
- **积分效率**：KPI 行最后一格给出当前区间的「每 100 积分换到的 token」与「对应平台金额」，
  用来判断同样的积分买到多少上下文。
- **模型视图（全部模型 / 单模型）**：工具栏「模型视图」下拉在「全部模型」与单个模型之间切换；
  选中单模型后 KPI、主图、任务表、近 7 日迷你柱、任务详情窗口与导出全部只统计该模型。
  日志里的别名（`deepseek-v4.1-flash` / `deepseek-flash` / `fast-model` → `deepseek-flash`，
  `hy4-free` / `hy4-flash-free` → `hy4-flash` 等）归并到同一规范模型。单模型视图的用量字段
  （请求、输入/输出/总 Token、命中率、峰谷、积分）按该模型全部记录统计（含未定价与本地部署）；
  费用仍只折算已定价记录：未定价模型费用列显示「未定价」、`每 100 积分` 的平台金额显示 `—`，
  本地部署 ¥0 并统计 `tokens_local`；开启「未定价模型按 Flash 估算」时则按估算值显示。
- **价格变化窗口**：工具栏「日期范围」旁的「价格变化」入口打开独立窗口，按日展示
  **100 积分折算金额（元/日）= 当日平台折算金额 `cost_wb` ÷ 当日积分 × 100**（平台口径，
  自付 API 与本地部署不计入；当日无积分记录留空断点，不补零）。窗口内主图占据最大版区且最醒目：
  横轴日期、纵轴 100 积分折算金额（元/日），单序列时带渐变面积、多模型时多折线对比；
  下方另有「每日积分消耗」「每日平台折算金额」与「模型对比 · 区间平均」三张相关图表，
  支持预设/自定义日期范围与最多 6 个模型同时对比，并随主看板实时刷新。
  只有同时具备平台积分与平台折算金额、且非估算（`--all-models`）的模型进入可比列表，
  其余模型在筹码上方提示中列明原因。
- **主图缩放与平移**：在总览主图上点一下激活后，滚轮以光标处日期为锚点缩放横轴范围
  （区间很长、曲线被压成一团时用来展开查看），按住左键拖动平移，双击复位；缩放窗口按日期保存，
  实时刷新（快照更新）时不会跳回全量；已缩放/激活时图内右上角显示状态与操作提示。
- **单模型切换与「比较」模式**：默认为单选模式，点击模型筹码直接切换为查看该模型（替换而不是叠加曲线）；
  模型后面的「比较」按钮点亮后进入比较模式，此时点击多个模型为叠加多选（最多 6 个，再点一次取消），
  关闭「比较」时多选折叠为最先选中的单模型；点「全部模型」回到汇总并退出比较模式；
  每个模型的曲线颜色按可比列表固定，与右下角「模型对比」排名条颜色一致。
- **趋势曲线**：总览图右上角「趋势」按钮点亮后叠加虚线拟合趋势（LOWESS 风格局部加权线性回归，
  只用有效点、两端不外推、内部缺数据日照样由前后数据拟合）；有效数据日少于 4 天时按钮禁用；
  趋势只作走势参考，不替代真实点值，悬停气泡会追加「趋势 · 模型」数值。
- **使用报告（手动生成、快照冻结）**：工具栏「生成使用报告」按钮按当前总览所选日期范围立即统计并打开
  独立报告子窗口：结论句 + 6 张 KPI（活跃天数 / 请求 / Tokens / 积分 / 平台折算 / 最长连续使用）、
  8 张奖项卡（最常用模型、单日最高积分、单日最低积分（有积分日，不含 0 积分活跃日）、单日最多 Tokens、
  单日最贵、单日最长使用跨度、最活跃时段（按积分；全无积分记录时如实改为「按请求」）、最长连续使用天数）、
  模型偏好请求份额、单日积分 Top 3、24 小时时段分布（无积分时改按请求展示）、最早/最晚请求时刻等。
  报告是点击时刻的手动快照，不随看板实时刷新；再次点击按最新数据重新生成；
  若看板启用了「未定价模型按 Flash 估算」，报告头部显示「含估算 N 次」角标，不把估算金额冒充真实价；
  无可生成用量时只在工具条提示、不打开窗口。
- **模型标注**：每个会话标注实际用过的模型并给出各模型的请求数与 token 数；
  当前价表未覆盖的模型高亮标注为「未定价」，只统计不折算费用。
- **多维筛选**：时间维度（预设 + 自定义日期范围）、模型视图（全部模型 / 单模型）、
  计价范围（按模型动态计价 / 未定价按 Flash 估算）、峰谷模式、标题搜索、排除当前活跃窗口。
- **导出**：逐会话 CSV、含每日/分时聚合的 JSON；导出内容按当前所选时间区间与模型视图重新采集，
  与界面口径一致（未定价模型过滤时 CSV/JSON 用量按全部记录统计、费用不折算）；
  `sub_*` 字段是子 agent 的**子集**（已包含在父会话合计内），
  `all_models` / `model_tokens` 含全部模型（未定价 / 本地部署）；CSV 末尾新增 `cost_api_cny`、`tokens_api`、`tokens_local`；
  JSON 同时记录 `since` / `until` 边界、`model_filter`（当前模型视图，全部模型时为 `null`）、按自然日的 24 小时分时桶 `hourly_by_day` 与当前 `price_book_cny_per_million`。
- **实时刷新**：默认 3 秒重扫，可调间隔、暂停、置顶；后台线程扫描不卡界面。
- **离线与回退**：`--offline` 只用内置价表且禁用更新按钮；单家拉取失败只回退该家旧值，
  并在状态栏 / 提示中标注价表来源与更新时间。
- **去重**：同一 `messageId` 只计一次，避免日志重放导致重复计费。

## 系统要求

| 使用方式 | 要求 |
|---|---|
| 预编译版 | Windows 10 1809+ / Windows 11，x64；无需安装 Python |
| 源码运行 | Python 3.10+，PySide6-Essentials 6.12；Windows 为主，macOS/Linux 未验证 |
| 数据源 | 本机使用过 WorkBuddy，存在 `~/.workbuddy/projects` 目录 |

## 安装

### 方式一：安装包（推荐）

1. 从 Releases 下载 `WorkBuddyTokenCost-<版本>-win64.zip` 并解压。
2. 双击 `installer\install.cmd`。
3. 安装完成后，桌面与开始菜单会出现快捷方式。

安装器为**按用户安装，不需要管理员权限**，默认写入
`%LOCALAPPDATA%\Programs\WorkBuddyTokenCost`。详细参数、静默安装与卸载说明见
[docs/INSTALL.md](docs/INSTALL.md)。

### 方式二：绿色版

直接运行压缩包内的 `WorkBuddyTokenCost.exe`（GUI）或
`WorkBuddyTokenCost_CLI.exe`（命令行），不写注册表、不创建快捷方式。

### 方式三：从源码运行

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

python gui_app.py                     # 图形界面
python token_cost.py --once --no-pause  # 一次性命令行报表
```

## 卸载

优先使用 Windows「设置 → 应用 → 已安装的应用 → WorkBuddy Token Cost → 卸载」，
或运行安装目录下的 `uninstall.ps1` / 压缩包内的 `installer\uninstall.cmd`。

静默卸载：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\installer\uninstall.ps1 -Silent
```

卸载会移除程序文件、快捷方式、可选的 PATH 条目与卸载注册项；不触碰 `~/.workbuddy`。

## 使用方法

### 图形界面

| 区域 | 说明 |
|---|---|
| 顶部筛选条第一行 | 时间维度预设（今天 / 近 7 天 / 近 30 天 / 全部）、「日期范围」日历按钮、「价格变化」入口（打开 100 积分折算金额窗口）；右侧为「模型视图」（全部模型 / 单个模型）、「更新定价」（手动联网拉取厂商官方定价）、刷新、刷新间隔、暂停、导出 |
| 顶部筛选条第二行 | 计价范围（按模型动态计价 / 未定价模型按 Flash 估算）、峰谷模式（仅 DeepSeek 生效）、标题搜索、排除本窗口；右侧显示当前区间与天数 |
| 日期范围弹层 | 点击「日期范围」打开双月日历：点选开始日与结束日（再次点击同一天即单日），支持翻月与「近 14 天 / 本月 / 上月 / 今年」快捷跨度；选中单日时摘要标注「按小时」；「应用」生效，「取消」或 Esc 关闭。「今天」之后的日期不可选 |
| KPI 卡片 | 消费金额、API 请求次数、Tokens、缓存命中率、积分、每 100 积分；消费金额卡右上角切换「全部调用 / 仅平台 / 自付 API」口径；随所选时间区间联动 |
| 主图表 | 消费 / 请求 / Tokens / 积分切换；「今天」预设与自定义单日按小时（00–23 时），其余按天；区间超过 120 天后自动按周聚合，约 120 周以上按月、再长按年聚合，提示区会标注当前粒度（KPI 与明细始终按完整区间统计） |
| 任务明细 | 点击表头排序，点击行打开该任务的独立图表窗口；子 agent 数量与悬停明细按当前区间汇总 |
| 任务详情窗口 | 自带时间维度与「日期范围」按钮；打开时继承主看板当前区间（含自定义单日起止日期），也可单独改选；今天或自定义单日时主图、请求/Tokens 子图与明细均按小时，其余按天；逐日明细、子 agent 明细与 KPI 均按该窗口所选区间计算 |
| 底部状态栏 | 刷新轮次、扫描耗时、文件/记录数、价表来源与更新时间；右上角显示版本与价表模型数 |
| 模型视图 | 下拉选择「全部模型」（默认汇总）或单个规范模型；切换后 KPI、主图、任务表、迷你柱、已打开的详情窗口与导出同步只统计该模型（不需要重扫日志）；选中模型在刷新后消失时自动回到「全部模型」 |
| 价格变化（独立窗口） | 主图：按日 100 积分折算金额（元/日），横轴日期、纵轴元/日，单序列带渐变面积、多模型多折线，缺失日为断点；**点一下主图后用滚轮缩放横轴、拖动平移、双击复位**，右上角「趋势」叠加虚线拟合趋势；模型筹码默认单选切换，点亮「比较」后多选叠加（≤6 个）；下方：每日积分消耗、每日平台折算金额、模型对比区间平均排名条；顶部可切换时间预设与「日期范围」自定义日历，右侧「生成使用报告」按当前区间手动生成报告窗口；KPI 卡显示区间平均 / 最高单日 / 最低单日 / 区间平台折算金额 |
| 使用报告（独立子窗口） | 由「生成使用报告」按当前区间从快照统计并冻结：结论句、6 张 KPI（活跃天数 / 总请求 / 总 Tokens / 总积分 / 平台折算金额 / 最长连续使用）、8 张奖项卡（最常用模型、单日最高积分、单日最低积分（有积分日）、单日最多 Tokens、单日最贵、单日最长使用跨度、最活跃时段（无积分记录时按请求）、最长连续使用）、模型偏好请求份额条、单日积分 Top 3、0–23 时段分布（按积分；全无积分时按请求）与最早/最晚请求时刻；估算模式下显示「含估算 N 次」角标；不随看板刷新变化，再次点击才重新生成 |
| 更新定价 | 工具栏「更新定价」按钮：后台并发拉取 DeepSeek / 智谱 / Kimi / MiniMax / 腾讯混元官方定价页，逐家校验并写入本地价表，完成后自动重新计价；`--offline` 模式禁用。仅手动触发，不会自动联网 |
| 导出 | 右上角「导出」，可选 CSV 或 JSON；按当前时间区间重新采集并导出（全部 = 全量） |

自定义区间生效时（示例 2026-11-25 → 2026-12-10，共 16 天）：

![自定义日期范围](docs/images/dashboard-custom-range.png)

常用参数：

```powershell
python gui_app.py --root "D:\data\.workbuddy" --range 30d --metric cost
python gui_app.py --since 2026-11-01 --until 2026-11-15   # 启动即进入自定义日期范围
python gui_app.py --detail 某个任务关键词        # 启动后直接打开该任务窗口
python gui_app.py --offline --topmost            # 只用内置价表（禁用更新定价）+ 窗口置顶
```

### 命令行

不传 `--once` 时默认进入实时刷新（每 3 秒），`Ctrl+C` 退出。

```powershell
WorkBuddyTokenCost_CLI.exe --once --top 0                 # 全部会话，一次性报表
WorkBuddyTokenCost_CLI.exe --watch 1 --title 交接          # 每秒刷新，只看标题含“交接”
WorkBuddyTokenCost_CLI.exe --once --peak all --csv out.csv # 全按高峰价并导出
WorkBuddyTokenCost_CLI.exe --once --update-pricing         # 先手动联网更新厂商定价，再出报表
WorkBuddyTokenCost_CLI.exe --once --offline --json out.json
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--root PATH` | `~/.workbuddy` | 数据根目录，需包含 `projects` 子目录；支持相对路径 |
| `--title TEXT` | 空 | 只统计标题包含该关键词的会话 |
| `--all-models` | 关 | 未定价模型按 `deepseek-flash` 价估算（报表与界面标注为估算） |
| `--model-filter MODEL` | 空 | 只统计单个规范模型（如 `deepseek-flash`、`glm-5.3-flash`；别名自动归一，如 `deepseek-v4.1-flash` → `deepseek-flash`）；报表增加「模型视图」行、导出仅含该模型 |
| `--include-pro` | 关 | 已废弃（保留兼容）：`deepseek-v4-pro` 现按官方价单独计价 |
| `--exclude-current` | 关 | 排除 `sessions/*.json` 中的当前活跃窗口 |
| `--peak auto\|all\|off` | `auto` | 按时间判峰谷 / 全高峰 / 全闲时（仅对有峰谷价的 DeepSeek 生效） |
| `--since YYYY-MM-DD` | 空 | 起始日期（含）；GUI 与 `--until` 同时提供时以自定义日期范围启动 |
| `--until YYYY-MM-DD` | 空 | 结束日期（含）；早于 `--since` 时 CLI/GUI 均报错退出（返回码 2） |
| `--holidays 日期,...` | 空 | 法定节假日，这些日期按闲时计价 |
| `--offline` | 关 | 不联网：只使用内置价表（不读在线更新缓存），且不可与 `--update-pricing` 同用 |
| `--update-pricing` | 关 | 启动前手动联网拉取 5 家模型厂商官方定价并更新本地价表 |
| `--top N` | 20 | 表格显示前 N 个会话，0 为全部 |
| `--watch [SEC]` | 3 | 实时刷新间隔 |
| `--once` | 关 | 只扫描一次后退出 |
| `--count N` | 0 | 实时模式重扫 N 次后退出，0 为持续 |
| `--price-refresh SEC` | 600 | 已废弃（保留兼容）：价格仅在 `--update-pricing` / 界面按钮时手动更新 |
| `--csv PATH` / `--json PATH` | 空 | 导出逐会话明细 / 汇总结果 |
| `--list` | 关 | 只列出会话，不计算金额 |
| `--pause` / `--no-pause` | 自动 | 结束前是否等待回车 |

### 计价口径

- 单位：人民币元 / 百万 tokens，每档为（缓存命中输入、缓存未命中输入、输出）；每条请求按**自己的模型**取价。
- 价表来源只用模型厂商官方定价页，不采用第三方部署商 / 聚合平台价格（官方页的限时免费、限时折扣、
  缓存存储文字一律忽略，只取常规标价；按输入长度分档的模型——同名多行或条件列非单值——整名跳过、
  保持未定价）：

  | 厂商 | 官方定价页 | 内置价表模型（命中 / 未命中 / 输出） |
  |---|---|---|
  | DeepSeek | `api-docs.deepseek.com/zh-cn/quick_start/pricing` | `deepseek-flash` 0.02/1/4（高峰 0.04/2/8）；`deepseek-v4-pro` 0.15/4.5/13.5（高峰 0.30/9/27） |
  | 智谱 | `docs.bigmodel.cn/cn/guide/start/pricing` | `glm-5.3-flash` 0.23/0.8/2.8；`glm-5.3`、`glm-5.4` 2/8/28 |
  | Kimi | `platform.kimi.com/docs/pricing/chat` | `kimi-k3.2-flash` 0.04/2/8，另缓存写入 5min 2 / 1h 4 |
  | MiniMax | `platform.minimax.cn/docs/pricing/overview.md` | `minimax-m4` 0.30/5/20；`minimax-m4-highspeed` 0.60/10/40；`minimax-m3.1-flash` 0.10/1/4 |
  | 腾讯混元 | `cloud.tencent.com/document/product/1823/130055` | `hy4-flash` 0.02/0.5/2；`hy4` 0.3/6/18；`hy3` 0.25/1/4 |

- 特例：仅 DeepSeek 分峰谷价（北京时间工作日 9:00–12:00、14:00–18:00 为高峰；其余时段、周末与
  `--holidays` 为闲时；`--peak all|off` 可强制，仅影响 DeepSeek）；仅 Kimi 有缓存写入价格
  （usage 有 `prompt_cache_write_tokens` 时按 5min 档计）；其他厂商固定单价。
- 模型名归一化：`deepseek-v4.1-flash` / `deepseek-v4-flash` / `fast-model` → `deepseek-flash`；
  `hy4-free`、`hy4-flash-free` → `hy4-flash`；`custom-local:<id>` 取 `<id>` 查 `models.json`。
  官方页暂无独立报价的型号（如 `hy4.1-flash-free`）保持未定价，只统计不折算并标注。
- **平台 / 自付 API / 本地部署**：读取 `~/.workbuddy/models.json`（只取 `id/name/vendor/url`，不读取 apiKey）。
  公网端点（如 `https://api.deepseek.com`）算自付 API，按对应厂商官方价计入 `cost_api`；
  回环/私网/单标签主机名（如 `http://127.0.0.1:18180`、`http://myhost`）算本地部署，成本 ¥0，
  仅统计 `tokens_local`；未登记的 `custom-local:` 端点无法判断归属，按自付 API 处理，若其模型 id 也不在价表
  （如已删除配置的 `custom-local:qwen3.5`）则保持未定价。金额三口径：全部 = 平台 + 自付 API；
  仅平台 = `cost_wb`；自付 API = `cost_api`。
- 未定价模型只统计 token / 积分并在界面与报表中标注为「未定价」，不折算金额；`--all-models`
  （GUI：未定价模型按 Flash 估算）按 `deepseek-flash` 价兜底估算并明确标注为估算。
- 在线更新：`更新定价` 按钮 / `--update-pricing` 并发拉取上述 5 家官方页，逐家校验后成功厂商整体替换、
  失败厂商沿用旧值；缓存写入 `%LOCALAPPDATA%\WorkBuddyTokenCost\pricing_cache.json`。历史费用按当前价表重算。
- 时间区间：预设与自定义日期范围均按北京时间自然日归集，含首尾两天；自定义范围可选
  2000-01-01 至今天（含）；「今天」预设与自定义单日按小时展示（00–23 时，与今日维度同款
  柱状图），其余按天展示；区间超过 120 天后图表自动按周/月/年聚合（KPI、任务表与明细
  仍按完整区间统计）。
- **积分与费用不是一回事**：WorkBuddy 按积分结算，本工具给出的是等效 API 成本，
  不是账单金额。把两者直接对比会得到错误结论。
- **100 积分折算金额（价格变化窗口）**：按日值 = 当日平台折算金额 `cost_wb` ÷ 当日积分 × 100
  （单位元/日，平台口径，仅平台调用计入；自付 API 与本地部署不参与；当日无积分记录不绘点）。
  区间平均按区间 `Σcost_wb ÷ Σcredit × 100` 加权；「最高/最低单日」取所选口径合并后的日序列；
  模型对比只收录同时具备平台积分与平台折算金额、且非估算的模型（未定价模型、`custom-local`
  本地部署、纯自付端点以及 `--all-models` 估算产生的条目均不参与对比）。
  估算模式下「全部模型」汇总基线仍包含估算金额（与首页 KPI 口径一致），仅单个模型对比排除估算条目。
- **趋势拟合（总览「趋势」）**：`compute_trend()` 对所选口径的每日折算序列做局部加权线性回归
  （tricube 权重、窗口取最近 `max(5, ceil(有效点数×28%))` 个有效点、至少 4 个有效点），只在首个至最后
  一个有效日之间取值，不向外推、不补端点；内部无数据日给出拟合值（虚线），稀疏锯齿/异常尖峰被平滑；
  非负输入截断为非负（不会拟合出负金额）；跨度超过 240 天时等距抽最多 240 个锚点拟合后线性插值，
  最近点由滑窗选取，并按序列数值缓存结果（数据未变不重复拟合），2000→今约 9860 天也可快速返回。
- **使用报告口径**：请求 / Tokens 取 `day_bounds` 与单模型留档的全部记录（含未定价与本地部署），
  积分取平台实际扣减，金额只算平台折算 `cost_wb`（自付 API 单列不混入）；单日使用跨度 = 当日最早与
  最晚用量记录的时间差；单日最低积分只统计有积分记录的活跃日（0 积分日不参与该项）；全区间都没有
  积分记录时「最活跃时段」与时段图如实改按请求展示并标注；估算模式下报告头部标注「含估算 N 次」；
  每份报告冻结于点击生成那一刻，不随后续快照变化，仅再次点击「生成使用报告」才重新计算。
- **模型视图口径**：单模型视图读取按记录规范模型名预聚合的日/小时/会话/子 agent 留档；
  用量（请求、输入/输出/总 Token、命中率、峰谷、积分）取该模型全部记录（含未定价与本地部署），
  费用与平台金额只算已定价记录（未定价模型显示「未定价」/`—`，本地部署 ¥0 并统计 `tokens_local`）；
  子 agent 归入其所属会话并按各自所用模型归属。`--model-filter` 的 CLI 报表/CSV/JSON 与界面模型视图同口径：
  未定价模型过滤时用量按全部记录统计、费用不折算；`--all-models` 估算模式下显示估算值并保留 `estimated` 计数。
- **积分口径**：`credit` 是平台逐请求记录的实际扣减，含全部模型（包括未定价模型）。
- **哪些记录没有积分**：只有 `requestModelId` 以 `custom-local:` 开头的自定义端点请求没有 `credit`。
  在表格里显示 `—`（整段都没有）或 `数字*`（部分缺失），悬停可看到条数，且不计入积分合计。
- **不要因为 custom 端点就没有费用**：自付 API 端点按对应厂商价计入「自付 API」口径；本地部署端点
  成本为 0，但 token 仍计入总量。

### 数据与隐私

- 程序只读 `~/.workbuddy`，不写入、不上传；无遥测、无账号体系。`models.json` 仅读取 `id/name/vendor/url`，不读取 `apiKey`。
- 在线更新的价表缓存写入 `%LOCALAPPDATA%\WorkBuddyTokenCost\pricing_cache.json`（删除即回退内置价表）；仅手动点击「更新定价」或传 `--update-pricing` 时联网访问 5 家厂商官方定价页。
- 会话标题可能包含敏感信息；导出的 CSV/JSON 会带上标题，分享前请自行脱敏。
- 仓库内的截图由 `scripts/make_demo_data.py` 生成的合成数据拍摄，不含真实会话。

## 目录结构

```text
.
├── assets/                      # 应用图标与尺寸预览
│   └── design/                  # 图标迭代与原始截图（本地保留，已忽略）
├── docs/                        # 审计报告、安装说明、截图
│   └── images/
├── installer/                   # PowerShell 安装 / 卸载程序
├── scripts/                     # 图标生成、演示数据、开发启动器
├── tests/                       # pytest 单元测试
├── .github/workflows/           # CI 与 Release
├── token_cost.py                # 核心：采集、计价、聚合、报表、导出
├── gui_app.py                   # PySide6 看板
├── WorkBuddyTokenCost.spec      # GUI 打包配置
├── WorkBuddyTokenCost_CLI.spec  # CLI 打包配置
├── version_info.txt             # Windows 版本资源
├── build.ps1                    # 构建 + 校验和 + Release zip
├── build.cmd                    # build.ps1 的双击包装（绕过执行策略）
├── pyproject.toml
├── requirements.txt
├── requirements-dev.txt
├── CHANGELOG.md
├── CONTRIBUTING.md
├── SECURITY.md
└── LICENSE
```

各目录的版本控制边界见 [docs/REPOSITORY.md](docs/REPOSITORY.md)。

## 项目文档

| 文档 | 内容 |
|---|---|
| [docs/INSTALL.md](docs/INSTALL.md) | 安装器参数、安装足迹、静默部署、卸载与排错 |
| [docs/AUDIT.md](docs/AUDIT.md) | 死引用、未使用依赖、断链路径、冗余注释的审计记录 |
| [docs/SECURITY-AUDIT.md](docs/SECURITY-AUDIT.md) | 威胁边界、风险分级、修复与残余风险 |
| [docs/REPOSITORY.md](docs/REPOSITORY.md) | 文件分类、忽略规则、分支与发布约定 |

## 开发与构建

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m pyflakes token_cost.py gui_app.py scripts tests

python scripts/make_demo_data.py --force      # 生成 demo-data/ 合成数据
python gui_app.py --root demo-data --offline  # 用合成数据调试

.\build.cmd                                   # 构建两个 exe、SHA256SUMS 与 zip（自动绕过执行策略）
.\build.cmd -SkipTests -CliOnly               # 只构建 CLI
.\build.ps1 -Python C:\Python313\python.exe   # 直接跑 ps1 时，可指定解释器
```

构建产物在 `dist/`，中间文件在 `build/`，均不纳入版本控制。

## 贡献

欢迎提交 Issue 与 Pull Request。开始之前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。
安全问题请按 [SECURITY.md](SECURITY.md) 私下报告，不要开公开 Issue。

## 许可证

[MIT](LICENSE)。

WorkBuddy、DeepSeek 等名称与商标归各自所有者，本项目仅作兼容性说明使用。
