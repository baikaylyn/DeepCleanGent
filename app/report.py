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
    generated_at = time.strftime("%Y-%m-%d %H:%M:%S")
    path = os.path.join(dest_dir, "DeepCleanGent-分析报告-%s.md" % stamp)
    html_path = os.path.join(dest_dir, "DeepCleanGent-分析报告-%s.html" % stamp)
    text = build_report(items, generated_at=generated_at)
    html_text = build_html_report(items, generated_at=generated_at)
    for target, content in ((path, text), (html_path, html_text)):
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp, target)
    residue = 0
    for it in items:
        state, _ = _status_of(it)
        if state == "not_found":
            residue += 1
    return {"path": path, "htmlPath": html_path, "count": len(items), "residueCount": residue}


def _html_escape(value):
    import html
    return html.escape(str(value or ""))


def _display_title(item):
    return str(item.get("name") or os.path.basename(str(item.get("path") or "")) or "未命名")


def _impact_of(item, attr):
    impact = attr.get("deleteImpact")
    if impact:
        return impact
    for m in item.get("knowledgeMatches") or []:
        if isinstance(m, dict) and m.get("deleteImpact"):
            return m.get("deleteImpact")
    return ""


def build_html_report(items, generated_at=None):
    """生成自包含的只读 HTML 分析报告（无外部资源，可离线打开）。"""
    items = list(items or [])
    groups = {k: 0 for k in STATUS_ORDER}
    rows = []
    for it in items:
        state, attr = _status_of(it)
        groups[state] += 1
        st = attr.get("installStatus") if isinstance(attr.get("installStatus"), dict) else {}
        advice = st.get("advice") or advice_for_state(state)
        impact = _impact_of(it, attr)
        title = _display_title(it)
        owner = attr.get("owner") or "尚未确认"
        rows.append(
            '<tr data-state="%s" data-search="%s">'
            '<td class="col-name"><div class="name">%s</div><div class="path">%s</div>%s</td>'
            '<td><div class="owner">%s</div><div class="muted">%s</div></td>'
            '<td><span class="pill st-%s">%s</span>%s</td>'
            '<td class="size">%s</td>'
            '<td><div>%s</div>%s</td>'
            '<td><div class="muted">%s</div><div class="muted">%s</div>%s</td>'
            '</tr>' % (
                _html_escape(state),
                _html_escape(" ".join([title, owner, state, it.get("kind") or "", it.get("path") or ""]).lower()),
                _html_escape(title),
                _html_escape(it.get("path") or ""),
                ('<div class="muted">%s · %s</div>' % (_html_escape(it.get("kind") or ""), _html_escape(it.get("locationTitle") or it.get("locationShort") or ""))) if (it.get("kind") or it.get("locationTitle") or it.get("locationShort")) else "",
                _html_escape(owner),
                _html_escape(attr.get("purpose") or ""),
                _html_escape(state),
                _html_escape(STATUS_LABELS.get(state, state)),
                ('<div class="note">%s</div>' % _html_escape(st.get("note"))) if st.get("note") else "",
                _html_escape(_human(it.get("sizeBytes"))),
                _html_escape(advice),
                ('<div class="impact">删除影响：%s</div>' % _html_escape(impact)) if impact else "",
                ('判断依据：%s' % _html_escape(attr.get("basis"))) if attr.get("basis") else "",
                _html_escape(attr.get("confidence") or ""),
                ('<div class="muted">置信度：%s</div>' % _html_escape(attr.get("confidence") or "unknown")) if attr.get("owner") else "",
            )
        )
    generated_at = generated_at or time.strftime("%Y-%m-%d %H:%M:%S")
    cards = []
    for k in STATUS_ORDER:
        cards.append('<div class="stat"><div class="stat-num">%d</div><div class="stat-label">%s</div></div>' % (
            groups[k], _html_escape(STATUS_LABELS[k])))
    filters = ['<button class="filter active" data-filter="all">全部（%d）</button>' % len(items)]
    for k in STATUS_ORDER:
        if groups[k]:
            filters.append('<button class="filter" data-filter="%s">%s（%d）</button>' % (
                _html_escape(k), _html_escape(STATUS_LABELS[k]), groups[k]))
    body = "\n".join(rows) if rows else '<tr><td colspan="6" class="empty">暂无扫描结果</td></tr>'
    return """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DeepCleanGent 只读分析报告</title>
<style>
:root { color-scheme: dark; --bg:#0d1117; --panel:#161b22; --line:#2d333b; --text:#e6edf3;
  --muted:#8b949e; --accent:#58a6ff; --good:#3fb950; --warn:#d29922; --bad:#f85149; --chip:#21262d; }
* { box-sizing:border-box; }
body { margin:0; padding:28px; background:var(--bg); color:var(--text);
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Helvetica Neue",Arial,sans-serif; }
.wrap { max-width:1500px; margin:0 auto; }
h1 { margin:0 0 6px; font-size:24px; letter-spacing:.2px; }
.sub { color:var(--muted); font-size:13px; margin-bottom:14px; }
.notice { background:#1c2128; border:1px solid var(--line); border-left:3px solid var(--accent);
  border-radius:8px; padding:10px 14px; color:#c9d1d9; font-size:13px; line-height:1.6; margin-bottom:18px; }
.stats { display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:10px; margin-bottom:16px; }
.stat { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:12px 14px; }
.stat-num { font-size:26px; font-weight:700; }
.stat-label { color:var(--muted); font-size:12px; margin-top:2px; }
.toolbar { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:12px; }
.filter { background:var(--chip); color:var(--text); border:1px solid var(--line); border-radius:99px;
  padding:6px 12px; font-size:12px; cursor:pointer; }
.filter.active { border-color:var(--accent); color:var(--accent); }
#q { margin-left:auto; background:var(--panel); border:1px solid var(--line); color:var(--text);
  border-radius:8px; padding:8px 12px; font-size:13px; width:300px; max-width:100%; }
.table-wrap { overflow:auto; border:1px solid var(--line); border-radius:10px; background:var(--panel); }
table { border-collapse:collapse; width:100%; min-width:1200px; font-size:13px; }
th { position:sticky; top:0; background:#1c2128; color:var(--muted); text-align:left; font-weight:600;
  padding:10px 12px; border-bottom:1px solid var(--line); white-space:nowrap; }
td { vertical-align:top; padding:11px 12px; border-bottom:1px solid #21262d; line-height:1.55; }
tr:last-child td { border-bottom:none; }
tr:hover td { background:#1b222c; }
.name { font-weight:600; word-break:break-all; }
.path { color:var(--muted); font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:11px;
  word-break:break-all; margin-top:2px; }
.muted { color:var(--muted); font-size:12px; }
.owner { font-weight:600; }
.size { white-space:nowrap; font-variant-numeric:tabular-nums; }
.pill { display:inline-block; padding:2px 8px; border-radius:99px; font-size:11px; font-weight:600;
  background:var(--chip); border:1px solid var(--line); }
.st-not_found { color:var(--warn); border-color:#9e6a03; }
.st-installed { color:var(--good); border-color:#238636; }
.st-system { color:var(--accent); border-color:#1f6feb; }
.st-project { color:#bc8cff; border-color:#8957e5; }
.st-unknown { color:var(--muted); }
.note, .impact { margin-top:4px; font-size:12px; color:#c9d1d9; }
.impact { color:var(--warn); }
.col-name { max-width:310px; }
.empty { text-align:center; color:var(--muted); padding:40px; }
.foot { color:var(--muted); font-size:12px; margin-top:14px; }
@media (max-width:900px) { .stats { grid-template-columns:repeat(2,minmax(0,1fr)); } body { padding:16px; } }
</style>
</head>
<body>
<div class="wrap">
  <h1>DeepCleanGent 只读分析报告</h1>
  <div class="sub">生成时间：__GENERATED__ · 条目总数：__TOTAL__ · 本报告不会删除任何文件</div>
  <div class="notice">按关联软件状态分组展示。处置建议与删除影响来自本地线索或知识包，仅作只读参考；清理前请自行确认并备份重要数据。</div>
  <div class="stats">__CARDS__</div>
  <div class="toolbar">__FILTERS__<input id="q" placeholder="搜索名称、归属、路径…"></div>
  <div class="table-wrap">
    <table>
      <thead><tr><th>名称 / 路径 / 类型</th><th>归属软件或项目 / 用途</th><th>关联软件状态</th><th>大小</th><th>处置建议 / 删除影响</th><th>判断依据</th></tr></thead>
      <tbody>__ROWS__</tbody>
    </table>
  </div>
  <div class="foot">DeepCleanGent · 本地只读目录深度归因工具 · 不联网删除任何文件</div>
</div>
<script>
(function(){
  var active = "all";
  var buttons = Array.prototype.slice.call(document.querySelectorAll(".filter"));
  var rows = Array.prototype.slice.call(document.querySelectorAll("tbody tr[data-state]"));
  var q = document.getElementById("q");
  function apply(){
    var kw = (q.value || "").trim().toLowerCase();
    rows.forEach(function(r){
      var okState = active === "all" || r.getAttribute("data-state") === active;
      var okKw = !kw || (r.getAttribute("data-search") || "").indexOf(kw) >= 0;
      r.style.display = (okState && okKw) ? "" : "none";
    });
  }
  buttons.forEach(function(b){
    b.addEventListener("click", function(){
      buttons.forEach(function(x){ x.classList.remove("active"); });
      b.classList.add("active");
      active = b.getAttribute("data-filter");
      apply();
    });
  });
  q.addEventListener("input", apply);
})();
</script>
</body>
</html>
""" .replace("__GENERATED__", _html_escape(generated_at)).replace("__TOTAL__", str(len(items))).replace("__CARDS__", "".join(cards)).replace("__FILTERS__", "".join(filters)).replace("__ROWS__", body)
