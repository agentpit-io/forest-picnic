"""使用前灵巧手检测：连桥接 → 读健康 → 真驱动挥手与归位。

每关开始、进击掌游戏前都先跑一遍，避免机器手没上电就直接开始。
判定只用真信号，不造假：

1. WebSocket 能连上手部桥接（默认 ws://127.0.0.1:8765/hand）；
2. 桥接 ping 回报 data_healthy 为真，且 CAN 接口确实收到手的应答帧
   （触觉矩阵是 SDK 缓存，手静默时旧值照样可读，只有收帧计数能揭穿）；
3. 「挥手」指令拿到桥接 done 回执（动作真跑完），挥手用高一点的
   速度/力矩，让人眼能看见手动；
4. 挥手后再 ping 一次，确认动作期间手仍在应答。

任一步失败都返回未通过，由界面提示拔电源、等 5 秒再插回，然后重新测试。
"""
from __future__ import annotations

import time
from typing import Any, Optional

from hand_client import HandClient

STEPS = (("wave", "挥手"), ("rest", "回到休息位"))

# 检测挥手要看得见：桥接默认档位 20/10 几乎不动
CHECK_SPEED = 120
CHECK_TORQUE = 180

HINT_UNPLUG = "请把灵巧手的电源拔掉，等 5 秒再插上，然后点【重新测试】"


def run_self_check(url: str,
                   logger: Any = None,
                   *,
                   connect_timeout_s: float = 2.0,
                   action_timeout_s: float = 6.0,
                   client: Optional[Any] = None) -> tuple[bool, list[str]]:
    """跑一次真检测；返回 (是否通过, 给人看的逐行说明)。"""
    lines: list[str] = []
    owns_client = client is None
    if client is None:
        client = HandClient(url, timeout_s=connect_timeout_s, logger=logger)
    try:
        if not client.connect():
            lines.append(f"连接手部服务失败：{url}")
            lines.append("请检查灵巧手电源、数据线，以及手部服务是否在运行")
            return False, lines
        lines.append(f"已连接手部服务：{url}")

        ok, reason = _check_health(client, lines)
        if not ok:
            return False, lines

        for index, (name, label) in enumerate(STEPS):
            kwargs = {}
            if name == "wave":
                kwargs = {"speed": CHECK_SPEED, "torque": CHECK_TORQUE}
            ok = bool(client.action(name, wait_done=True,
                                    timeout_s=action_timeout_s, **kwargs))
            if not ok:
                error = str(getattr(client, "last_action_error", "") or "")
                lines.append(f"「{label}」指令失败：{error or '没有收到手部回执'}")
                lines.append(HINT_UNPLUG)
                return False, lines
            lines.append(f"「{label}」已执行，手部回执成功")
            if index == 0:
                # 动作期间总线被占，最容易出现“回执照收、手却掉线”，
                # 必须再要一次真实应答证据。
                # 动作刚做完时手可能还在收尾，反馈帧会晚到一两秒；
                # 给它一个短暂缓冲，等真正的新帧再判，避免误报“没回传”。
                ok, reason = _check_health(client, lines, after_action=True,
                                           wait_s=5.0)
                if not ok:
                    return False, lines

        lines.append("结论：灵巧手检测通过，可以开始")
        _log(logger, "hand_self_check", result="passed", steps=len(STEPS))
        return True, lines
    except Exception as exc:  # 兜底，绝不静默
        lines.append(f"检测异常：{type(exc).__name__}: {exc}")
        lines.append("请检查灵巧手电源、数据线，以及手部服务是否在运行")
        _log(logger, "hand_self_check", result="error",
             error=type(exc).__name__)
        return False, lines
    finally:
        if owns_client:
            try:
                client.close()
            except Exception:
                pass


def _check_health(client: Any, lines: list[str],
                  after_action: bool = False,
                  wait_s: float = 0.0) -> tuple[bool, str]:
    """读 ping 健康；healthy 与 CAN 收帧新鲜度都必须是真。

    wait_s > 0 时最多等这么久，期间反复 ping，只要拿到一次
    “healthy + 新帧”就通过；全部失败才按最后一次结果报错。
    """
    where = "动作后" if after_action else ""
    deadline = time.monotonic() + max(0.0, float(wait_s))
    while True:
        health = client.ping()
        detail = health.get("detail") or {}
        healthy = bool(health.get("data_healthy", False))
        rx_ok = detail.get("rx_ok")
        if healthy and rx_ok is True:
            lines.append(f"手部传感器{where}：正常")
            return True, ""
        if time.monotonic() >= deadline:
            break
        time.sleep(0.3)

    if rx_ok is False:
        age = detail.get("rx_age_ms")
        lines.append(f"手部传感器{where}：没有回传数据（CAN 已 "
                     f"{_fmt_age(age)} 没收到手的应答帧）")
    elif not healthy:
        lines.append(f"手部传感器{where}：异常")
        reason = str(health.get("error") or detail.get("error") or "")
        if reason:
            lines.append(f"读取健康状态失败：{reason}")
    else:
        # 桥接版本太旧、没有 rx 证据：不能给“通过”，否则又是假阳性
        lines.append(f"手部传感器{where}：桥接未提供回传证据，无法确认手在应答")
    lines.append(HINT_UNPLUG)
    return False, "unhealthy"


def _fmt_age(age_ms: Any) -> str:
    try:
        seconds = float(age_ms) / 1000.0
    except (TypeError, ValueError):
        return "很久"
    if seconds >= 60:
        return f"{seconds / 60:.0f} 分钟"
    return f"{seconds:.0f} 秒"


def _log(logger: Any, event: str, **fields: Any) -> None:
    if logger is None:
        return
    try:
        logger.log(event, **fields)
    except Exception:
        pass
