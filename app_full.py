"""《森林小伙伴的彩虹野餐》六阶段连续入口。

    QT_QPA_PLATFORM=offscreen .venv/bin/python app_full.py --selftest
    QT_QPA_PLATFORM=offscreen .venv/bin/python app_full.py --mock-hand
    .venv/bin/python app_full.py

阶段一/二复用 app.py / app_stage2.py 的 build 与控制器/窗口；
阶段三~六复用 app_stages.py 的 build_stage。全流程共用一个 Session，
携带篮子食物、找到的物品、布置进度、心情与跳过记录。

支持：暂停 / 停止 / 跳过当前阶段 / 重玩单阶段（build_full_game 返回的对象
可直接调用 pause()/stop()/skip()/replay_stage(n)）。
"""
from __future__ import annotations

import argparse
import copy
import os
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional

if any(flag in sys.argv for flag in ("--selftest", "--screenshot")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from app import build_stage1
from app_stage2 import build_stage2
from app_stages import build_stage
from core.config import _deep_merge, get as cfg_get, load_config, load_env_file
from core.full_game import (
    FullGamePlan, STAGE_IDS, STAGE_NAMES, harvest_stage, summary_lines,
)
from core.session import Session
from services.hand_vision_runtime import build_hand_runtime
from stages.highfive_reward import build_reward_highfive
from stages.reward_g01 import build_reward_g01
from stages.web_rps_reward import build_reward_web_rps
from ui.camera_host import make_runtime_preview_provider
from ui.hand_gate import run_hand_gate
from ui.level_select import LevelSelectWindow

ROOT = Path(__file__).resolve().parent

# 已接入总目录的奖励小游戏。新增游戏时在这里加一项即可进入随机池。
REWARD_GAMES: Dict[str, Dict[str, Any]] = {
    "HIGH_FIVE": {
        "name": "击掌游戏",
        "rules": "先检测灵巧手，再和团团轻轻击掌。",
        "factory": build_reward_highfive,
    },
    "WEB_RPS": {
        "name": "灵巧手猜拳",
        "rules": "摄像头看手势，团团用手回应；每回合都有星星。",
        "factory": build_reward_web_rps,
    },
    "G01": {
        "name": "猜拳大挑战（旧版）",
        "rules": "石头赢剪刀 · 剪刀赢布 · 布赢石头；每回合都有一颗星。",
        "factory": build_reward_g01,
    },
}


@dataclass
class FullGameApp:
    config: dict
    session: Session
    plan: FullGamePlan
    mock_hand: bool = False
    vision_factory: Optional[Callable[[int], Any]] = None
    current_ctx: Any = None
    finished: bool = False
    end_reason: str = ""
    hand_runtime: Any = None
    menu_mode: bool = False
    directory: Any = None
    in_directory: bool = False
    completed_stages: set = field(default_factory=set)
    reward_factory: Optional[Callable[..., Any]] = None
    reward_chooser: Optional[Callable[[], str]] = None
    reward_ctx: Any = None
    reward_played: set = field(default_factory=set)
    hand_check: Optional[Callable[[int], bool]] = None
    _reward_from_directory: bool = False
    _completed_stage: Optional[int] = None
    _completed_next: Optional[int] = None
    _poll: Any = None
    _advancing: bool = False
    _started: bool = False
    _stopping: bool = False
    _epoch: int = 0

    # ------------------------------------------------------------ 生命周期
    def start(self, start_stage: int = 1) -> bool:
        if self._started:
            return False
        self._started = True
        self.plan = FullGamePlan(start_stage)
        self.session = Session.new()
        self.hand_runtime = build_hand_runtime(self.config)
        return self._build_current()

    def start_at(self, stage_no: int) -> bool:
        if self._started:
            return self.replay_stage(stage_no)
        self._started = True
        self.plan = FullGamePlan(stage_no)
        self.session = Session.new()
        self.hand_runtime = build_hand_runtime(self.config)
        return self._build_current()

    # ------------------------------------------------------------ 总目录
    def start_menu(self) -> bool:
        """先停在总目录：六关可任选，不预建任何阶段窗口。"""
        if self._started:
            return False
        self._started = True
        self.hand_runtime = build_hand_runtime(self.config)
        # 总目录也要实时预览：先把摄像头/采样线程拉起来（不激活任何阶段）。
        if self.hand_runtime is not None and not getattr(
                self.hand_runtime, "started", False):
            try:
                self.hand_runtime.start()
            except Exception:
                pass
        self._set_preview_stage(True)
        self.in_directory = True
        self._show_directory_home()
        return True

    def _ensure_directory(self) -> Any:
        if self.directory is None:
            self.directory = LevelSelectWindow(
                self.config,
                title=str(cfg_get(self.config, "app.title",
                                  "森林小伙伴 · 彩虹野餐")))
            self.directory.stage_selected.connect(self._on_stage_selected)
            self.directory.reward_requested.connect(self._on_directory_reward)
            self.directory.rps_requested.connect(self._on_directory_rps)
            self.directory.set_reward_enabled(
                self._reward_enabled(), self._reward_label())
            self.directory.set_rps_enabled(self._rps_enabled())
            setter = getattr(self.directory, "set_camera_preview_provider", None)
            if callable(setter):
                try:
                    setter(self._preview_snapshot)
                except Exception:
                    pass
        return self.directory

    def _preview_snapshot(self) -> dict:
        """所有界面共用的摄像头预览：只读当前运行时缓存。"""
        return make_runtime_preview_provider(self.hand_runtime)()

    def _set_preview_stage(self, active: bool) -> None:
        """总目录没有具体关卡时，用 PREVIEW 伪阶段维持实时取帧。"""
        runtime = self.hand_runtime
        if runtime is None:
            return
        try:
            runtime.set_stage("PREVIEW", bool(active))
        except Exception:
            pass

    def _hide_directory(self) -> None:
        if self.directory is not None:
            # macOS 上隐藏一个仍处于原生全屏 Space 的窗口，会让随后打开的
            # 奖励窗口落在另一个 Space 且拿不到焦点（用户看就是「没反应」）。
            # 先退出原生全屏再隐藏，奖励窗口才能出现在眼前。
            try:
                state = self.directory.windowState()
                if state & Qt.WindowState.WindowFullScreen:
                    self.directory.setWindowState(
                        state & ~Qt.WindowState.WindowFullScreen)
                    self.directory.showNormal()
            except Exception:
                pass
            try:
                self.directory.hide()
            except Exception:
                pass

    def _show_directory(self) -> None:
        directory = self._ensure_directory()
        self._set_preview_stage(True)
        directory.update_progress(set(self.plan.visited),
                                 set(self.completed_stages))
        if bool(cfg_get(self.config, "app.fullscreen", False)):
            try:
                self.directory.setMaximumWidth(16777215)
                self.directory.showFullScreen()
            except Exception:
                self.directory.show()
        else:
            self.directory.show()
        try:
            self.directory.raise_()
            self.directory.activateWindow()
        except Exception:
            pass

    def _show_directory_home(self) -> None:
        directory = self._ensure_directory()
        self._set_preview_stage(True)
        directory.update_progress(set(self.plan.visited),
                                 set(self.completed_stages))
        # 玩过一关（不管成功失败）就把奖励入口留在目录上
        played = max(self.plan.visited) if self.plan.visited else None
        directory.show_home(played)
        self._show_directory()

    def open_directory(self) -> bool:
        """从任意一关点「目录」：收好本关故事状态，回到总目录。"""
        ctx = self.current_ctx
        if ctx is not None:
            try:
                harvest_stage(self.session, self.plan.stage_no,
                              ctx.controller.machine)
            except Exception:
                pass
            self._teardown(ctx)
        if self._poll is not None:
            try:
                self._poll.stop()
            except Exception:
                pass
        self._epoch += 1
        self._advancing = False
        self.in_directory = True
        self._show_directory_home()
        return True

    def restart_stage(self) -> bool:
        """回到本关开始：只重开当前关，保留其他关的故事与总目录进度。"""
        if self.current_ctx is None:
            return False
        stage_no = self.plan.stage_no
        # 重开本关也要先检测手：手没启动就不拆当前窗口，避免玩到一半卡死。
        if not self._pass_hand_gate(stage_no):
            return False
        self._epoch += 1
        self._advancing = False
        ctx = self.current_ctx
        try:
            ctx.controller.voice.stop("restart")
        except Exception:
            pass
        self._teardown(ctx)
        self.plan.replay(stage_no)
        self.finished = False
        self.end_reason = ""
        self.in_directory = False
        # 停止过的话手部运行时已关闭，重开时补建一个。
        if self.hand_runtime is None:
            self.hand_runtime = build_hand_runtime(self.config)
        if self.session.ended_at:
            self.session.ended_at = None
            self.session.ended_reason = None
            self.session.last_stage = STAGE_IDS.get(stage_no, "S1")
        if self._poll is not None:
            self._poll.start()
        return self._build_current(hand_checked=True)

    def _on_stage_selected(self, stage_no: int) -> None:
        self._hide_directory()
        self.in_directory = False
        if not self.start_at(int(stage_no)):
            # 检测没通过：回到目录，不让孩子停在空白页。
            self.in_directory = True
            self._show_directory()

    def _pass_hand_gate(self, stage_no: int) -> bool:
        """每关开始前检测灵巧手；没配置检测（无手/演示）直接放行。"""
        checker = self.hand_check
        if checker is None:
            return True
        try:
            return bool(checker(stage_no))
        except Exception:
            return False

    def _build_current(self, hand_checked: bool = False) -> bool:
        stage_no = self.plan.stage_no
        if not hand_checked and not self._pass_hand_gate(stage_no):
            # 检测没通过就不开这一关，避免手没启动就开玩。
            self._advancing = False
            self.in_directory = True
            if self.menu_mode:
                self._show_directory_home()
            return False
        stage_no = self.plan.mark_entered()
        cfg = self.config
        self._epoch += 1
        if stage_no == 1:
            ctx = build_stage1(config=cfg, mock_hand=self.mock_hand,
                               restart_handler=self.restart_stage,
                               hand_runtime_override=self.hand_runtime)
        elif stage_no == 2:
            vision = self.vision_factory(2) if self.vision_factory else None
            ctx = build_stage2(config=cfg, mock_hand=self.mock_hand,
                               vision_override=vision,
                               restart_handler=self.restart_stage,
                               hand_runtime_override=self.hand_runtime)
        else:
            vision = self.vision_factory(stage_no) if self.vision_factory else None
            ctx = build_stage(stage_no, config=cfg, mock_hand=self.mock_hand,
                              vision_override=vision,
                              restart_handler=self.restart_stage,
                              hand_runtime_override=self.hand_runtime)
        # 全流程共用一个 Session 与事件 session_id。
        ctx.controller.session = self.session
        try:
            ctx.events.session_id = self.session.session_id
        except Exception:
            pass
        self.current_ctx = ctx
        self._advancing = False
        self.in_directory = False
        setter = getattr(ctx.window, "set_camera_preview_provider", None)
        if callable(setter):
            try:
                setter(self._preview_snapshot)
            except Exception:
                pass

        if self._poll is None:
            self._poll = QTimer()
            self._poll.setInterval(120)
            self._poll.timeout.connect(self._check)
        self._poll.start()

        self._hide_directory()
        if hasattr(ctx.window, "directory_requested"):
            ctx.window.directory_requested.connect(self.open_directory)
        planet_btn = getattr(ctx.window, "planet_btn", None)
        if planet_btn is not None:
            planet_btn.show()
        if bool(cfg_get(self.config, "app.fullscreen", False)):
            try:
                ctx.window.setMaximumWidth(16777215)
                ctx.window.showFullScreen()
            except Exception:
                ctx.window.show()
        else:
            ctx.window.show()
        ctx.controller.start()
        return True

    def _check(self) -> None:
        if self.finished or self._advancing or self.current_ctx is None:
            return
        if self.plan.ended:
            self._finish(self.plan.end_reason or "stopped")
            return
        state = self.current_ctx.controller.machine.state.value
        if not self.plan.is_complete(state):
            return
        self._advancing = True
        # 让最后的字幕/语音停一下，再进入下一阶段。
        # 记下当前纪元：中途重开本关或回目录时，这次延迟推进自动作废。
        delay = int(cfg_get(self.config, "app.stage_gap_ms", 900))
        epoch = self._epoch
        QTimer.singleShot(max(0, delay), lambda: self._advance(epoch))

    def _advance(self, epoch: Optional[int] = None) -> None:
        if (self.finished
                or (epoch is not None and epoch != self._epoch)
                or self.reward_ctx is not None):
            return
        ctx = self.current_ctx
        stage_no = self.plan.stage_no
        if ctx is not None:
            harvest_stage(self.session, stage_no, ctx.controller.machine)
            self._teardown(ctx)
        # 总目录模式：过关后回目录，由「奖励随机游戏」按钮决定是否玩；
        # 顺序模式（--no-menu）没有目录，保留原来的自动奖励流程。
        if (not self.menu_mode and self._reward_enabled()
                and self.reward_ctx is None
                and stage_no not in self.reward_played):
            self.reward_played.add(stage_no)
            if self._launch_reward():
                return
        self._continue_after_reward()

    def _enabled_reward_games(self) -> list:
        enabled = []
        for game_id in REWARD_GAMES:
            key = "reward_games.%s.enabled" % game_id.lower()
            if bool(cfg_get(self.config, key, False)):
                enabled.append(game_id)
        return enabled

    def _reward_enabled(self) -> bool:
        return bool(self._enabled_reward_games())

    def _rps_enabled(self) -> bool:
        return "WEB_RPS" in self._enabled_reward_games()

    def _reward_label(self) -> str:
        """只有一个奖励小游戏启用时，目录按钮直接写出它的名字。"""
        enabled = self._enabled_reward_games()
        if len(enabled) == 1:
            return str(REWARD_GAMES[enabled[0]].get("name") or "")
        return ""

    def _pick_reward_game(self) -> str:
        chooser = self.reward_chooser
        if callable(chooser):
            try:
                game_id = str(chooser() or "")
                if game_id in REWARD_GAMES:
                    return game_id
            except Exception:
                pass
        enabled = self._enabled_reward_games()
        return random.choice(enabled or list(REWARD_GAMES))

    def _launch_reward(self, from_directory: bool = False,
                       game_id: Optional[str] = None) -> bool:
        """打开奖励小游戏；失败则退回原流程，绝不卡死。"""
        game_id = game_id or self._pick_reward_game()
        if game_id not in REWARD_GAMES:
            game_id = self._pick_reward_game()
        factory = self.reward_factory or REWARD_GAMES[game_id]["factory"]
        kwargs: Dict[str, Any] = {
            "config": self.config,
            "mock_hand": self.mock_hand,
            "session_id": self.session.session_id,
            "on_finished": self._on_reward_finished,
        }
        if self.reward_factory is None:
            # 共用六阶段的摄像头/手部采样运行时，奖励结束不关闭它。
            kwargs["hand_runtime_override"] = self.hand_runtime
        try:
            reward = factory(**kwargs)
        except Exception:
            return False
        self.reward_ctx = reward
        self._reward_from_directory = bool(from_directory)
        try:
            window = reward.window
            if bool(cfg_get(self.config, "app.fullscreen", False)):
                try:
                    window.setMaximumWidth(16777215)
                except Exception:
                    pass
                self._present_reward_window(window)
            else:
                window.show()
                self._raise_reward_window(window)
            reward.controller.start()
        except Exception:
            self.reward_ctx = None
            self._reward_from_directory = False
            try:
                reward.shutdown()
            except Exception:
                pass
            return False
        # 奖励期间当前阶段窗口已拆除，轮询保持等待；_advancing 仍然为真，
        # 防止 _check 重复触发。
        self.in_directory = False
        return True

    def _present_reward_window(self, window) -> None:
        """把奖励窗口真正摆到用户眼前。

        macOS 原生全屏会给窗口单独分配一个 Space：目录窗口还占着全屏
        Space 时，奖励窗口常常只拿到 WindowMaximized、active=False，
        屏幕仍停在旧画面，看起来就是「窗口没启动 / 闪退」。
        这里改用铺满可用屏幕的普通窗口，并在加载完成与延时后重复置前。
        """
        screen = QApplication.primaryScreen()
        if screen is not None:
            try:
                window.setGeometry(screen.availableGeometry())
            except Exception:
                pass
        try:
            window.show()
        except Exception:
            try:
                window.showMaximized()
            except Exception:
                pass
        self._raise_reward_window(window)
        try:
            window.view.loadFinished.connect(
                lambda _ok: self._raise_reward_window(window))
        except Exception:
            pass
        QTimer.singleShot(300, lambda: self._raise_reward_window(window))
        QTimer.singleShot(1200, lambda: self._raise_reward_window(window))

    @staticmethod
    def _raise_reward_window(window) -> None:
        try:
            window.raise_()
            window.activateWindow()
        except Exception:
            pass
        try:
            QApplication.setActiveWindow(window)
        except Exception:
            pass

    def _on_reward_finished(self, reason: str) -> None:
        """奖励结束/跳过/停止/关窗后回到目录或继续原流程（幂等）。"""
        if self.finished or self._stopping or self.reward_ctx is None:
            return
        from_directory = self._reward_from_directory
        self._reward_from_directory = False
        reward, self.reward_ctx = self.reward_ctx, None
        if reward is not None:
            try:
                reward.shutdown()
            except Exception:
                pass
            try:
                reward.window.close()
            except Exception:
                pass
            # 彻底释放窗口与网页引擎。只 close 不回收会让每次打开都留下
            # 一个 QWebEngine 渲染进程（实测累积 7 个，输出 null texture）。
            dispose = getattr(reward, "dispose", None)
            if callable(dispose):
                try:
                    dispose()
                except Exception:
                    pass
        if from_directory:
            self._show_directory_completed()
        else:
            self._continue_after_reward()

    def _on_directory_reward(self) -> None:
        """总目录点「游戏奖励」：进入击掌游戏（启用时）；否则随机小游戏。"""
        if (self.finished or self.reward_ctx is not None
                or not self._reward_enabled()):
            return
        self._hide_directory()
        game_id = ("HIGH_FIVE" if "HIGH_FIVE" in self._enabled_reward_games()
                   else None)
        if not self._launch_reward(from_directory=True, game_id=game_id):
            # 启动失败就回到目录，不让孩子卡在空白页。
            self._show_directory_completed()

    def _on_directory_rps(self) -> None:
        """总目录点「灵巧手猜拳」：直接进猜拳奖励（手部没通过检测也不挡入口，
        奖励游戏内部会先自检并给出拔电源重试的提示）。"""
        if self.finished or self.reward_ctx is not None:
            return
        if "WEB_RPS" not in self._enabled_reward_games():
            return
        self._hide_directory()
        if not self._launch_reward(from_directory=True, game_id="WEB_RPS"):
            self._show_directory_completed()

    def _show_directory_completed(self) -> None:
        """回到总目录并保留「第 N 关完成」与两个按钮。"""
        if self._completed_stage is None:
            self._show_directory_home()
            return
        self._advancing = False
        self.in_directory = True
        directory = self._ensure_directory()
        directory.update_progress(set(self.plan.visited),
                                 set(self.completed_stages))
        directory.set_reward_enabled(self._reward_enabled(), self._reward_label())
        directory.set_rps_enabled(self._rps_enabled())
        directory.show_completed(self._completed_stage, self._completed_next)
        self._show_directory()

    def _continue_after_reward(self) -> None:
        """奖励结束（或未启用）后继续六阶段旧流程。"""
        stage_no = self.plan.stage_no
        next_stage = self.plan.advance()
        if self.menu_mode:
            # 总目录模式：不自动进下一关，先回目录让孩子/成人选。
            self.completed_stages.add(stage_no)
            self._completed_stage = stage_no
            self._completed_next = next_stage
            self._advancing = False
            self.in_directory = True
            directory = self._ensure_directory()
            directory.update_progress(set(self.plan.visited),
                                     set(self.completed_stages))
            directory.set_reward_enabled(self._reward_enabled(), self._reward_label())
            directory.set_rps_enabled(self._rps_enabled())
            directory.show_completed(stage_no, next_stage)
            self._show_directory()
            return
        if next_stage is None:
            self._finish("complete")
            return
        self._build_current()

    def _teardown(self, ctx) -> None:
        try:
            ctx.window.hide()
        except Exception:
            pass
        try:
            ctx.shutdown()
        except Exception:
            pass
        try:
            ctx.window.deleteLater()
        except Exception:
            pass
        self.current_ctx = None

    def _finish(self, reason: str) -> None:
        if self.finished:
            return
        self.finished = True
        self.end_reason = reason
        if self.reward_ctx is not None:
            reward, self.reward_ctx = self.reward_ctx, None
            self._reward_from_directory = False
            try:
                reward.shutdown()
            except Exception:
                pass
            try:
                reward.window.close()
            except Exception:
                pass
        if self._poll is not None:
            try:
                self._poll.stop()
            except Exception:
                pass
        if self.current_ctx is not None:
            harvest_stage(self.session, self.plan.stage_no,
                          self.current_ctx.controller.machine)
        if self.hand_runtime is not None:
            try:
                self.hand_runtime.close()
            except Exception:
                pass
            self.hand_runtime = None
        self.session.finish(reason, STAGE_IDS.get(self.plan.stage_no, "S6"))
        path = cfg_get(self.config, "logging.progress_path",
                       "logs/progress_full.json")
        try:
            self.session.save(path)
        except Exception:
            pass

    def shutdown(self) -> None:
        if self.reward_ctx is not None:
            reward, self.reward_ctx = self.reward_ctx, None
            try:
                reward.shutdown()
            except Exception:
                pass
            try:
                reward.window.close()
            except Exception:
                pass
        if self.hand_runtime is not None:
            try:
                self.hand_runtime.close()
            except Exception:
                pass
            self.hand_runtime = None
        if self._poll is not None:
            try:
                self._poll.stop()
            except Exception:
                pass
        if self.current_ctx is not None:
            harvest_stage(self.session, self.plan.stage_no,
                          self.current_ctx.controller.machine)
            self._teardown(self.current_ctx)
        if not self.session.ended_at:
            try:
                self.session.finish("app_close",
                                    STAGE_IDS.get(self.plan.stage_no, "S1"))
                self.session.save(cfg_get(self.config,
                                          "logging.progress_path",
                                          "logs/progress_full.json"))
            except Exception:
                pass

    # ------------------------------------------------------------ 控制
    def pause(self) -> bool:
        if self.reward_ctx is not None:
            try:
                return bool(self.reward_ctx.controller.rest())
            except Exception:
                return False
        ctx = self.current_ctx
        if ctx is None:
            return False
        controller = ctx.controller
        if hasattr(controller, "choose"):
            return bool(controller.choose("rest", channel="touch"))
        return False

    def stop(self, reason: str = "adult_stop") -> bool:
        if self.reward_ctx is not None:
            self._stopping = True
            reward, self.reward_ctx = self.reward_ctx, None
            try:
                reward.controller.finish("stop")
            except Exception:
                pass
            try:
                reward.shutdown()
            except Exception:
                pass
            try:
                reward.window.close()
            except Exception:
                pass
            self.plan.stop(self.session, reason)
            self._finish(reason)
            self._stopping = False
            return True
        ctx = self.current_ctx
        if ctx is None:
            return False
        controller = ctx.controller
        try:
            controller.choose("stop", channel="touch")
        except Exception:
            try:
                controller.stop(reason)
            except Exception:
                pass
        self.plan.stop(self.session, reason)
        self._finish(reason)
        return True

    def skip(self, reason: str = "skip") -> bool:
        if self.reward_ctx is not None:
            try:
                self.reward_ctx.controller.finish("skip")
            except Exception:
                self._on_reward_finished("skip")
            return True
        if self.finished or self.current_ctx is None:
            return False
        harvest_stage(self.session, self.plan.stage_no,
                      self.current_ctx.controller.machine)
        self._teardown(self.current_ctx)
        next_stage = self.plan.skip(self.session, reason)
        if next_stage is None:
            self._finish("skip_end")
        else:
            self._build_current()
        return True

    def replay_stage(self, stage_no: int) -> bool:
        if stage_no not in (1, 2, 3, 4, 5, 6):
            return False
        # 每关开始先检测手；不通过就保持现状（目录/当前关不动）。
        if not self._pass_hand_gate(int(stage_no)):
            return False
        if self.current_ctx is not None:
            self._teardown(self.current_ctx)
        self.plan.replay(stage_no)
        self.finished = False
        self.end_reason = ""
        if self._poll is not None:
            self._poll.start()
        return self._build_current(hand_checked=True)

    # ------------------------------------------------------------ 摘要
    def summary(self) -> Dict[str, Any]:
        return {
            "stage": self.plan.stage_no,
            "stage_id": self.plan.stage_id,
            "stage_name": STAGE_NAMES.get(self.plan.stage_no, ""),
            "finished": self.finished,
            "end_reason": self.end_reason,
            "lines": summary_lines(self.session),
            "game": self.session.game_summary(),
        }


def build_full_game(config_path: Optional[str] = None,
                    config: Optional[dict] = None,
                    config_override: Optional[dict] = None,
                    mock_hand: bool = False,
                    vision_factory: Optional[Callable[[int], Any]] = None,
                    start_stage: int = 1,
                    menu_mode: bool = False,
                    hand_check: Optional[Callable[[int], bool]] = None
                    ) -> FullGameApp:
    cfg = config if config is not None else load_config(
        config_path or (ROOT / "config_full.yaml"))
    if config_override:
        cfg = _deep_merge(cfg, config_override)
    app = FullGameApp(config=cfg, session=Session.new(),
                      plan=FullGamePlan(start_stage), mock_hand=mock_hand,
                      vision_factory=vision_factory, menu_mode=menu_mode,
                      hand_check=hand_check)
    if menu_mode:
        app.start_menu()
    else:
        app.start_at(start_stage)
    return app


def _pump(app: QApplication, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)


def run_selftest(args, cfg: dict) -> int:
    cfg = copy.deepcopy(cfg)
    cfg.setdefault("voice", {})["mode"] = "silent"
    cfg.setdefault("camera", {})["enabled"] = False
    if not args.mock_hand:
        cfg.setdefault("hand", {})["enabled"] = False
    for key in ("stage3", "stage4", "stage5", "stage6"):
        cfg.setdefault(key, {}).setdefault("vision_actions", {})["enabled"] = False
    cfg.setdefault("stage2", {}).setdefault("vision", {})["enabled"] = False

    qapp = QApplication.instance() or QApplication([])
    qapp.setApplicationName("森林小伙伴 · 彩虹野餐 · 六阶段")
    game = build_full_game(config=cfg)
    _pump(qapp, max(0.8, args.wait_s))
    out = Path(args.screenshot or (ROOT / "logs" / "full_start.png"))
    out.parent.mkdir(parents=True, exist_ok=True)
    ok = False
    if game.current_ctx is not None:
        ok = game.current_ctx.window.screenshot(str(out))
    print(f"SELFTEST stage={game.plan.stage_no} "
          f"state={game.current_ctx.controller.machine.state.value} "
          f"screenshot={out} ok={bool(ok)}")
    game.shutdown()
    return 0 if ok else 2


def main(argv=None) -> int:
    load_env_file(ROOT / ".env")
    parser = argparse.ArgumentParser(description="森林小伙伴·彩虹野餐 六阶段")
    parser.add_argument("--config", default=str(ROOT / "config_full.yaml"))
    parser.add_argument("--mock-hand", action="store_true")
    parser.add_argument("--no-hand", action="store_true")
    parser.add_argument("--no-voice", action="store_true")
    parser.add_argument("--start-stage", type=int, choices=(1, 2, 3, 4, 5, 6),
                        default=1)
    parser.add_argument("--no-menu", "--story", dest="no_menu",
                        action="store_true",
                        help="完整流程：跳过总目录，一关接一关，"
                             "每关结束自动进入奖励小游戏")
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--screenshot", default="")
    parser.add_argument("--wait-s", type=float, default=1.1)
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    if args.no_voice:
        cfg.setdefault("voice", {})["enabled"] = False
        cfg["voice"]["mode"] = "silent"
    if args.no_hand:
        cfg.setdefault("hand", {})["enabled"] = False
    if args.fullscreen:
        cfg.setdefault("app", {})["fullscreen"] = True

    if args.selftest:
        return run_selftest(args, cfg)

    if args.fullscreen:
        cfg.setdefault("app", {})["fullscreen"] = True

    # 每关开始前真检测灵巧手：无手/演示模式不拦。
    hand_check: Optional[Callable[[int], bool]] = None
    if (not args.mock_hand
            and bool(cfg_get(cfg, "hand.enabled", True))
            and bool(cfg_get(cfg, "hand.self_check.enabled", True))):
        hand_check = lambda stage_no: run_hand_gate(stage_no, cfg)

    qapp = QApplication.instance() or QApplication([])
    qapp.setApplicationName("森林小伙伴 · 彩虹野餐 · 六阶段")
    game = build_full_game(config=cfg, mock_hand=args.mock_hand,
                           start_stage=args.start_stage,
                           menu_mode=not args.no_menu,
                           hand_check=hand_check)
    code = qapp.exec()
    game.shutdown()
    return int(code)


if __name__ == "__main__":
    sys.exit(main())
