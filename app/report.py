"""DeepCleanGent 只读分析报告导出（Markdown）。"""
from __future__ import annotations

import os
import time

try:
    from local_evidence import advice_for_state
except Exception:  # noqa: BLE001
    def advice_for_state(state):
        return "归属尚未确认：建议保留，并先查明来源。"


def _human(n):
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        n = 0.0
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "%.1f TB" % n


STATUS_LABELS = {
    "not_found": "可能残留（本机未找到已安装应用）",
    "installed": "本机已安装应用相关数据",
    "system": "macOS 系统组件",
    "project": "项目/应用元数据",
    "unknown": "尚未确认归属",
}
STATUS_ORDER = ("not_found", "installed", "system", "project", "unknown")


def _status_of(item):
    attr = item.get("attributionHint") if isinstance(item.get("attributionHint"), dict) else {}
    if not attr.get("owner"):
        return "unknown", attr
    st = attr.get("installStatus") if isinstance(attr.get("installStatus"), dict) else {}
    state = str(st.get("state") or "").strip()
    return (state if state in STATUS_LABELS else "unknown"), attr


def build_report(items, generated_at=None):
    items = list(items or [])
    groups = {k: [] for k in STATUS_ORDER}
    for it in items:
        state, attr = _status_of(it)
        groups[state].append((it, attr))
    generated_at = generated_at or time.strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "# DeepCleanGent 只读分析报告",
        "",
        "- 生成时间：%s" % generated_at,
        "- 条目总数：%d" % len(items),
    ]
    for k in STATUS_ORDER:
        lines.append("- %s：%d" % (STATUS_LABELS[k], len(groups[k])))
    lines.extend([
        "",
        "> DeepCleanGent 第一版只读分析，不会删除任何文件。以下按关联软件状态分组，供人工判断；删除影响来自本地线索或知识包，请结合实际情况决定。",
        "",
    ])
    if items:
        def _cell(val, limit=64):
            text = str(val or "").replace("|", "／").replace("\n", " ").strip()
            return text if len(text) <= limit else text[:limit - 1] + "…"
        lines.append("## 总览")
        lines.append("")
        lines.append("| 名称 | 归属软件/项目 | 关联软件状态 | 大小 | 处置建议 |")
        lines.append("|---|---|---|---|---|")
        for it in items:
            state, attr = _status_of(it)
            title = it.get("name") or os.path.basename(str(it.get("path") or "")) or "未命名"
            st = attr.get("installStatus") if isinstance(attr.get("installStatus"), dict) else {}
            advice = st.get("advice") or advice_for_state(state)
            lines.append("| %s | %s | %s | %s | %s |" % (
                _cell(title), _cell(attr.get("owner") or "尚未确认"),
                _cell(STATUS_LABELS.get(state, state), 40), _human(it.get("sizeBytes")),
                _cell(advice, 48)))
        lines.append("")
    for k in STATUS_ORDER:
        entries = groups[k]
        if not entries:
            continue
        lines.append("## %s（%d）" % (STATUS_LABELS[k], len(entries)))
        lines.append("")
        for it, attr in entries:
            title = str(it.get("name") or os.path.basename(str(it.get("path") or "")) or "未命名")
            lines.append("### %s" % title)
            lines.append("- 大小：%s" % _human(it.get("sizeBytes")))
            if it.get("kind"):
                lines.append("- 类型：%s" % it.get("kind"))
            if it.get("locationShort") or it.get("locationTitle"):
                lines.append("- 位置：%s" % (it.get("locationTitle") or it.get("locationShort")))
            if attr.get("owner"):
                lines.append("- 归属：%s（%s）" % (attr.get("owner"), attr.get("confidence") or "unknown"))
            if attr.get("purpose"):
                lines.append("- 用途：%s" % attr.get("purpose"))
            st = attr.get("installStatus") if isinstance(attr.get("installStatus"), dict) else {}
            if st.get("note"):
                lines.append("- 关联软件状态：%s" % st.get("note"))
            lines.append("- 处置建议：%s" % (st.get("advice") or advice_for_state(k)))
            if attr.get("basis"):
                lines.append("- 判断依据：%s" % attr.get("basis"))
            impact = attr.get("deleteImpact")
            if not impact:
                for m in it.get("knowledgeMatches") or []:
                    if isinstance(m, dict) and m.get("deleteImpact"):
                        impact = m.get("deleteImpact")
                        break
            if impact:
                lines.append("- 删除影响：%s" % impact)
            if it.get("path"):
                lines.append("- 路径：`%s`" % it.get("path"))
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def export(items, dest_dir=None):
    items = list(items or [])
    if not items:
        raise RuntimeError("还没有扫描结果：请先点击「重新扫描」。")
    dest_dir = dest_dir or os.path.expanduser("~/Downloads")
    if not os.path.isdir(dest_dir):
        dest_dir = os.path.expanduser("~/Library/Application Support/DeepCleanGent")
    os.makedirs(dest_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = os.path.join(dest_dir, "DeepCleanGent-分析报告-%s.md" % stamp)
    text = build_report(items)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)
    residue = 0
    for it in items:
        state, _ = _status_of(it)
        if state == "not_found":
            residue += 1
    return {"path": path, "count": len(items), "residueCount": residue}
