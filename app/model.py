"""本地模型适配器：调用 OpenAI 兼容的本地推理服务。

支持 Ollama、llama.cpp llama-server 等提供 /v1/chat/completions 的本地服务。
模型只负责结合「本地证据 + 知识库条目」做解释，不允许编造软件名；
接口不可用时返回清楚的中文错误，不阻塞扫描。
"""

from __future__ import annotations

import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

SYSTEM_PROMPT = """你是 DeepCleanGent 的目录归属分析助手。你只能根据用户提供的本地证据、本地线索和知识库条目判断，不能凭空编造软件名或用途。
请用简体中文输出一个 JSON 对象，不要输出 Markdown 代码块或多余文字。字段固定为：
{
  "owner": "这个目录属于哪个具体软件/工具/项目，尽量写出产品名，例如「Trae CN」「OpenAI Codex」「Wine」「联通云盘」；实在没有线索才写「无法确定」",
  "purpose": "它是什么东西、是哪个软件用来做什么的，60-160字，必须点名软件/项目",
  "whyLeft": "为什么卸载后还在，或由哪个软件/工具在什么时候创建，40-120字",
  "deleteImpact": "删掉会怎样、是否可再生、建议保留还是可清理，40-120字",
  "confidence": "high / medium / low 之一",
  "basis": ["依据1", "依据2"],
  "needsMoreEvidence": true 或 false
}
规则：
1. 优先采用知识库条目和本地线索里明确写出的软件名、路径、已安装应用匹配、配置文件线索；能点名具体软件或项目就必须点名，不能只写「某个工具」或泛泛的「开发工具」；
2. 如果本地线索里出现「本机已安装应用匹配」，必须直接采用该应用名作为 owner，并在 basis 中说明匹配依据；
3. 如果目录名或目录内文件名符合知名软件/工具的常见数据目录约定（例如 .codex → OpenAI Codex、.wine → Wine、.gradle → Gradle、.npm → npm、.minimax → MiniMax），可以点名该软件，confidence 用 medium，并在 basis 里说明是「目录名/文件结构约定」依据；
4. 内部代号（例如 wocloud）如果有日志路径、已安装应用或知识库给出真实应用名，要用真实应用名；
5. 只有在目录名、目录内容、已安装应用和知识库都完全没有可对应线索时，才允许写「无法确定」，confidence 必须是 low，并在 basis 里说明还缺什么线索（例如需要查看哪个配置文件的哪一行）；
6. 证据不足时 confidence 用 low 或 medium，禁止硬猜不存在的软件名；如果 suggestedOwner 为空、localHints 里也没有出现任何软件名或项目名，不要凭记忆猜品牌或游戏名，owner 写「无法确定」，并按目录里实际看到的文件/子目录描述用途；
7. 不要给出自动删除指令，只说明删除影响。"""



QA_SYSTEM_PROMPT = """你是 DeepCleanGent 的目录解释助手，正在回答用户关于当前扫描条目的追问。
请用简体中文简洁回答，控制在 260 字以内，直接回答问题，不要输出 Markdown 代码块。
只能根据提供的目录上下文、本地证据、知识包条目和已有模型分析作答：
1. 上下文里没有依据的软件名、路径、命令或结论不要编造；被问到的具体信息（例如是否含登录信息）在目录名、文件名和证据里没有直接出现时，要明确说「目录证据中未直接看到……」，并基于目录内已有的文件/子目录给出谨慎判断，不要用一句「现有证据不足」结束回答；
2. suggestedOwner 或 existingModelAnalysis.owner 非空时就是明确归属，回答中必须点名这个软件；suggestedPurpose、suggestedWhyLeft、suggestedDeleteImpact 是程序根据本机证据算出的已知结论，回答用途、是否可删、为什么还在时直接基于它们展开，不要改成别的软件，也不要回答「无法确定」；
3. 被问到登录信息、密码、密钥、账号、支付等敏感信息时，只能回答「目录证据中未直接看到」，绝不能断言「不会包含/没有/不含」；
4. 涉及删除时只说明风险和影响，不建议直接删除未确认归属的目录，也不要假装已经执行了任何删除操作；
5. 不要暴露或改写主目录用户名；
6. 对话历史仅供理解上下文，请只回答最后一条最新问题，不要照抄之前的回答；最新问题与之前不同时，必须针对最新问题给出新的回答。"""


def endpoint_url(endpoint):
    url = (endpoint or "").strip()
    if not url:
        return ""
    url = url.rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    if url.endswith("/v1"):
        return url + "/chat/completions"
    return url + "/v1/chat/completions"


def resolve_model(settings):
    """返回当前模式实际使用的接口、模型名与提示信息。"""
    settings = settings or {}
    mode = settings.get("modelMode") or "builtin"
    if mode == "builtin":
        import runtime
        st = runtime.status()
        return {
            "mode": "builtin",
            "endpoint": runtime.endpoint(),
            "model": runtime.default_model_name(),
            "runtime": st,
            "label": runtime.model_label(),
        }
    return {
        "mode": "external",
        "endpoint": endpoint_url(settings.get("modelEndpoint")),
        "model": str(settings.get("modelName") or "").strip(),
        "runtime": None,
        "label": str(settings.get("modelName") or "未配置"),
    }


def _builtin_not_ready_message(st):
    state = (st or {}).get("state")
    if state == "cancelling":
        return "正在取消内置模型下载，请稍候重试。"
    if state == "downloading_model":
        pct = int(float((st or {}).get("progress") or 0) * 100)
        return "内置模型正在下载（%d%%），请等待下载完成后重试。" % pct
    if state == "downloading_runtime":
        return "正在准备 llama.cpp 运行时，请稍候重试。"
    if state == "starting":
        return "内置模型正在启动，请稍候几秒重试。"
    if state == "runtime_missing":
        return "缺少 llama.cpp 运行时：请打开右上角「设置」→ 本地小模型，点击「下载并启动内置模型」（Intel Mac 会自动下载 x64 运行时）。"
    if state == "model_missing":
        return "内置模型尚未下载：请打开右上角「设置」→ 本地小模型，点击「下载并启动内置模型」。"
    if state == "error":
        err = (st or {}).get("error") or "未知错误"
        return "内置模型启动失败：%s。可打开「设置」查看状态并重试。" % err
    return "内置本地模型还没启动：请打开右上角「设置」→ 本地小模型，点击「启动内置模型」。"


def _redact(text):
    home = os.path.expanduser("~")
    s = str(text or "")
    if home and home != "/":
        s = s.replace(home, "~")
    return s


def _is_placeholder(text):
    s = str(text or "")
    return any(x in s for x in (
        "单凭目录名还不能确定", "可能是开发工具、运行时或应用", "无法确定",
        "这是主目录下的隐藏目录", "单凭目录名",
    ))


def build_payload(item, matches):
    evidence = item.get("evidence") or []
    if not isinstance(evidence, list):
        evidence = [str(evidence)]
    kb = []
    for m in (matches or [])[:3]:
        kb.append({
            "title": m.get("title"),
            "owner": m.get("owner"),
            "purpose": m.get("purpose"),
            "deleteImpact": m.get("deleteImpact"),
            "confidence": m.get("confidence"),
            "matchReasons": m.get("matchReasons") or [],
        })
    hints = item.get("localHints") or []
    if not isinstance(hints, list):
        hints = [str(hints)]
    what = _redact(item.get("whatItIs"))
    why = _redact(item.get("whyLeft"))
    if _is_placeholder(what):
        what = ""
    if _is_placeholder(why):
        why = ""
    attr = item.get("attributionHint") or {}
    install = attr.get("installStatus") if isinstance(attr, dict) else None
    mtime = item.get("mtime") or 0
    last_modified = ""
    try:
        if mtime:
            last_modified = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(mtime)))
    except (TypeError, ValueError, OSError):
        last_modified = ""
    return {
        "directory": {
            "name": item.get("name"),
            "path": _redact(item.get("path")),
            "kind": item.get("kind"),
            "sizeBytes": item.get("sizeBytes"),
            "lastModified": last_modified,
            "confidence": item.get("confidence"),
            "whatItIs": what,
            "whyLeft": why,
            "suggestedOwner": attr.get("owner") or "",
            "suggestedOwnerBasis": _redact(attr.get("basis") or ""),
            "suggestedOwnerConfidence": attr.get("confidence") or "",
            "suggestedPurpose": _redact(attr.get("purpose") or ""),
            "suggestedWhyLeft": _redact(attr.get("whyLeft") or ""),
            "suggestedDeleteImpact": _redact(attr.get("deleteImpact") or ""),
            "installStatus": {
                "state": install.get("state") or "",
                "note": _redact(install.get("note") or ""),
                "advice": _redact(install.get("advice") or ""),
            } if isinstance(install, dict) and install else {},
            "localHints": [_redact(x) for x in hints[:12]],
            "evidence": [_redact(x) for x in evidence[:20]],
        },
        "knowledgeBaseMatches": kb,
        "note": "扫描器原来的 whatItIs/whyLeft 只是未分析前的粗略占位内容，已清空，不要自行编造占位描述。"
                "请优先使用 suggestedOwner（程序根据本机应用匹配/配置/目录约定算出的候选）；"
                "suggestedOwner 非空时 owner 必须直接写它，不能写无法确定，purpose 围绕它说明。"
                "只能使用以上本地证据、本地线索和知识库条目。",
    }


def _post_json(url, payload, api_key="", timeout=90):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        if exc.code == 404:
            raise RuntimeError("本地模型服务返回 404：模型名或接口地址不对（%s）" % body)
        raise RuntimeError("本地模型服务报错 HTTP %s（%s）" % (exc.code, body or "无详情"))
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, socket.timeout) or "timed out" in str(reason):
            raise RuntimeError("本地模型响应超时（%s 秒）" % timeout)
        raise RuntimeError(
            "连接本地模型失败（%s）。内置模型请在设置里启动；外部 Ollama/llama-server 请确认已运行且接口地址正确。"
            % reason
        )
    except socket.timeout:
        raise RuntimeError("本地模型响应超时（%s 秒）" % timeout)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("调用本地模型失败：%s" % exc)


def _extract_content(raw):
    try:
        data = json.loads(raw)
    except ValueError:
        raise RuntimeError("本地模型返回的不是合法 JSON")
    choices = data.get("choices") if isinstance(data, dict) else None
    if not choices:
        err = data.get("error") if isinstance(data, dict) else None
        raise RuntimeError("本地模型没有返回内容%s" % (("：" + str(err)) if err else ""))
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if content is None:
        content = choices[0].get("text") or ""
    if isinstance(content, list):
        # 某些服务把内容拆成多个部分
        content = "".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    return str(content)


def _parse_model_json(content):
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError("本地模型输出里没有找到 JSON：%s" % text[:120])
    try:
        obj = json.loads(text[start:end + 1])
    except ValueError as exc:
        raise RuntimeError("本地模型输出 JSON 解析失败：%s" % exc)
    if not isinstance(obj, dict):
        raise RuntimeError("本地模型输出格式不对（不是对象）")
    conf = str(obj.get("confidence") or "low").lower()
    if conf not in ("high", "medium", "low"):
        conf = "low"
    basis = obj.get("basis") or []
    if isinstance(basis, str):
        basis = [basis]
    return {
        "owner": str(obj.get("owner") or "无法确定"),
        "purpose": str(obj.get("purpose") or ""),
        "whyLeft": str(obj.get("whyLeft") or ""),
        "deleteImpact": str(obj.get("deleteImpact") or ""),
        "confidence": conf,
        "basis": [str(x) for x in basis[:6]],
        "needsMoreEvidence": bool(obj.get("needsMoreEvidence")),
    }


def _is_generic_owner(owner):
    s = str(owner or "").strip()
    if not s or len(s) <= 1:
        return True
    return any(x in s for x in (
        "无法确定", "无法判断", "不能确定", "未知", "不确定", "某个", "某软件",
        "某工具", "某种", "可能",
    ))


_GROUND_STOPWORDS = {
    "the", "and", "for", "mac", "macos", "app", "apps", "desktop", "client", "service",
    "system", "tool", "tools", "helper", "agent", "daemon", "software", "company",
    "软件", "应用", "客户端", "工具", "系统", "组件", "公司", "平台", "相关", "程序",
    "数据", "目录", "缓存", "本地", "一个", "这个", "可能", "属于", "使用",
}


def _grounding_tokens(text):
    raw = str(text or "")
    parts = re.split(r"[^A-Za-z0-9\u4e00-\u9fff]+", raw.lower())
    out = []
    for part in parts:
        if len(part) >= 2 and part not in _GROUND_STOPWORDS:
            out.append(part)
    # 中文词组按 2-4 字滑窗补充，支持「霍格沃茨之遗」「联通云盘」这类名称匹配
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]+", raw))
    for size in (2, 3, 4):
        for i in range(0, max(0, len(cjk) - size + 1)):
            chunk = cjk[i:i + size]
            if chunk not in _GROUND_STOPWORDS and chunk not in out:
                out.append(chunk)
    return out


def _grounding_corpus(item, matches):
    parts = [
        item.get("name"), item.get("path"), item.get("kind"), item.get("whatItIs"),
        item.get("whyLeft"),
    ]
    for key in ("localHints", "evidence"):
        val = item.get(key) or []
        if isinstance(val, str):
            val = [val]
        parts.extend(val)
    attr = item.get("attributionHint") or {}
    parts.extend([attr.get("owner"), attr.get("basis"), attr.get("purpose")])
    for m in matches or []:
        parts.extend([m.get("title"), m.get("owner"), m.get("purpose"),
                      " ".join(m.get("matchReasons") or [])])
    return " ".join(str(x or "") for x in parts).lower()


def _owner_is_grounded(owner, item, matches):
    corpus = _grounding_corpus(item, matches)
    corpus_compact = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", corpus)
    tokens = _grounding_tokens(owner)
    for tok in tokens:
        if len(tok) < 2:
            continue
        if tok in corpus or tok in corpus_compact:
            return True, tok
    return False, ""


def _local_visible_summary(item):
    hints = item.get("localHints") or []
    if not isinstance(hints, list):
        hints = [str(hints)]
    for hint in hints:
        if isinstance(hint, str) and hint.startswith("目录内容"):
            return hint.split("：", 1)[-1]
    return ""


def _apply_attribution(item, parsed, matches=None):
    """用本地证据算出的确定候选兜底，避免小模型把明确归属说成无法确定；
    同时对模型没有本地依据的猜测降级标注，避免编造软件名。"""
    attr = item.get("attributionHint") or {}
    owner = str(attr.get("owner") or "").strip()
    if not owner:
        current_owner = str(parsed.get("owner") or "").strip()
        if _is_generic_owner(current_owner):
            visible = _local_visible_summary(item)
            parsed["owner"] = "无法确定（缺少可识别线索）"
            parsed["confidence"] = "low"
            parsed["needsMoreEvidence"] = True
            parsed["purpose"] = (
                "本地线索不足：本机目录名、目录内容和配置里都没有出现能确认所属软件的线索。"
                + ("目录内可见：" + visible + "。" if visible else "")
                + "可以查看目录内具体文件，或等知识包补充后再判断。"
            )
            parsed["whyLeft"] = "缺少能确认所属软件的本地线索，暂时无法判断是谁创建的。"
            parsed["deleteImpact"] = "归属未确认前建议先不要删除；可先查看目录内文件或保留。"
            existing = [x for x in (parsed.get("basis") or []) if x]
            parsed["basis"] = ["本地线索不足以确认所属软件"] + existing[:4]
            return parsed
        grounded, token = _owner_is_grounded(current_owner, item, matches)
        if not grounded:
            parsed["owner"] = current_owner
            parsed["confidence"] = "low"
            parsed["needsMoreEvidence"] = True
            visible = _local_visible_summary(item)
            parsed["purpose"] = (
                "模型推测这可能与「%s」有关，但本机目录名、目录内容和配置里没有直接出现这个名称，"
                "不能确认归属。" % current_owner
                + ("目录内可见：" + visible + "。" if visible else "")
            )
            parsed["whyLeft"] = "缺少能直接证明所属软件的本地线索，需要查看目录内具体文件才能确认。"
            parsed["deleteImpact"] = "归属未确认前建议不要直接删除；可先查看目录内容或保留。"
            existing = [x for x in (parsed.get("basis") or [])
                        if "本地证据" not in x and "没有直接" not in x]
            parsed["basis"] = [
                "模型推测「%s」，但本机目录线索中没有直接出现该名称" % current_owner
            ] + existing[:4]
        return parsed
    conf = str(attr.get("confidence") or "medium").lower()
    if conf not in ("high", "medium", "low"):
        conf = "medium"
    current_owner = parsed.get("owner") or ""
    combined = (current_owner + " " + (parsed.get("purpose") or "") + " " +
                " ".join(parsed.get("basis") or []))
    mentions = owner.lower() in combined.lower()
    if _is_generic_owner(current_owner) or conf == "high" or mentions:
        parsed["owner"] = owner
        rank = {"low": 0, "medium": 1, "high": 2}
        if rank.get(parsed.get("confidence") or "low", 0) < rank.get(conf, 1) or _is_generic_owner(current_owner):
            parsed["confidence"] = conf
        parsed["needsMoreEvidence"] = False
        b = attr.get("basis") or ""
        existing_basis = [x for x in (parsed.get("basis") or []) if b and x != b]
        parsed["basis"] = ([b] if b else []) + existing_basis[:5]
        # 本地已有确定归属时，用基于本地证据的固定说明，避免小模型编造软件来历
        parsed["purpose"] = attr.get("purpose") or ("这是「%s」使用的本地数据/配置目录。" % owner)
        parsed["whyLeft"] = attr.get("whyLeft") or (
            "由「%s」在本机运行或更新时自动创建，通常退出或卸载后不会自动清理。" % owner
        )
        parsed["deleteImpact"] = attr.get("deleteImpact") or (
            "删除后可能影响「%s」的配置、登录状态或本地缓存，可能下次启动重新生成或需要重新登录；"
            "建议确认不再使用该软件后再清理。" % owner
        )
    return parsed


def _resolve_endpoint(settings):
    resolved = resolve_model(settings)
    if resolved["mode"] == "builtin":
        st = resolved.get("runtime") or {}
        if st.get("state") != "running" or not resolved.get("endpoint"):
            raise RuntimeError(_builtin_not_ready_message(st))
        endpoint = resolved["endpoint"]
        model = resolved["model"]
    else:
        endpoint = resolved["endpoint"]
        model = resolved["model"]
        if not endpoint:
            raise RuntimeError("还没有配置本地模型接口地址")
        if not model:
            raise RuntimeError("还没有配置本地模型名称")
    timeout = settings.get("modelTimeout") or 90
    try:
        timeout = max(5, min(300, int(timeout)))
    except (TypeError, ValueError):
        timeout = 90
    return endpoint, model, timeout


def analyze_item(item, matches, settings):
    endpoint, model, timeout = _resolve_endpoint(settings)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(build_payload(item, matches),
                                                   ensure_ascii=False)},
        ],
        "temperature": 0.1,
        "stream": False,
    }
    raw = _post_json(endpoint, payload, settings.get("modelApiKey") or "", timeout)
    content = _extract_content(raw)
    return _apply_attribution(item, _parse_model_json(content), matches)


def _strip_code_fence(text):
    s = str(text or "").strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    return s


_SENSITIVE_QUESTION_RE = re.compile(r"登录|密码|密钥|凭据|token|cookie|账号|账户|支付|隐私|授权", re.I)
_ABSENCE_CLAIM_RE = re.compile(
    r"(不会包含|不包含|不含|不会存储|不存储|不会保存|不保存|不会涉及|不涉及|没有|无)"
    r"(?:任何)?(登录|密码|密钥|凭据|token|账号|账户|cookie|隐私|支付)", re.I)


def _guard_answer(question, answer):
    """涉及敏感信息时，禁止小模型把「没看到」说成「绝对没有」。"""
    if _SENSITIVE_QUESTION_RE.search(str(question or "")) and _ABSENCE_CLAIM_RE.search(str(answer or "")):
        note = "提示：目录名和文件名无法证明绝对不含登录凭据或密钥；清理前建议先备份并人工检查配置文件。"
        if note not in answer:
            answer = answer.rstrip() + "\n\n" + note
    return answer


def _clean_answer(text):
    """清理小模型偶发的重复短语与连续重复句，避免回答出现复读。"""
    s = str(text or "").strip()
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r'([^、，,；;。！？\n]{2,24})(?:[、，,；;]\1)+', r'\1', s)
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r'([^。！？\n]{2,80}[。！？])(?:\s*\1)+', r'\1', s)
        s = re.sub(r'\n{3,}', '\n\n', s)
    lines = []
    for ln in s.splitlines():
        ln = ln.strip()
        if ln and lines and ln == lines[-1]:
            continue
        lines.append(ln)
    return "\n".join(lines).strip()[:2000]


def answer_question(item, matches, question, history, settings, analysis=None):
    """针对单个目录回答用户追问；只携带本地证据、知识包、已有分析和最近对话。"""
    endpoint, model, timeout = _resolve_endpoint(settings)
    context = build_payload(item, matches)
    if isinstance(analysis, dict) and analysis:
        basis = analysis.get("basis") or []
        if isinstance(basis, str):
            basis = [basis]
        context["existingModelAnalysis"] = {
            "owner": _redact(analysis.get("owner") or ""),
            "purpose": _redact(analysis.get("purpose") or ""),
            "whyLeft": _redact(analysis.get("whyLeft") or ""),
            "deleteImpact": _redact(analysis.get("deleteImpact") or ""),
            "confidence": analysis.get("confidence") or "",
            "basis": [_redact(x) for x in basis[:5]],
        }
    messages = [{
        "role": "system",
        "content": QA_SYSTEM_PROMPT + "\n\n目录上下文（JSON）：\n" +
                   json.dumps(context, ensure_ascii=False),
    }]
    clean_history = []
    for h in (history or [])[-6:]:
        if not isinstance(h, dict):
            continue
        role = h.get("role")
        content = str(h.get("content") or h.get("text") or "").strip()
        if role not in ("user", "assistant") or not content:
            continue
        clean_history.append({"role": role, "content": _redact(content)[:1200]})
    messages.extend(clean_history)
    messages.append({"role": "user", "content": _redact(question).strip()})
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.15,
        "stream": False,
        "max_tokens": 600,
        "frequency_penalty": 0.5,
        "presence_penalty": 0.2,
    }
    raw = _post_json(endpoint, payload, settings.get("modelApiKey") or "", timeout)
    answer = _clean_answer(_strip_code_fence(_extract_content(raw)))
    answer = _guard_answer(question, answer)
    if not answer:
        raise RuntimeError("本地模型没有返回回答，请重试")
    return answer