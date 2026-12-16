(function () {
  "use strict";

  const state = {
    data: null,
    filter: "all",
    query: "",
    selectedPath: null,
    listSig: "",
    analysis: {},
    analyzing: {},
    scanning: false,
    modelStatus: null,
    modelTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function human(bytes) {
    let v = Number(bytes || 0);
    const units = ["B", "KB", "MB", "GB", "TB"];
    for (let i = 0; i < units.length; i++) {
      if (v < 1024 || i === units.length - 1) {
        return (i === 0 ? v.toFixed(0) : v.toFixed(1)) + " " + units[i];
      }
      v /= 1024;
    }
    return "0 B";
  }

  async function api(path, opts) {
    const res = await fetch(path, opts || {});
    let data = null;
    try { data = await res.json(); } catch (e) { data = { ok: false, error: "返回不是 JSON" }; }
    return data || {};
  }

  function post(path, body) {
    return api(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  }

  function items() {
    return (state.data && state.data.items) || [];
  }

  function selectedItem() {
    return items().find((it) => it.path === state.selectedPath) || null;
  }

  function filteredItems() {
    const q = state.query.trim().toLowerCase();
    return items().filter((it) => {
      if (state.filter === "deep" && !it.needsDeep) return false;
      if (state.filter === "hidden" && it.location !== "homeHidden") return false;
      if (!q) return true;
      return [it.name, it.path, it.kind, it.whatItIs].join(" ").toLowerCase().includes(q);
    });
  }

  function runtimeLabel(st) {
    const rt = st || {};
    switch (rt.state) {
      case "running": return { text: "运行中", cls: "ok" };
      case "downloading_model":
      case "downloading_runtime":
      case "starting": {
        const pct = Math.max(0, Math.min(100, Math.round(Number(rt.progress || 0) * 100)));
        return { text: (rt.state === "starting" ? "启动中…" : "下载中 " + pct + "%"), cls: "warn" };
      }
      case "cancelling": return { text: "取消中…", cls: "warn" };
      case "model_missing": return { text: "未下载", cls: "warn" };
      case "runtime_missing": return { text: "不支持/缺失", cls: "warn" };
      case "stopped": return { text: "未启动", cls: "warn" };
      case "error": return { text: "出错", cls: "warn" };
      default: return { text: "未就绪", cls: "warn" };
    }
  }

  function renderTop() {
    const d = state.data || {};
    const kb = d.knowledge || {};
    const modelBadge = $("modelBadge");
    const mode = d.modelMode || "builtin";
    if (!d.modelEnabled) {
      modelBadge.textContent = "模型：已关闭";
      modelBadge.className = "badge";
    } else if (mode === "builtin") {
      const lab = runtimeLabel(d.modelRuntime || {});
      modelBadge.textContent = "内置模型：" + lab.text;
      modelBadge.className = "badge " + lab.cls;
    } else if (d.modelConfigured) {
      modelBadge.textContent = "外部模型：" + (d.modelName || "已配置");
      modelBadge.className = "badge ok";
    } else {
      modelBadge.textContent = "模型：未配置";
      modelBadge.className = "badge warn";
    }
    const kbBadge = $("kbBadge");
    const count = (kb.entryCount != null ? kb.entryCount : 0);
    const version = kb.version || "内置";
    kbBadge.textContent = "知识包：" + version + " · " + count + " 条";
    kbBadge.title = kb.source || "";
    kbBadge.className = "badge" + (kb.synced ? " ok" : "");
    $("statusText").textContent = d.status || "准备就绪";
    $("progressBar").style.width = Math.round((Number(d.progress || 0)) * 100) + "%";
    const total = items().reduce((a, it) => a + Number(it.sizeBytes || 0), 0);
    const deep = items().filter((it) => it.needsDeep).length;
    $("statsText").textContent = items().length + " 项 · " + human(total) + " · " + deep + " 项需深度分析";
    $("scanBtn").disabled = !!d.running;
    $("scanBtn").textContent = d.running ? "扫描中…" : "重新扫描";
  }

  function renderList(force) {
    const d = state.data || {};
    const sig = JSON.stringify([items().length, d.finishedAt, d.running, state.filter, state.query]);
    if (!force && sig === state.listSig) return;
    state.listSig = sig;
    const list = $("itemList");
    const arr = filteredItems();
    if (!arr.length) {
      list.innerHTML = '<div class="empty">' + (d.running ? "正在扫描…" : "没有符合条件的条目") + "</div>";
      return;
    }
    const html = arr.map((it) => {
      const active = it.path === state.selectedPath ? " active" : "";
      const dot = it.needsDeep ? " deep" : " ok";
      return '<div class="item' + active + '" data-path="' + esc(it.path) + '">' +
        '<span class="dot' + dot + '"></span>' +
        '<div class="item-main">' +
          '<div class="item-name">' + esc(it.name) + '</div>' +
          '<div class="item-kind">' + esc(it.kind || "未分类") + '</div>' +
        '</div>' +
        '<div class="item-size">' + human(it.sizeBytes) + '</div>' +
      '</div>';
    }).join("");
    list.innerHTML = html;
    list.querySelectorAll(".item").forEach((el) => {
      el.addEventListener("click", () => {
        state.selectedPath = el.getAttribute("data-path");
        renderList(true);
        renderDetail();
      });
    });
  }

  function confidenceLabel(c) {
    return { high: "高置信度", medium: "中置信度", low: "低置信度" }[c] || (c || "未知");
  }

  function matchesHtml(matches) {
    if (!matches || !matches.length) {
      return '<div class="card muted">知识包没有命中这个目录。可以点击「同步知识包」更新，或让本地模型结合本地证据判断。</div>';
    }
    return '<div class="card">' + matches.map((m) => {
      return '<div class="kb-entry">' +
        '<div class="kb-title">' + esc(m.title || m.owner || "未命名条目") +
          ' <span class="pill accent">' + esc(confidenceLabel(m.confidence)) + '</span></div>' +
        (m.owner ? '<div class="kb-reason">归属：' + esc(m.owner) + '</div>' : '') +
        (m.purpose ? '<div style="margin-top:5px">' + esc(m.purpose) + '</div>' : '') +
        (m.deleteImpact ? '<div class="kb-reason" style="margin-top:5px">删除影响：' + esc(m.deleteImpact) + '</div>' : '') +
        ((m.matchReasons && m.matchReasons.length) ? '<div class="kb-reason">匹配依据：' + esc(m.matchReasons.join("；")) + '</div>' : '') +
      '</div>';
    }).join("") + '</div>';
  }

  function modelResultHtml(path) {
    const a = state.analysis[path];
    if (state.analyzing[path]) {
      return '<div class="card muted"><span class="spinner"></span>正在请本地模型结合证据判断…第一次加载模型可能需要十几秒。</div>';
    }
    if (!a) return "";
    let html = "";
    if (a.modelUsed && a.model) {
      const m = a.model;
      html += '<div class="card analysis-card">' +
        '<div class="analysis-title"><span>本地模型判断</span><span class="pill ' +
          (m.confidence === "high" ? "good" : (m.confidence === "low" ? "warn" : "accent")) + '">' +
          esc(confidenceLabel(m.confidence)) + '</span></div>' +
        '<div class="kv">' +
          '<div class="k">归属</div><div class="v">' + esc(m.owner) + '</div>' +
          '<div class="k">是什么</div><div class="v">' + esc(m.purpose) + '</div>' +
          '<div class="k">为什么在</div><div class="v">' + esc(m.whyLeft) + '</div>' +
          '<div class="k">删除影响</div><div class="v">' + esc(m.deleteImpact) + '</div>' +
        '</div>' +
        (m.basis && m.basis.length ? '<div class="kb-reason" style="margin-top:9px">判断依据：' + esc(m.basis.join("；")) + '</div>' : '') +
        (m.needsMoreEvidence ? '<div class="kb-reason" style="margin-top:6px">模型认为证据还不够，建议保留并人工确认。</div>' : '') +
      '</div>';
    }
    if (a.candidateSaved) {
      html += '<div class="candidate-note">已自动记录为知识候选：可在设置顶部「导出候选知识包」，审核后合并进 GitHub 知识库。</div>';
    }
    if (a.modelError) {
      html += '<div class="error-box">' + esc(a.modelError) + '</div>';
    }
    return html;
  }

  function renderDetail() {
    const box = $("detail");
    const it = selectedItem();
    if (!it) {
      box.innerHTML = '<div class="empty-detail"><div class="empty-icon">⌕</div>' +
        '<div>选择左侧条目查看本地证据、知识包匹配和本地模型判断</div></div>';
      return;
    }
    const matches = it.knowledgeMatches || [];
    const cache = state.analysis[it.path];
    const shownMatches = (cache && cache.matches) ? cache.matches : matches;
    const ev = it.evidence || [];
    const html =
      '<div class="detail-head">' +
        '<div style="min-width:0">' +
          '<div class="detail-title">' + esc(it.name) + '</div>' +
          '<div class="detail-path">' + esc(it.path) + '</div>' +
          '<div class="detail-meta">' +
            '<span class="pill">' + esc(it.kind || "未分类") + '</span>' +
            '<span class="pill">' + human(it.sizeBytes) + '</span>' +
            '<span class="pill ' + (it.confidence === "high" ? "good" : (it.confidence === "low" ? "warn" : "accent")) + '">' +
              confidenceLabel(it.confidence) + '</span>' +
            (it.needsDeep ? '<span class="pill warn">建议深度分析</span>' : '<span class="pill good">本地证据较完整</span>') +
            (it.risk === "protected" ? '<span class="pill warn">受保护数据</span>' : '') +
          '</div>' +
        '</div>' +
        '<button class="btn small ghost" id="revealBtn">在 Finder 中显示</button>' +
      '</div>' +

      '<div class="section"><h3>本地证据</h3>' +
        '<div class="card">' +
          '<div class="kv">' +
            '<div class="k">这是什么</div><div class="v">' + esc(it.whatItIs || "暂无说明") + '</div>' +
            '<div class="k">为什么留着</div><div class="v">' + esc(it.whyLeft || "暂无说明") + '</div>' +
          '</div>' +
          (ev.length ? '<ul class="evidence-list">' + ev.slice(0, 10).map((x) => '<li>' + esc(x) + '</li>').join("") + '</ul>' : '') +
        '</div>' +
      '</div>' +

      '<div class="section"><h3>知识包匹配（' + shownMatches.length + '）</h3>' +
        matchesHtml(shownMatches) +
      '</div>' +

      '<div class="section"><h3>本地模型深度判断</h3>' +
        '<div class="hint">只把目录结构、文件名和以上证据摘要发给本机模型，不读取文档内容。模型接口不可用时不影响本地结论。</div>' +
        '<div class="analyze-row">' +
          '<button class="btn primary" id="analyzeBtn"' + (state.analyzing[it.path] ? ' disabled' : '') + '>' +
            (state.analyzing[it.path] ? "分析中…" : (cache ? "重新让模型分析" : "用本地模型分析")) +
          '</button>' +
          '<span class="hint">当前模型：' + esc((state.data && state.data.modelDisplay) || "未配置") + '</span>' +
        '</div>' +
        modelResultHtml(it.path) +
      '</div>';

    box.innerHTML = html;
    $("revealBtn").addEventListener("click", () => { post("/api/reveal", { path: it.path }); });
    $("analyzeBtn").addEventListener("click", () => runAnalyze(it));
  }

  async function runAnalyze(it) {
    const path = it.path;
    if (state.analyzing[path]) return;
    state.analyzing[path] = true;
    renderDetail();
    try {
      const res = await post("/api/analyze", { path: path });
      state.analysis[path] = res;
    } catch (e) {
      state.analysis[path] = { ok: false, matches: it.knowledgeMatches || [], model: null, modelError: String(e) };
    } finally {
      delete state.analyzing[path];
      renderDetail();
    }
  }

  async function refresh() {
    let d;
    try { d = await api("/api/state"); } catch (e) { return; }
    state.data = d;
    renderTop();
    renderList(false);
    if (state.selectedPath) {
      if (!items().some((it) => it.path === state.selectedPath)) state.selectedPath = null;
      renderDetail();
    }
  }

  async function startScan() {
    if (state.data && state.data.running) return;
    await post("/api/scan", {});
    refresh();
  }

  async function syncKnowledge() {
    const btn = $("syncBtn");
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "同步中…";
    try {
      const res = await post("/api/knowledge/sync", {});
      if (res.ok) {
        const k = res.knowledge || {};
        alert("知识包已更新：版本 " + (k.version || "未知") + "，共 " + (k.entryCount || 0) + " 条");
      } else {
        alert("同步失败：" + (res.error || "未知错误"));
      }
    } catch (e) {
      alert("同步失败：" + e);
    } finally {
      btn.disabled = false;
      btn.textContent = old;
      refresh();
    }
  }

  function selectedModelMode() {
    return $("modelModeExternal").checked ? "external" : "builtin";
  }

  function applyModelModeUI() {
    const builtin = selectedModelMode() === "builtin";
    $("builtinBox").classList.toggle("hidden", !builtin);
    $("externalBox").classList.toggle("external-box-disabled", builtin);
    ["modelEndpointInput", "modelNameInput", "modelKeyInput"].forEach((id) => {
      $(id).disabled = builtin;
    });
  }

  function updateBuiltinUI(st) {
    state.modelStatus = st || {};
    const rt = state.modelStatus;
    const lab = runtimeLabel(rt);
    const pill = $("builtinStatusPill");
    if (!pill) return;
    pill.textContent = lab.text;
    pill.className = "badge " + lab.cls;
    const busy = ["downloading_model", "downloading_runtime", "starting", "cancelling"].includes(rt.state);
    const total = Number(rt.total || 0);
    const bytes = Number(rt.bytes || 0);
    let detail = rt.message || "";
    if (rt.state === "downloading_model" && total > 0) {
      detail = "正在下载 " + (rt.modelLabel || "模型") + "：" + human(bytes) + " / " + human(total) +
        "（" + Math.round(bytes * 100 / total) + "%）。可随时取消，已下载部分会保留，下次点击继续续传。";
    } else if (rt.state === "cancelling") {
      detail = "正在取消下载，保留已下载的部分…";
    } else if (rt.state === "running") {
      detail = "内置模型（" + (rt.modelLabel || "") + "）正在本机运行（127.0.0.1 随机端口），可以回到条目里点击「用本地模型分析」。";
    } else if (rt.state === "model_missing") {
      detail = "还没有下载 " + (rt.modelLabel || "模型") + "（约 " + human(total || 1117320736) +
        "），点击下方按钮会从国内镜像下载，支持断点续传。";
    } else if (rt.state === "runtime_missing") {
      detail = rt.message || "缺少 llama.cpp 运行时。";
    } else if (rt.state === "stopped") {
      detail = "模型已下载到本机，但还没有启动。点击「启动内置模型」即可，无需重新下载。";
    } else if (rt.state === "error") {
      detail = "启动失败：" + (rt.error || "未知错误");
    }
    $("builtinStatus").textContent = detail || "等待操作";
    const pct = rt.state === "running" ? 100 :
      Math.max(0, Math.min(100, Math.round(Number(rt.progress || 0) * 100)));
    $("modelProgressBar").style.width = pct + "%";
    const prep = $("modelPrepareBtn");
    const stop = $("modelStopBtn");
    const cancel = $("modelCancelBtn");
    prep.disabled = busy;
    if (busy) {
      prep.textContent = rt.state === "starting" ? "正在启动…" : (rt.state === "cancelling" ? "正在取消…" : "下载/启动中…");
    } else if (rt.state === "running") {
      prep.textContent = "模型运行中";
      prep.disabled = true;
    } else if (rt.state === "model_missing" || rt.state === "runtime_missing") {
      prep.textContent = "下载并启动内置模型（约 " + human(total || 1117320736) + "）";
    } else {
      prep.textContent = rt.state === "error" ? "重试启动内置模型" : "启动内置模型";
    }
    stop.disabled = rt.state !== "running";
    if (cancel) {
      cancel.classList.toggle("hidden", !(rt.state === "downloading_model" || rt.state === "cancelling"));
      cancel.disabled = rt.state !== "downloading_model";
    }
  }

  async function refreshModelStatus() {
    const res = await api("/api/model/status");
    if (res.ok) updateBuiltinUI(res.runtime || {});
    return res;
  }

  function startModelStatusPolling() {
    if (state.modelTimer) clearInterval(state.modelTimer);
    state.modelTimer = setInterval(() => {
      if ($("settingsModal").classList.contains("hidden")) return;
      refreshModelStatus();
    }, 1000);
  }

  async function refreshCandidates() {
    const res = await api("/api/knowledge/candidates");
    const n = Number(res.count || 0);
    $("candidateCountHint").textContent = n > 0
      ? "已自动收集 " + n + " 条模型候选（知识库未命中的目录）"
      : "暂无候选：对知识库未命中的目录点「用本地模型分析」后会自动收集";
    $("exportCandidatesBtn").disabled = n <= 0;
  }

  async function exportCandidates() {
    const res = await post("/api/knowledge/candidates/export", {});
    if (res.ok) {
      alert("已导出 " + (res.count || 0) + " 条候选知识到：\n" + res.path);
      post("/api/reveal", { path: res.path });
    } else {
      alert("导出失败：" + (res.error || "未知错误"));
    }
  }

  async function openSettings() {
    const res = await api("/api/settings");
    const s = res.settings || {};
    $("manifestUrlInput").value = s.manifestUrl || "";
    $("modelModeBuiltin").checked = (s.modelMode || "builtin") !== "external";
    $("modelModeExternal").checked = s.modelMode === "external";
    $("builtinModelSelect").value = s.builtinModel || "1.5b";
    $("modelEndpointInput").value = s.modelEndpoint || "";
    $("modelNameInput").value = s.modelName || "";
    $("modelTimeoutInput").value = s.modelTimeout || 90;
    $("modelEnabledInput").checked = !!s.modelEnabled;
    $("modelKeyInput").value = "";
    $("modelKeyInput").placeholder = s.hasApiKey ? "已保存 Key（留空不修改）" : "本地服务通常不需要";
    applyModelModeUI();
    $("settingsModal").classList.remove("hidden");
    startModelStatusPolling();
    await Promise.all([refreshModelStatus(), refreshCandidates()]);
  }

  async function saveSettings() {
    const res = await post("/api/settings", {
      manifestUrl: $("manifestUrlInput").value.trim(),
      modelMode: selectedModelMode(),
      builtinModel: $("builtinModelSelect").value,
      modelEndpoint: $("modelEndpointInput").value.trim(),
      modelName: $("modelNameInput").value.trim(),
      modelEnabled: $("modelEnabledInput").checked,
      modelTimeout: Number($("modelTimeoutInput").value || 90),
      modelApiKey: $("modelKeyInput").value,
    });
    if (res.ok) {
      $("settingsModal").classList.add("hidden");
      if (state.modelTimer) clearInterval(state.modelTimer);
      state.modelTimer = null;
      refresh();
    } else {
      alert("保存失败：" + (res.error || "未知错误"));
    }
  }

  async function prepareBuiltinModel() {
    const btn = $("modelPrepareBtn");
    btn.disabled = true;
    const res = await post("/api/model/prepare", {});
    if (res.runtime) updateBuiltinUI(res.runtime);
    if (!res.ok) alert("启动失败：" + (res.error || "未知错误"));
    refresh();
  }

  async function stopBuiltinModel() {
    const res = await post("/api/model/stop", {});
    if (res.runtime) updateBuiltinUI(res.runtime);
    refresh();
  }

  async function cancelBuiltinDownload() {
    const res = await post("/api/model/cancel", {});
    if (res.runtime) updateBuiltinUI(res.runtime);
    refresh();
  }

  $("scanBtn").addEventListener("click", startScan);
  $("syncBtn").addEventListener("click", syncKnowledge);
  $("settingsBtn").addEventListener("click", openSettings);
  $("modelBadge").addEventListener("click", openSettings);
  $("modelModeBuiltin").addEventListener("change", applyModelModeUI);
  $("modelModeExternal").addEventListener("change", applyModelModeUI);
  $("modelPrepareBtn").addEventListener("click", prepareBuiltinModel);
  $("exportCandidatesBtn").addEventListener("click", exportCandidates);
  $("modelStopBtn").addEventListener("click", stopBuiltinModel);
  $("modelCancelBtn").addEventListener("click", cancelBuiltinDownload);
  $("closeSettings").addEventListener("click", () => {
    $("settingsModal").classList.add("hidden");
    if (state.modelTimer) clearInterval(state.modelTimer);
    state.modelTimer = null;
  });
  $("saveSettingsBtn").addEventListener("click", saveSettings);
  $("openSupportBtn").addEventListener("click", () => post("/api/open-support", {}));
  $("searchInput").addEventListener("input", (e) => { state.query = e.target.value; renderList(true); });
  document.querySelectorAll(".tab").forEach((el) => {
    el.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
      el.classList.add("active");
      state.filter = el.getAttribute("data-filter");
      renderList(true);
    });
  });

  (async function init() {
    await refresh();
    if (state.data && !state.data.running && items().length === 0) startScan();
    setInterval(refresh, 900);
  })();
})();