# 阶段一 · 测试与验收报告

- 日期：2026-12-09
- 分支：`stage1`
- 环境：Linux 开发服务器 `agent-dev-01`，Python 3.12.3，PySide6，offscreen
- 范围：阶段一「认识朋友：团团来打招呼」+ 阶段二转场占位

---

## 1. 自动化测试

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests
Ran 162 tests ... OK
```

其中阶段一新增 109 个测试，旧「你好朋友」原型保留 53 个测试（用于复用底座回归）。

| 模块 | 数量 | 覆盖 |
|---|---:|---|
| test_state_machine | 21 | 每个选择/暂停/恢复/停止优先级/8 秒提示只一次/LOOK 循环/重播/帮助/迟到回调 |
| test_controller | 28 | prompt 三模态、字幕先行、休息/停止、H08/H01、ASR 回退、静音、低刺激、日志 |
| test_ui_smoke | 13 | 启动 3 秒、四图卡、点击、休息页、结束页、按键说话、截图、无失败文案 |
| test_prompts | 9 | 每条 prompt 有字幕/语音/动画/手部绑定；只允许 H01/H08；≤12 字；无禁用词 |
| test_asr | 12 | 词表、高/中/低置信度、停止/休息优先、无麦克风/无凭据/识别异常 |
| test_hand | 9 | H01/H08 白名单、假桥接、busy 重试、2 秒超时、断桥静默、休息 stop ≤1 秒 |
| test_stage1_voice | 9 | 资产优先、缓存/在线、静音、重播、休息/停止不发声、silent provider |
| test_events | 7 | 事件 schema、隐私字段丢弃、查看/清空、进度保存 |
| test_acceptance | 1 | 无头完整一轮 25 项检查全过 |

---

## 2. 三轮无头验收

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage1.py --runs 3
汇总：3/3 轮通过
```

每轮 25 项检查，包括：

- 启动 3 秒内出现四个图卡（实测约 0.25s）；
- 8 秒提示只出现一次、不重复；
- 点「你好」→ H01 被假桥接接受；
- 点「休息」→ 4ms 进入安静页、当前语音停止、不再起新声音、桥接 stop 约 0.003s、H08；
- 「继续」回到邀请；
- 「看一看」安静观察 → 继续看/跳过/休息；
- 「跳过」→ 阶段二占位「野餐篮还空着」；
- 「今天到这里」→ 平静结束、保存进度、可「回到开始」；
- 日志无原始音视频字段；机械手只出现 H01/H08；界面无失败/错误文案。

验收明细 JSON：`logs/acceptance_stage1_<时间>.json`（每轮事件 JSONL 同目录）。

---

## 3. 交付截图

`docs/screenshots/`：

| 文件 | 状态 |
|---|---|
| `stage1_invite.png` | 邀请：团团 + 四个图卡 |
| `stage1_hello.png` | 你好回应 +「团团要挥挥手」动作前提示 |
| `stage1_look.png` | 看一看：安静观察 |
| `stage1_rest.png` | 休息中 +「继续 / 今天到这里」 |

另有 M0 骨架截图：`logs/stage1_skeleton.png`（由 `app.py --selftest` 生成）。

---

## 4. 需求覆盖矩阵

| 硬约束/验收点 | 证据 |
|---|---|
| 一个事件驱动三模态（SY-01） | `test_controller.py::test_hello_same_prompt_drives_ui_voice_hand` |
| 停止/休息最高优先级 | `test_state_machine.py::test_stop_has_priority_from_every_state`、`test_controller.py::test_rest_*`、验收「休息 1 秒内 stop」 |
| 休息 1 秒内静音 | `test_controller.py::test_rest_cancels_pending_wave_and_stops_voice`、验收 |
| 任何输入都有触摸回退 | 无 ASR/无手部/无凭据路径均有 controller/UI 测试 |
| 不保存原始媒体 | `test_events.py::test_forbidden_media_fields_are_dropped`、`test_controller.py::test_event_log_has_no_raw_media`、验收 |
| 无失败文案 | `test_prompts.py::test_no_failure_words`、`test_ui_smoke.py::test_no_failure_words_in_ui`、验收 |
| 只允许 H01/H08 | `test_prompts.py::test_only_h01_and_h08_hand_actions`、`test_hand.py::test_only_h01_h08_are_allowed`、验收 |
| 动作超时 2 秒/断桥静默 | `test_hand.py::test_action_timeout_is_silent_and_game_continues`、`test_unreachable_bridge_does_not_raise` |
| ASR 词表/置信度回退 | `test_asr.py`、`test_controller.py::test_asr_*`、`test_ui_smoke.py::test_push_to_talk_*` |
| 无 TTS 凭据只显示字幕 | `test_stage1_voice.py::test_silent_mode_has_no_backend`、验收（voice mode silent） |
| 成人查看/清空日志 | `test_controller.py::test_log_view_and_clear`、UI「日志」入口 |
| 低刺激（动画/图卡/音量） | `ui.reduce_motion`、`ui.reduced_cards`、`test_controller.py::test_reduced_cards` |

---

## 5. 隐私审计

- 事件文件只包含 JSON 结构化字段；`core/events.py` 对 `audio/pcm/frame/image/face/emotion/gaze/score/...`
  字段做丢弃并计数。
- ASR 只在内存中保存 PCM，识别完立即丢弃；日志只写意图/置信度档位/匹配词，不写原始识别文本。
- 不读写任何摄像头画面；阶段一摄像头默认关闭。
- 截图仅作为验收产物保存到 `docs/screenshots/` 和 `logs/`，不进入运行时日志。
- 进度文件只保存 session、选择过的图卡和阶段，不含媒体。

---

## 6. 已知边界

- 真机 L6 的挥手幅度/速度、实体安全区、桥接固件行为需要在 Mac 上按
  `docs/MAC_ACCEPTANCE.md` 手动确认；服务器只验证了假桥接协议与降级路径。
- 服务器没有声卡，TTS 用 silent provider 验收；真实音色/音量在 Mac 上确认。
- 阶段二只有占位页；摄像头道具识别、实体触摸/击掌/握手、自由对话、家长后台均不在阶段一范围。
- Linux 播放后端沿用 macOS 的 `afplay`/`say`；服务器无声卡时不会播放，也不影响游戏。

---

## 7. 提交

- 阶段一主提交：`a965868`（M5 文档与交付，包含 M0–M5 里程碑）
- `STAGE1 DELIVERED` 记录：见 `progress.log`
- 最终文档提交（交付哈希记录）：见 `git log -1`
