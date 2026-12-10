"""灵巧手自检：只认真信号，连不上/健康异常/动作没回执都算不通过。"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from helpers import ROOT  # noqa: F401,E402
from services.hand_self_check import run_self_check  # noqa: E402


class FakeLogger:
    def __init__(self):
        self.events = []

    def log(self, event, **fields):
        self.events.append((event, fields))


class FakeClient:
    """注入用的手部客户端：记录调用，按预设返回。"""

    def __init__(self, connected=True, health=None,
                 action_ok=None, raise_in=None):
        self.connected = bool(connected)
        # 默认走新桥接：健康 + CAN 收帧新鲜
        self.health = ({"data_healthy": True,
                        "detail": {"healthy": True, "rx_ok": True,
                                   "rx_packets": 120, "rx_age_ms": 40}}
                       if health is None else health)
        self.action_ok = dict(action_ok or {})
        self.raise_in = raise_in
        self.actions = []
        self.kwargs_list = []
        self.last_action_error = ""
        self.closed = False

    def connect(self):
        if self.raise_in == "connect":
            raise RuntimeError("boom-connect")
        return self.connected

    def ping(self):
        if self.raise_in == "ping":
            raise RuntimeError("boom-ping")
        return dict(self.health)

    def action(self, name, wait_done=False, timeout_s=None, **kwargs):
        self.actions.append((name, bool(wait_done), timeout_s))
        self.kwargs_list.append(kwargs)
        if self.raise_in == "action":
            raise RuntimeError("boom-action")
        ok = bool(self.action_ok.get(name, True))
        if not ok:
            self.last_action_error = "busy"
        return ok

    def close(self):
        self.closed = True


class HandSelfCheckTest(unittest.TestCase):
    def test_pass_drives_wave_then_rest(self):
        client = FakeClient()
        logger = FakeLogger()
        ok, lines = run_self_check("ws://test/hand", logger, client=client)
        self.assertTrue(ok)
        self.assertEqual([a[0] for a in client.actions], ["wave", "rest"])
        for _name, wait_done, timeout_s in client.actions:
            self.assertTrue(wait_done)
            self.assertEqual(timeout_s, 6.0)
        # 外部传入的客户端不在自检里关闭，交给调用方复用。
        self.assertFalse(client.closed)
        self.assertTrue(any("检测通过" in line for line in lines))
        self.assertEqual(logger.events[-1][0], "hand_self_check")
        self.assertEqual(logger.events[-1][1].get("result"), "passed")
        # 挥手必须用看得见的档位，归位不覆盖
        self.assertEqual(client.kwargs_list[0],
                         {"speed": 120, "torque": 180})
        self.assertEqual(client.kwargs_list[1], {})

    def test_stale_can_rx_fails_before_any_action(self):
        """手不回话时旧矩阵照样可读：ping 说健康也要被 RX 证据拦下。"""
        client = FakeClient(health={
            "data_healthy": True,
            "detail": {"healthy": True, "rx_ok": False,
                       "rx_packets": 61, "rx_age_ms": 56946730},
        })
        ok, lines = run_self_check("ws://test/hand", client=client)
        self.assertFalse(ok)
        self.assertEqual(client.actions, [])
        text = "\n".join(lines)
        self.assertIn("没有回传数据", text)
        self.assertIn("拔掉", text)
        self.assertNotIn("检测通过", text)

    def test_bridge_without_rx_evidence_is_not_a_pass(self):
        client = FakeClient(health={"data_healthy": True})
        ok, lines = run_self_check("ws://test/hand", client=client)
        self.assertFalse(ok)
        self.assertEqual(client.actions, [])
        self.assertIn("未提供回传证据", "\n".join(lines))

    def test_connect_failure_returns_hint(self):
        client = FakeClient(connected=False)
        ok, lines = run_self_check("ws://test/hand", client=client)
        self.assertFalse(ok)
        self.assertEqual(client.actions, [])
        self.assertTrue(any("连接手部服务失败" in line for line in lines))

    def test_unhealthy_sensor_asks_unplug_and_retest(self):
        client = FakeClient(health={"data_healthy": False,
                                    "error": "can0 down"})
        ok, lines = run_self_check("ws://test/hand", client=client)
        self.assertFalse(ok)
        self.assertEqual(client.actions, [])
        text = "\n".join(lines)
        self.assertIn("can0 down", text)
        self.assertIn("拔掉", text)
        self.assertIn("重新测试", text)

    def test_action_failure_reports_step_and_error(self):
        client = FakeClient(action_ok={"rest": False})
        ok, lines = run_self_check("ws://test/hand", client=client)
        self.assertFalse(ok)
        self.assertEqual([a[0] for a in client.actions], ["wave", "rest"])
        text = "\n".join(lines)
        self.assertIn("「回到休息位」指令失败", text)
        self.assertIn("busy", text)
        self.assertIn("拔掉", text)

    def test_exception_is_caught_and_logged(self):
        client = FakeClient(raise_in="ping")
        logger = FakeLogger()
        ok, lines = run_self_check("ws://test/hand", logger, client=client)
        self.assertFalse(ok)
        self.assertTrue(any("检测异常" in line for line in lines))
        self.assertEqual(logger.events[-1][1].get("result"), "error")

    def test_failed_check_does_not_claim_success(self):
        client = FakeClient(action_ok={"wave": False})
        ok, lines = run_self_check("ws://test/hand", client=client)
        self.assertFalse(ok)
        self.assertFalse(any("检测通过" in line for line in lines))


if __name__ == "__main__":
    unittest.main()
