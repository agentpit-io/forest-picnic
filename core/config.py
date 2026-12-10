"""配置加载：YAML + 环境变量，带安全默认值。

设计原则：
- 缺文件、缺字段都能启动；摄像头默认关闭；
- 密钥只从环境变量读取，不写进日志；
- 配置值只影响“怎么说/怎么动”，不改变安全规则。
"""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any, Dict

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_env_file(path: Any = None) -> int:
    """读取项目根目录的 .env，只补充尚未设置的环境变量。

    视觉模型和语音凭据都从环境变量读取；直接双击/命令行启动 Python 时
    不会自动加载 .env，所以入口脚本先调这里。返回新增的变量数量。
    不覆盖调用者已有的环境变量，避免临时覆盖失效。
    """
    env_path = Path(path) if path else ROOT / ".env"
    if not env_path.is_file():
        return 0
    try:
        lines = env_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return 0
    loaded = 0
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if not key or key in os.environ:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        else:
            # 去掉行尾空格注释（例如 `KEY=value  # 说明`）
            value = value.split(" #", 1)[0].rstrip()
        os.environ[key] = value
        loaded += 1
    return loaded


DEFAULTS: Dict[str, Any] = {
    "app": {
        "title": "森林小伙伴 · 彩虹野餐",
        "fullscreen": False,
    },
    "stage1": {
        "appear_ms": 2200,          # 团团出现 + 自我介绍
        "response_hold_ms": 2500,   # 点「你好」后的回应停留
        "look_ms": 8000,            # 「看一看」的安静观察时间
        "hint_ms": 8000,            # 邀请页无选择后的轻提示
        "help_ms": 3400,            # 帮助台词说完后回到邀请
        "transition_ms": 2600,      # 转场台词停留
        "asr_retry_ms": 2600,       # 没听清提示停留
        "hand_cue_ms": 600,         # 动作前屏幕提示时长
        "hand_timeout_ms": 2000,    # 单次手部动作超时（桥接端配合）
        "rest_silent": True,        # 休息立即静音，不再起新台词
        "stop_silent": True,        # 停止立即静音，不再起新台词
    },
    "hand": {
        "enabled": True,            # 连不上桥接也照常玩
        "required": False,
        "url": "ws://127.0.0.1:8765/hand",
        "timeout_s": 1.0,           # 仅连接超时
        "action_timeout_s": 2.0,    # 动作等待 ack 的超时
        "busy_retry_gap_ms": 250,
        # 每关开始前的真实动作自检（挥手 → 回休息位）：
        # 拿到手部回执才放行；关掉则跳过弹窗，方便无手演示。
        "self_check": {
            "enabled": True,
            "action_timeout_s": 6.0,
        },
    },
    "voice": {
        "enabled": True,
        "mode": "auto",             # auto / silent
        "app_id": "",
        "api_key": "",
        "api_secret": "",
        "vcn": "xiaoqi",
        "fallback_vcn": "xiaoyan",
        "speed": 45,
        "pitch": 48,
        "volume": 50,
        "playback_volume": 0.25,
        "system_voice": "Tingting",
        "system_rate": 150,
        "cache_dir": "voice_cache",
        "assets_dir": "assets/audio",
        "timeout_s": 10,
    },
    "voice_input": {
        "enabled": True,
        "app_id": "",
        "api_key": "",
        "api_secret": "",
        "timeout_s": 8,
        "max_record_s": 6.0,
        "high_confidence": 0.80,
        "medium_confidence": 0.50,
    },
    "logging": {
        "path": "logs/events.jsonl",
        "progress_path": "logs/progress.json",
        "echo": False,
        "max_view_lines": 300,
    },
    "ui": {
        "fullscreen": False,
        "reduce_motion": False,
        "reduced_cards": False,     # 4 张主图卡 → 2 张（你好/休息）
        "volume": 0.25,
    },
    "camera": {
        "enabled": False,           # 阶段一默认关闭
    },
    # 本地手部关键点（MediaPipe sidecar）：默认全部关闭，关闭时行为与现在一致。
    # 有效启用 = camera.enabled AND parent_mode.hand_hints_enabled
    #            AND hand_vision.enabled AND stage_enabled[当前阶段]
    "hand_vision": {
        "enabled": False,
        "url": "ws://127.0.0.1:8766/hand",
        "timeout_s": 0.8,
        "sample_hz": 8,
        "low_power_hz": 4,
        "frame_max_side": 960,
        "jpeg_quality": 80,
        "max_frame_age_ms": 300,
        "stage_enabled": {1: True, 2: True, 3: True, 4: True, 5: True, 6: False},
        "stage_hz": {1: 8, 2: 5, 3: 8, 4: 8, 5: 5, 6: 5},
        "rules": {
            "min_hand_score": 0.60,
            "min_action_score": 0.70,
            "min_gesture_confidence": 0.60,
            "point_confidence": 0.65,
            "ok_confidence": 0.65,
            # 篮子大致区域：覆盖画面中下部，避免玩具只露一半就漏检
            "basket_roi": [0.08, 0.30, 0.84, 0.62],
        },
    },
    "safety": {
        "enabled": False,           # 手靠近安全区暂停的占位，默认关闭
        "zone": "hand_safe_zone",
    },
    "stage2": {
        "stub": False,
        "transition_ms": 2600,      # 转场台词停留
        "asr_retry_ms": 2600,       # 没听清提示停留
        "hand_cue_ms": 600,         # H05 动作前屏幕提示
        "hand_timeout_ms": 2000,
        "rest_silent": True,
        "stop_silent": True,
        # 摄像头道具识别：默认关闭；只有显式打开且环境有 ONEAPI_API_KEY
        # 时才调用视觉模型；无凭据/无摄像头一律回退图卡。
        "vision": {
            "enabled": False,
            "interval_ms": 3000,
            # 归一化 x/y/w/h：几乎覆盖整个桌面（左右 5%~95%，上下 20%~95%），
            # 保证苹果/玩偶等物品完整进入裁剪图；模型提示词会忽略背景。
            "roi": [0.05, 0.20, 0.90, 0.75],
            "high_confidence": 0.80,
            "medium_confidence": 0.50,
            "max_tokens": 80,
        },
    },
    # 阶段三~六：默认全部可离线运行；摄像头动作识别默认关闭。
    "stage3": {
        "transition_ms": 2600,
        "asr_retry_ms": 2600,
        "hand_cue_ms": 600,
        "explore_ms": 45000,
        "vision_actions": {
            "enabled": False,
            "interval_ms": 2500,
            "roi": [0.05, 0.28, 0.90, 0.62],
            "high_confidence": 0.80,
            "medium_confidence": 0.50,
            "debounce_hits": 2,
            "conflict_window_s": 6.0,
            "max_tokens": 100,
        },
    },
    "stage4": {
        "intro_ms": 1400,
        "tt_turn_ms": 1600,
        "placed_ms": 2200,
        "transition_ms": 2600,
        "asr_retry_ms": 2600,
        "hand_cue_ms": 600,
        "vision_actions": {
            "enabled": False,
            "interval_ms": 2500,
            "roi": [0.08, 0.28, 0.84, 0.58],
            "high_confidence": 0.80,
            "medium_confidence": 0.50,
            "debounce_hits": 2,
            "conflict_window_s": 6.0,
            "max_tokens": 100,
        },
    },
    "stage5": {
        "done_ms": 2400,
        "transition_ms": 2600,
        "asr_retry_ms": 2600,
        "hand_cue_ms": 600,
        "highfive_hold_ms": 5000,
        "vision_actions": {"enabled": False, "interval_ms": 0},
    },
    "stage6": {
        "summary_ms": 1800,
        "summary_hold_ms": 2200,
        "scene_ms": 3600,
        "asr_retry_ms": 2600,
        "hand_cue_ms": 600,
        "vision_actions": {"enabled": False, "interval_ms": 0},
    },
    "reward_gestures": {
        "enabled": True,
        "pool": ["H10", "H11", "H07"],
        "seed": 20261209,
        "max_per_stage": 1,
        "avoid_repeat": True,
        "stage2_pool": ["H10"],
    },
    # 每关完成后的奖励小游戏。默认关闭：既有六阶段/阶段一行为完全不变；
    # config_full.yaml 显式打开 G01。其余字段由 core/reward_game.py 的
    # RewardG01Config 兜底（缺配置也能跑，难度预设不会被默认值覆盖）。
    "reward_games": {
        "high_five": {
            "enabled": True,
            "invite_timeout_ms": 10000,   # 招手 10 秒没人碰就回退到点图片
            "applause_ms": 5000,
            "applause_volume": 0.25,
            # 完成判定双通道：触觉或视觉任一成立即可。
            "vision_enabled": True,
            "vision_frames": 3,           # 连续命中帧数，防单帧误判
            "vision_poll_ms": 250,
        },
        "g01": {
            "enabled": False,
        },
    },
    "parent_mode": {
        "vision_enabled": True,
        "hand_enabled": True,
        "hand_hints_enabled": False,   # 家长/老师明确同意才开手部提示
        "touch_enabled": False,
        "asr_enabled": True,
        "tts_enabled": True,
        "reduce_motion": False,
        "allow_adult_notes": True,
    },
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _apply_env(cfg: Dict[str, Any]) -> None:
    """只把密钥类字段从环境变量补进去；不覆盖显式 YAML 值。"""
    voice = cfg.setdefault("voice", {})
    for key, env in (("app_id", "XFYUN_APP_ID"),
                     ("api_key", "XFYUN_API_KEY"),
                     ("api_secret", "XFYUN_API_SECRET")):
        if not voice.get(key):
            voice[key] = os.environ.get(env, "")

    vi = cfg.setdefault("voice_input", {})
    for key, env in (("app_id", "XFYUN_APP_ID"),
                     ("api_key", "XFYUN_API_KEY"),
                     ("api_secret", "XFYUN_API_SECRET")):
        if not vi.get(key):
            vi[key] = os.environ.get(env, "")

    if os.environ.get("FOREST_VOICE_VOLUME"):
        try:
            voice["playback_volume"] = max(
                0.0, min(1.0, float(os.environ["FOREST_VOICE_VOLUME"])))
        except ValueError:
            pass
    if os.environ.get("FOREST_VOICE_MODE"):
        voice["mode"] = os.environ["FOREST_VOICE_MODE"]

    hand = cfg.setdefault("hand", {})
    if os.environ.get("FOREST_HAND_URL"):
        hand["url"] = os.environ["FOREST_HAND_URL"]
    if os.environ.get("FOREST_HAND_ENABLED") is not None:
        hand["enabled"] = os.environ["FOREST_HAND_ENABLED"].lower() not in ("0", "false", "no")

    # 低刺激开关也允许环境变量临时覆盖，便于演示
    ui = cfg.setdefault("ui", {})
    if os.environ.get("FOREST_REDUCE_MOTION"):
        ui["reduce_motion"] = os.environ["FOREST_REDUCE_MOTION"].lower() not in ("0", "false", "no")
    if os.environ.get("FOREST_REDUCED_CARDS"):
        ui["reduced_cards"] = os.environ["FOREST_REDUCED_CARDS"].lower() not in ("0", "false", "no")


def load_config(path: str | os.PathLike | None = None) -> Dict[str, Any]:
    path = Path(path or (ROOT / "config.yaml"))
    data: Dict[str, Any] = {}
    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    cfg = _deep_merge(DEFAULTS, data)
    _apply_env(cfg)
    return cfg


def get(cfg: Dict[str, Any], dotted: str, default=None):
    node: Any = cfg
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def resolve_path(value: str, root: Path = ROOT) -> Path:
    path = Path(value)
    return path if path.is_absolute() else root / path


def redacted(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """给日志/状态栏用的脱敏副本：密钥只显示是否配置。"""
    out = copy.deepcopy(cfg)
    for section in ("voice", "voice_input"):
        node = out.get(section) or {}
        for key in ("app_id", "api_key", "api_secret"):
            if key in node:
                node[key] = "***" if node[key] else ""
    return out
