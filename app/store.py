"""DeepCleanGent 本地配置与数据目录。"""

from __future__ import annotations

import json
import os

HOME = os.path.expanduser("~")
APP_NAME = "DeepCleanGent"
SUPPORT = os.path.join(HOME, "Library", "Application Support", APP_NAME)
SETTINGS_PATH = os.path.join(SUPPORT, "settings.json")

DEFAULT_MANIFEST_URL = (
    "https://github.com/baikaylyn/DeepCleanGent-Knowledge/"
    "releases/latest/download/manifest.json"
)

DEFAULT_SETTINGS = {
    "manifestUrl": DEFAULT_MANIFEST_URL,
    "modelMode": "builtin",
    "builtinModel": "1.5b",
    "modelEndpoint": "http://127.0.0.1:11434/v1/chat/completions",
    "modelName": "qwen2.5:1.5b",
    "modelApiKey": "",
    "modelEnabled": True,
    "modelTimeout": 90,
    "autoSyncKnowledge": True,
    "includeLibraryCaches": True,
    "includeAppSupport": True,
    "includeContainers": True,
    "includeLibraryExtras": True,
    "includePreferences": True,
    "extraScanDirs": [],
}


def ensure_support():
    os.makedirs(SUPPORT, exist_ok=True)
    return SUPPORT


def load_settings():
    ensure_support()
    data = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if isinstance(raw, dict):
            for k in DEFAULT_SETTINGS:
                if k in raw:
                    data[k] = raw[k]
    except (OSError, ValueError):
        pass
    if not isinstance(data.get("extraScanDirs"), list):
        data["extraScanDirs"] = []
    data["extraScanDirs"] = [str(x).strip() for x in data["extraScanDirs"] if str(x).strip()]
    return data


def save_settings(settings):
    ensure_support()
    data = dict(DEFAULT_SETTINGS)
    for k in DEFAULT_SETTINGS:
        if k in (settings or {}):
            data[k] = settings[k]
    extra = data.get("extraScanDirs")
    if isinstance(extra, str):
        extra = extra.splitlines()
    if not isinstance(extra, list):
        extra = []
    data["extraScanDirs"] = [str(x).strip() for x in extra if str(x).strip()]
    tmp = SETTINGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, SETTINGS_PATH)
    return data