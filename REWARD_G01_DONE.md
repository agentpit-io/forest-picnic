# 森林小伙伴 · G01「猜拳大挑战」开发完成标记

- 完成日期：2026-12-10
- 分支：`main`
- 提交：`e3b9b24`（功能提交 `b8e653c` + 完成标记 `79ca356` + 难度预设合规修正 `e3b9b24`）

## 交付内容

- **集成**：六阶段 `app_full.py` 的每关完成/收状态/拆窗口之后，先进入 G01；
  结束/跳过/关闭后按原逻辑回总目录（`menu_mode`）或进入下一关/结束。
  `reward_games.g01.enabled=false` 时行为与旧版完全一致。
- **独立入口**：`app_reward_g01.py`，支持 `--selftest`、`--mock-hand`、
  `--no-hand`、`--no-voice`、`--no-camera`、`--fullscreen`。
- **识别**：`services/rps_classifier.py` 用归一化几何规则输出
  ROCK/PAPER/SCISSORS/UNKNOWN；多帧连续 + dwell 才确认；遮挡、手不在 ROI、
  手掌朝向不适合、置信度不足均返回 UNKNOWN。
- **状态机**：`core/reward_game.py`，1–3 回合、平局/胜负话术、每回合参与星星、
  提前结束、三档难度预设、完整事件日志。
- **界面**：`ui/reward_scene.py` + `ui/reward_window.py`，三张大按钮、
  双方手势卡、倒计时、结果条、星星、固定沟通栏（帮助/不要/休息/停止）。
- **机械手**：只发白名单动作；布→H05、石头→H08、剪刀→H06 共同亮牌并记
  `g01_hand_unavailable(no_scissors_action)`；默认机器人只出石头/布，
  保证屏幕/语音/机械手一致。单帧识别不会触发机械手。
- **配置**：`config_full.yaml` 打开 G01；`config.yaml` 保留默认值但关闭；
  `core/config.py` 缺省兜底。
- **验收**：`tools/acceptance_g01.py` + `tools/fixtures/hand_sequences/g01_*.json`。

## 测试与验收结果（均已实际执行）

```text
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests
Ran 459 tests in ~47s
OK
```

- 新增测试 46 个（分类器/稳定门/状态机/UI 冒烟/六阶段集成）。
- 仓库原有测试全部通过；服务器基线实际为 413 个（任务书写 326，按实跑 413 计）。

```text
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_g01.py
ACCEPTANCE_G01 OK 32/32
```

覆盖：石头/剪刀/布/UNKNOWN 摄像头路径；纯触摸、无摄像头、无机械手完整玩完；
屏幕/语音（字幕）/机械手结果一致；停止 H08；事件隐私字段检查。

## 截图（真实生成）

- `docs/screenshots/g01_intro.png`
- `docs/screenshots/g01_round.png`
- `docs/screenshots/g01_result.png`

自检截图：`logs/g01_selftest_intro.png`、`logs/g01_selftest_round.png`、
`logs/g01_selftest_result.png`。

## 已知限制

- 服务器无真实摄像头/机械手：本轮仅离屏 + 合成关键点序列 + MockHand 验证；
  三种手势在真实距离/光照/手掌朝向上的识别率、机械手 H05/H08 时序需在
  L6 真机环境按 `docs/MAC_ACCEPTANCE.md` 复测，不声称真机指标。
- 机械手没有剪刀动作，默认机器人只出石头/布；如产品要求机器人出剪刀，
  需硬件侧新增动作后再把 SCISSORS 加入 `robot_gesture_pool`。
- 规则分类器对严重遮挡、手掌完全侧对/背对镜头、戴厚手套等情况返回 UNKNOWN，
  这是预期行为，不描述为儿童失败。
- 音效开关已进配置，但本轮未接入独立音效资源；语音静音时字幕照常。

## 下一步建议

1. 在 L6 真机采三种手势各 30 次，建立距离/光照/朝向混淆矩阵，回调
   `extend_ratio` / `fold_ratio` / `min_scissors_spread` / `palm_facing_min`。
2. 真机确认 H08/H05 的亮牌时序与屏幕结果同帧（当前同一结果事件驱动）。
3. 如硬件支持剪刀动作，补 `SCISSORS` 专属动作并加入默认出手池。
4. 视需要接入轻量星星音效，并沿用低刺激/静音设置。
