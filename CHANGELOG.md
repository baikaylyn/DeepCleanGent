## 0.19.0
- 同步 WorkBuddy / WorkBuddy AI 数据目录的只读解释（`app/large.py` `HIDDEN_DIR_INFO`）：`.workbuddy` 与 `.workbuddy-ai` 的 `workspace/sessions` 明确为 `modify_backup_v2/commits/*/snapshots` 修改前回退快照，不是任务工作区；说明其中旧安装包、截图、视频和文档副本的性质，以及 `projects` / `blobs` / `file-history` / `plugins` / `binaries` / `logs` / `cache` 等子目录用途。
- 删除建议与 ClearGent 1.7.0 对齐：只有经 ClearGent 大文件模式用文件名、大小、SHA-256 与 GitHub Release 或外置卷副本核对一致的安装包快照才标「已验证备份」并可单独清理，未确认备份的回退快照保留；强调 DeepCleanGent 只读、不执行删除。
- `app/data/knowledge.json` 的 `workbuddy` 条目同步更新（关键词新增 sessions / modify_backup_v2 / snapshots，版本 2026.12.18.7）；GitHub 知识包仓库发布 v7（commit 2b771c2，tag v7，manifest sha256 e1e67d5e9f48540e0fddf153186574561439051e462d22ca73ef7c39f1e64af4）。
- 新增 2 项 WorkBuddy 解释同步单测，共 49 项单测通过。

## 0.18.0
- 新增 `app/history.py`：扫描完成后保存轻量历史快照（最多 10 次，原子写入 `history.json`），下次扫描对比上次快照并给条目写入 `historyChange`（`baseline/new/grown/shrank/same`），统计新增/变大/变小/消失数量、总体积变化与已消失目录列表；变化阈值 1 MB；历史文件损坏或写入失败时不影响扫描本身。
- `deep_engine.run_scan` 在知识包匹配后调用历史对比，把摘要写入 `AppState.history` 并随 `/api/state` 返回。
- 前端新增历史摘要条 `#historyBar` 与「只看变化」按钮、侧栏「较上次变化」筛选标签、列表项变化徽标、详情页变化 pill 与「上次扫描为 X，本次 Y（±Z）」说明；标签栏支持换行避免新增标签溢出。
- 新增扫描历史单测 3 项（首次基线、二次新增/变大/变小/消失、1 MB 噪声阈值、损坏文件与 10 次快照上限），共 47 项单测。

## 0.17.0
- 新增「追问本地模型」：`app/model.py` 提取 `_resolve_endpoint` 并新增 `answer_question` 与 `QA_SYSTEM_PROMPT`，只携带当前目录的本地证据/知识包匹配/已有模型分析/最近 6 条对话，强制脱敏主目录名并禁止编造软件名或假装执行删除；`app/deep_analyze.py` 新增 `ask()` 做问题长度、模型开关与错误收敛；`app/server.py` 新增 `POST /api/ask`（只接受当前扫描结果中的路径）。
- 详情页新增「追问本地模型」区块：4 个快捷问题、对话记录、输入框与「追问」按钮（支持回车），按目录分别保存本次会话内的对话，显示错误原因与回答中状态；`renderDetail` 改为内容签名比对，900ms 轮询不再清空正在输入的追问内容。
- `build_payload` 补充 `suggestedPurpose`/`suggestedWhyLeft`/`suggestedDeleteImpact` 与 `installStatus`（note/advice）上下文，让追问直接基于本机归属结论回答，并强化多轮提示词避免照抄上一轮回答或笼统说「证据不足」；涉及登录/密码/密钥/账号等敏感追问时，若小模型断言「不会包含/没有」会自动追加「无法证明绝对不含，清理前建议备份并人工检查」提示。
- 新增追问上下文脱敏与历史传递、`deep_analyze.ask` 校验、`/api/ask` 路由端到端单测、回答复读清理与敏感信息断言保护单测，共 44 项单测。

## 0.16.1
- 图标风格与 Gent 系列统一：改为浅白/极浅灰蓝圆角玻璃底、顶部柔和高光与细边、青绿渐变（#19b8a6 → #0b7f73）的文件夹+放大镜，并以暖橙星光（#f26b3a）点缀，去掉深蓝紫霓虹风格；同步更新 `assets/AppIcon-1024.png`、`assets/AppIcon.icns`、`app/web/icon-128.png` 与顶栏 Logo 阴影色。

## 0.16.0
- 新增专属 Logo / 应用图标：`assets/AppIcon-1024.png`（透明底圆角图标，深海军蓝到靛紫渐变 + 青绿/天蓝发光文件夹 + 放大镜与薄荷星光），生成 `assets/AppIcon.icns`、`app/web/icon-128.png`。
- 应用顶栏原「D」字母块改为展示图标图片，并新增网页 favicon；`tools/make_icon.py` 改为仅依赖 macOS 自带 `sips` 与 `iconutil`，旧版因缺少 Pillow 跳过图标的问题不再存在；`build.sh` 优先从 1024 源图生成图标。
- 构建产物与 `/Applications/DeepCleanGent.app/Contents/Resources/AppIcon.icns` 同步更新。

## 0.15.0
- 新增「复核可能残留」批量范围：`deep_analyze.select_batch_items(items, scope)` 支持 `unmatched`（知识库未命中）与 `uncertain`（`installStatus.state == not_found` 或尚无归属）；`POST /api/analyze/batch` 接受 `scope`，批次状态记录 `scope`，进度条文案区分两种批量。
- 顶栏新增「复核可能残留（N）」按钮，数量随扫描和筛选实时统计；尚未确认归属的详情卡片也会显示「归属尚未确认，建议保留，并先查明来源」处置建议。
- 新增批量范围筛选单测，共 39 项。

## 0.14.0
- 新增自包含 HTML 可视化报告 `report.build_html_report()`：不依赖外部资源，深色界面，含状态统计卡片、按关联软件状态筛选按钮、关键字搜索，以及名称/路径/类型、归属与用途、关联状态与提示、大小、处置建议与删除影响、判断依据列；所有文本经过 HTML 转义。
- 「导出报告」同时生成 Markdown 与 HTML（同名不同后缀）到 Downloads，`POST /api/report/export` 返回 `htmlPath` 并在完成弹窗中列出两份文件。
- 新增 HTML 报告导出与脚本转义测试，共 38 项。

## 0.13.0
- 归属卡片新增「处置建议」：`local_evidence` 按关联软件状态生成只读参考建议（可能已卸载先确认并备份、仍安装建议保留、系统组件保留、项目元数据确认是否仍在使用），写入 `attributionHint.installStatus.advice`。
- 分析报告增强：顶部新增总览表（名称 / 归属软件或项目 / 关联软件状态 / 大小 / 处置建议），逐项新增「处置建议」与「判断依据」，Markdown 中的 `|` 自动转义避免破坏表格。
- 补充处置建议与报告字段单测，共 37 项。

## 0.12.0
- 新增左侧「可能残留」筛选标签：只展示 `attributionHint.installStatus.state == not_found` 的条目，并在列表副标题追加「· 可能已卸载」提示。
- 新增只读分析报告导出：`app/report.py` 按「可能残留 / 本机已安装应用相关数据 / macOS 系统组件 / 项目与应用元数据 / 尚未确认归属」分组生成 Markdown 报告（含大小、类型、位置、归属、用途、关联软件状态、删除影响与路径），顶部「导出报告」按钮写入 Downloads（`DeepCleanGent-分析报告-时间.md`），接口 `POST /api/report/export`。
- 新增报告分组与导出单测（含空结果报错），共 37 项单测。
- 修复 `/api/settings` 处理分支缩进错误：此前保存设置会误报异常或落到导出路由，导致应用数据/容器/偏好设置等开关无法生效。

## 0.11.0
- 归属卡片新增「关联软件状态」：`local_evidence._installation_status()` / `annotate_installation()` 在本地归属与知识包覆盖之后，统一标注 `installed`（本机已安装，并显示应用路径）、`system`（macOS 系统组件）、`not_found`（本机已安装应用列表未找到同名软件，可能已卸载/名称不同/命令行工具）、`project`（来自项目/应用元数据）。
- 严格别名匹配：`_owner_aliases()` / `_match_owner_to_app()` 提取软件名主名和括号内别名（去掉「桌面客户端/客户端/mac」等后缀），只在名称相等、应用名包含别名或带厂商前缀时匹配，修复「微信开发者工具」误配到 WeChat 的问题，改为匹配 wechatwebdevtools。
- 知识包 v6：修正微信开发者工具条目的英文名为 WeChat Web DevTools 并补充 wechatwebdevtools 关键词，便于跨用户匹配已安装应用。
- 新增归属软件安装状态与别名匹配单测，共 35 项单测。

## 0.10.0
- 新增 `~/Library/Preferences` 偏好设置文件只读扫描：只统计顶层 `.plist` 文件（≥8 KB，取占用最大的 20 项），设置新增 `includePreferences`（默认开启），前端归入「其他残留」筛选标签。
- `.plist` 归因：本地证据匹配和反向域名识别自动去掉 `.plist` 后缀（如 `com.tencent.xinWeChat.plist` → 腾讯 xinWeChat）；偏好设置条目明确说明是配置文件而非缓存，删除会重置应用设置。
- 知识包 v5：新增钉钉、115 桌面客户端、FlClash、豆包办公（DoubaoWork）、哔哩哔哩 5 条应用数据/容器/偏好设置条目，共 109 条。
- 新增偏好设置扫描与 plist 归因测试，共 34 项单测。

## 0.9.0
- 扩展只读扫描范围到四个常见 Library 残留位置：`~/Library/Logs`（应用日志）、`~/Library/HTTPStorages`（网络缓存）、`~/Library/WebKit`（WebKit 应用数据）、`~/Library/Saved Application State`（窗口恢复状态）；新增设置 `includeLibraryExtras`（默认开启）和左侧「其他残留」筛选标签，合计取占用最大的 20 项（≥1 MB，单目录 8000 文件 / 3 层 / 0.5 秒，总耗时上限 8 秒）。
- 窗口恢复状态归因：自动去掉 `.savedState` 后缀再按包标识/已安装应用/知识包归因（如 `com.tencent.xinWeChat.savedState` → 腾讯 xinWeChat）。
- 新增 `DiagnosticReports` 通用约定：识别为 macOS 诊断报告目录（应用崩溃日志与诊断报告）。
- 新增其他残留扫描与窗口恢复状态归因测试，共 33 项单测。

## 0.8.0
- 扩展只读扫描范围到 `~/Library/Containers`（沙盒应用容器）和 `~/Library/Group Containers`（应用共享容器）：设置新增 `includeContainers`（默认开启），左侧新增「应用容器」筛选标签（同时汇总两类容器）。
- 容器扫描限制：各取占用最大的 15 项、≥1 MB；单目录最多 8000 文件 / 3 层 / 0.5 秒，每类总耗时上限 8 秒，超出时标记快速估算；跳过隐藏目录与无名称的纯 UUID 沙盒容器（其元数据通常受系统保护，读不出归属）。
- 容器目录自动归因：`Containers/com.apple.geod` → macOS 系统组件（geod）、`Containers/5ZSL2CJU2T.com.dingtalk.mac` → DingTalk、`Group Containers/group.com.apple.storekit` → macOS 系统组件（storekit）。
- 新增容器扫描单测（跳过 UUID、沙盒/共享容器归因、设置字段），共 32 项单测。

## 0.7.0
- 扩展只读扫描范围到 `~/Library/Application Support`：新增「应用数据」筛选标签和设置开关 `includeAppSupport`（默认开启），按有上限的快速估算取占用最大的 20 个应用数据目录；单目录最多 12000 文件 / 4 层 / 0.8 秒，总耗时上限 10 秒，超出时标记快速估算。
- 应用数据目录归因：修复带前缀名称（如 `Application Support/`、`Caches/`）干扰已安装应用匹配和反向域名识别的问题；`_apply_knowledge_attribution` 不再覆盖 `source=metadata` 的本地元数据归属。
- 反向域名归因增强：支持 `group.` 前缀、Apple 开发团队前缀（10 位大写字母数字）及更多 TLD；未知厂商且末段为 `mac`/`macos`/`client`/`desktop` 等平台后缀时改用厂商名作为归属主体，避免把 `com.dingtalk.mac` 显示成「mac 相关应用」。
- 知识包 v4：新增「微信开发者工具（WeChat DevTools）」条目，共 104 条。
- 新增 3 项单测（应用数据扫描与归因、元数据归属不被覆盖、group/团队前缀反向域名），共 31 项单测。

## 0.6.4
- 知识包 v3：条目从 50 扩充到 103 条，新增 AI 编程工具（Claude Code、Gemini CLI、Qwen Code、OpenCode、Aider、Windsurf、Kiro、Zed）、语言/版本管理工具（Bun、Deno、Volta、fnm、asdf、mise、NuGet、dotnet、Composer、RubyGems、Bundler、Go、SwiftPM、Kotlin/Native、node-gyp、LM Studio、AWS/Azure CLI、~/.config、VS Code Insiders、~/.ssh、~/.gnupg）以及 Homebrew、pip、uv、Poetry、go-build、ms-playwright、Electron、CocoaPods、JetBrains、Chrome、Microsoft、Firefox、Spotify、Slack、Discord、ChatGPT、微信、Xcode、Apple Music、Safari、iCloud 等缓存条目。
- 本地证据新增元数据探测：只读目录内最多 12 个目录 / 3 层内的 `package.json`、`pyproject.toml`、`Cargo.toml`、`go.mod`、`composer.json` 和 `.app/.bundle/Contents/Info.plist`，提取项目名/应用名/bundle id/描述，并写入归属候选（`source=metadata`）；敏感文件名继续跳过、token 等自动脱敏。
- 本地已知目录约定扩充到 60+ 项，离线也能识别常见开发工具和 AI 工具数据目录。
- 模型结果证据校验：模型给出的软件名如果没有出现在目录名、路径、本地线索、知识包或归属候选里，自动降级为 low 并标注“模型推测，缺少直接证据”；完全无线索时输出“无法确定（缺少可识别线索）”并给出目录内可见内容。
- 已安装应用匹配优化：应用显示名精确/包含匹配优先于只在 bundle id 中出现的匹配，修复 `.workbuddy` 被 WebGent 误抢（现在优先匹配 WorkBuddy）。
- 新增 6 项单测（package.json、Info.plist、pyproject/go.mod 元数据归因、无依据猜测降级、有依据猜测保留、应用名优先匹配），共 29 项单测。

## 0.6.3
- Intel Mac 内置模型支持：在 `app/runtime.py` 增加 llama.cpp 官方 macOS x64 运行时（b13171）自动下载与安装，存放于 `~/Library/Application Support/DeepCleanGent/runtime/llama-x64/`，不再要求 Intel 用户切换到 Ollama。
- 运行时下载增加官方 sha256 校验（arm64/x64 都会校验），x64 线路按镜像优先、失败自动切换；校验不通过自动换线路。
- 移除 `app/model.py` / `app/runtime.py` 中的“Intel 暂不支持内置模型”提示，改为自动准备 x64 运行时。
- 新增 2 项单测（x64 运行时计划、x64 压缩包解压与动态库符号链接），共 23 项。

# CHANGELOG

## 0.6.2 — 2026-12-17

- 未知 bundle id 目录自动归因：目录名是 `com.apple.xxx`、`com.tencent.xxx`、`com.netease.xxx` 等反向域名格式时，不再只显示“无法确定”；自动说明厂商（Apple/macOS 系统组件、腾讯、网易、Google、Microsoft、字节跳动、米哈游等）与末段应用/组件名；`com.xxx.霍格沃茨之遗` 这类游戏目录会写明“bundle id 为 … 的应用或游戏「霍格沃茨之遗」的数据/缓存目录”，并注明前缀是开发者标识。
- 知识包归属接入详情卡片：知识包命中的目录（如 `Caches/com.apple.helpd`、`wocloud`）会直接把知识包归属写入 `attributionHint`，在「归属判断（本地证据 / 知识包）」卡片和列表副标题直接显示；知识包高置信度归属可覆盖较弱的反向域名推断，但不会覆盖本机已安装应用 / 配置 / 配置路径的更强归属。
- 模型判断使用知识包/归属里的专用说明：`model._apply_attribution` 优先采用归属候选自带的 `whyLeft` / `deleteImpact`，保留知识包中“可删/会重新生成/不要删”的具体删除影响，不再统一改成泛泛提示。
- 本机已安装应用扫描补充 `/System/Applications/Utilities` 与 `/Applications/Utilities`。
- 新增反向域名归因、知识包归属桥接与模型说明保留测试，共 21 项单测。

## 0.6.1 — 2026-12-17

- 知识包扩充到 **50 条**：补齐 Trae / Trae CN、OpenAI Codex、MiniMax、微信小程序运行环境、流量监控器 联通版、Cursor、VS Code、Wine、npm/Yarn/pnpm、Ollama、Android 模拟器、Flutter pub、Conda、Maven、pyenv/rbenv、Jupyter、Expo、Terraform、Kubernetes、SDKMAN、CocoaPods、PlatformIO、ESP-IDF、联通云盘、Playwright 等常见数据目录，以及 `~/Library/Caches` 下的 GeoServices、helpd、TypeScript、cacheimage、App Store、Apple 媒体服务、网易 UU 远程、腾讯 WorkBuddy、EdgeUpdater、小米互联等缓存归属；内置 `app/data/knowledge.json` 同步更新。
- 候选知识 id 冲突修复：不同路径的同名目录不再互相覆盖，第二个起自动追加路径哈希后缀；同一路径重复分析保留原 id，只更新内容。
- 自选目录扫描性能保护：单个目录最多遍历 2 万文件 / 6 层 / 2.5 秒，总耗时上限 12 秒；达到上限时显示“快速估算（已到遍历上限）”，不再长时间卡住；自动跳过 `/`、`/tmp`、`/System`、`/Volumes` 根等系统与临时目录；扫描时逐项显示进度（如 1/3），完成状态提示跳过数量；设置界面补充说明。
- 新增候选 id 冲突与扫描上限单测，共 19 项单测。

## 0.6.0 — 2026-12-17

- 软件检查更新：新增 `app/updater.py` 读取 GitHub 最新 Release（api.github.com，带 10 分钟缓存），与 Info.plist 当前版本比较；顶部发现新版本时显示入口，设置里可手动「检查更新」并打开发布页（`GET /api/update/check`、`POST /api/open-url`）。
- 扫描范围扩展：默认只读分析 `~/Library/Caches`（按体积取最大的 20 个顶层缓存目录，≥1MB），设置里新增「纳入 ~/Library/Caches 应用缓存」开关；新增「额外扫描目录」多行输入与「选择目录…」系统文件夹选择框（`POST /api/pick-folder`），支持 `~` 展开、跳过不存在或符号链接项；列表新增「应用缓存」筛选。
- 本地归属直接展示：详情新增「本地归属判断」卡片（归属软件、置信度、用途、判断依据）；列表条目的副标题优先显示本地归属结果；已有确定归属时仍使用本地证据固定说明。
- 新增 `TestScanScope`、`TestUpdater` 单测（共 16 项）。

## 0.5.0 — 2026-12-17

- 知识包自动同步：App 启动后后台检查 GitHub 知识包更新（默认开启，可在设置里关闭），不阻塞界面；版本有更新时自动刷新已扫描条目的知识匹配；同步结果/失败提示显示在设置与顶部徽标提示里。
- 本地证据增强：扫描时自动读取目录前 14 项名称、少量非敏感配置片段（自动隐藏 token/apiKey/secret 等敏感值），并与本机「应用程序」里的应用名和 bundle id 做匹配；结果作为「本地线索」展示并传给模型。
- 模型归属判断增强：程序先结合本机已安装应用匹配、配置字段、通用目录约定给出 `suggestedOwner`，模型结果仍写「无法确定」时自动采用该归属；已有确定归属时用途/残留原因/删除影响使用基于本地证据的固定说明，避免小模型编造软件来历；分析缓存键加入本地线索与归属候选，线索变化自动失效重算。
- 新增本地证据与缓存键单元测试（共 11 项单测）。

## 0.4.0 — 2026-12-17

- 批量分析：新增「批量分析未命中（N）」按钮，顺序分析所有知识库未命中的条目，显示进度条、当前目录、成功/缓存/失败计数，可随时取消。
- 分析结果缓存：新增 `analysis-cache.json`，按目录路径、大小、修改时间、知识命中和模型身份生成缓存键；重复查看或重新扫描后直接复用缓存，不再重复调用本地模型；点「重新让模型分析」可强制刷新。切换模型/知识命中变化时自动失效。
- 候选知识管理：设置里新增「管理候选」弹窗，可查看候选列表，修改标题、归属、用途、为什么留着、删除影响、置信度后保存，或删除，或「合并到本地知识库」写入本机 `knowledge/local.json` 并立即参与知识匹配，同时移出候选列表。
- 界面重新选中条目时自动读取已有分析结果；缓存结果显示「来自缓存」标记；新增 `GET /api/analysis?path=`、`POST /api/analyze/batch`、`POST /api/analyze/cancel`、候选 update/delete/merge 接口。
- 新增候选编辑/合并/删除、分析缓存单测（共 9 项）。

## 0.3.0 — 2026-12-17

- 内置独立 Python 运行时（python-build-standalone 3.11.18，arm64 与 x86_64 双架构已打包并裁剪），普通用户无需安装 Xcode Command Line Tools 或其他 Python 即可启动本地服务。
- 原生外壳编译为 Universal（arm64 + x86_64）；Intel Mac 能打开界面，内置模型依赖的 llama.cpp 目前仍只有 arm64，Intel 上会明确提示切换外部本地服务（Ollama / llama-server）。
- 新增模型档位：默认 Qwen2.5-1.5B-Instruct，可切换 Qwen2.5-0.5B-Instruct 轻量档；下载前检查磁盘剩余空间，支持取消下载并保留已下载部分用于续传。
- 新增知识包候选机制：模型解释过但知识库未命中的目录会自动记录为候选，设置里可查看数量并「导出候选知识包」JSON（写入 Downloads 并定位文件），审核后合并进 DeepCleanGent-Knowledge 仓库发版。
- 修复取消下载按钮未正确隐藏的样式问题；新增候选知识单元测试（共 7 项单测）。

## 0.2.0 — 2026-12-17

- 内置本地模型：App 包内自带 llama.cpp（macOS arm64）运行时；设置里一次点击从 ModelScope 镜像下载 Qwen2.5-1.5B-Instruct Q4_K_M（约 1.1 GB，断点续传），自动启动并管理 llama-server（仅 127.0.0.1 随机端口）。
- 模型已下载后，启动 App 自动加载内置模型；退出 App / 停止按钮会结束 llama-server，启动时清理上次异常退出留下的进程。
- 设置弹窗新增「内置模型 / 外部本地服务」切换；顶部状态徽标显示未下载、下载百分比、启动中、运行中、未启动、出错等状态，点击可直接打开设置。
- GitHub 知识包 `baikaylyn/DeepCleanGent-Knowledge` 已创建并发布 v1（9 条）；同步遇到 GitHub 直连超时自动改用镜像回退。
- 模型调用改为按实际模式选择接口：内置模式使用本机 llama-server，外部模式继续兼容 Ollama。

## 0.1.0 — 2026-12-16

首个可运行版本：

- 新建独立 App `DeepCleanGent`（bundle id `com.wilkins.deepcleangent`），复用 ClearGent 扫描内核，第一版只读分析。
- 新增主目录顶层隐藏目录扫描（≥30 MB）、本地知识库匹配、GitHub Release 知识包同步（manifest / sha256 校验）。
- 接入 OpenAI 兼容本地模型接口（默认 Ollama `qwen2.5:1.5b`），返回固定结构化 JSON（归属、用途、留存原因、删除影响、置信度、依据、是否需补充证据）；模型不可用时保留本地结果并显示中文错误。
- 搭建本地 HTTP 服务与暗色 Web 界面：条目列表、筛选、本地证据、知识包匹配、本地模型判断、设置与同步知识包。
- 原生 WKWebView 外壳启动本地服务并加载界面；日志写入 `~/Library/Logs/DeepCleanGent.log`。
- 修复首次启动扫描卡在 macOS「访问可移除宗卷上的文件」授权框：`shader_cache_items()` 对指向外接盘的快捷方式改为 `os.readlink` 只读链接文字，不访问目标盘。
- 构建脚本改用 `osascript` 退出旧实例；单测 5 项与 `./verify.sh` 全部通过。