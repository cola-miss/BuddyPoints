"""主界面（tkinter）+ 系统托盘。

界面布局与 WxTimer 保持一致：顶部工具栏 + 选项行 + 状态条 + 可伸缩的日志区，
窗口可自由缩放和最大化。
"""

from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import APP_ID, APP_NAME, __version__
from .engine import Engine
from .store import Store

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
MINIMIZED_FLAG = "--minimized"

HINT = (
    "使用须知：到点后程序会接管鼠标键盘几秒去点「Buddy加油站 → 领取」，期间请不要操作电脑，"
    "并保持 WorkBuddy 窗口打开、不要锁屏。已领取时会自动跳过，不会重复领。"
)


# -------------------------------------------------------------------- 开机自启


def autostart_enabled() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, APP_ID)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, APP_ID, 0, winreg.REG_SZ, f'"{sys.executable}" {MINIMIZED_FLAG}')
        else:
            try:
                winreg.DeleteValue(key, APP_ID)
            except OSError:
                pass


# -------------------------------------------------------------------- 快速检测


def detect_window() -> dict:
    """只找窗口、不截图不点击，用来秒级确认程序认得 WorkBuddy。"""
    try:
        import win32gui

        from .buddy import find_window
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"无法加载识别模块：{type(exc).__name__}: {exc}"}

    hwnd = find_window()
    if not hwnd:
        return {"ok": False, "detail": "没有找到 WorkBuddy 主窗口，请先打开并登录 WorkBuddy。"}
    try:
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"读取窗口位置失败：{exc}"}
    return {
        "ok": True,
        "detail": f"已找到 WorkBuddy 窗口 ({left},{top})-({right},{bottom})，尺寸 {right - left}×{bottom - top}",
        "rect": (left, top, right, bottom),
    }


# -------------------------------------------------------------------- 主窗口


class App:
    def __init__(self, root: tk.Tk, start_minimized: bool = False):
        self.root = root
        self.store = Store()
        self.q: queue.Queue = queue.Queue()
        self.engine = Engine(self.store, log=self._log)
        self.engine.on_result = self._push_result
        self._quitting = False
        self.tray = None

        root.title(f"{APP_NAME} v{__version__}")
        self._set_geometry()
        self._set_window_icon()

        self._build_ui()
        self._refresh_status()

        self.engine.start()
        self._poll_queue()

        self._build_tray()

        if start_minimized:
            root.withdraw()
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------ 界面
    def _set_geometry(self) -> None:
        """按屏幕物理像素定窗口大小，观感接近微信窗口，并允许拉大/最大化。

        进程是 DPI 感知的，geometry 的单位就是物理像素；高分屏（本机 2560×1600、
        266% 缩放）上字体也会同比放大，所以窗口必须给足尺寸，否则内容会被截断。
        """
        screen_w = self.root.winfo_screenwidth() or 1920
        screen_h = self.root.winfo_screenheight() or 1080
        width = max(980, min(int(screen_w * 0.70), 1800))
        height = max(680, min(int(screen_h * 0.76), 1250))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 4)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(min(980, width), min(680, height))

    def _set_window_icon(self) -> None:
        try:
            from PIL import ImageTk

            from .icon import make_icon

            self._icon_image = ImageTk.PhotoImage(make_icon(64))
            self.root.iconphoto(True, self._icon_image)
        except Exception:  # noqa: BLE001 - 图标不是关键功能
            pass

    def _build_ui(self) -> None:
        # 顶部工具栏
        bar = ttk.Frame(self.root, padding=(10, 10, 10, 4))
        bar.pack(fill="x")
        self.save_btn = ttk.Button(bar, text="保存设置", command=self._save_settings)
        self.save_btn.pack(side="left", padx=(0, 6))
        self.now_btn = ttk.Button(bar, text="立即领取一次", command=self._claim_now)
        self.now_btn.pack(side="left", padx=(0, 6))
        self.dry_btn = ttk.Button(bar, text="干跑测试（不点击）", command=self._dry_run)
        self.dry_btn.pack(side="left", padx=(0, 6))
        self.detect_btn = ttk.Button(bar, text="检测窗口", command=self._detect)
        self.detect_btn.pack(side="right", padx=(6, 0))
        self.clear_btn = ttk.Button(bar, text="清空记录", command=self._clear_log)
        self.clear_btn.pack(side="right")

        # 选项行
        options = ttk.Frame(self.root, padding=(10, 0, 10, 4))
        options.pack(fill="x")
        self.enabled_var = tk.BooleanVar(value=bool(self.store.get("enabled", True)))
        ttk.Checkbutton(
            options, text="启用每天定时领取", variable=self.enabled_var, command=self._save_settings
        ).pack(side="left")
        self.auto_var = tk.BooleanVar(value=autostart_enabled())
        ttk.Checkbutton(
            options, text="开机自动启动（托盘运行）", variable=self.auto_var, command=self._toggle_autostart
        ).pack(side="left", padx=(18, 0))

        # 领取时间
        time_row = ttk.Frame(self.root, padding=(10, 0, 10, 6))
        time_row.pack(fill="x")
        ttk.Label(time_row, text="每天领取时间").pack(side="left")
        self.time_var = tk.StringVar(value=self.store.get("claim_time", "09:00"))
        self.time_entry = ttk.Entry(time_row, textvariable=self.time_var, width=10)
        self.time_entry.pack(side="left", padx=(8, 10))
        ttk.Label(time_row, text="24 小时制，例如 09:00", foreground="#666").pack(side="left")

        # 状态
        status_row = ttk.Frame(self.root, padding=(10, 0, 10, 6))
        status_row.pack(fill="x")
        self.status_var = tk.StringVar(value="—")
        self.status_label = ttk.Label(
            status_row, textvariable=self.status_var, foreground="#0a7", justify="left", anchor="w"
        )
        self.status_label.pack(side="left", fill="x", expand=True)

        # 日志区：跟随窗口伸缩
        log_frame = ttk.Labelframe(self.root, text="运行记录", padding=(6, 4))
        log_frame.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        self.log_text = tk.Text(
            log_frame,
            height=10,
            wrap="char",  # 中文没有空格，用字符换行才不会顶到边框被截断
            state="disabled",
            font=("Microsoft YaHei UI", 9),
        )
        scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)

        self.hint_label = ttk.Label(
            self.root, padding=(10, 4), foreground="#555", justify="left", text=HINT
        )
        self.hint_label.pack(side="bottom", fill="x")  # 贴底，不被日志区挤掉
        self.root.bind("<Configure>", self._on_root_configure)

        # 载入已有日志（只带最近 60 行，避免每次启动刷出一大堆重复记录）
        try:
            content = self.store.log_path.read_text(encoding="utf-8")
        except (FileNotFoundError, OSError):
            content = ""
        if content.strip():
            self._append_log("\n".join(content.splitlines()[-60:]))
            self._append_log("—— 以上为历史记录，以下是本次运行 ——")

    def _append_log(self, text: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self) -> None:
        """一键清屏：清空界面记录，并同步清空磁盘上的 app.log。"""
        # 界面：整段删除
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        # 磁盘：清空日志文件（不删文件，避免影响正在写入的句柄）
        try:
            with self.store.log_path.open("w", encoding="utf-8"):
                pass
        except OSError:
            pass
        # 留一条明确的系统提示，让用户知道清屏动作已生效
        self._log("运行记录已清空")

    def _on_root_configure(self, event) -> None:
        """窗口尺寸变化时重算换行宽度，避免文字被截断。"""
        if event.widget is not self.root:
            return
        width = max(320, event.width - 40)
        self.status_label.configure(wraplength=width)
        self.hint_label.configure(wraplength=width)

    # ------------------------------------------------------------ 托盘
    def _build_tray(self) -> None:
        try:
            import pystray

            from .icon import make_icon

            menu = pystray.Menu(
                pystray.MenuItem("显示/隐藏", self._toggle_window, default=True),
                pystray.MenuItem("立即领取", self._claim_now_thread),
                pystray.MenuItem("退出", self._quit),
            )
            self.tray = pystray.Icon(APP_ID, make_icon(64), f"{APP_NAME} v{__version__}", menu)
            threading.Thread(target=self.tray.run, daemon=True).start()
        except Exception:  # noqa: BLE001 - 托盘不可用时不影响主界面
            self.tray = None

    def _toggle_window(self, *_args) -> None:
        self.root.after(0, self._do_toggle)

    def _do_toggle(self) -> None:
        if self.root.state() == "withdrawn":
            self.root.deiconify()
            self.root.lift()
        else:
            self.root.withdraw()

    # ------------------------------------------------------------ 线程通信
    def _log(self, msg: str) -> None:
        """可在任意线程调用。"""
        self.store.log(msg)
        self.q.put(("log", msg))

    def _push_result(self, result: dict) -> None:
        self.q.put(("result", result))

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "result":
                    self._on_claim_result(payload)
                elif kind == "dryrun":
                    self._on_dry_run(*payload)
                elif kind == "detect":
                    self._on_detect(payload)
                elif kind == "call":
                    payload()
        except queue.Empty:
            pass
        if not self._quitting:
            self.root.after(300, self._poll_queue)

    # ------------------------------------------------------------ 结果处理
    def _on_claim_result(self, result: dict) -> None:
        self._reset_buttons()
        detail = result.get("detail", "未知结果")
        if result.get("ok"):
            self._log(f"领取完成：{detail}")
            self._refresh_status()
        else:
            self._log(f"领取失败：{detail}")
            self.status_label.configure(foreground="#c0392b")
            self.status_var.set(f"领取失败：{detail}")

    def _on_dry_run(self, res: dict, cost: float) -> None:
        self._reset_buttons()
        self._restore_window()
        ok = bool(res.get("ok"))
        detail = res.get("detail", "")
        if not ok:
            self._log(f"干跑失败（{cost:.1f} 秒）：{detail}")
            self.status_label.configure(foreground="#c0392b")
            self.status_var.set(f"干跑失败：{detail}")
            return

        info = res.get("result") or {}
        lines = info.get("lines") or []
        self._log(f"干跑完成（{cost:.1f} 秒）：{detail}")
        self._log(f"  窗口位置：{info.get('window')}")
        self._log(f"  头像点击坐标：{info.get('avatar_click')}")
        self._log(f"  屏幕识别到 {len(lines)} 行文字")
        for line in lines[:12]:
            self._append_log(f"    {line}")
        self.status_label.configure(foreground="#0a7")
        self.status_var.set(
            f"干跑通过：认到了 WorkBuddy 窗口，屏幕识别 {len(lines)} 行文字。"
            "要点真正领取，请点「立即领取一次」。"
        )
        self._log("提示：干跑会把最小化的 WorkBuddy 还原到前台再截图（全程不点击），"
                  "跑完本窗口自动回来。")

    def _on_detect(self, data: dict) -> None:
        self.detect_btn.configure(state="normal", text="检测窗口")
        if data.get("ok"):
            self._log(f"检测窗口：{data.get('detail')}")
            self.status_label.configure(foreground="#0a7")
            self.status_var.set(data.get("detail", ""))
        else:
            self._log(f"检测窗口失败：{data.get('detail')}")
            self.status_label.configure(foreground="#c0392b")
            self.status_var.set(f"没找到窗口：{data.get('detail')}")

    def _refresh_status(self) -> None:
        date = self.store.get("last_claim_date", "")
        status = self.store.get("last_status", "")
        at = self.store.get("last_claim_at", "")
        enabled = "开启" if self.store.get("enabled", True) else "已关闭"
        time_s = self.store.get("claim_time", "09:00")
        head = f"每天 {time_s} 自动领取（当前{enabled}）"
        if date:
            when = at or date
            line2 = f"上次处理：{when}" + (f"　{status}" if status else "")
        else:
            line2 = "尚未领取过" + (f"　{status}" if status else "")
        self.status_label.configure(foreground="#0a7")
        self.status_var.set(f"{head}\n{line2}")

    def _reset_buttons(self) -> None:
        self.now_btn.configure(state="normal", text="立即领取一次")
        self.dry_btn.configure(state="normal", text="干跑测试（不点击）")
        self.detect_btn.configure(state="normal", text="检测窗口")

    def _restore_window(self) -> None:
        self.root.deiconify()
        self.root.lift()

    # ------------------------------------------------------------ 操作
    def _save_settings(self) -> None:
        from .engine import parse_hhmm

        value = self.time_var.get().strip()
        if parse_hhmm(value) is None:
            messagebox.showerror("时间格式错误", "请填写 时:分，例如 09:00 或 18:30（24 小时制）")
            self.time_var.set(self.store.get("claim_time", "09:00"))
            return
        self.store.set(claim_time=value, enabled=bool(self.enabled_var.get()))
        self._refresh_status()
        self._log(f"设置已保存：每天 {value}，领取{'开启' if self.enabled_var.get() else '关闭'}")

    def _toggle_autostart(self) -> None:
        try:
            set_autostart(bool(self.auto_var.get()))
            self._log(f"开机自启：{'已开启' if self.auto_var.get() else '已关闭'}")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("设置失败", f"无法设置开机自启：{exc}")

    def _claim_now(self) -> None:
        if self.engine.busy:
            messagebox.showinfo("请稍候", "正在领取中，请稍候")
            return
        self.now_btn.configure(state="disabled", text="领取中…")
        self.dry_btn.configure(state="disabled")
        self.detect_btn.configure(state="disabled")
        self.status_label.configure(foreground="#b8860b")
        self.status_var.set("正在领取…程序会接管鼠标键盘几秒，请不要操作电脑")
        self._log("手动触发领取：接管鼠标键盘几秒，请不要操作电脑")
        threading.Thread(target=self._claim_worker, daemon=True).start()

    def _claim_worker(self) -> None:
        try:
            self.engine.claim_now()
        except Exception as exc:  # noqa: BLE001 - 线程里的异常必须自己兜住
            self._log(f"领取线程异常：{type(exc).__name__}: {exc}")
            self.q.put(("result", {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}))
        finally:
            self.root.after(0, self._reset_buttons)

    def _claim_now_thread(self, *_args) -> None:
        self.root.after(0, self._claim_now)

    def _dry_run(self) -> None:
        self.dry_btn.configure(state="disabled", text="干跑中…")
        self.now_btn.configure(state="disabled")
        self.detect_btn.configure(state="disabled")
        self.status_label.configure(foreground="#b8860b")
        self.status_var.set(
            "正在干跑：窗口会最小化，识别完成后自动恢复，约 10～30 秒…"
        )
        self._log("开始干跑测试：只截图识别，不点击任何东西")
        # 本窗口会挡住 WorkBuddy，先让出屏幕，识别结果才真实。
        self.root.iconify()
        self.root.after(120_000, self._restore_window)  # 兜底，防止异常后窗口回不来

        started = time.monotonic()

        def work() -> None:
            try:
                from .runner import run_claim

                res = run_claim(self.store, dry_run=True, timeout=180.0)
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
            self.q.put(("dryrun", (res, time.monotonic() - started)))

        threading.Thread(target=work, daemon=True).start()

    def _detect(self) -> None:
        self.detect_btn.configure(state="disabled", text="检测中…")
        self._log("正在检测 WorkBuddy 窗口…")

        def work() -> None:
            try:
                data = detect_window()
            except Exception as exc:  # noqa: BLE001
                data = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
            self.q.put(("detect", data))

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ 托盘与退出
    def _on_close(self) -> None:
        self.root.withdraw()  # 关闭窗口只是最小化到托盘

    def _quit(self, *_args) -> None:
        def do() -> None:
            self._quitting = True
            self.engine.stop()
            if self.tray:
                try:
                    self.tray.stop()
                except Exception:  # noqa: BLE001
                    pass
            self.root.quit()
            self.root.destroy()

        self.root.after(0, do)


def main(start_minimized: bool = False) -> None:
    # 与 WxTimer 保持一致：主界面按系统 DPI 缩放，窗口用逻辑像素
    # （1080×640），在高分屏上由 Windows 整体放大，字体不会糊。
    # 真正接管鼠标的截图/点击跑在独立的 worker 子进程里，那里会自己设
    # per-monitor DPI 感知，保证坐标是物理像素，两者互不影响。
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    App(root, start_minimized=start_minimized)
    root.mainloop()
