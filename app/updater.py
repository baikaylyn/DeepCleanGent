"""App 检查更新：读取 GitHub 最新 Release，与当前 Info.plist 版本比较。"""

from __future__ import annotations

import json
import os
import plistlib
import re
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = "baikaylyn/DeepCleanGent"
API_URL = "https://api.github.com/repos/%s/releases/latest" % REPO
RELEASES_URL = "https://github.com/%s/releases/latest" % REPO
CACHE_TTL = 600
_LOCK = threading.Lock()
_CACHE = {"at": 0.0, "data": None}


def _plist_candidates():
    return [
        os.path.join(HERE, "..", "..", "Info.plist"),  # App 包内 Resources/app/../../Info.plist
        os.path.join(HERE, "..", "Info.plist"),        # 开发目录 app/../Info.plist
    ]


def current_version(plist_path=None):
    paths = [plist_path] if plist_path else _plist_candidates()
    for p in paths:
        try:
            with open(p, "rb") as fh:
                info = plistlib.load(fh)
            v = str((info or {}).get("CFBundleShortVersionString") or "").strip()
            if v:
                return v
        except Exception:  # noqa: BLE001
            continue
    return "0.0.0"


def parse_version(version):
    parts = []
    for token in re.findall(r"\d+", str(version or "")):
        parts.append(int(token))
        if len(parts) >= 4:
            break
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer(latest, current):
    return parse_version(latest) > parse_version(current)


def _fetch_json(url, timeout=8):
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "DeepCleanGent/%s" % current_version(),
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _fetch_release_page(timeout=8):
    """API 不可达时的兜底：从 releases/latest 页面（含镜像）提取 tag。"""
    candidates = [
        RELEASES_URL,
        "https://gh-proxy.com/" + RELEASES_URL,
        "https://ghfast.top/" + RELEASES_URL,
    ]
    last = None
    for idx, cand in enumerate(candidates):
        try:
            req = urllib.request.Request(
                cand,
                headers={"Accept": "text/html", "User-Agent": "DeepCleanGent/%s" % current_version()},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=timeout if idx == 0 else 12) as resp:
                final_url = resp.geturl() or ""
                html = resp.read(400000).decode("utf-8", "replace")
            m = re.search(r"/releases/tag/([A-Za-z0-9._-]+)", final_url) or \
                re.search(r"/releases/tag/([A-Za-z0-9._-]+)", html)
            if m:
                return m.group(1), html
            last = RuntimeError("发布页没有找到版本号")
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise last or RuntimeError("发布页检查失败")


def check(force=False, current=None, url=None, timeout=8):
    """返回更新检查结果；失败时 ok=False 且带中文 error，不抛异常。"""
    now = time.time()
    use_cache = not force and url is None and current is None
    if use_cache:
        with _LOCK:
            if _CACHE.get("data") and now - float(_CACHE.get("at") or 0) < CACHE_TTL:
                return dict(_CACHE["data"])
    cur = str(current or current_version())
    api = url or API_URL
    try:
        data = _fetch_json(api, timeout=timeout)
    except urllib.error.HTTPError as exc:
        res = {"ok": False, "currentVersion": cur,
               "error": "检查更新失败：GitHub 返回 HTTP %s" % exc.code}
        return res
    except Exception as exc:  # noqa: BLE001
        if url is None:
            try:
                tag, _html = _fetch_release_page(timeout=min(timeout, 6))
                data = {"tag_name": tag, "html_url": RELEASES_URL}
            except Exception:  # noqa: BLE001
                res = {"ok": False, "currentVersion": cur, "error": "检查更新失败：%s" % exc}
                return res
        else:
            res = {"ok": False, "currentVersion": cur, "error": "检查更新失败：%s" % exc}
            return res
    if not isinstance(data, dict):
        return {"ok": False, "currentVersion": cur, "error": "检查更新失败：返回格式不对"}
    tag = str(data.get("tag_name") or data.get("name") or "").strip()
    latest = tag.lstrip("vV")
    html_url = str(data.get("html_url") or "").strip() or RELEASES_URL
    assets = []
    for a in data.get("assets") or []:
        if isinstance(a, dict):
            assets.append({
                "name": str(a.get("name") or ""),
                "size": int(a.get("size") or 0),
                "url": str(a.get("browser_download_url") or ""),
            })
    res = {
        "ok": bool(latest),
        "currentVersion": cur,
        "latestVersion": latest,
        "tag": tag,
        "hasUpdate": bool(latest) and is_newer(latest, cur),
        "releaseUrl": html_url,
        "publishedAt": str(data.get("published_at") or ""),
        "notes": str(data.get("body") or "")[:500],
        "assets": assets[:3],
        "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if not latest:
        res["ok"] = False
        res["error"] = "检查更新失败：没有读取到版本号"
        return res
    if use_cache:
        with _LOCK:
            _CACHE["at"] = time.time()
            _CACHE["data"] = dict(res)
    return res