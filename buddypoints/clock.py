"""把本机时钟对齐到标准时间。

Windows 的时钟常常慢一两秒（主板时钟漂移、长期没同步），而“整点送达”必须按
真实时间算：如果本机慢 1.5 秒，程序在本机 17:05:59.5 按下时，真实时间已经
17:06:01 了，对方手机上必然显示晚一秒。

这里用 SNTP 向时间服务器要一个偏差值，之后所有“预定时刻”都换成标准时间来算。
连不上时间服务器时偏差记 0，退化成只按本机时钟走，不影响发送。
"""

from __future__ import annotations

import socket
import struct
import threading
import time
from datetime import datetime, timedelta

SERVERS = ("ntp.aliyun.com", "ntp.tencent.com", "cn.pool.ntp.org", "time.windows.com")
SAMPLES = 3

_lock = threading.Lock()
_skew = 0.0  # 标准时间 - 本机时间（秒），正数表示本机走慢了
_synced_at = 0.0  # 最近一次成功校时的 time.time()


def skew() -> float:
    with _lock:
        return _skew


def synced_at() -> float:
    with _lock:
        return _synced_at


def real_time() -> float:
    """标准时间（time.time() 口径），按下发送键时用它核对。"""
    with _lock:
        return time.time() + _skew


def real_now() -> datetime:
    """标准时间的 datetime，用来判断任务是否到点。"""
    return datetime.now() + timedelta(seconds=skew())


def to_local(real_epoch: float) -> float:
    """把标准时间换算成本机时钟的时间戳，供 _wait_until、time.sleep 使用。"""
    return real_epoch - skew()


def _query(host: str, timeout: float) -> tuple[float, float] | None:
    """返回 (偏差秒, 往返秒)；偏差 = 服务器时间 - 本机时间。"""
    best = None
    for _ in range(SAMPLES):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        try:
            packet = b"\x1b" + 47 * b"\0"  # LI=0 VN=3 Mode=3(client)
            sent = time.time()
            sock.sendto(packet, (host, 123))
            data, _addr = sock.recvfrom(48)
            arrived = time.time()
        except OSError:
            continue
        finally:
            sock.close()
        words = struct.unpack("!12I", data)
        server = words[10] - 2208988800 + words[11] / 2**32
        offset = server - (sent + arrived) / 2
        rtt = arrived - sent
        if best is None or rtt < best[1]:
            best = (offset, rtt)
    return best


def sync(timeout: float = 2.0) -> float | None:
    """向时间服务器取偏差，成功返回新的偏差值，全部失败返回 None（保持原值）。"""
    for host in SERVERS:
        result = _query(host, timeout)
        if result is None:
            continue
        offset, _rtt = result
        if abs(offset) > 60:  # 超过一分钟说明要么时区错了，要么服务器返回了垃圾
            continue
        set_offset(offset)
        return offset
    return None


def set_offset(seconds: float) -> None:
    """直接把偏差设成指定值（手动校准、测试用）。"""
    global _skew, _synced_at
    with _lock:
        _skew = seconds
        _synced_at = time.time()


def describe() -> str:
    """给运行记录看的一句话。"""
    value = skew()
    if synced_at() == 0:
        return "时钟校正：连不上时间服务器，按本机时钟计算（本机时钟不准时会整体偏几秒）"
    if abs(value) < 0.05:
        return "时钟校正：本机时间与标准时间一致"
    if value > 0:
        return f"时钟校正：本机时间比标准时间慢 {value * 1000:.0f} 毫秒，已按标准时间补偿"
    return f"时钟校正：本机时间比标准时间快 {-value * 1000:.0f} 毫秒，已按标准时间补偿"
