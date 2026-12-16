# CHANGELOG

## 0.1.0 — 2026-12-16

首个可运行版本：

- 新建独立 App `DeepCleanGent`（bundle id `com.wilkins.deepcleangent`），复用 ClearGent 扫描内核，第一版只读分析。
- 新增主目录顶层隐藏目录扫描（≥30 MB）、本地知识库匹配、GitHub Release 知识包同步（manifest / sha256 校验）。
- 接入 OpenAI 兼容本地模型接口（默认 Ollama `qwen2.5:1.5b`），返回固定结构化 JSON（归属、用途、留存原因、删除影响、置信度、依据、是否需补充证据）；模型不可用时保留本地结果并显示中文错误。
- 搭建本地 HTTP 服务与暗色 Web 界面：条目列表、筛选、本地证据、知识包匹配、本地模型判断、设置与同步知识包。
- 原生 WKWebView 外壳启动本地服务并加载界面；日志写入 `~/Library/Logs/DeepCleanGent.log`。
- 修复首次启动扫描卡在 macOS「访问可移除宗卷上的文件」授权框：`shader_cache_items()` 对指向外接盘的快捷方式改为 `os.readlink` 只读链接文字，不访问目标盘。
- 构建脚本改用 `osascript` 退出旧实例；单测 5 项与 `./verify.sh` 全部通过。