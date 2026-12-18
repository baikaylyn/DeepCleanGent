"""大文件扫描。

定位不是「帮你决定删什么」，而是「先把占地方的东西找出来」：
按体积从大到小列出 $HOME 里 ≥ 200MB 的文件与资源包，标明位置、类型、
最后修改时间，再由用户逐个确认。

安全边界：
- 只读扫描，不做任何删除；
- 不进入隐藏目录（.ssh、.gnupg、.git 这类一律跳过，既不列表也不统计）；
- 不进入 node_modules / 虚拟环境这类碎文件堆，避免扫描被拖住；
- 删除仍由原生外壳执行，进废纸篓，可撤销。
"""

from __future__ import annotations

import os
import time

import core

HOME = core.HOME

MIN_SIZE = 200 * 1024 * 1024        # 200MB 以下不进大文件列表
MAX_ITEMS = 200                      # 只留最大的 200 个，列表才有意义
MAX_SECONDS = 150                    # 到点就收工，宁可少列也不让界面一直转
RULES_VERSION = 3

# 碎文件堆：进了只会拖慢扫描，且它们该由「缓存」模式处理
PRUNE_NAMES = {
    "node_modules", "__pycache__", ".venv", "venv", "env",
    ".git", ".svn", ".hg", ".Trash", ".Trashes",
    ".Spotlight-V100", ".fseventsd", ".DocumentRevisions-V100",
    "Photos Library.photoslibrary/incomplete",
}

# 主目录顶层允许参与统计的隐藏目录里，这些一律跳过（系统/隐私/版本库）
HIDDEN_SKIP_TOP = {
    ".Trash", ".Trashes", ".Spotlight-V100", ".fseventsd",
    ".DocumentRevisions-V100", ".TemporaryItems", ".ssh", ".gnupg", ".git",
}

# 目录汇总门槛：没有 ≥200MB 的单文件、但整个目录 ≥400MB 时，按目录汇总列出
DIR_MIN_SIZE = 400 * 1024 * 1024
# 主目录顶层隐藏数据目录的归属与说明：名字 → (应用名, 这是什么, 清理建议)
HIDDEN_DIR_INFO = {
    ".workbuddy": (
        "WorkBuddy", "WorkBuddy",
        "WorkBuddy 的本机数据目录（应用本体在 /Applications/WorkBuddy.app），不是系统垃圾。"
        "workspace/sessions 是修改文件前留下的回退快照（modify_backup_v2/commits/*/snapshots），"
        "保存旧版本文件副本，包括 .dmg/.pkg/.apk 安装包、截图、视频和文档；"
        "projects 是项目数据，blobs 是附件与内容缓存，file-history 是文件修改历史，"
        "plugins 是已装插件与缓存，binaries / app / remote / remote-package 是运行所需的工具链与程序，"
        "logs / cache / clipboard-images / connectors-marketplace-sources 是可再生的日志与缓存。",
        "不要整目录删除：projects、file-history、plugins 里有项目数据、修改历史和已装插件，"
        "删掉会丢失或需要重装。workspace/sessions 是回退快照，不等于有备份："
        "只有文件名、大小和 SHA-256 与 GitHub Release 或外置卷副本完全一致的安装包快照，"
        "经 ClearGent 大文件模式核验后才会标为「已验证备份」并可单独清理；"
        "其余未确认备份的回退快照应保留。DeepCleanGent 只做只读解释，不执行删除。"),
    ".workbuddy-ai": (
        "WorkBuddy AI", "WorkBuddy AI",
        "WorkBuddy AI 的本机数据目录（应用本体在 /Applications/WorkBuddy AI.app），不是系统垃圾。"
        "workspace/sessions 是修改文件前留下的回退快照（modify_backup_v2/commits/*/snapshots），"
        "保存旧版本文件副本，可能包含旧安装包、截图、视频和文档；"
        "projects 是项目数据，blobs 是附件与内容缓存，file-history 是文件修改历史，"
        "plugins / connectors 是插件，binaries / app / remote / remote-package 是运行所需组件，"
        "logs / cache / clipboard-images / connectors-marketplace-sources 是可再生的日志与缓存。",
        "不要整目录删除：projects、file-history、plugins 里有项目数据、修改历史和已装插件。"
        "workspace/sessions 的回退快照只有经 ClearGent 大文件模式核验与 GitHub Release 或外置卷副本 "
        "SHA-256 一致后，才会标为「已验证备份」并允许单独清理；未确认备份的快照应保留。"
        "logs、cache、clipboard-images 等可再生缓存可按需清理。DeepCleanGent 只读，不执行删除。"),
}


def _human_short(n):
    return _human(n)


def _list_names(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def _hidden_dir_attribution(base, path, size):
    """对主目录顶层隐藏目录按内部结构做「深挖」归因。

    不只说「可能是开发工具」，而是看它里面有哪些子目录、分别是哪类工具生成的：
    `.local` 是 Linux 风格的用户级软件安装目录，macOS 上常被 pip --user、
    命令行工具、模拟器和构建工具链共用。其他隐藏目录若没有专门规则返回 None。
    """
    if base != ".local":
        return None
    share = os.path.join(path, "share")
    lib = os.path.join(path, "lib")
    bin_dir = os.path.join(path, "bin")
    state_dir = os.path.join(path, "state")
    tmp_dir = os.path.join(path, "tmp")
    parts = []
    sources = []
    advice = []

    # 1) Python 用户级库：~/.local/lib/pythonX.Y/site-packages
    for ver in _list_names(lib):
        site = os.path.join(lib, ver, "site-packages")
        if not (ver.startswith("python") and os.path.isdir(site)):
            continue
        dists = [x[:-len(".dist-info")] for x in _list_names(site)
                 if x.endswith(".dist-info")]
        pkgs = []
        for d in dists:
            name = d.rsplit("-", 1)[0] if "-" in d else d
            name = name.split("-")[0]
            if name and name not in pkgs:
                pkgs.append(name)
        psize = core.directory_size(os.path.join(lib, ver))
        top = "、".join(pkgs[:6])
        more = "等 %d 个库" % len(pkgs) if len(pkgs) > 6 else ""
        parts.append("lib/%s（约 %s）：通过 `pip install --user` 安装的 Python 用户级第三方库，"
                     "含 %s%s；由 pip 写入，供命令行脚本或 Python 脚本直接 import，不装在系统 Python 里"
                     % (ver, _human(psize), top or "若干包", (" " + more) if more else ""))
        sources.append("pip（Python 用户级安装）")

    # 2) share 下各工具自己的数据目录
    for name in _list_names(share):
        sp = os.path.join(share, name)
        if not os.path.isdir(sp) or os.path.islink(sp):
            continue
        low = name.lower()
        ssize = core.directory_size(sp)
        if "eden" in low and (os.path.isdir(os.path.join(sp, "nand"))
                              or os.path.isdir(os.path.join(sp, "keys"))):
            parts.append("share/%s（约 %s）：Eden（任天堂 Switch 模拟器）的模拟器数据，包含系统固件"
                         "（nand/system）、密钥（keys）、SD 卡目录与存档/着色器缓存；运行 Eden 时生成"
                         % (name, _human(ssize)))
            sources.append("Eden 模拟器")
            advice.append("还在用 Eden 就保留（里面有存档和密钥）；不用了可以整个删")
            continue
        if "toolchain" in low or any(os.path.isdir(os.path.join(sp, x))
                                      for x in ("jdk-17.0.21+9", "gradle-8.7", "sdk")):
            inner = _list_names(sp)
            has_android = os.path.isdir(os.path.join(sp, "sdk", "platforms")) or any(
                x.startswith("android-") for x in _list_names(os.path.join(sp, "sdk", "platforms")))
            what_kind = "Android 构建工具链" if has_android else "开发构建工具链"
            zips = [x for x in inner if x.lower().endswith((".zip", ".tar.gz", ".tgz"))]
            owner = name
            if name.lower().endswith("-toolchain") and len(name) > len("-toolchain"):
                owner = name[:-len("-toolchain")]
            parts.append("share/%s（约 %s）：%s（JDK + Gradle + Android SDK），目录名表明是给"
                         "「%s」项目的安卓构建准备的；里面还留着 %s 原始安装包（约 %s）没有清理"
                         % (name, _human(ssize), what_kind, owner,
                            "、".join(zips[:4]) if zips else "安装文件",
                            _human(sum(core._file_size(os.path.join(sp, z)) for z in zips)) if zips else "0"))
            sources.append("%s 项目的构建工具链" % owner)
            advice.append("如果「%s」已经不再构建安卓应用，可以删掉整份工具链和压缩包；以后构建会重新下载" % owner)
            continue
        if "goldberg" in low and "steam" in low:
            parts.append("share/%s（约 %s）：Goldberg Steam 模拟器的存档/设置目录，"
                         "给不在 Steam 上购买或已卸载 Steam 的 Windows 游戏模拟 Steam 存档用；玩游戏时自动生成"
                         % (name, _human(ssize)))
            sources.append("Goldberg Steam 模拟器（游戏运行时）")
            advice.append("如果还在玩相关游戏，里面可能有存档，先备份再删")
            continue
        if "cmaketools" in low:
            logp = os.path.join(sp, "log.txt")
            when = ""
            try:
                when = time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(logp)))
            except OSError:
                pass
            parts.append("share/%s（约 %s）：VS Code 的 CMake Tools 扩展留下的配置与日志"
                         "%s；用该扩展打开 CMake 项目时生成"
                         % (name, _human(ssize), ("（最近记录 %s）" % when) if when else ""))
            sources.append("VS Code / CMake Tools 扩展")
            advice.append("不占地方，可留；删了扩展下次会重建")
            continue
        parts.append("share/%s（约 %s）：某个命令行/桌面工具自己保存的数据目录" % (name, _human(ssize)))

    # 3) bin 下的可执行工具
    bins = []
    for name in _list_names(bin_dir):
        fp = os.path.join(bin_dir, name)
        if os.path.isfile(fp) and os.access(fp, os.X_OK) and not name.endswith((".py", ".pyc")):
            bins.append(name)
    if bins:
        bsize = core.directory_size(bin_dir)
        parts.append("bin（约 %s）：通过 pip --user 或手动下载放进去的命令行程序：%s；"
                     "安装这些工具时创建" % (_human(bsize), "、".join(bins[:8]) + ("等" if len(bins) > 8 else "")))
        sources.append("手动安装的命令行工具（如 gh、arduino-cli）")
        advice.append("你日常用这些命令（gh、arduino-cli 等）就保留；不用了可删对应文件")

    # 4) state / tmp
    if os.path.isdir(state_dir) and _list_names(state_dir):
        parts.append("state（%s）：命令行工具的本地状态/登录信息，例如 gh 的 GitHub CLI 状态"
                     % "、".join(_list_names(state_dir)[:4]))
        sources.append("gh（GitHub CLI）状态")
    if os.path.isdir(tmp_dir) and _list_names(tmp_dir):
        tsize = core.directory_size(tmp_dir)
        parts.append("tmp（约 %s）：安装 gh、arduino-cli 等工具时下载的压缩包和解压临时目录"
                     "（%s），装完没有清理" % (_human(tsize), "、".join(_list_names(tmp_dir)[:5])))
        sources.append("下载安装命令行工具留下的临时文件")
        advice.append("tmp 里的压缩包和解压残留可以放心删除；不影响已安装的工具")

    if not parts:
        return None
    owner = "多个开发/命令行工具共用"
    kind_name = "用户级工具安装目录"
    uniq_sources = list(dict.fromkeys(sources))
    what = ("这是 Linux 风格的用户级软件安装目录 ~/.local，不是 macOS 系统目录，也不是某一个应用创建的，"
            "而是多个开发工具共用；按内部结构拆开是：" + "；".join(parts) + "。"
            "整个目录目前占 %s，来源包括 %s。" % (_human(size), "、".join(uniq_sources[:6])))
    why = ("它不会在卸载某个应用时整体消失，因为每个子目录由不同工具写入。"
           + ("；".join(advice) + "。" if advice else "")
           + " 不建议直接删整个 ~/.local，否则依赖这些库和命令的脚本会失效；"
             "要省空间优先处理 tmp 里的安装包，以及已经不再使用的工具链/模拟器目录。")
    return owner, kind_name, what, why


# 资源包：当成一个整体算体积，不列里面的散文件# 资源包：当成一个整体算体积，不列里面的散文件
ATOMIC_SUFFIXES = (
    ".photoslibrary", ".musiclibrary", ".tvlibrary", ".imovielibrary",
    ".app", ".framework", ".bundle", ".vmwarevm", ".sparsebundle",
    ".logicx", ".band", ".fcpbundle",
)

KIND_BY_EXT = {
    "video": ("mp4 mov mkv avi m4v wmv flv webm ts m2ts", "视频"),
    "image": ("dmg iso img toast sparseimage", "磁盘映像 / 安装包"),
    "archive": ("zip rar 7z tar gz bz2 xz tgz", "压缩包"),
    "vm": ("qcow2 vmdk vdi raw ova", "虚拟机磁盘"),
    "db": ("sqlite sqlite3 db realm", "数据库"),
    "audio": ("wav aiff flac mp3 m4a", "音频"),
    "doc": ("pdf pptx key pages", "文档"),
}

# 常用目录：只扫用户真正会放东西的几处，速度大约是全盘的 1/6
QUICK_ROOTS = ("Downloads", "Movies", "Documents", "Desktop", "Pictures")

TOP_LABELS = {
    "Desktop": "桌面", "Documents": "文稿", "Downloads": "下载",
    "Movies": "影片", "Music": "音乐", "Pictures": "图片",
    "Public": "公共", "Library": "资源库", "Applications": "应用程序",
}


def _human(n: int) -> str:
    v = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or unit == "TB":
            return ("%d %s" % (v, unit)) if unit == "B" else ("%.1f %s" % (v, unit))
        v /= 1024.0
    return "%.1f TB" % v


def _kind_of(path: str) -> str:
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    for _key, (exts, label) in KIND_BY_EXT.items():
        if ext in exts.split():
            return label
    if os.path.isdir(path):
        return "应用 / 资源包"
    if ext in ("", "bin", "dat", "pak", "cache"):
        return "数据文件"
    return "其他文件"


def _dir_size(path: str, cap: int = 200000):
    """目录体积；超过 cap 个文件就截断，返回 (体积, 是否截断)。"""
    total = 0
    count = 0
    for root, dirs, files in os.walk(path, onerror=lambda e: None):
        if count > cap:
            return total, True
        for name in files:
            count += 1
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total, False


class LargeState:
    def __init__(self):
        self.items = []
        self.running = False
        self.status = "准备就绪"
        self.progress = 0.0
        self.installed_count = 0
        self.finished_at = None
        self.error = None
        self.scanned_dirs = 0

    def snapshot(self):
        return {
            "mode": "large",
            "rulesVersion": RULES_VERSION,
            "running": self.running,
            "status": self.status,
            "progress": self.progress,
            "installedCount": self.installed_count,
            "finishedAt": self.finished_at,
            "error": self.error,
            "count": len(self.items),
            "items": self.items,
        }


def _make_item(path: str, size: int, approx: bool, scanned_dirs: int):
    rel = os.path.relpath(path, HOME)
    top = rel.split(os.sep)[0]
    loc_short = TOP_LABELS.get(top, top)
    try:
        st = os.lstat(path)
        mtime = st.st_mtime
    except OSError:
        mtime = time.time()
    age_days = int(max(0, (time.time() - mtime) // 86400))
    kind = _kind_of(path)
    when = time.strftime("%Y-%m-%d", time.localtime(mtime))
    what = ("这是 %s 的%s，位于「%s」，最后修改于 %s。"
            % (_human(size), kind, loc_short, when))
    why = ("大文件不会自动判断用途：可能是要留着的素材，也可能是忘了删的安装包或录像。"
           "勾选后删除会进废纸篓，随时可以恢复；确认不再需要再动手。")
    return {
        "name": rel,
        "path": path,
        "sizeBytes": size,
        "sizeApprox": approx,
        "category": "large",
        "mode": "large",
        "kind": kind,
        "risk": "caution",
        "defaultSelect": False,
        "mtime": mtime,
        "ageDays": age_days,
        "location": top,
        "locationShort": loc_short,
        "appName": "",
        "running": False,
        "confidence": "high",
        "evidence": ["%s · %s" % (_human(size), kind), rel],
        "whatItIs": what,
        "whyLeft": why,
    }


def _add(state, found, path, size, approx):
    if size < MIN_SIZE:
        return
    found.append(_make_item(path, size, approx, state.scanned_dirs))
    if len(found) > MAX_ITEMS * 2:
        found.sort(key=lambda x: -x["sizeBytes"])
        del found[MAX_ITEMS:]
    state.items = sorted(found, key=lambda x: -x["sizeBytes"])[:MAX_ITEMS]


def _add_dir(state, found, path, size, approx, kind="目录（多小文件）"):
    """把一整个目录当一条列出（里面没有 ≥200MB 的单文件，但小文件加起来很大）。"""
    if size < DIR_MIN_SIZE:
        return
    item = _make_item(path, size, approx, state.scanned_dirs)
    item["kind"] = kind
    if kind == "隐藏目录（占用）":
        base = os.path.basename(path)
        known = HIDDEN_DIR_INFO.get(base)
        if not known:
            known = _hidden_dir_attribution(base, path, size)
        if known:
            owner, kind_name, what_detail, why_detail = known
            item["kind"] = kind_name + " · 应用数据"
            item["name"] = "%s 数据目录（%s）" % (owner, base)
            item["whatItIs"] = what_detail + " 整个目录目前占 %s。" % _human(size)
            item["whyLeft"] = why_detail
            item["relatedApp"] = owner
        else:
            item["whatItIs"] = ("这是主目录下的隐藏目录，整体占用 %s，位于「%s」。"
                                "隐藏目录不在常规清理范围里，这里只把它的大小摆出来。"
                                % (_human(size), item["locationShort"]))
            item["whyLeft"] = ("可能是开发工具、运行时或应用的数据目录。删除会整个目录进废纸篓、"
                               "可恢复，但可能影响依赖它的工具或丢失数据；确认不是自己在用的目录再动手。")
    else:
        item["whatItIs"] = ("这是一个目录的汇总体积：里面没有 ≥%s 的单个文件，但小文件加起来 %s，"
                            "位于「%s」。" % (_human(MIN_SIZE), _human(size), item["locationShort"]))
        item["whyLeft"] = ("大文件模式按体积找占地方的东西：这种目录通常是一堆小文件堆出来的。"
                           "删除会整个目录进废纸篓、可恢复；确认不是应用数据或项目源码再动手。")
    item["evidence"] = ["%s · 目录汇总" % _human(size), item["name"]]
    found.append(item)
    if len(found) > MAX_ITEMS * 2:
        found.sort(key=lambda x: -x["sizeBytes"])
        del found[MAX_ITEMS:]
    state.items = sorted(found, key=lambda x: -x["sizeBytes"])[:MAX_ITEMS]


def _walk(state, path: str, found, started: float, top: str,
          depth: int = 0, allow_aggregate: bool = True):
    """统计目录体积。返回 (目录总体积, 是否已产出 ≥200MB 的条目)。"""
    if time.time() - started > MAX_SECONDS:
        return 0, False
    try:
        entries = list(os.scandir(path))
    except OSError:
        return 0, False
    state.scanned_dirs += 1
    if state.scanned_dirs % 240 == 0:
        state.status = "正在统计：%s…" % (top or path)
        # 目录数没有可靠总量，用收敛曲线给一个「有在动」的进度
        state.progress = min(0.95, 1 - 1.0 / (1.0 + state.scanned_dirs / 1500.0))
    total = 0
    has_big = False
    for entry in entries:
        name = entry.name
        if name in PRUNE_NAMES:
            continue
        hidden = name.startswith(".")
        if hidden:
            # 只允许主目录顶层的隐藏目录（如 ~/.workbuddy / ~/.gradle）整体参与统计
            if depth != 0 or top or name in HIDDEN_SKIP_TOP:
                continue
        try:
            if entry.is_symlink():
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            continue
        if is_dir:
            if hidden:
                size, approx = _dir_size(entry.path)
                total += size
                if size >= MIN_SIZE:
                    _add_dir(state, found, entry.path, size, approx, "隐藏目录（占用）")
                    has_big = True
                continue
            if name.endswith(ATOMIC_SUFFIXES):
                size, approx = _dir_size(entry.path)
                total += size
                if size >= MIN_SIZE:
                    _add(state, found, entry.path, size, approx)
                    has_big = True
                continue
            sub_total, sub_big = _walk(state, entry.path, found, started, top,
                                       depth + 1)
            total += sub_total
            has_big = has_big or sub_big
        else:
            try:
                size = entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
            total += size
            if size >= MIN_SIZE:
                _add(state, found, entry.path, size, False)
                has_big = True
    if (not has_big and allow_aggregate and depth >= 2 and total >= DIR_MIN_SIZE):
        _add_dir(state, found, path, total, False)
        has_big = True
    return total, has_big


def run_large_scan(state: LargeState, quick: bool = False):
    state.running = True
    state.items = []
    state.progress = 0.0
    state.error = None
    state.status = ("正在统计常用目录体积…" if quick else "正在统计主目录体积…")
    started = time.time()

    try:
        found = []
        if quick:
            for name in QUICK_ROOTS:
                root = os.path.join(HOME, name)
                if os.path.isdir(root):
                    _walk(state, root, found, started, name)
        else:
            _walk(state, HOME, found, started, "")
        found.sort(key=lambda x: -x["sizeBytes"])
        state.items = found[:MAX_ITEMS]
        state.progress = 1.0
        total = sum(i["sizeBytes"] for i in state.items)
        state.status = "%s：%d 个 ≥ %s 的文件，合计 %s" % (
            "常用目录扫描完成" if quick else "扫描完成",
            len(state.items), _human(MIN_SIZE), _human(total))
        if time.time() - started > MAX_SECONDS:
            state.status += "（到 %d 秒就先收了，可能没列全）" % MAX_SECONDS
        state.finished_at = time.time()
    except Exception as exc:  # noqa: BLE001
        state.error = str(exc)
        state.status = "扫描出错：%s" % exc
    finally:
        state.running = False


if __name__ == "__main__":
    st = LargeState()
    run_large_scan(st)
    for it in st.items:
        print("%8.1fMB  %-58s %s" % (
            it["sizeBytes"] / 1048576, it["name"], it["kind"]))
    print("\n共 %d 个" % len(st.items))
