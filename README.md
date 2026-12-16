# DeepCleanGent

> 本地小模型 + 可更新知识包的「深度目录归因」工具（第一版只读分析，不做删除）。

DeepCleanGent 复用 ClearGent 的扫描内核，但目标不同：不只判断「能不能清」，而是尽量说清楚每个大目录 / 隐藏目录 **是什么软件生成的、用来做什么、为什么还留着、删掉会影响什么**。

## 当前版本（0.1.0）

- macOS 原生 WKWebView 外壳（`/Applications/DeepCleanGent.app`），内部启动本地 Python 服务，只监听 `127.0.0.1`。
- 扫描 ClearGent 的残留 / 缓存 / 大文件位置，并补充主目录顶层隐藏目录（≥30 MB，最多 40 个；跳过 `.Trash` / `.ssh` / `.git` 等）。
- 内置知识库 `app/data/knowledge.json`（9 条起步），按目录名、bundle id、路径和关键词命中并返回匹配理由。
- 支持从 GitHub Release 的 `manifest.json` 同步知识包（校验 `sha256`），缓存在 `~/Library/Application Support/DeepCleanGent/knowledge/`。
- 可选本地模型判断：OpenAI 兼容接口（默认 Ollama `http://127.0.0.1:11434/v1/chat/completions`，模型 `qwen2.5:1.5b`），发送前把本地用户名脱敏成 `~`。
- 第一版 **只读**：没有删除、移动或自动勾选按钮。

## 本地模型

当前不内置模型下载器，先准备 Ollama：

```bash
brew install ollama
ollama serve
ollama pull qwen2.5:1.5b
```

然后打开 DeepCleanGent → 设置，确认接口地址与模型名。界面右上角显示「本地模型配置」；点击条目里的「用本地模型分析」时才会真正连接。模型没启动或超时不会影响本地证据和知识包结果，只会显示中文错误提示。

## 知识包

默认从 `https://github.com/baikaylyn/DeepCleanGent-Knowledge/releases/latest/download/manifest.json` 同步。manifest 支持两种格式：

1. 带 `entries` 的 JSON（直接包含知识条目）；
2. 指向数据文件的清单：`{ "fileUrl": "https://.../knowledge.json", "sha256": "..." }`。

每条知识条目包含：`id`、`title`、`aliases`（目录名 / bundle id / 关键词）、`owner`、`kind`、`purpose`、`whyLeft`、`deleteImpact`、`risk`、`confidence`。下载后会保存到本地 `knowledge/knowledge.json` 与 `meta.json`，断网也能用内置 + 上次同步的版本。

## 关键路径

| 内容 | 路径 |
|---|---|
| 设置 | `~/Library/Application Support/DeepCleanGent/settings.json` |
| 本地知识包 | `~/Library/Application Support/DeepCleanGent/knowledge/` |
| 运行日志 | `~/Library/Logs/DeepCleanGent.log` |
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
- 当前知识包仓库尚未创建/发布，默认 manifest 地址在同步时会提示 404；内置知识包仍可用。
- 本地模型需要用户自行安装 Ollama；后续可评估应用内下载模型或内置 llama.cpp。
- 未接入云端大模型，所有判断尽量留在本机。