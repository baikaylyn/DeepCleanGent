"""本地模型适配器：调用 OpenAI 兼容的本地推理服务。

支持 Ollama、llama.cpp llama-server 等提供 /v1/chat/completions 的本地服务。
模型只负责结合「本地证据 + 知识库条目」做解释，不允许编造软件名；
接口不可用时返回清楚的中文错误，不阻塞扫描。
"""

from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

SYSTEM_PROMPT = """你是 DeepCleanGent 的目录归属分析助手。你只能根据用户提供的本地证据和知识库条目判断，不能凭空编造软件名或用途。
请用简体中文输出一个 JSON 对象，不要输出 Markdown 代码块或多余文字。字段固定为：
{
  "owner": "这个目录属于哪个软件/工具；无法确定就写「无法确定」",
  "purpose": "它是什么东西、用来做什么，60-160字",
  "whyLeft": "为什么卸载后还在，或由哪个工具在什么时候创建，40-120字",
  "deleteImpact": "删掉会怎样、是否可再生、建议保留还是可清理，40-120字",
  "confidence": "high / medium / low 之一",
  "basis": ["依据1", "依据2"],
  "needsMoreEvidence": true 或 false
}
规则：
1. 优先采用知识库条目和本地证据里明确写出的软件名、路径和日志线索；
2. 内部代号（例如 wocloud）如果有日志路径或知识库给出真实应用名，要用真实应用名；
3. 证据不足时 confidence 必须是 low 或 medium，并在 basis 里说明缺什么，禁止硬猜；
4. 不要给出自动删除指令，只说明删除影响。"""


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
    if state == "runtime_missing" and (st or {}).get("runtimeReady") is False and "Intel" in ((st or {}).get("message") or ""):
        return "Intel Mac 暂不支持内置模型：请打开右上角「设置」切换为「外部本地服务」（如 Ollama）。"
    if state == "downloading_model":
        pct = int(float((st or {}).get("progress") or 0) * 100)
        return "内置模型正在下载（%d%%），请等待下载完成后重试。" % pct
    if state == "downloading_runtime":
        return "正在准备 llama.cpp 运行时，请稍候重试。"
    if state == "starting":
        return "内置模型正在启动，请稍候几秒重试。"
    if state == "runtime_missing":
        return "缺少 llama.cpp 运行时：请打开右上角「设置」→ 本地小模型，点击「下载并启动内置模型」。"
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
    return {
        "directory": {
            "name": item.get("name"),
            "path": _redact(item.get("path")),
            "kind": item.get("kind"),
            "sizeBytes": item.get("sizeBytes"),
            "confidence": item.get("confidence"),
            "whatItIs": _redact(item.get("whatItIs")),
            "whyLeft": _redact(item.get("whyLeft")),
            "evidence": [_redact(x) for x in evidence[:12]],
        },
        "knowledgeBaseMatches": kb,
        "note": "只能使用以上本地证据和知识库条目；知识库为空或证据不足时请明确标注不确定。",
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


def analyze_item(item, matches, settings):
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
    return _parse_model_json(content)