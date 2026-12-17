"""每日定时调度：到点且今天还没领过，就跑一次领取。"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta

from . import clock
from .runner import run_claim
from .store import Store

CLOCK_SYNC_SECONDS = 1800  # 每半小时重新对表


def parse_hhmm(text: str) -> tuple[int, int] | None:
    parts = str(text).strip().replace("：", ":").split(":")
    if len(parts) != 2:
        return None
    try:
        h, m = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    return (h, m) if 0 <= h <= 23 and 0 <= m <= 59 else None


class Engine:
    def __init__(self, store: Store, log=None):
        self.store = store
        self.log = log or (lambda msg: store.log(msg))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_sync = 0.0
        self.busy = False
        self.on_result = None  # 回调：把领取结果推给界面

    # ------------------------------------------------------------ 生命周期
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.log("调度器已启动")
        self._sync_clock()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        import time

        while not self._stop.is_set():
            if time.monotonic() - self._last_sync > CLOCK_SYNC_SECONDS:
                self._sync_clock()
            try:
                self.tick(clock.real_now())
            except Exception as exc:  # noqa: BLE001 - 调度线程不能死
                self.log(f"调度器内部错误：{type(exc).__name__}: {exc}")
            self._stop.wait(2.0)

    def _sync_clock(self) -> None:
        import time

        self._last_sync = time.monotonic()
        if not self.store.get("clock_sync", True):
            return
        try:
            clock.sync()
        except Exception as exc:  # noqa: BLE001
            self.log(f"时钟校正失败：{type(exc).__name__}: {exc}")
            return
        self.log(clock.describe())

    # ------------------------------------------------------------ 每日检查
    def tick(self, now: datetime) -> None:
        if self.busy:
            return
        if not self.store.get("enabled", True):
            return

        hhmm = parse_hhmm(self.store.get("claim_time", "09:00"))
        if hhmm is None:
            return
        hour, minute = hhmm

        # 今天的预定时刻（标准时间口径）
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if now < due:
            return  # 还没到点

        today = now.date().isoformat()
        last_date = self.store.get("last_claim_date", "")
        if last_date == today:
            return  # 今天已经处理过（领过或确认已领）

        # 到点了且今天没处理过 -> 领取
        self.busy = True
        try:
            self.log(f"到点，开始每日领取（预定 {hour:02d}:{minute:02d}）")
            result = run_claim(self.store)
            self._record(result, now)
        finally:
            self.busy = False

    def _record(self, result: dict, now: datetime) -> None:
        status = result.get("status")
        detail = result.get("detail", "")
        at = result.get("at", "")

        if result.get("ok"):
            today = now.date().isoformat()
            claimed_at = clock.real_now().strftime("%Y-%m-%d %H:%M:%S")
            # claimed / already / uncertain 都算今天处理过，避免反复尝试
            self.store.set(
                last_claim_date=today,
                last_status=detail,
                last_claim_at=claimed_at,
            )
            self.log(f"每日领取：{detail}")
        else:
            # 失败不写 last_claim_date，下一分钟会再试；但记录原因
            self.store.set(last_status=f"失败：{detail}")
            self.log(f"每日领取失败：{detail}")

        if self.on_result:
            try:
                self.on_result(result)
            except Exception:
                pass

    # ------------------------------------------------------------ 手动领取
    def claim_now(self) -> dict:
        if self.busy:
            return {"ok": False, "status": "busy", "detail": "正在领取中，请稍候", "at": ""}
        self.busy = True
        try:
            self.log("手动触发领取")
            result = run_claim(self.store)
            if result.get("ok"):
                today = clock.real_now().date().isoformat()
                self.store.set(
                    last_claim_date=today,
                    last_status=result.get("detail", ""),
                    last_claim_at=clock.real_now().strftime("%Y-%m-%d %H:%M:%S"),
                )
                self.log(f"手动领取：{result.get('detail', '')}")
            else:
                self.log(f"手动领取失败：{result.get('detail', '')}")
            if self.on_result:
                try:
                    self.on_result(result)
                except Exception:
                    pass
            return result
        finally:
            self.busy = False
