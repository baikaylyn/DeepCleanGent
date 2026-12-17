"""软件归属知识库：内置基础条目 + GitHub 知识包同步 + 本地匹配。

知识包是结构化 JSON，不是网页原文：
{
  "version": "2026.12.16",
  "updatedAt": "2026-12-16",
  "entries": [
    {"id": "...", "title": "...", "dirNames": [".local"], "bundleIds": [],
     "pathContains": ["library/application support/wocloud"], "keywords": ["pip --user"],
     "owner": "...", "purpose": "...", "deleteImpact": "...",
     "confidence": "high", "source": "github", "updatedAt": "..."}
  ]
}
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

import store

BUNDLED_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "knowledge.json")
KNOWLEDGE_DIR = os.path.join(store.SUPPORT, "knowledge")
SYNCED_PATH = os.path.join(KNOWLEDGE_DIR, "knowledge.json")
META_PATH = os.path.join(KNOWLEDGE_DIR, "meta.json")
MAX_DOWNLOAD = 16 * 1024 * 1024


def local_path():
    return os.path.join(KNOWLEDGE_DIR, "local.json")


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _normalize_entries(data):
    if not isinstance(data, dict):
        return []
    raw = data.get("entries")
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        entry = {
            "id": str(item.get("id") or ""),
            "title": str(item.get("title") or ""),
            "owner": str(item.get("owner") or ""),
            "purpose": str(item.get("purpose") or ""),
            "whyLeft": str(item.get("whyLeft") or ""),
            "deleteImpact": str(item.get("deleteImpact") or ""),
            "confidence": str(item.get("confidence") or "medium"),
            "source": str(item.get("source") or ""),
            "updatedAt": str(item.get("updatedAt") or ""),
        }
        for key in ("dirNames", "bundleIds", "pathContains", "keywords"):
            vals = item.get(key) or []
            if isinstance(vals, str):
                vals = [vals]
            entry[key] = [str(v).strip() for v in vals if str(v).strip()]
        if entry["title"] or entry["owner"]:
            out.append(entry)
    return out


class KnowledgeBase:
    def __init__(self):
        self.entries = []
        self.meta = {}
        self.matches = {}
        self.reload()

    def reload(self):
        bundled = _read_json(BUNDLED_PATH) or {}
        local = _read_json(local_path()) or {}
        synced = _read_json(SYNCED_PATH) or {}
        merged = {}
        for entry in _normalize_entries(bundled):
            merged[entry["id"] or entry["title"]] = entry
        for entry in _normalize_entries(local):
            key = entry["id"] or entry["title"]
            # 本机候选合并条目覆盖内置条目
            merged[key] = entry
        for entry in _normalize_entries(synced):
            key = entry["id"] or entry["title"]
            # GitHub 知识包优先于内置与本机条目（同 id 覆盖）
            merged[key] = entry
        self.entries = list(merged.values())
        meta = _read_json(META_PATH) or {}
        if not isinstance(meta, dict):
            meta = {}
        meta.setdefault("source", "bundled")
        meta.setdefault("version", str(bundled.get("version") or "bundled"))
        meta.setdefault("updatedAt", str(bundled.get("updatedAt") or ""))
        synced_entries = _normalize_entries(synced)
        meta["entryCount"] = len(self.entries)
        meta["syncedEntryCount"] = len(synced_entries)
        meta["localEntryCount"] = len(_normalize_entries(local))
        meta["synced"] = bool(synced)
        self.meta = meta
        return self.meta

    def add_local_entry(self, entry):
        """把审核通过的候选知识写入本机 local.json 并立即生效。"""
        if not isinstance(entry, dict):
            raise RuntimeError("知识条目格式不对")
        path = local_path()
        os.makedirs(KNOWLEDGE_DIR, exist_ok=True)
        doc = _read_json(path) or {}
        entries = doc.get("entries") if isinstance(doc.get("entries"), list) else []
        normalized = _normalize_entries({"entries": [entry]})
        if not normalized:
            raise RuntimeError("知识条目缺少标题或归属")
        item = normalized[0]
        key = item["id"] or item["title"]
        replaced = False
        for i, old in enumerate(entries):
            if not isinstance(old, dict):
                continue
            old_key = str(old.get("id") or old.get("title") or "")
            if old_key == key:
                entries[i] = item
                replaced = True
                break
        if not replaced:
            entries.append(item)
        doc = {
            "version": "local-%s" % time.strftime("%Y.%m.%d"),
            "updatedAt": time.strftime("%Y-%m-%d"),
            "entries": entries,
        }
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        self.reload()
        return item

    def lookup(self, name, path, kind="", what="", limit=3):
        low_path = (path or "").replace(os.sep, "/").lower()
        low_name = (name or "").lower()
        low_kind = (kind or "").lower()
        haystack = " ".join([low_name, low_path, low_kind, (what or "").lower()])
        scored = []
        for entry in self.entries:
            score = 0
            reasons = []
            for pat in entry.get("dirNames", []):
                p = pat.replace("\\", "/").lower().strip("/")
                if not p:
                    continue
                if "/" in p:
                    if p in low_path:
                        score += 120
                        reasons.append("路径包含 %s" % pat)
                elif low_name == p or low_path.endswith("/" + p):
                    score += 110
                    reasons.append("目录名匹配 %s" % pat)
            for bid in entry.get("bundleIds", []):
                if bid.lower() in low_path or bid.lower() == low_name:
                    score += 100
                    reasons.append("bundle id 匹配 %s" % bid)
            for p in entry.get("pathContains", []):
                if p.lower() in low_path:
                    score += 80
                    reasons.append("路径包含 %s" % p)
            for kw in entry.get("keywords", []):
                if kw.lower() in haystack:
                    score += 12
                    reasons.append("关键词 %s" % kw)
            if score >= 20:
                scored.append((score, entry, reasons))
        scored.sort(key=lambda x: -x[0])
        out = []
        for score, entry, reasons in scored[:limit]:
            item = dict(entry)
            item["matchScore"] = score
            item["matchReasons"] = reasons[:4]
            out.append(item)
        return out

    def lookup_dir(self, base_name, full_path="", kind="", what=""):
        return self.lookup(base_name, full_path, kind, what)

    # ------------------------------------------------------------ GitHub 同步
    def _fetch_once(self, url, timeout=20):
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "DeepCleanGent/0.2", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(MAX_DOWNLOAD + 1)
        if len(data) > MAX_DOWNLOAD:
            raise RuntimeError("知识包文件超过 16 MB 上限")
        return data

    def _fetch(self, url, timeout=20):
        url = (url or "").strip()
        if not url:
            raise RuntimeError("还没有填写知识包地址")
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("https", "http"):
            raise RuntimeError("知识包地址必须是 https:// 或 http://")
        candidates = [url]
        host = (parsed.hostname or "").lower()
        if host in ("github.com", "raw.githubusercontent.com"):
            candidates.extend([
                "https://gh-proxy.com/" + url,
                "https://ghfast.top/" + url,
            ])
        last = None
        primary_timeout = 8 if host in ("github.com", "raw.githubusercontent.com") else timeout
        for idx, cand in enumerate(candidates):
            try:
                return self._fetch_once(cand, timeout=primary_timeout if idx == 0 else 15)
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    last = RuntimeError("知识包地址不存在（404），可能还没有发布 Release")
                else:
                    last = RuntimeError("下载知识包失败：HTTP %s" % exc.code)
            except urllib.error.URLError as exc:
                last = RuntimeError("连接知识包地址失败：%s" % getattr(exc, "reason", exc))
            except Exception as exc:  # noqa: BLE001
                last = RuntimeError("下载知识包失败：%s" % exc)
            # 404 也尝试镜像：可能只是官方线路异常
        raise last or RuntimeError("下载知识包失败")

    def sync(self, manifest_url):
        """下载清单 → 下载知识包 → 校验 → 保存。返回新的 meta。"""
        url = (manifest_url or "").strip()
        if not url:
            raise RuntimeError("请先在设置里填写 GitHub 知识包 manifest 地址")
        raw = self._fetch(url)
        try:
            manifest = json.loads(raw.decode("utf-8"))
        except Exception:
            raise RuntimeError("清单不是合法 JSON")
        if not isinstance(manifest, dict):
            raise RuntimeError("清单格式不对")

        pack_bytes = None
        pack = None
        if isinstance(manifest.get("entries"), list):
            # 允许直接把知识包 JSON 当地址（GitHub raw 链接也可）
            pack = manifest
            pack_bytes = raw
        else:
            file_url = manifest.get("fileUrl") or manifest.get("url") or ""
            if not file_url:
                raise RuntimeError("清单里缺少 fileUrl")
            file_url = urllib.parse.urljoin(url, file_url)
            pack_bytes = self._fetch(file_url)
            expected = str(manifest.get("sha256") or "").strip().lower()
            if expected:
                actual = hashlib.sha256(pack_bytes).hexdigest().lower()
                if actual != expected:
                    raise RuntimeError("知识包校验失败（SHA-256 不一致）")
            try:
                pack = json.loads(pack_bytes.decode("utf-8"))
            except Exception:
                raise RuntimeError("下载的知识包不是合法 JSON")
        entries = _normalize_entries(pack)
        if not entries:
            raise RuntimeError("知识包里没有任何有效条目")
        # 包体积过大（未压缩的原始文本）时拒绝
        if len(pack_bytes) > 8 * 1024 * 1024:
            raise RuntimeError("知识包超过 8 MB，请压缩/精简后再发布")

        os.makedirs(KNOWLEDGE_DIR, exist_ok=True)
        tmp = SYNCED_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(pack, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, SYNCED_PATH)
        meta = {
            "source": url,
            "version": str(pack.get("version") or manifest.get("version") or ""),
            "updatedAt": str(pack.get("updatedAt") or manifest.get("updatedAt") or ""),
            "entryCount": len(entries),
            "sha256": hashlib.sha256(pack_bytes).hexdigest(),
            "syncedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
            "synced": True,
        }
        tmp_meta = META_PATH + ".tmp"
        with open(tmp_meta, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_meta, META_PATH)
        self.reload()
        return self.meta