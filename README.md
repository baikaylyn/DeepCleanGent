# DeepCleanGent

> 本地小模型 + 可更新知识包的「深度目录归因」工具（第一版只读分析，不做删除）。

DeepCleanGent 复用 ClearGent 的扫描内核，但目标不同：不只判断「能不能清」，而是尽量说清楚每个大目录 / 隐藏目录 **是什么软件生成的、用来做什么、为什么还留着、删掉会影响什么**。

## 下载安装

- Release 页面：<https://github.com/baikaylyn/DeepCleanGent/releases/latest>
- 安装包：`DeepCleanGent-0.19.0.dmg`（macOS 11+，Apple Silicon 使用包内 arm64 运行时，Intel 首次使用自动下载 x64 运行时；模型首次使用在 App 内下载）
- 首次打开如遇系统拦阻：右键 App → 打开，或到「系统设置 → 隐私与安全性」允许。

## 当前版本（0.19.0）

- 同步 WorkBuddy 数据目录只读解释：`.workbuddy` / `.workbuddy-ai` 的 `workspace/sessions` 明确说明为 `modify_backup_v2/commits/*/snapshots` 修改前回退快照；只有经 ClearGent 1.7.0 大文件模式核验（GitHub Release 或外置卷同名同大小且 SHA-256 一致）的安装包快照才标「已验证备份」，其余保留；DeepCleanGent 仍只读、不参与删除。内置知识库与 GitHub 知识包同步 v7。
- 新增「扫描历史对比」：每次扫描完成后在本地保存轻量快照（最多保留 10 次），下次扫描时自动标注每个目录为「新增 / 变大 / 变小 / 持平 / 首次扫描基线」，并统计消失目录与总体积变化（变化阈值 1 MB，避免轻微波动刷屏）。
- 顶栏状态区下方新增历史摘要条（新增/变大/变小/消失数量、总体积增减、已消失目录名），支持一键「只看变化」；侧栏新增「较上次变化」筛选标签，列表和详情页同步显示变化徽标与上次体积对比。
- 历史快照仅保存在 `~/Library/Application Support/DeepCleanGent/history.json`，只记录路径、体积、归属等轻量信息，不上传网络、不影响扫描速度；单测增至 47 项。

- 新增「追问本地模型」：选中任意目录后，可在详情页继续追问本地模型（如「能直接删吗」「为什么现在还在」「会不会有登录信息」），模型只基于当前目录的本地证据、知识包匹配、已有模型判断和最近 6 条对话回答，并加入重复短语/重复句清理与采样惩罚，抑制 1.5B 小模型偶发复读；涉及登录/密码/密钥等敏感追问时不允许断言「绝对不含」，会追加谨慎提示；附带 4 个快捷问题，输入框支持回车发送，历史对话按目录分开保存在本次会话中，不落盘、不执行任何删除。
- 详情页在后台 900ms 轮询刷新时改为按内容签名比对，仅当条目、分析结果、追问状态或模型名称变化时才重绘，避免输入框内容与焦点被轮询清空。
- macOS 原生 WKWebView 外壳（`/Applications/DeepCleanGent.app`），内部启动 App 自带的独立 Python 运行时运行本地服务（用户无需另装 Python / Command Line Tools），只监听 `127.0.0.1`。
- 扫描 ClearGent 的残留 / 缓存 / 大文件位置，并补充主目录顶层隐藏目录（≥30 MB，最多 40 个；跳过 `.Trash` / `.ssh` / `.git` 等）。
- 内置知识库 `app/data/knowledge.json`（109 条），按目录名、bundle id、路径和关键词命中并返回匹配理由。
- 新增专属应用图标与界面 Logo：与 Gent 系列统一的浅白圆角玻璃底、青绿渐变文件夹与放大镜、暖橙星光点缀，已生成 AppIcon.icns 并用于应用图标、窗口顶栏 Logo 与网页 favicon；图标生成脚本改为直接基于 1024 源图（不依赖 Pillow）。
- 顶栏新增「复核可能残留（N）」：只把可能残留（本机未找到已安装应用）和尚未确认归属的条目交给本地模型逐项复核，与「批量分析未命中」分开；尚未确认归属的条目也会显示处置建议。
- 新增自包含 HTML 可视化报告：点击「导出报告」时同时生成 Markdown 与 HTML（深色界面、状态统计卡片、按关联状态筛选、关键字搜索、归属/用途/处置建议/删除影响/判断依据一览），可离线打开与分享。
- 归属卡片新增「处置建议」：按关联软件状态自动给出只读参考（可能已卸载/仍已安装/系统组件/项目元数据），报告新增总览表、逐项处置建议与判断依据。
- 新增「可能残留」筛选标签：只显示本机未找到已安装应用的条目，列表副标题标注「可能已卸载」；顶部新增「导出报告」按钮，把当前扫描结果按可能残留/已安装应用/系统组件/项目元数据分组导出为 Markdown 报告到 Downloads。
- 归属卡片新增「关联软件状态」：标注本机已安装（含应用路径）、macOS 系统组件、未检测到已安装应用（可能已卸载/名称不同/命令行工具）或来自项目元数据；按软件名/括号别名严格匹配，避免把微信开发者工具误配到 WeChat。
- 新增 `~/Library/Preferences` 偏好设置文件扫描（`.plist`，≥8 KB，取占用最大的 20 项，默认开启、设置可关闭）；去掉 `.plist` 后缀后按包标识/厂商/已安装应用归因，归入「其他残留」筛选标签。
- 新增 `~/Library/Logs`、`~/Library/HTTPStorages`、`~/Library/WebKit`、`~/Library/Saved Application State` 其他残留扫描（默认开启，设置可关闭，合计取占用最大的 20 项）；`DiagnosticReports` 自动识别为 macOS 诊断报告，`.savedState` 自动按对应包标识归因。
- 新增 `~/Library/Containers`（沙盒应用容器）与 `~/Library/Group Containers`（应用共享容器）只读扫描：默认开启，设置里可关闭，各取占用最大的 15 项；自动跳过无应用名的纯 UUID 目录，目录仍按包标识/厂商自动归因。
- 新增 `~/Library/Application Support` 应用数据扫描（默认开启，设置里可关闭，取占用最大的 20 项；单目录有文件数/深度/时间上限，避免卡顿）。
- 应用数据目录同样自动读取目录内项目/应用元数据、已安装应用匹配、反向域名与知识包归因；本机元数据置信度较高时不会被较弱的知识包命中覆盖。
- 反向域名归因支持 `group.` 前缀和 Apple 开发团队前缀（如 `group.com.tencent.xinWeChat`、`5ZSL2CJU2T.com.dingtalk.mac`），未知厂商且末段为 `mac`/`client` 等平台后缀时按厂商名展示。
- 支持从 GitHub Release 的 `manifest.json` 同步知识包（校验 `sha256`），缓存在 `~/Library/Application Support/DeepCleanGent/knowledge/`；默认启动后后台自动检查更新（设置里可关闭），也可手动点「同步知识包」。
- 本地证据增强：自动提取目录内容名称、非敏感配置线索（token/apiKey 等自动隐藏），并匹配本机已安装应用名和 bundle id，作为「本地线索」展示并交给模型判断归属。
- 内置本地模型（推荐）：App 自带 llama.cpp 运行时，首次在设置里点一次「下载并启动内置模型」，从国内镜像下载 Qwen2.5-1.5B-Instruct（Q4_K_M，约 1.1 GB，支持断点续传），之后每次启动 App 自动加载；也支持切换为外部 Ollama / llama-server。发送前把本地用户名脱敏成 `~`。
- 批量分析未命中项：顶部「批量分析未命中（N）」顺序分析所有未命中知识库的目录，带进度条与取消；分析结果按目录信息 + 知识命中 + 模型缓存，相同条件不重复请求模型，点「重新让模型分析」强制刷新。
- 候选知识管理：模型分析未命中目录后自动记为候选；设置 →「管理候选」可编辑归属/用途/删除影响/置信度，删除，或一键「合并到本地知识库」（写入 `knowledge/local.json` 立即生效）；也可导出 JSON 合并进 GitHub 知识包仓库。
- 模型归属增强：要求结合本机应用匹配、目录内容、配置线索和常见目录约定尽量点名具体软件/项目，证据完全不足才标「无法确定」。
- 未知 bundle id 目录自动归因：`com.apple.*`、`com.tencent.*`、`com.xxx.游戏名` 等自动写明厂商与包名；知识包命中的目录直接把归属、用途和删除影响写进归属卡片。
- 陌生目录元数据归因：自动检查目录内 3 层内的 `package.json`、`pyproject.toml`、`Cargo.toml`、`go.mod`、`composer.json` 和 `.app/.bundle/Contents/Info.plist`，直接识别项目名/应用名与 bundle id，不依赖知识包也能说清归属。
- 模型结论证据校验：没有本地证据支撑的模型猜测会降级为 low 并标注“模型推测，缺少直接证据”，不会直接当作确定软件名展示。
- 知识包覆盖常见开发工具、AI 编程工具、语言包管理器、应用缓存和 `~/Library/Caches` 系统缓存（109 条，启动自动同步 GitHub 最新版）。
- 自选目录扫描带快速估算上限（约 2 万文件 / 6 层 / 2.5 秒，总 12 秒），自动跳过系统/临时目录，并逐项显示进度。
- 候选知识同名目录自动加路径哈希，避免不同路径互相覆盖。
- 软件检查更新：启动后台检查 GitHub 最新 Release，顶部有新版入口，设置里可手动检查并打开发布页。
- 扫描范围扩展：默认纳入 `~/Library/Caches` 中占用最大的 20 个应用缓存（≥1MB，可关闭），设置里还可添加额外扫描目录或点击「选择目录…」选择；列表支持「应用缓存」筛选。
- 详情新增「本地归属判断」卡片，直接显示本地证据匹配到的软件、置信度和依据，模型不可用时也能看到。
- 第一版 **只读**：没有删除、移动或自动勾选按钮。

## 本地模型

**方式一：内置模型（默认）**

打开 DeepCleanGent → 右上角「设置」→「本地小模型」→ 点击「下载并启动内置模型」。下载完成后自动启动 llama-server（只监听 127.0.0.1 随机端口）；以后打开 App 会自动加载已下载的模型，不需要再手动操作。

模型保存在 `~/Library/Application Support/DeepCleanGent/models/qwen2.5-1.5b-instruct-q4_k_m.gguf`，运行日志 `~/Library/Logs/DeepCleanGent-llama.log`。停止 App 时会自动结束 llama-server。

**方式二：外部本地服务**

在设置中切到「外部本地服务」，可填 Ollama（`http://127.0.0.1:11434/v1/chat/completions`、`qwen2.5:1.5b`）或任意 OpenAI 兼容接口。

模型没下载/没启动/超时都不会影响本地证据和知识包结果，只会显示中文错误提示。

## 知识包

默认从 `https://github.com/baikaylyn/DeepCleanGent-Knowledge/releases/latest/download/manifest.json` 同步（已发布 v1，含 9 条起步条目；GitHub 直连超时会自动走镜像回退）。manifest 支持两种格式：

1. 带 `entries` 的 JSON（直接包含知识条目）；
2. 指向数据文件的清单：`{ "fileUrl": "https://.../knowledge.json", "sha256": "..." }`。

每条知识条目包含：`id`、`title`、`aliases`（目录名 / bundle id / 关键词）、`owner`、`kind`、`purpose`、`whyLeft`、`deleteImpact`、`risk`、`confidence`。下载后会保存到本地 `knowledge/knowledge.json` 与 `meta.json`，断网也能用内置 + 上次同步的版本。

## 关键路径

| 内容 | 路径 |
|---|---|
| 设置 | `~/Library/Application Support/DeepCleanGent/settings.json` |
| 本地知识包 | `~/Library/Application Support/DeepCleanGent/knowledge/` |
| 模型文件 | `~/Library/Application Support/DeepCleanGent/models/`（约 1.1 GB） |
| 运行日志 | `~/Library/Logs/DeepCleanGent.log`、`DeepCleanGent-llama.log` |
| 扫描核心 | `app/core.py`、`evidence.py`、`junk.py`、`large.py`（复制自 ClearGent，独立运行，不依赖已安装的 ClearGent） |
| 深度分析 | `app/deep_engine.py`、`deep_analyze.py`、`knowledge.py`、`model.py` |
| 本地服务与界面 | `app/server.py`、`app/web/` |

## 构建与验证

```bash
cd "/Users/wilkins-/开发台/DeepCleanGent"
./build.sh      # 编译、签名并安装到 /Applications/DeepCleanGent.app
./verify.sh     # 单测 + 原生外壳 + 包内副本 + 签名校验
```

说明：`build.sh` 用 `osascript` 退出正在运行的 App，避免 `pkill` 触发系统风险确认；扫描遇到指向外接盘的快捷方式只读链接文字，不访问目标盘（避免首次启动弹「访问可移除宗卷」授权框）。图标生成需要 Pillow，没有时自动跳过。

## 边界与下一步

- 只读分析；删除动作留给 ClearGent 或后续版本单独设计。
- 知识包仓库 `baikaylyn/DeepCleanGent-Knowledge` 已发布 v2（50 条），当前已扩充为 103 条；后续在仓库里改 `knowledge.json` 后运行 `./make-release.sh vN` 并创建 Release 即可更新。
- 内置运行时使用 llama.cpp 官方预编译包：Apple Silicon 随 App 提供 arm64（b13375）；Intel Mac 首次点击「下载并启动内置模型」时自动下载官方 x64 包（b13171，约 12MB，保存到 `~/Library/Application Support/DeepCleanGent/runtime/llama-x64/`）。两种架构的压缩包都会校验官方 sha256。
- 模型档位：默认 Qwen2.5-1.5B-Instruct（约 1.1 GB），可在设置里切换 Qwen2.5-0.5B-Instruct（约 491 MB）；下载前检查磁盘空间，可随时取消并续传。
- 知识包候选：内置模型解释过、但知识库未命中的目录会自动记为候选；设置里可「管理候选」（编辑/删除/合并到本机知识库）或「导出候选知识包」把 JSON 存到 Downloads，审核后合并进 DeepCleanGent-Knowledge 仓库发布新版本。
- 分析缓存保存在 `~/Library/Application Support/DeepCleanGent/analysis-cache.json`；本机合并知识保存在 `knowledge/local.json`。
- 未接入云端大模型，所有判断尽量留在本机。