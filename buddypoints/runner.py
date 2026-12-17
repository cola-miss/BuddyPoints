"""执行领取。

默认直接在当前进程调用 buddy.claim()——OCR 在调用方已经开好的线程里跑，
onnxruntime 计算时会释放 GIL，界面仍能响应。这样彻底绕开了「打包后的
windowed 程序启动自身 exe 当子进程」时 bootloader 随机返回退出码 5 的死结。

只有直接执行抛异常时，才退回到旧的「启动自身 exe --worker」方式再试一次。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from . import APP_ID, clock
from .store import Store

DEBUG_LOG = "worker-debug.log"


def _debug(message: str, directory: Path | None = None) -> None:
    """把关键信息写到 %APPDATA%\\BuddyPoints，出问题时能直接看到原因。"""
    try:
        base = directory or (Path(os.environ.get("APPDATA", Path.home())) / APP_ID)
        base.mkdir(parents=True, exist_ok=True)
        target = base / DEBUG_LOG
        if target.exists() and target.stat().st_size > 200_000:
            target.unlink()
        with target.open("a", encoding="utf-8") as fh:
            fh.write(f"[{clock.describe()}] {message}\n")
    except Exception:
        pass


def _direct(store: Store, dry_run: bool) -> dict:
    """在主进程内直接执行一次领取，返回统一格式的结果。"""
    from . import buddy

    result = buddy.claim(dry_run=dry_run, settings=store.all())
    return {
        "ok": True,
        "status": result.get("status", "done"),
        "detail": result.get("detail", ""),
        "at": clock.describe(),
        "result": result,
    }


def _workdir() -> str:
    return str(Path(__file__).resolve().parent.parent)


def _clean_env() -> dict:
    env = dict(os.environ)
    for key in [k for k in env if k.startswith("_PYI_")]:
        env.pop(key, None)
    return env


def _parse_result(stdout: str) -> dict | None:
    for line in reversed((stdout or "").splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            candidate = json.loads(line)
        except ValueError:
            continue
        if isinstance(candidate, dict) and "ok" in candidate:
            return candidate
    return None


def _subprocess_fallback(store: Store, dry_run: bool, timeout: float, directory: Path) -> dict | None:
    """备用：启动自身 exe --worker（仅当直接执行失败时用）。"""
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--worker"]
    else:
        cmd = [sys.executable, "-m", "buddypoints.buddy", "--worker"]
    payload = json.dumps({"dry_run": dry_run, "settings": store.all()}, ensure_ascii=False)
    for label, env in [("clean-env", _clean_env())] + (
        [("inherit-env", None)] if getattr(sys, "frozen", False) else []
    ):
        try:
            proc = subprocess.run(
                cmd,
                input=payload + "\n",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                cwd=_workdir(),
                env=env,
            )
        except (subprocess.TimeoutExpired, OSError):
            continue
        data = _parse_result(proc.stdout or "")
        _debug(
            f"{label} rc={proc.returncode} got_json={data is not None} "
            f"stdout={len(proc.stdout or '')}B",
            directory,
        )
        if data is None:
            continue
        if not data.get("ok"):
            return {"ok": False, "status": "failed", "detail": data.get("error", "未知错误"), "at": clock.describe()}
        result = data.get("result") or {}
        return {
            "ok": True,
            "status": result.get("status", "done"),
            "detail": result.get("detail", ""),
            "at": clock.describe(),
            "result": result,
        }
    return None


def run_claim(store: Store, dry_run: bool = False, timeout: float = 180.0) -> dict:
    """返回 {ok, status, detail, at, result?}。

    先直接执行；仅在抛出异常时才退回子进程方式。
    """
    try:
        return _direct(store, dry_run)
    except Exception as exc:  # noqa: BLE001
        reason = f"{type(exc).__name__}: {exc}"
        _debug(f"direct 失败：{reason}", store.dir)
        fallback = _subprocess_fallback(store, dry_run, timeout, store.dir)
        if fallback is not None:
            return fallback
        return {"ok": False, "status": "failed", "detail": reason, "at": clock.describe()}
