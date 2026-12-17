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
    qa: {},
    asking: {},
    detailSig: "",
    scanning: false,
    modelStatus: null,
    modelTimer: null,
    candidates: [],
    candidateModalOpen: false,
    batchSummary: "",
    batchSummaryUntil: 0,
    batchWasRunning: false,
    updateInfo: null,
    updateChecked: false,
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

  function isChangedItem(it) {
    const st = (it.historyChange || {}).state;
    return st === "new" || st === "grown" || st === "shrank";
  }

  function signedBytes(bytes) {
    const n = Number(bytes || 0);
    return (n >= 0 ? "+" : "-") + human(Math.abs(n));
  }

  function timeShort(ts) {
    if (!ts) return "";
    const d = new Date(Number(ts) * 1000);
    const p = (x) => String(x).padStart(2, "0");
    return (d.getMonth() + 1) + "/" + d.getDate() + " " + p(d.getHours()) + ":" + p(d.getMinutes());
  }

  function historyTagHtml(it) {
    const h = it.historyChange || {};
    if (h.state === "new") return '<span class="hist-pill new">新增</span>';
    if (h.state === "grown") return '<span class="hist-pill up">+' + human(Math.abs(h.deltaBytes)) + '</span>';
    if (h.state === "shrank") return '<span class="hist-pill down">-' + human(Math.abs(h.deltaBytes)) + '</span>';
    return "";
  }

  function historyDetailHtml(it) {
    const h = it.historyChange;
    if (!h) return "";
    const hist = (state.data && state.data.history) || {};
    if (h.state === "baseline") {
      return '<div class="kb-reason" style="margin-top:6px">扫描历史：首次扫描，已记录为基线；下次扫描开始对比变化。</div>';
    }
    if (h.state === "new") {
      return '<div class="kb-reason" style="margin-top:6px">扫描历史：上次扫描（' + esc(timeShort(hist.previousAt) || "未知时间") +
        '）未出现这个目录。</div>';
    }
    if (h.state === "grown" || h.state === "shrank") {
      return '<div class="kb-reason" style="margin-top:6px">扫描历史：上次扫描（' + esc(timeShort(hist.previousAt) || "未知时间") +
        '）为 ' + human(h.previousSizeBytes) + '，本次 ' + human(it.sizeBytes) + '（' + signedBytes(h.deltaBytes) + '）。</div>';
    }
    return "";
  }

  function renderHistoryBar() {
    const bar = $("historyBar");
    if (!bar) return;
    const d = state.data || {};
    const h = d.history;
    if (!h || d.running) {
      bar.classList.add("hidden");
      return;
    }
    bar.classList.remove("hidden");
    let text = "";
    if (h.firstScan) {
      text = "首次扫描：已记录 " + Number(h.count || 0) + " 项基线（" + human(h.totalBytes) +
        "），下次扫描开始对比新增 / 变大 / 变小 / 消失目录。";
    } else {
      const parts = [
        "新增 " + Number(h.newCount || 0),
        "变大 " + Number(h.grownCount || 0),
        "变小 " + Number(h.shrankCount || 0),
        "消失 " + Number(h.removedCount || 0),
      ];
      text = "较上次扫描（" + (timeShort(h.previousAt) || "未知时间") + "）：" + parts.join(" · ") +
        " · 总体积 " + signedBytes(h.deltaBytes);
      if (h.removed && h.removed.length) {
        text += " · 已消失：" + h.removed.slice(0, 3).map((x) => x.name).join("、") +
          (h.removed.length > 3 ? " 等" : "");
      }
    }
    $("historyText").textContent = text;
    $("historyText").title = text;
    const btn = $("historyChangedBtn");
    if (btn) {
      const changed = Number(h.changedCount || 0);
      btn.textContent = state.filter === "changed" ? "显示全部" : ("只看变化（" + changed + "）");
      btn.disabled = changed === 0 && state.filter !== "changed";
    }
  }

  function filteredItems() {
    const q = state.query.trim().toLowerCase();
    return items().filter((it) => {
      if (state.filter === "deep" && !it.needsDeep) return false;
      if (state.filter === "hidden" && it.location !== "homeHidden") return false;
      if (state.filter === "caches" && it.location !== "libraryCaches") return false;
      if (state.filter === "appsupport" && it.location !== "libraryAppSupport") return false;
      if (state.filter === "containers" && it.location !== "libraryContainers" && it.location !== "libraryGroupContainers") return false;
      if (state.filter === "extras" && it.location !== "libraryExtras" && it.location !== "libraryPreferences") return false;
      if (state.filter === "residue" && (((it.attributionHint || {}).installStatus || {}).state !== "not_found")) return false;
      if (state.filter === "changed" && !isChangedItem(it)) return false;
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
    kbBadge.title = [kb.source || "", d.knowledgeNotice || ""].filter(Boolean).join("\n");
    kbBadge.className = "badge" + (kb.synced ? " ok" : "");
    const noticeEl = $("knowledgeNoticeHint");
    if (noticeEl) noticeEl.textContent = d.knowledgeNotice || "知识包会在启动时后台自动检查更新。";
    renderUpdateUI();
    $("statusText").textContent = d.status || "准备就绪";
    $("progressBar").style.width = Math.round((Number(d.progress || 0)) * 100) + "%";
    const total = items().reduce((a, it) => a + Number(it.sizeBytes || 0), 0);
    const deep = items().filter((it) => it.needsDeep).length;
    $("statsText").textContent = items().length + " 项 · " + human(total) + " · " + deep + " 项需深度分析";
    $("scanBtn").disabled = !!d.running;
    $("scanBtn").textContent = d.running ? "扫描中…" : "重新扫描";
    const changedTab = document.querySelector('.tab[data-filter="changed"]');
    if (changedTab) {
      const changedN = items().filter(isChangedItem).length;
      changedTab.textContent = "较上次变化" + (changedN ? "（" + changedN + "）" : "");
    }
    const batch = d.batch || {};
    const unmatched = items().filter((it) => !(it.knowledgeMatches && it.knowledgeMatches.length)).length;
    const batchBtn = $("batchBtn");
    if (batchBtn) {
      batchBtn.textContent = (batch.running && batch.scope !== "uncertain") ? "批量分析中…" : ("批量分析未命中（" + unmatched + "）");
      batchBtn.disabled = !!batch.running || !!d.running || unmatched === 0 || !d.modelEnabled;
      batchBtn.title = !d.modelEnabled ? "请先在设置中启用本地模型" : (unmatched === 0 ? "所有条目都已命中知识库" : "逐个用本地模型分析知识库未命中的条目，并缓存结果");
    }
    const uncertain = items().filter((it) => {
      const a = it.attributionHint || {};
      const st = (a.installStatus || {}).state;
      return st === "not_found" || !a.owner;
    }).length;
    const uncertainBtn = $("batchUncertainBtn");
    if (uncertainBtn) {
      uncertainBtn.textContent = (batch.running && batch.scope === "uncertain") ? "复核中…" : ("复核可能残留（" + uncertain + "）");
      uncertainBtn.disabled = !!batch.running || !!d.running || uncertain === 0 || !d.modelEnabled;
      uncertainBtn.title = !d.modelEnabled ? "请先在设置中启用本地模型" : (uncertain === 0 ? "当前没有可能残留或尚未确认归属的条目" : "用本地模型逐项复核可能残留（本机未找到已安装应用）和尚未确认归属的条目");
    }
  }

  function renderBatchBar() {
    const bar = $("batchBar");
    if (!bar) return;
    const d = state.data || {};
    const b = d.batch || {};
    const running = !!b.running;
    if (running) {
      bar.classList.remove("hidden");
      $("batchCancelBtn").classList.remove("hidden");
      const done = Number(b.done || 0);
      const total = Number(b.total || 0);
      const pct = total > 0 ? Math.round(done * 100 / total) : 0;
      const label = b.scope === "uncertain" ? "复核可能残留/未确认项" : "批量分析";
      const parts = [label + " " + done + "/" + total + (b.current ? "：" + b.current : "")];
      parts.push("成功 " + Number(b.succeeded || 0) + " · 缓存 " + Number(b.cached || 0) + " · 失败 " + Number(b.failed || 0));
      $("batchText").textContent = parts.join(" · ");
      $("batchText").title = parts.join(" · ");
      $("batchProgressBar").style.width = pct + "%";
      $("batchCancelBtn").textContent = b.canceled ? "取消中…" : "取消";
      $("batchCancelBtn").disabled = !!b.canceled;
      state.batchWasRunning = true;
      return;
    }
    if (state.batchWasRunning) {
      state.batchWasRunning = false;
      state.batchSummary = "批量分析完成：共 " + Number(b.total || 0) + " 项，模型新分析 " +
        Number(b.succeeded || 0) + "，缓存复用 " + Number(b.cached || 0) + "，失败 " + Number(b.failed || 0) +
        (b.canceled ? "（已取消）" : "");
      state.batchSummaryUntil = Date.now() + 8000;
      if (state.selectedPath) loadAnalysis(state.selectedPath, true);
      refreshCandidates();
    }
    if (state.batchSummary && Date.now() < state.batchSummaryUntil) {
      bar.classList.remove("hidden");
      $("batchText").textContent = state.batchSummary;
      $("batchText").title = state.batchSummary;
      $("batchProgressBar").style.width = "100%";
      $("batchCancelBtn").classList.add("hidden");
      return;
    }
    $("batchCancelBtn").classList.remove("hidden");
    bar.classList.add("hidden");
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
      const histTag = historyTagHtml(it);
      return '<div class="item' + active + '" data-path="' + esc(it.path) + '">' +
        '<span class="dot' + dot + '"></span>' +
        '<div class="item-main">' +
          '<div class="item-name">' + esc(it.name) + '</div>' +
          '<div class="item-kind">' + esc((it.attributionHint && it.attributionHint.owner) ? it.attributionHint.owner : (it.kind || "未分类")) +
            ((((it.attributionHint || {}).installStatus || {}).state === "not_found") ? ' · 可能已卸载' : '') + '</div>' +
        '</div>' +
        '<div class="item-size">' + human(it.sizeBytes) +
          (histTag ? '<div class="item-hist">' + histTag + '</div>' : '') +
        '</div>' +
      '</div>';
    }).join("");
    list.innerHTML = html;
    list.querySelectorAll(".item").forEach((el) => {
      el.addEventListener("click", () => {
        state.selectedPath = el.getAttribute("data-path");
        renderList(true);
        renderDetail();
        if (state.selectedPath && !state.analysis[state.selectedPath]) loadAnalysis(state.selectedPath);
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

  function attributionHtml(it) {
    const a = it.attributionHint || {};
    if (!a.owner) {
      return '<div class="card muted">暂时没有从本地线索或知识包里确定具体软件；可以交给本地模型进一步分析。</div>' +
        '<div class="kb-reason" style="margin-top:6px">处置建议：归属尚未确认，建议保留，并先查明来源。</div>';
    }
    const conf = a.confidence || "medium";
    const confCls = conf === "high" ? "good" : (conf === "low" ? "warn" : "accent");
    const inst = a.installStatus || {};
    const instMeta = {
      installed: ["本机已安装", "good"],
      system: ["系统组件", "accent"],
      not_found: ["未找到已安装应用", "warn"],
      project: ["项目/应用元数据", "accent"],
    }[inst.state] || [];
    const instHtml = (inst.note ? '<div class="kb-reason" style="margin-top:6px">关联软件状态：' +
      (instMeta.length ? '<span class="pill ' + instMeta[1] + '">' + esc(instMeta[0]) + '</span> ' : '') +
      esc(inst.note) + '</div>' : '') +
      (inst.advice ? '<div class="kb-reason" style="margin-top:4px">处置建议：' + esc(inst.advice) + '</div>' : '');
    return '<div class="attribution-card">' +
      '<div class="analysis-title"><span>本地归属：' + esc(a.owner) + '</span>' +
      '<span class="pill ' + confCls + '">' + esc(confidenceLabel(conf)) + '</span></div>' +
      (a.purpose ? '<div class="attribution-purpose">' + esc(a.purpose) + '</div>' : '') +
      instHtml +
      (a.basis ? '<div class="kb-reason" style="margin-top:6px">判断依据：' + esc(a.basis) + '</div>' : '') +
    '</div>';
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
        '<div class="analysis-title"><span>本地模型判断' +
          (a.cached ? ' <span class="pill">来自缓存</span>' : '') + '</span><span class="pill ' +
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
        (a.cached ? '<div class="kb-reason" style="margin-top:6px">结果来自本地缓存' + (a.cachedAt ? '（' + esc(a.cachedAt) + '）' : '') + '，没有重复调用模型；点「重新让模型分析」可刷新。</div>' : '') +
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

  const QA_SUGGESTIONS = [
    "它是什么软件生成的？",
    "删掉会影响什么？",
    "为什么现在还在？",
    "能直接清理吗？",
  ];

  function qaHtml(path) {
    const qa = state.qa[path] || [];
    const asking = !!state.asking[path];
    const msgs = qa.map((m) => {
      if (m.role === "user") {
        return '<div class="qa-msg user"><div class="qa-role">你</div><div class="qa-text">' +
          esc(m.text) + '</div></div>';
      }
      return '<div class="qa-msg assistant' + (m.error ? ' error' : '') + '"><div class="qa-role">本地模型</div>' +
        '<div class="qa-text">' + esc(m.error || m.text || "").replace(/\n/g, "<br>") + '</div></div>';
    }).join("");
    const chips = QA_SUGGESTIONS.map((q) =>
      '<button type="button" class="qa-chip" data-q="' + esc(q) + '">' + esc(q) + '</button>').join("");
    return '<div class="qa-box">' +
      '<div class="qa-chips">' + chips + '</div>' +
      (msgs ? '<div class="qa-list">' + msgs + '</div>' : '') +
      (asking ? '<div class="qa-thinking"><span class="spinner"></span>本地模型正在结合证据回答…</div>' : '') +
      '<div class="analyze-row qa-input-row">' +
        '<input class="input" id="qaInput" maxlength="500" ' +
          'placeholder="继续追问，例如：这个目录能直接删吗？里面会有登录信息吗？"' +
          (asking ? ' disabled' : '') + '>' +
        '<button class="btn primary" id="qaAskBtn"' + (asking ? ' disabled' : '') + '>' +
          (asking ? "回答中…" : "追问") + '</button>' +
      '</div>' +
      '<div class="hint">只把当前目录的本地证据、知识包匹配、已有模型判断和最近对话发给本机模型；不会读取文档正文，也不会执行删除。</div>' +
    '</div>';
  }

  async function askQuestion(path, question) {
    question = String(question || "").trim();
    if (!question || state.asking[path]) return;
    const list = state.qa[path] || (state.qa[path] = []);
    const history = list
      .map((m) => ({ role: m.role, content: m.role === "assistant" ? (m.text || m.error || "") : m.text }))
      .filter((m) => m.content);
    list.push({ role: "user", text: question });
    state.asking[path] = true;
    renderDetail(true);
    try {
      const res = await post("/api/ask", { path: path, question: question, history: history });
      if (res.ok) {
        list.push({ role: "assistant", text: res.answer || "" });
      } else {
        list.push({ role: "assistant", error: res.error || "追问失败" });
      }
    } catch (e) {
      list.push({ role: "assistant", error: String(e) });
    } finally {
      delete state.asking[path];
      renderDetail(true);
    }
  }

  function renderDetail(force) {
    const box = $("detail");
    const it = selectedItem();
    if (!it) {
      state.detailSig = "";
      box.innerHTML = '<div class="empty-detail"><div class="empty-icon">⌕</div>' +
        '<div>选择左侧条目查看本地证据、知识包匹配和本地模型判断</div></div>';
      return;
    }
    const matches = it.knowledgeMatches || [];
    const cache = state.analysis[it.path];
    const shownMatches = (cache && cache.matches) ? cache.matches : matches;
    const ev = it.evidence || [];
    const detailSig = JSON.stringify([
      it.path, it, cache || null, state.qa[it.path] || [], !!state.asking[it.path],
      (state.data && state.data.modelDisplay) || "",
    ]);
    if (!force && detailSig === state.detailSig) return;
    state.detailSig = detailSig;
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
            (function () {
              const h = it.historyChange || {};
              if (h.state === "new") return '<span class="pill good">较上次新增</span>';
              if (h.state === "grown") return '<span class="pill warn">较上次 ' + signedBytes(h.deltaBytes) + '</span>';
              if (h.state === "shrank") return '<span class="pill good">较上次 -' + human(Math.abs(h.deltaBytes)) + '</span>';
              if (h.state === "baseline") return '<span class="pill">首次扫描基线</span>';
              return "";
            })() +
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
          (ev.length ? '<ul class="evidence-list">' + ev.slice(0, 14).map((x) => '<li>' + esc(x) + '</li>').join("") + '</ul>' : '') +
          historyDetailHtml(it) +
        '</div>' +
      '</div>' +

      '<div class="section"><h3>归属判断（本地证据 / 知识包）</h3>' +
        attributionHtml(it) +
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
          '<span class="hint">当前模型：' + esc((state.data && state.data.modelDisplay) || "未配置") +
            (cache && cache.cached ? " · 已有缓存结果，可重新分析刷新" : "") + '</span>' +
        '</div>' +
        modelResultHtml(it.path) +
      '</div>' +

      '<div class="section"><h3>追问本地模型</h3>' +
        qaHtml(it.path) +
      '</div>';

    box.innerHTML = html;
    $("revealBtn").addEventListener("click", () => { post("/api/reveal", { path: it.path }); });
    $("analyzeBtn").addEventListener("click", () => runAnalyze(it, !!cache));
    const qaInput = $("qaInput");
    const qaAskBtn = $("qaAskBtn");
    if (qaAskBtn) {
      qaAskBtn.addEventListener("click", () => {
        if (state.asking[it.path]) return;
        askQuestion(it.path, qaInput ? qaInput.value : "");
      });
    }
    if (qaInput) {
      qaInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          if (state.asking[it.path]) return;
          askQuestion(it.path, qaInput.value);
        }
      });
    }
    box.querySelectorAll(".qa-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (state.asking[it.path]) return;
        askQuestion(it.path, btn.getAttribute("data-q") || "");
      });
    });
  }

  async function runAnalyze(it, force) {
    const path = it.path;
    if (state.analyzing[path]) return;
    state.analyzing[path] = true;
    renderDetail();
    try {
      const res = await post("/api/analyze", { path: path, force: !!force });
      state.analysis[path] = res;
      refresh();
    } catch (e) {
      state.analysis[path] = { ok: false, matches: it.knowledgeMatches || [], model: null, modelError: String(e) };
    } finally {
      delete state.analyzing[path];
      renderDetail();
    }
  }

  async function loadAnalysis(path, forceRender) {
    if (!path) return;
    try {
      const res = await api("/api/analysis?path=" + encodeURIComponent(path));
      if (res.ok && res.found && res.result) {
        if (forceRender || !state.analysis[path] || res.result.cached || !state.analysis[path].model) {
          state.analysis[path] = res.result;
        }
        if (forceRender || state.selectedPath === path) renderDetail();
      }
    } catch (e) { /* 忽略：缓存读取失败不影响手动分析 */ }
  }

  async function startBatchAnalyze(scope) {
    const res = await post("/api/analyze/batch", { scope: scope || "unmatched" });
    if (!res.ok) {
      alert(res.error || "无法开始批量分析");
      return;
    }
    if (res.started) {
      state.batchSummary = "";
      state.batchWasRunning = true;
    }
    refresh();
  }

  async function cancelBatchAnalyze() {
    await post("/api/analyze/cancel", {});
    refresh();
  }

  async function refresh() {
    let d;
    try { d = await api("/api/state"); } catch (e) { return; }
    state.data = d;
    renderTop();
    renderBatchBar();
    renderHistoryBar();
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
    state.candidates = res.candidates || state.candidates || [];
    $("candidateCountHint").textContent = n > 0
      ? "已自动收集 " + n + " 条模型候选（知识库未命中的目录）"
      : "暂无候选：对知识库未命中的目录点「用本地模型分析」或「批量分析未命中」后会自动收集";
    $("exportCandidatesBtn").disabled = n <= 0;
    $("manageCandidatesBtn").disabled = n <= 0;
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

  function candidateCardHtml(c) {
    const id = esc(c.id || "");
    const opts = [["high", "高置信度"], ["medium", "中置信度"], ["low", "低置信度"]].map(([v, label]) =>
      '<option value="' + v + '"' + ((c.confidence || "medium") === v ? " selected" : "") + '>' + label + '</option>').join("");
    return '<div class="candidate-card" data-id="' + id + '" data-path="' + esc(c.candidatePath || "") + '">' +
      '<div class="candidate-head"><strong>' + esc(c.title || c.owner || "未命名目录") + '</strong>' +
        '<span class="pill ' + (c.confidence === "high" ? "good" : (c.confidence === "low" ? "warn" : "accent")) + '">' +
        esc(confidenceLabel(c.confidence)) + '</span></div>' +
      '<div class="candidate-path">' + esc(c.candidatePath || "") + '</div>' +
      '<div class="candidate-grid">' +
        '<div><label>标题</label><input data-field="title" value="' + esc(c.title || "") + '"></div>' +
        '<div><label>归属</label><input data-field="owner" value="' + esc(c.owner || "") + '"></div>' +
        '<div class="full"><label>用途（是什么）</label><textarea data-field="purpose">' + esc(c.purpose || "") + '</textarea></div>' +
        '<div class="full"><label>为什么留着</label><textarea data-field="whyLeft">' + esc(c.whyLeft || "") + '</textarea></div>' +
        '<div class="full"><label>删除影响</label><textarea data-field="deleteImpact">' + esc(c.deleteImpact || "") + '</textarea></div>' +
      '</div>' +
      '<div class="candidate-actions">' +
        '<label style="margin:0;display:flex;align-items:center;gap:6px;color:var(--muted);font-size:11px">置信度' +
          '<select data-field="confidence">' + opts + '</select></label>' +
        '<button class="btn small ghost" data-act="save">保存修改</button>' +
        '<button class="btn small primary" data-act="merge">合并到本地知识库</button>' +
        '<button class="btn small ghost danger" data-act="delete">删除</button>' +
      '</div>' +
    '</div>';
  }

  function candidatePatchFromCard(card) {
    const val = (field) => {
      const el = card.querySelector('[data-field="' + field + '"]');
      return el ? el.value : "";
    };
    return {
      title: val("title").trim(),
      owner: val("owner").trim(),
      purpose: val("purpose").trim(),
      whyLeft: val("whyLeft").trim(),
      deleteImpact: val("deleteImpact").trim(),
      confidence: val("confidence"),
    };
  }

  function renderCandidates() {
    const box = $("candidateList");
    if (!box) return;
    if (!state.candidates.length) {
      box.innerHTML = '<div class="empty">暂无候选知识：先对知识库未命中的目录用本地模型分析，或在批量分析后回来查看。</div>';
      return;
    }
    box.innerHTML = state.candidates.map(candidateCardHtml).join("");
    box.querySelectorAll(".candidate-card").forEach((card) => {
      const cid = card.getAttribute("data-id");
      card.querySelectorAll("button[data-act]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const act = btn.getAttribute("data-act");
          const patch = candidatePatchFromCard(card);
          if (act === "delete") {
            if (!confirm("确定删除这条候选知识？")) return;
            btn.disabled = true;
            const res = await post("/api/knowledge/candidates/delete", { id: cid });
            if (!res.ok) alert("删除失败：" + (res.error || "未知错误"));
            await loadCandidates();
            refreshCandidates();
            refresh();
            return;
          }
          if (act === "merge") {
            if (!confirm("把这条候选合并到本机知识库？合并后本机之后会直接命中，并把这条移出候选列表。")) return;
            btn.disabled = true;
            btn.textContent = "合并中…";
            const res = await post("/api/knowledge/candidates/merge", Object.assign({ id: cid }, patch));
            if (res.ok) {
              alert("已合并到本机知识库：" + ((res.entry && res.entry.title) || ""));
            } else {
              alert("合并失败：" + (res.error || "未知错误"));
              btn.disabled = false;
              btn.textContent = "合并到本地知识库";
            }
            await loadCandidates();
            refreshCandidates();
            refresh();
            return;
          }
          if (act === "save") {
            btn.disabled = true;
            const res = await post("/api/knowledge/candidates/update", Object.assign({ id: cid }, patch));
            btn.disabled = false;
            if (res.ok) {
              btn.textContent = "已保存";
              setTimeout(() => { btn.textContent = "保存修改"; }, 1200);
            } else {
              alert("保存失败：" + (res.error || "未知错误"));
            }
          }
        });
      });
    });
  }

  async function loadCandidates() {
    const res = await api("/api/knowledge/candidates");
    state.candidates = (res && res.candidates) || [];
    renderCandidates();
  }

  async function openCandidates() {
    $("candidateModal").classList.remove("hidden");
    state.candidateModalOpen = true;
    $("candidateList").innerHTML = '<div class="empty">正在读取候选…</div>';
    await loadCandidates();
  }

  function closeCandidates() {
    $("candidateModal").classList.add("hidden");
    state.candidateModalOpen = false;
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
    $("autoSyncKnowledgeInput").checked = s.autoSyncKnowledge !== false;
    $("includeLibraryCachesInput").checked = s.includeLibraryCaches !== false;
    $("includeAppSupportInput").checked = s.includeAppSupport !== false;
    $("includeContainersInput").checked = s.includeContainers !== false;
    $("includeLibraryExtrasInput").checked = s.includeLibraryExtras !== false;
    $("includePreferencesInput").checked = s.includePreferences !== false;
    $("extraScanDirsInput").value = (s.extraScanDirs || []).join("\n");
    renderUpdateUI();
    $("knowledgeNoticeHint").textContent = (state.data && state.data.knowledgeNotice) || "知识包会在启动时后台自动检查更新。";
    $("modelKeyInput").value = "";
    $("modelKeyInput").placeholder = s.hasApiKey ? "已保存 Key（留空不修改）" : "本地服务通常不需要";
    applyModelModeUI();
    $("settingsModal").classList.remove("hidden");
    startModelStatusPolling();
    await Promise.all([refreshModelStatus(), refreshCandidates()]);
  }

  function renderUpdateUI() {
    const btn = $("updateBtn");
    const hint = $("updateStatusHint");
    const openBtn = $("openReleaseBtn");
    const info = state.updateInfo;
    const cur = (info && info.currentVersion) || (state.data && state.data.appVersion) || "";
    if (btn) {
      if (info && info.ok && info.hasUpdate) {
        btn.textContent = "发现新版本 v" + info.latestVersion;
        btn.classList.remove("hidden");
      } else {
        btn.classList.add("hidden");
      }
    }
    if (!hint) return;
    if (!info) {
      hint.textContent = "当前版本 " + (cur || "读取中") + "；启动时会后台检查更新。";
      if (openBtn) openBtn.classList.add("hidden");
    } else if (info.ok) {
      hint.textContent = info.hasUpdate
        ? "当前版本 " + info.currentVersion + "，最新版本 " + info.latestVersion + "（" + (info.checkedAt || "") + "）"
        : "当前已是最新版本 " + info.currentVersion + "（" + (info.checkedAt || "") + "）";
      if (openBtn) openBtn.classList.toggle("hidden", !info.releaseUrl);
    } else {
      hint.textContent = info.error || "检查更新失败";
      if (openBtn) openBtn.classList.add("hidden");
    }
  }

  async function checkUpdate(manual) {
    if (manual) {
      const hint = $("updateStatusHint");
      if (hint) hint.textContent = "正在检查更新…";
    }
    try {
      const res = await api("/api/update/check" + (manual ? "?force=1" : ""));
      state.updateInfo = res;
      state.updateChecked = true;
      renderUpdateUI();
      if (manual) {
        if (!res.ok) alert(res.error || "检查更新失败");
        else if (res.hasUpdate) alert("发现新版本 v" + res.latestVersion + "（当前 " + res.currentVersion + "）");
        else alert("当前已是最新版本 " + res.currentVersion);
      }
    } catch (e) {
      state.updateInfo = { ok: false, error: "检查更新失败：" + e };
      renderUpdateUI();
      if (manual) alert("检查更新失败：" + e);
    }
  }

  function openRelease() {
    const url = (state.updateInfo && state.updateInfo.releaseUrl) ||
      "https://github.com/baikaylyn/DeepCleanGent/releases/latest";
    post("/api/open-url", { url: url });
  }

  async function pickFolder() {
    const res = await post("/api/pick-folder", {});
    if (!res.ok) {
      if (res.error && res.error !== "已取消选择") alert(res.error);
      return;
    }
    const input = $("extraScanDirsInput");
    const lines = input.value.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
    if (res.path && !lines.includes(res.path)) lines.push(res.path);
    input.value = lines.join("\n");
  }

  async function saveSettings() {
    const res = await post("/api/settings", {
      manifestUrl: $("manifestUrlInput").value.trim(),
      modelMode: selectedModelMode(),
      builtinModel: $("builtinModelSelect").value,
      modelEndpoint: $("modelEndpointInput").value.trim(),
      modelName: $("modelNameInput").value.trim(),
      modelEnabled: $("modelEnabledInput").checked,
      autoSyncKnowledge: $("autoSyncKnowledgeInput").checked,
      includeLibraryCaches: $("includeLibraryCachesInput").checked,
      includeAppSupport: $("includeAppSupportInput").checked,
      includeContainers: $("includeContainersInput").checked,
      includeLibraryExtras: $("includeLibraryExtrasInput").checked,
      includePreferences: $("includePreferencesInput").checked,
      extraScanDirs: $("extraScanDirsInput").value.split(/\r?\n/).map((x) => x.trim()).filter(Boolean),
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

  async function exportReport() {
    const res = await post("/api/report/export", {});
    if (res.ok) {
      alert("已导出只读分析报告（共 " + (res.count || 0) + " 项，其中可能残留 " + (res.residueCount || 0) + " 项）：\n" +
        "Markdown：" + res.path + (res.htmlPath ? "\n网页版：" + res.htmlPath : ""));
    } else {
      alert("导出失败：" + (res.error || "未知错误"));
    }
  }

  async function cancelBuiltinDownload() {
    const res = await post("/api/model/cancel", {});
    if (res.runtime) updateBuiltinUI(res.runtime);
    refresh();
  }

  $("scanBtn").addEventListener("click", startScan);
  $("syncBtn").addEventListener("click", syncKnowledge);
  $("batchBtn").addEventListener("click", () => startBatchAnalyze("unmatched"));
  $("batchUncertainBtn").addEventListener("click", () => startBatchAnalyze("uncertain"));
  $("exportReportBtn").addEventListener("click", exportReport);
  $("batchCancelBtn").addEventListener("click", cancelBatchAnalyze);
  $("manageCandidatesBtn").addEventListener("click", openCandidates);
  $("closeCandidates").addEventListener("click", closeCandidates);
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
  $("pickFolderBtn").addEventListener("click", pickFolder);
  $("updateBtn").addEventListener("click", openRelease);
  $("checkUpdateBtn").addEventListener("click", () => checkUpdate(true));
  $("openReleaseBtn").addEventListener("click", openRelease);
  $("openSupportBtn").addEventListener("click", () => post("/api/open-support", {}));
  $("searchInput").addEventListener("input", (e) => { state.query = e.target.value; renderList(true); });
  document.querySelectorAll(".tab").forEach((el) => {
    el.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
      el.classList.add("active");
      state.filter = el.getAttribute("data-filter");
      renderList(true);
      renderHistoryBar();
    });
  });
  $("historyChangedBtn").addEventListener("click", () => {
    state.filter = state.filter === "changed" ? "all" : "changed";
    document.querySelectorAll(".tab").forEach((x) => {
      x.classList.toggle("active", x.getAttribute("data-filter") === state.filter);
    });
    renderList(true);
    renderHistoryBar();
  });

  (async function init() {
    await refresh();
    if (state.data && !state.data.running && items().length === 0) startScan();
    setTimeout(() => { if (!state.updateChecked) checkUpdate(false); }, 1200);
    setInterval(refresh, 900);
  })();
})();