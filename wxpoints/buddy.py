"""操作 WorkBuddy 窗口领取每日积分（只在 worker 子进程里使用）。

WorkBuddy 是 Electron 应用，读不到可靠的控件树，所以走截图 + 离线 OCR + 鼠标点击：

流程：
1. 找到并激活 WorkBuddy 主窗口；
2. 点左下角头像 -> 弹出账号菜单；
3. OCR 找到菜单里的「Buddy加油站」并点击；
4. 左下角出现小卡片，OCR 读卡片里的按钮文字：
   - 出现「今日已领取」-> 今天已领，跳过；
   - 出现「领取 / 立即领取 / +100」这类可领取按钮 -> 点击领取；
5. 再截图确认按钮变成「今日已领取」。

坐标体系：进程设为 DPI-aware 后，GetWindowRect、ImageGrab、pyautogui.click
三者都使用物理像素，OCR 返回的坐标可以直接拿来点击，无需缩放换算。
"""

from __future__ import annotations

import ctypes
import html
import time
import unicodedata

import pyautogui
import win32api
import win32con
import win32gui
import win32process

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.08

MAIN_TITLE = "WorkBuddy"
PROCESS_NAMES = {"workbuddy-app.exe", "workbuddy.exe"}


class BuddyError(Exception):
    """提示语直接展示给用户。"""


def make_dpi_aware() -> None:
    """让截图/点击/窗口坐标统一到物理像素。必须在任何窗口操作前调用。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _process_name(pid: int) -> str:
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        size = ctypes.c_ulong(520)
        buffer = ctypes.create_unicode_buffer(size.value)
        if ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return buffer.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def find_window() -> int:
    """找到 WorkBuddy 主窗口。

    可能有多个同名窗口（含最小化的托盘窗口，坐标是 -32000），
    所以跳过最小化的，选可见且面积最大的那个。
    """
    visible: list[tuple[int, int]] = []  # (面积, hwnd)
    minimized: list[tuple[int, int]] = []

    def visit(hwnd: int, _extra) -> bool:
        if win32gui.GetWindowText(hwnd) == MAIN_TITLE:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if _process_name(pid) not in PROCESS_NAMES:
                return True
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            area = max(0, r - l) * max(0, b - t)
            entry = (area, hwnd)
            if win32gui.IsIconic(hwnd) or l <= -30000:
                minimized.append(entry)
            elif win32gui.IsWindowVisible(hwnd):
                visible.append(entry)
        return True

    win32gui.EnumWindows(visit, None)
    if visible:
        return max(visible)[1]
    if minimized:
        return max(minimized)[1]  # 若都是最小化的，返回最大的，activate() 会还原它
    return 0


def is_screen_locked() -> bool:
    user32 = ctypes.windll.user32
    desktop = user32.OpenDesktopW("Default", 0, False, 0x0100)
    if not desktop:
        return False
    try:
        return not user32.SwitchDesktop(desktop)
    finally:
        user32.CloseDesktop(desktop)


# ------------------------------------------------------------------ 文字识别

_engine = None


def read_lines(image) -> list[tuple[int, int, int, int, str]]:
    """识别截图里的文字，返回 [(左,上,右,下,文字)]，按从上到下排序。"""
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR

        _engine = RapidOCR()
    import numpy

    pixels = numpy.array(image.convert("RGB"))[:, :, ::-1]
    result, _elapsed = _engine(pixels)
    lines = []
    for box, text, _score in result or []:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        lines.append((int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys)), html.unescape(text)))
    return sorted(lines, key=lambda line: (line[1], line[0]))


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in text if not ch.isspace()).casefold()


def find_text(lines, *needles: str, exclude: tuple[str, ...] = (), max_chars: int | None = None) -> tuple[int, int] | None:
    """找到包含任一 needle 且不含 exclude 的文字块，返回其中心坐标。

    max_chars 用来排除长描述句：领取按钮只有几个字，而
    「每日可领100积分，有效期为领取之日起1个月」这类说明文字也含"领取"。
    """
    for l, t, r, b, text in lines:
        norm = normalize(text)
        if max_chars is not None and len(norm) > max_chars:
            continue
        if any(normalize(n) in norm for n in needles) and not any(normalize(x) in norm for x in exclude):
            return ((l + r) // 2, (t + b) // 2)
    return None


# ------------------------------------------------------------------ 窗口操作

def activate(hwnd: int, maximize: bool = True) -> None:
    # 先还原最小化，再（可选）最大化：领积分时窗口铺满屏幕，头像位置固定，坐标最可靠。
    # 干跑测试传 maximize=False，只把窗口还原到前台，不改变用户原来的窗口大小。
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(0.3)
    if maximize:
        win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
        time.sleep(0.3)
    for _ in range(4):
        try:
            win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        finally:
            win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        time.sleep(0.35)
        if win32gui.GetForegroundWindow() == hwnd:
            return
    raise BuddyError("无法把 WorkBuddy 窗口调到前台，可能被全屏程序或弹窗挡住了。")


def grab_window(hwnd: int):
    from PIL import ImageGrab

    l, t, r, b = win32gui.GetWindowRect(hwnd)
    return ImageGrab.grab((l, t, r, b), all_screens=True)


# ------------------------------------------------------------------ 领取主流程

def _click_avatar(hwnd: int, dx: int, dy_bottom: int) -> None:
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    pyautogui.click(l + dx, b - dy_bottom)


def _region(lines, x0, y0, x1, y1):
    """过滤出落在窗口相对区域 [x0,x1]×[y0,y1] 内的文字行。"""
    return [ln for ln in lines if x0 <= ln[0] <= x1 and y0 <= ln[1] <= y1]


def claim(dry_run: bool = False, settings: dict | None = None, on_step=None) -> dict:
    """执行一次领取。返回 dict：{status, detail, lines}。

    status: claimed / already / failed / dryrun
    """
    settings = settings or {}
    def step(msg: str) -> None:
        if on_step:
            on_step(msg)

    make_dpi_aware()

    if not dry_run and is_screen_locked():
        raise BuddyError("电脑处于锁屏状态，无法操作窗口。请保持解锁（可关显示器但不要锁屏）。")

    hwnd = find_window()
    if not hwnd:
        raise BuddyError("没有找到 WorkBuddy 主窗口，请先打开并登录 WorkBuddy。")
    step("已找到 WorkBuddy 窗口")

    if not dry_run:
        activate(hwnd)
    elif win32gui.IsIconic(hwnd):
        # 干跑也要能把最小化的窗口还原，否则截到的是 -32000 那块空白。
        activate(hwnd, maximize=False)

    l, t, r, b = win32gui.GetWindowRect(hwnd)
    width, height = r - l, b - t

    # 头像偏移是物理像素（实测于 2560×1600 / 200% 缩放的截图）。
    # 不同分辨率下按窗口物理宽度等比换算，基准宽度 2560。
    base_w = 2560.0
    scale = max(0.4, width / base_w)
    dx = int(settings.get("avatar_dx", 60) * scale)
    dy_bottom = int(settings.get("avatar_dy_from_bottom", 78) * scale)

    def shot_region(region):
        """只裁剪并识别关心的区域，行坐标换算回「窗口相对」坐标。

        RapidOCR 的耗时跟图片面积近似成正比，整张 2560×1600 截图一次要 2~4 秒；
        而卡片/菜单只占左下角一小块，裁掉其余部分后单次识别可降到 1 秒以内。
        """
        img = grab_window(hwnd)
        x0, y0, x1, y1 = region
        crop = img.crop((x0, y0, x1, y1))
        rows = read_lines(crop)
        return [(l + x0, t + y0, r + x0, b + y0, text) for (l, t, r, b, text) in rows]

    card_box = (0, int(height * 0.6), int(width * 0.55), height)
    # 菜单从头像上方弹出，实测「Buddy加油站」约在窗口高 49% 处，框到 70% 足够且更快。
    menu_box = (0, int(height * 0.18), int(width * 0.32), int(height * 0.70))

    # 1) 先看看当前屏幕状态：卡片可能已经打开
    card_region = shot_region(card_box)
    already = find_text(card_region, "今日已领取", "已领取")
    claim_btn = find_text(
        card_region, "立即领取", "领取", "+100",
        exclude=("已领取", "每日", "有效期", "积分"), max_chars=6,
    )

    if dry_run:
        all_text = [ln[4] for ln in card_region]
        return {
            "status": "dryrun",
            "detail": "干跑：仅截图识别，未点击",
            "window": (l, t, r, b),
            "avatar_click": (l + dx, b - dy_bottom),
            "card_already": already,
            "card_claim_btn": claim_btn,
            "lines": all_text,
        }

    # 2) 如果卡片没开，点头像 -> 找 Buddy加油站 -> 点开卡片
    if not already and not claim_btn:
        step("点击左下角头像")
        _click_avatar(hwnd, dx, dy_bottom)
        time.sleep(0.45)
        menu_region = shot_region(menu_box)
        gas = find_text(menu_region, "Buddy加油站", "加油站")
        if not gas:
            raise BuddyError("弹出菜单里没找到「Buddy加油站」。可能头像位置有偏差或菜单没弹出。")
        step(f"找到 Buddy加油站 菜单项，坐标 {gas}")
        # gas 是窗口相对坐标，换算成屏幕绝对坐标
        pyautogui.click(l + gas[0], t + gas[1])
        time.sleep(0.5)
        card_region = shot_region(card_box)

    # 3) 判断卡片按钮：「今日已领取」优先，避免被说明文字里的"领取"误导
    already = find_text(card_region, "今日已领取", "已领取")
    if already:
        detail = "卡片显示「今日已领取」，今天无需再领"
        step(detail)
        return {"status": "already", "detail": detail, "lines": [ln[4] for ln in card_region]}

    claim_btn = find_text(
        card_region, "立即领取", "领取", "+100",
        exclude=("已领取", "每日", "有效期", "积分"), max_chars=6,
    )
    if not claim_btn:
        raise BuddyError("在左下角卡片里既没找到「今日已领取」也没找到「领取」按钮，已停止以免误点。")

    step(f"找到领取按钮，坐标 {claim_btn}")
    pyautogui.click(l + claim_btn[0], t + claim_btn[1])
    time.sleep(0.9)

    # 4) 二次确认
    card_region = shot_region(card_box)
    confirmed = find_text(card_region, "今日已领取", "已领取")
    if confirmed:
        detail = "已点击领取，并确认卡片变为「今日已领取」"
        step(detail)
        return {"status": "claimed", "detail": detail, "lines": [ln[4] for ln in card_region]}
    detail = "已点击领取按钮，但二次截图未确认到「今日已领取」，请到 WorkBuddy 里核实"
    step(detail)
    return {"status": "uncertain", "detail": detail, "lines": [ln[4] for ln in card_region]}


# ------------------------------------------------------------------ worker 入口

def worker_main() -> None:
    """子进程入口：从 stdin 读一行 JSON 参数，stdout 写一行 JSON 结果。

    注意：Windows 下子进程的 stdout 默认是 GBK 编码，而 OCR 识别出的文字里
    常含有 GBK 编不了的字符（例如某些偏旁、符号），直接 print 会抛
    UnicodeEncodeError 让整个进程崩掉。所以这里绕过文本层，直接用二进制
    写 UTF-8 字节，与 runner.py 那边 encoding="utf-8" 读取保持一致。
    """
    import json
    import os
    import sys

    def emit(obj: dict) -> None:
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
        except Exception:
            try:
                os.write(1, data)
            except Exception:
                pass

    try:
        raw = sys.stdin.buffer.readline().decode("utf-8", "replace")
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}

    try:
        result = claim(dry_run=bool(payload.get("dry_run")), settings=payload.get("settings") or {})
        emit({"ok": True, "result": result})
    except Exception as exc:  # noqa: BLE001
        emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    worker_main()
