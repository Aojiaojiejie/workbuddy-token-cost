# WorkBuddy Token 费用看板

读取本机 WorkBuddy 的会话日志，按 DeepSeek 官方峰谷价格把 token 用量折算成人民币费用，
提供深色图形看板与命令行报表。**只读本地文件，不登录、不上传、不修改任何 WorkBuddy 数据。**

![费用看板](docs/images/dashboard.png)

![日期范围选择](docs/images/date-range-picker.png)

![单日分时视图](docs/images/dashboard-single-day.png)

> 非官方工具，与 WorkBuddy、DeepSeek 无隶属或背书关系。费用为估算值，最终以官方账单为准。
>
> **适用范围**：内置价表只覆盖 DeepSeek 系列（开发者日常使用 `deepseek-v4.1-flash`，
> 价格数据也仅针对该系列采集与校验）。默认只对 flash 系列计费；`hy3`、`hy4-free`、
> `glm-5.3-flash`、`deepseek-v4-pro` 等其他模型的用量会**如实统计并标注**在会话上，
> 但**不折算金额**（它们的定价尚未采集）。需要按 Flash 价粗估时用 `--all-models`，
> 此时结果会明确标注为估算。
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
- **峰谷计价**：工作日的 9:00–12:00、14:00–18:00（北京时间）按高峰价，其余时段、
  周末与指定节假日按闲时价；也可强制全高峰 / 全闲时。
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
- **金额双口径**：消费金额卡右上角的开关在「全部调用」与「仅 WorkBuddy」之间切换。
  前者把你自付 API（`custom-local:`）的花费也算进来，后者只算平台计费调用，与积分一一对应。
- **积分效率**：KPI 行最后一格给出当前区间的「每 100 积分换到的 token」与「对应平台金额」，
  用来判断同样的积分买到多少上下文。
- **模型标注**：每个会话标注实际用过的模型；出现非 Flash 模型时高亮标记并给出
  各模型的请求数与 token 数（只标注，不单独计费）。
- **多维筛选**：时间维度（预设 + 自定义日期范围）、模型范围、峰谷模式、标题搜索、排除当前活跃窗口。
- **导出**：逐会话 CSV、含每日/分时聚合的 JSON；导出内容按当前所选时间区间重新采集，
  与界面口径一致；`sub_*` 字段是子 agent 的**子集**（已包含在父会话合计内），
  `all_models` / `model_tokens` 含未计费模型。JSON 同时记录 `since` / `until` 边界，
  以及按自然日的 24 小时分时桶 `hourly_by_day`。
- **实时刷新**：默认 3 秒重扫，可调间隔、暂停、置顶；后台线程扫描不卡界面。
- **离线兜底**：官网价格页不可达时回落到内置价格表，并明确标注来源。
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
| 顶部筛选条第一行 | 时间维度预设（今天 / 近 7 天 / 近 30 天 / 全部）、「日期范围」日历按钮；右侧为刷新、刷新间隔、暂停、导出 |
| 顶部筛选条第二行 | 模型范围（仅 flash / 含 v4-pro / 全部模型估算）、峰谷模式、标题搜索、排除本窗口；右侧显示当前区间与天数 |
| 日期范围弹层 | 点击「日期范围」打开双月日历：点选开始日与结束日（再次点击同一天即单日），支持翻月与「近 14 天 / 本月 / 上月 / 今年」快捷跨度；选中单日时摘要标注「按小时」；「应用」生效，「取消」或 Esc 关闭。「今天」之后的日期不可选 |
| KPI 卡片 | 消费金额、API 请求次数、Tokens、缓存命中率、积分、每 100 积分；随所选时间区间联动 |
| 主图表 | 消费 / 请求 / Tokens / 积分切换；「今天」预设与自定义单日按小时（00–23 时），其余按天；区间超过 120 天后自动按周聚合，约 120 周以上按月、再长按年聚合，提示区会标注当前粒度（KPI 与明细始终按完整区间统计） |
| 任务明细 | 点击表头排序，点击行打开该任务的独立图表窗口；子 agent 数量与悬停明细按当前区间汇总 |
| 任务详情窗口 | 自带时间维度与「日期范围」按钮；打开时继承主看板当前区间（含自定义单日起止日期），也可单独改选；今天或自定义单日时主图、请求/Tokens 子图与明细均按小时，其余按天；逐日明细、子 agent 明细与 KPI 均按该窗口所选区间计算 |
| 底部状态栏 | 刷新轮次、扫描耗时、文件/记录数、价格来源 |
| 导出 | 右上角「导出」，可选 CSV 或 JSON；按当前时间区间重新采集并导出（全部 = 全量） |

自定义区间生效时（示例 2026-11-25 → 2026-12-10，共 16 天）：

![自定义日期范围](docs/images/dashboard-custom-range.png)

常用参数：

```powershell
python gui_app.py --root "D:\data\.workbuddy" --range 30d --metric cost
python gui_app.py --since 2026-11-01 --until 2026-11-15   # 启动即进入自定义日期范围
python gui_app.py --detail 某个任务关键词        # 启动后直接打开该任务窗口
python gui_app.py --offline --topmost            # 不联网取价 + 窗口置顶
```

### 命令行

不传 `--once` 时默认进入实时刷新（每 3 秒），`Ctrl+C` 退出。

```powershell
WorkBuddyTokenCost_CLI.exe --once --top 0                 # 全部会话，一次性报表
WorkBuddyTokenCost_CLI.exe --watch 1 --title 交接          # 每秒刷新，只看标题含“交接”
WorkBuddyTokenCost_CLI.exe --once --peak all --csv out.csv # 全按高峰价并导出
WorkBuddyTokenCost_CLI.exe --once --offline --json out.json
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--root PATH` | `~/.workbuddy` | 数据根目录，需包含 `projects` 子目录；支持相对路径 |
| `--title TEXT` | 空 | 只统计标题包含该关键词的会话 |
| `--all-models` | 关 | 纳入所有模型（仍按 flash 价估算，报表标注） |
| `--include-pro` | 关 | 纳入 `deepseek-v4-pro`（官网说明其按 flash 计费） |
| `--exclude-current` | 关 | 排除 `sessions/*.json` 中的当前活跃窗口 |
| `--peak auto\|all\|off` | `auto` | 按时间判峰谷 / 全高峰 / 全闲时 |
| `--since YYYY-MM-DD` | 空 | 起始日期（含）；GUI 与 `--until` 同时提供时以自定义日期范围启动 |
| `--until YYYY-MM-DD` | 空 | 结束日期（含）；早于 `--since` 时 CLI/GUI 均报错退出（返回码 2） |
| `--holidays 日期,...` | 空 | 法定节假日，这些日期按闲时计价 |
| `--offline` | 关 | 不联网，直接使用内置价格表 |
| `--top N` | 20 | 表格显示前 N 个会话，0 为全部 |
| `--watch [SEC]` | 3 | 实时刷新间隔 |
| `--once` | 关 | 只扫描一次后退出 |
| `--count N` | 0 | 实时模式重扫 N 次后退出，0 为持续 |
| `--price-refresh SEC` | 600 | 实时模式下重新拉取官网价格的间隔 |
| `--csv PATH` / `--json PATH` | 空 | 导出逐会话明细 / 汇总结果 |
| `--list` | 关 | 只列出会话，不计算金额 |
| `--pause` / `--no-pause` | 自动 | 结束前是否等待回车 |

### 计价口径

- 单位：人民币元 / 百万 tokens，顺序为（缓存命中输入、缓存未命中输入、输出）。
- 内置价表（离线兜底）：

  | 时段 | 命中输入 | 未命中输入 | 输出 |
  |---|---|---|---|
  | 闲时 | 0.02 | 1.00 | 4.00 |
  | 高峰 | 0.04 | 2.00 | 8.00 |

- 高峰时段：北京时间工作日 9:00–12:00、14:00–18:00；周末与 `--holidays` 指定日期为闲时。
- 时间区间：预设与自定义日期范围均按北京时间自然日归集，含首尾两天；自定义范围可选
  2000-01-01 至今天（含）；「今天」预设与自定义单日按小时展示（00–23 时，与今日维度同款
  柱状图），其余按天展示；区间超过 120 天后图表自动按周/月/年聚合（KPI、任务表与明细
  仍按完整区间统计）。
- 默认只对 flash 系列（`deepseek-flash`、`deepseek-v4.1-flash`、`deepseek-v4-flash`、
  `deepseek-v4-flash-vision-exp`）计费；其他模型（hy3 / hy4-free / glm 等）的请求数与
  token 数照常统计并标注在会话上，只是不折算金额。
- 联网时会校验官网价格结构（闲时:高峰 = 1:2、数值为正且递增），校验失败即回落内置表。
- **价表只覆盖 DeepSeek 系列**：开发者日常使用 `deepseek-v4.1-flash` 开发与验证，只有该系列
  有采集并校验过的价格。默认口径下其他模型只统计 token、不折算金额；只有显式传
  `--all-models` 时才会按 DeepSeek 价格估算，那种结果仅能作量级参考，不能当作实际成本。
- **积分与费用不是一回事**：WorkBuddy 按积分结算，本工具给出的是等效 API 成本，
  不是账单金额。把两者直接对比会得到错误结论。
- **全部调用 vs 仅 WorkBuddy**：`custom-local:` 前缀的请求走你自付的 API，不产生平台积分。
  「全部调用」把它们按模型名折算进金额，「仅 WorkBuddy」只统计平台调用——后者与积分同源，
  两者的差额就是自付 API 那部分支出。开关只影响金额显示，不改变积分与 token 统计。
- **积分口径**：`credit` 是平台逐请求记录的实际扣减，含所有模型（包括只标注不计费的
  非 Flash 模型）。
- **哪些记录没有积分**：只有 `requestModelId` 以 `custom-local:` 开头的请求没有 `credit`。
  这类请求走本地/自建端点，不经过平台的计费链路，客户端没有可写的扣减；在表格里显示
  `—`（整段都没有）或 `数字*`（部分缺失），悬停可看到条数，且不计入积分合计。本机实测
  1,478 / 17,437 条（8.5%）属于这一类，全部是 `custom-local:deepseek-flash`（1,476）与
  `custom-local:qwen3.5`（2），时间集中在 2026-10-30 至 2026-11-20。
- **别把“没有积分”当成“没有费用”**：工具按模型名计费，`custom-local:deepseek-flash`
  这类请求仍会折算进「费用」列——本机约占估算总额的 10%。如果你跑的是自建推理，这部分
  金额偏保守（实际不产生 API 支出）；如果是自己付费的 API 代理，金额依然成立。工具不做
  区分，也不据此调整数字。

### 数据与隐私

- 程序只读 `~/.workbuddy`，不写入、不上传；无遥测、无账号体系。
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
