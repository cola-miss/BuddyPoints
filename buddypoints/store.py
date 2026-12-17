"""本地设置存储（%APPDATA%\\BuddyPoints\\settings.json）。

设置项很少：领取时间、开关、上次领取日期、以及定位校准参数。
每次修改立即落盘，线程安全。
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path

from . import APP_ID

LEGACY_APP_ID = "WxPoints"


def data_dir() -> Path:
    override = os.environ.get("BUDDYPOINTS_DATA_DIR") or os.environ.get("WXPOINTS_DATA_DIR")
    appdata = Path(os.environ.get("APPDATA", Path.home()))
    base = Path(override) if override else appdata / APP_ID
    base.mkdir(parents=True, exist_ok=True)
    if not override:
        _migrate_legacy(appdata / LEGACY_APP_ID, base)
    return base


def _migrate_legacy(old: Path, new: Path) -> None:
    """旧版本（WxPoints）的设置目录搬到新名字后，首次启动时把 settings.json 复制过来。"""
    if not old.is_dir() or (new / "settings.json").exists():
        return
    legacy = old / "settings.json"
    if legacy.exists():
        try:
            shutil.copy2(legacy, new / "settings.json")
        except OSError:
            pass


# 头像与卡片的定位参数说明见 buddy.py。默认值来自 2560×1600 / 200% 缩放的实测截图，
# 程序里会按窗口实际尺寸和 DPI 自动换算，一般无需手动改。
DEFAULT_SETTINGS = {
    "claim_time": "09:00",      # 每天自动领取时间，24 小时制 HH:MM
    "enabled": True,            # 定时领取总开关
    "clock_sync": True,         # 开机向时间服务器对表
    "last_claim_date": "",      # 上次成功领取的日期 YYYY-MM-DD，避免同一天重复领
    "last_status": "",          # 上次领取结果描述
    "last_claim_at": "",        # 上次领取时刻（标准时间）
    "avatar_dx": 60,            # 头像中心相对窗口左边缘的物理像素偏移（基准 2560 宽）
    "avatar_dy_from_bottom": 78,  # 头像中心相对窗口底边缘的物理像素偏移
}


def _write_json(path: Path, payload) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class Store:
    def __init__(self, directory: Path | None = None):
        self.dir = directory or data_dir()
        self.settings_path = self.dir / "settings.json"
        self.log_path = self.dir / "app.log"
        self._lock = threading.RLock()
        self.settings = dict(DEFAULT_SETTINGS)
        self.version = 0
        self._load()

    def _load(self) -> None:
        if self.settings_path.exists():
            try:
                self.settings.update(json.loads(self.settings_path.read_text(encoding="utf-8")))
            except (ValueError, TypeError):
                backup = self.settings_path.with_suffix(".json.broken")
                os.replace(self.settings_path, backup)

    def get(self, key: str, default=None):
        with self._lock:
            return self.settings.get(key, default)

    def all(self) -> dict:
        with self._lock:
            return dict(self.settings)

    def set(self, **changes) -> None:
        with self._lock:
            self.settings.update(changes)
            self._save()

    def _save(self) -> None:
        _write_json(self.settings_path, self.settings)
        self.version += 1

    def log(self, message: str) -> None:
        from datetime import datetime
        stamp = datetime.now().strftime("%m-%d %H:%M:%S")
        with self._lock:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"[{stamp}] {message}\n")
