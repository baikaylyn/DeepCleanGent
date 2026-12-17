"""内置本地模型运行时：管理 llama.cpp 与 Qwen2.5 GGUF 模型。

- llama.cpp 运行时随 App 打包在 Contents/Resources/llama（Apple Silicon）。
- 模型文件首次使用时下载到 Application Support（支持 1.5B / 0.5B 两档、断点续传、取消下载）。
- llama-server 只监听 127.0.0.1 的随机端口，退出 App 时自动停止。
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import signal
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request

import store

HERE = os.path.dirname(os.path.abspath(__file__))
SUPPORT = store.SUPPORT
MODELS_DIR = os.path.join(SUPPORT, "models")
RUNTIME_DIR = os.path.join(SUPPORT, "runtime")
LOG_PATH = os.path.join(os.path.expanduser("~"), "Library", "Logs", "DeepCleanGent-llama.log")
PID_PATH = os.path.join(RUNTIME_DIR, "llama-server.pid")

DEFAULT_MODEL_KEY = "1.5b"
MODEL_SPECS = {
    "1.5b": {
        "key": "1.5b",
        "filename": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "size": 1117320736,
        "alias": "qwen2.5-1.5b-instruct",
        "label": "Qwen2.5-1.5B-Instruct（内置）",
        "short": "Qwen2.5-1.5B（推荐）",
        "urls": [
            "https://modelscope.cn/models/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/master/qwen2.5-1.5b-instruct-q4_k_m.gguf",
            "https://hf-mirror.com/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
            "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
        ],
    },
    "0.5b": {
        "key": "0.5b",
        "filename": "qwen2.5-0.5b-instruct-q4_k_m.gguf",
        "size": 491400032,
        "alias": "qwen2.5-0.5b-instruct",
        "label": "Qwen2.5-0.5B-Instruct（内置轻量）",
        "short": "Qwen2.5-0.5B（轻量）",
        "urls": [
            "https://modelscope.cn/models/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/master/qwen2.5-0.5b-instruct-q4_k_m.gguf",
            "https://hf-mirror.com/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf",
            "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf",
        ],
    },
}

LLAMA_TAG = "b13375"
LLAMA_ASSET_ARM64 = "llama-%s-bin-macos-arm64.tar.gz" % LLAMA_TAG
LLAMA_SHA256_ARM64 = "f69b2eb363b48b0bfa0cd24c7a7dbfd176f178a55cf76fbffa74de8af4a211c5"
LLAMA_URLS_ARM64 = [
    "https://github.com/ggml-org/llama.cpp/releases/download/%s/%s" % (LLAMA_TAG, LLAMA_ASSET_ARM64),
    "https://gh-proxy.com/https://github.com/ggml-org/llama.cpp/releases/download/%s/%s" % (LLAMA_TAG, LLAMA_ASSET_ARM64),
    "https://ghfast.top/https://github.com/ggml-org/llama.cpp/releases/download/%s/%s" % (LLAMA_TAG, LLAMA_ASSET_ARM64),
]
# Intel Mac 运行时：llama.cpp 官方最后一个带 macOS x64 预编译包的版本（b13171，CPU/BLAS）
LLAMA_TAG_X64 = "b13171"
LLAMA_ASSET_X64 = "llama-%s-bin-macos-x64.tar.gz" % LLAMA_TAG_X64
LLAMA_SHA256_X64 = "bae9cd399cb4d676a85c736edbc7c0ef4e186a5be615efd0b8d17bdaaff04b86"
# 走镜像优先；下载后会校验官方 sha256，校验不通过自动换下一条线路
LLAMA_URLS_X64 = [
    "https://gh-proxy.com/https://github.com/ggml-org/llama.cpp/releases/download/%s/%s" % (LLAMA_TAG_X64, LLAMA_ASSET_X64),
    "https://ghfast.top/https://github.com/ggml-org/llama.cpp/releases/download/%s/%s" % (LLAMA_TAG_X64, LLAMA_ASSET_X64),
    "https://github.com/ggml-org/llama.cpp/releases/download/%s/%s" % (LLAMA_TAG_X64, LLAMA_ASSET_X64),
]


class DownloadCancelled(Exception):
    pass


_lock = threading.RLock()
_proc = None
_port = None
_worker = None
_cancel_event = threading.Event()
_state = {
    "state": "idle",
    "message": "",
    "progress": 0.0,
    "bytes": 0,
    "total": 0,
    "error": None,
    "pid": None,
    "port": None,
    "modelReady": False,
    "runtimeReady": False,
}


def _arch():
    try:
        return os.uname().machine
    except Exception:  # noqa: BLE001
        return ""


def current_model_key():
    try:
        key = store.load_settings().get("builtinModel") or DEFAULT_MODEL_KEY
    except Exception:  # noqa: BLE001
        key = DEFAULT_MODEL_KEY
    return key if key in MODEL_SPECS else DEFAULT_MODEL_KEY


def current_spec():
    return MODEL_SPECS[current_model_key()]


def model_label():
    return current_spec()["label"]


def default_model_name():
    return current_spec()["alias"]


def _model_path(spec=None):
    spec = spec or current_spec()
    return os.path.join(MODELS_DIR, spec["filename"])


def _set_state(**kwargs):
    with _lock:
        _state.update(kwargs)


def _bundle_llama_candidates():
    parent = os.path.dirname(HERE)  # Contents/Resources（App）或项目根目录（源码）
    if _arch() in ("x86_64", "i386"):
        dirs = ["llama-x64", "vendor/llama-x64", "runtime/llama-x64"]
    else:
        dirs = ["llama", "vendor/llama", "runtime/llama"]
    out = [os.environ.get("DEEPCLEAN_LLAMA_SERVER", "")]
    for rel in dirs:
        if rel == "runtime/llama":
            out.append(os.path.join(RUNTIME_DIR, "llama", "llama-server"))
        elif rel == "runtime/llama-x64":
            out.append(os.path.join(RUNTIME_DIR, "llama-x64", "llama-server"))
        else:
            out.append(os.path.join(parent, rel, "llama-server"))
    return out


def find_llama_server():
    for path in _bundle_llama_candidates():
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return ""


def _model_looks_valid(path, spec=None):
    spec = spec or current_spec()
    try:
        if os.path.getsize(path) != spec["size"]:
            return False
        with open(path, "rb") as fh:
            return fh.read(4) == b"GGUF"
    except OSError:
        return False


def model_ready():
    return _model_looks_valid(_model_path())


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _pid_is_llama(pid):
    try:
        out = subprocess.check_output(
            ["/bin/ps", "-p", str(int(pid)), "-o", "command="],
            stderr=subprocess.DEVNULL,
        ).decode("utf-8", "replace")
        return "llama-server" in out
    except Exception:  # noqa: BLE001
        return False


def _read_pid_file():
    try:
        with open(PID_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return int(data.get("pid")), int(data.get("port") or 0)
    except Exception:  # noqa: BLE001
        return None, 0


def _write_pid_file(pid, port):
    try:
        os.makedirs(RUNTIME_DIR, exist_ok=True)
        with open(PID_PATH, "w", encoding="utf-8") as fh:
            json.dump({"pid": int(pid), "port": int(port)}, fh)
    except OSError:
        pass


def _remove_pid_file():
    try:
        os.remove(PID_PATH)
    except OSError:
        pass


def cleanup_stale():
    """App 上次异常退出后可能留下 llama-server，启动时清掉自己的旧进程。"""
    pid, _port = _read_pid_file()
    if pid and _pid_alive(pid) and _pid_is_llama(pid):
        try:
            os.kill(pid, signal.SIGTERM)
            for _ in range(20):
                if not _pid_alive(pid):
                    break
                time.sleep(0.1)
            if _pid_alive(pid):
                os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    _remove_pid_file()


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _health_ok(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/health" % int(port), timeout=1.5) as resp:
            return resp.status == 200
    except urllib.error.HTTPError as exc:
        return exc.code == 200
    except Exception:  # noqa: BLE001
        return False


def _part_size(spec):
    try:
        return os.path.getsize(_model_path(spec) + ".part")
    except OSError:
        return 0


def status():
    global _proc, _port
    spec = current_spec()
    with _lock:
        out = dict(_state)
    out["modelKey"] = spec["key"]
    out["modelLabel"] = spec["label"]
    out["total"] = spec["size"]
    with _lock:
        busy = _state.get("state") in (
            "downloading_runtime", "downloading_model", "starting", "cancelling")
    if busy:
        out["runtimeReady"] = bool(find_llama_server())
        out["modelReady"] = model_ready()
        if _state.get("state") == "cancelling":
            out["message"] = "正在取消下载…"
        return out
    alive = _proc is not None and _proc.poll() is None
    if not alive:
        pid, port = _read_pid_file()
        alive = bool(pid and _pid_alive(pid) and _pid_is_llama(pid))
        if alive:
            _port = port
            with _lock:
                _state.update(state="running", pid=pid, port=port, error=None,
                              message="内置模型运行中", progress=1.0)
            _proc = None
    runtime_ready = bool(find_llama_server())
    m_ready = model_ready()
    if out.get("state") == "error":
        out["runtimeReady"] = runtime_ready
        out["modelReady"] = m_ready
        return out
    if alive:
        out.update(state="running", runtimeReady=True, modelReady=True, error=None)
        out["port"] = _port
        out["pid"] = _state.get("pid")
        return out
    if not runtime_ready:
        out.update(state="runtime_missing", runtimeReady=False, modelReady=m_ready,
                   error=None, message=(
                       "缺少 llama.cpp x64 运行时，点击开始后会自动下载"
                       if _arch() in ("x86_64", "i386") else "缺少 llama.cpp 运行时，点击开始后会自动下载"))
        return out
    if not m_ready:
        got = _part_size(spec)
        out.update(state="model_missing", runtimeReady=True, modelReady=False,
                   progress=(got / float(spec["size"])) if got else 0.0,
                   bytes=got, total=spec["size"], error=None,
                   message=("模型已下载 %.0f%%，点击继续下载" % (got * 100.0 / spec["size"]))
                   if got > 0 else "模型尚未下载（约 %.1f GB）" % (spec["size"] / 1073741824.0))
        return out
    out.update(state="stopped", runtimeReady=True, modelReady=True, error=None,
               message="模型已下载，尚未启动", progress=0.0, port=None, pid=None,
               bytes=0)
    return out


def _download(url, dest, expected_size=0, progress_cb=None, timeout=60, cancel_event=None):
    """下载到 dest；存在 .part 时尝试 Range 续传。返回最终大小。"""
    part = dest + ".part"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    existing = 0
    try:
        existing = os.path.getsize(part)
    except OSError:
        existing = 0
    if expected_size and existing >= expected_size:
        os.replace(part, dest)
        return existing
    headers = {"User-Agent": "DeepCleanGent/0.3"}
    if existing > 0:
        headers["Range"] = "bytes=%d-" % existing
    req = urllib.request.Request(url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and existing > 0:
            os.replace(part, dest)
            return existing
        raise RuntimeError("下载失败 HTTP %s" % exc.code)
    except urllib.error.URLError as exc:
        raise RuntimeError("连接失败：%s" % getattr(exc, "reason", exc))
    mode = "ab" if existing > 0 and getattr(resp, "status", 200) == 206 else "wb"
    if mode == "wb":
        existing = 0
    total = expected_size
    try:
        total = int(resp.headers.get("Content-Length") or 0) + existing
    except ValueError:
        total = expected_size
    if not total:
        total = expected_size
    got = existing
    last = time.time()
    try:
        with resp, open(part, mode) as fh:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled()
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                got += len(chunk)
                now = time.time()
                if progress_cb and (now - last >= 0.3 or (total and got >= total)):
                    progress_cb(got, total or expected_size)
                    last = now
    except DownloadCancelled:
        raise
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("下载中断：%s（已下载 %.0f MB，可重试续传）"
                           % (exc, got / 1048576.0))
    if progress_cb:
        progress_cb(got, total or expected_size)
    if expected_size and got != expected_size:
        raise RuntimeError("下载文件大小不对：期望 %d 字节，实际 %d 字节" % (expected_size, got))
    os.replace(part, dest)
    return got


def _runtime_plan():
    """按当前 CPU 架构返回 (运行时目录, 下载地址列表, 架构标签, 官方 sha256)。"""
    if _arch() in ("x86_64", "i386"):
        return os.path.join(RUNTIME_DIR, "llama-x64"), list(LLAMA_URLS_X64), "x64", LLAMA_SHA256_X64
    return os.path.join(RUNTIME_DIR, "llama"), list(LLAMA_URLS_ARM64), "arm64", LLAMA_SHA256_ARM64


def _sha256_file(path):
    import hashlib
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _download_runtime():
    if find_llama_server():
        return find_llama_server()
    dest_dir, urls, arch_label, expected_sha = _runtime_plan()
    last_err = None
    for url in urls:
        tmp = None
        try:
            _set_state(state="downloading_runtime",
                       message="正在下载 llama.cpp %s 运行时…" % arch_label,
                       progress=0.02, error=None)
            os.makedirs(RUNTIME_DIR, exist_ok=True)
            fd, tmp = tempfile.mkstemp(suffix=".tar.gz", dir=RUNTIME_DIR)
            os.close(fd)
            _download(url, tmp, timeout=30, cancel_event=_cancel_event)
            if expected_sha and _sha256_file(tmp) != expected_sha:
                raise RuntimeError("运行时压缩包校验失败（sha256 不匹配）")
            tmpdir = tempfile.mkdtemp(prefix="llama-extract-", dir=RUNTIME_DIR)
            try:
                with tarfile.open(tmp, "r:gz") as tf:
                    for member in tf.getmembers():
                        base = os.path.basename(member.name.rstrip("/"))
                        if member.isdir():
                            continue
                        if base == "llama-server" or (base.startswith("lib") and ".dylib" in base):
                            target = os.path.join(tmpdir, base)
                            if member.issym():
                                os.symlink(member.linkname, target)
                            else:
                                src = tf.extractfile(member)
                                if src is None:
                                    continue
                                with open(target, "wb") as out:
                                    shutil.copyfileobj(src, out)
                                os.chmod(target, 0o755)
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            if os.path.isdir(dest_dir):
                shutil.rmtree(dest_dir, ignore_errors=True)
            os.replace(tmpdir, dest_dir)
            server = os.path.join(dest_dir, "llama-server")
            if os.path.isfile(server):
                os.chmod(server, 0o755)
                return server
            raise RuntimeError("运行时压缩包里没有 llama-server")
        except DownloadCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            continue
    raise RuntimeError("下载 llama.cpp 运行时失败：%s" % last_err)


def _start_server(server, spec):
    global _proc, _port
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    try:
        os.remove(LOG_PATH)
    except OSError:
        pass
    port = _free_port()
    threads = max(2, min(4, os.cpu_count() or 2))
    cmd = [
        server,
        "-m", _model_path(spec),
        "--host", "127.0.0.1",
        "--port", str(port),
        "-c", "4096",
        "-t", str(threads),
        "-np", "1",
        "--alias", spec["alias"],
        "--no-webui",
    ]
    log = open(LOG_PATH, "ab")
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            cwd=os.path.dirname(server),
            close_fds=True,
        )
    finally:
        log.close()
    with _lock:
        _proc = proc
        _port = port
    _write_pid_file(proc.pid, port)
    deadline = time.time() + 90
    while time.time() < deadline:
        if proc.poll() is not None:
            tail = ""
            try:
                with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as fh:
                    tail = "".join(fh.readlines()[-5:]).strip()
            except OSError:
                pass
            raise RuntimeError("本地模型启动失败（退出码 %s）%s"
                               % (proc.returncode, ("：" + tail) if tail else ""))
        if _health_ok(port):
            with _lock:
                _state.update(state="running", pid=proc.pid, port=port,
                              message="内置模型运行中", progress=1.0, error=None)
            return port
        time.sleep(0.5)
    stop()
    raise RuntimeError("本地模型启动超时（90 秒），请查看日志：" + LOG_PATH)


def _dispatch():
    global _worker
    _worker = threading.Thread(target=_prepare_and_start, daemon=True)
    _worker.start()


def _prepare_and_start():
    spec = current_spec()
    try:
        server = find_llama_server()
        if not server:
            server = _download_runtime()
        if not model_ready():
            path = _model_path(spec)
            part = path + ".part"
            existing = 0
            try:
                existing = os.path.getsize(part)
            except OSError:
                existing = 0
            free = shutil.disk_usage(SUPPORT).free
            need = max(0, spec["size"] - existing) + 200 * 1024 * 1024
            if free < need:
                raise RuntimeError(
                    "磁盘空间不足：下载%s还需要约 %.1f GB，当前磁盘可用 %.1f GB。请清理空间后重试。"
                    % (spec["short"], need / 1073741824.0, free / 1073741824.0))
            last_err = None
            for url in spec["urls"]:
                try:
                    _set_state(state="downloading_model", error=None,
                               message="正在下载模型…", progress=0.0, bytes=existing,
                               total=spec["size"], modelKey=spec["key"], modelLabel=spec["label"])
                    if _cancel_event.is_set():
                        raise DownloadCancelled()

                    def cb(got, total):
                        total = total or spec["size"]
                        pct = min(1.0, got / float(total)) if total else 0.0
                        _set_state(bytes=got, total=total, progress=pct,
                                   message="正在下载模型 %.0f MB / %.0f MB（%d%%）"
                                   % (got / 1048576.0, total / 1048576.0, int(pct * 100)))

                    _download(url, path, expected_size=spec["size"], progress_cb=cb,
                              cancel_event=_cancel_event)
                    if not _model_looks_valid(path, spec):
                        raise RuntimeError("模型文件校验失败（不是有效 GGUF）")
                    last_err = None
                    break
                except DownloadCancelled:
                    raise
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    try:
                        if os.path.exists(path) and not _model_looks_valid(path, spec):
                            os.remove(path)
                    except OSError:
                        pass
                    continue
            if last_err is not None:
                raise RuntimeError("下载本地模型失败：%s" % last_err)
        _set_state(state="starting", message="正在启动内置模型…", progress=0.95, error=None)
        _start_server(server, spec)
        _set_state(state="running", message="内置模型运行中", progress=1.0, error=None)
    except DownloadCancelled:
        got = _part_size(spec)
        with _lock:
            _state.update(state="model_missing", error=None, bytes=got, total=spec["size"],
                          progress=(got / float(spec["size"])) if got else 0.0,
                          message="已取消下载，已下载部分保留可续传")
    except Exception as exc:  # noqa: BLE001
        with _lock:
            _state.update(state="error", error=str(exc), message="内置模型启动失败")
    finally:
        with _lock:
            global _worker
            _worker = None


def start_async():
    global _worker
    st = status()
    if st.get("state") == "running":
        return st
    with _lock:
        if _worker is not None and _worker.is_alive():
            return dict(_state)
        _cancel_event.clear()
        _state.update(state="starting", error=None, message="准备内置模型…")
        _dispatch()
    return status()


def cancel_download():
    with _lock:
        if _worker is not None and _worker.is_alive() and _state.get("state") == "downloading_model":
            _cancel_event.set()
            _state.update(state="cancelling", message="正在取消下载…")
    return status()


def stop():
    global _proc, _port
    proc = _proc
    pid, _p = _read_pid_file()
    with _lock:
        _proc = None
        _port = None
    targets = []
    if proc is not None and proc.poll() is None:
        targets.append(proc)
    if pid and _pid_alive(pid) and _pid_is_llama(pid) and (proc is None or pid != proc.pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    for p in targets:
        try:
            p.terminate()
            p.wait(timeout=3)
        except Exception:  # noqa: BLE001
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass
    _remove_pid_file()
    with _lock:
        if _state.get("state") == "running":
            _state.update(state="stopped", message="内置模型已停止", port=None, pid=None)
    return status()


def endpoint():
    st = status()
    if st.get("state") != "running" or not st.get("port"):
        return ""
    return "http://127.0.0.1:%d/v1/chat/completions" % int(st["port"])


atexit.register(stop)