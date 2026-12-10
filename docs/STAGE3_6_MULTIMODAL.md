# 阶段 3–6 与多模态动作识别说明

> 适用版本：2026-12-09 交付（阶段三~六 + 六阶段连续流程）  
> 代码入口：`app_stages.py`（单阶段）、`app_full.py`（连续流程）

## 1. 能力总览

| 模块 | 文件 | 作用 |
|---|---|---|
| 动作识别 | `services/vision_actions.py` | 复用阶段二抓帧/ROI/模型管线，识别指向、放入、拿起、举手、OK、竖大拇指、张掌 |
| 奖励手势 | `services/reward_gestures.py` | 在“有意义的参与”节点随机选 H10/H11/H07，支持 seed、每阶段一次、避免连续重复、降级 |
| 多模态控制器 | `stages/game_stage.py` | 一条 `prompt_id` 同步屏幕字幕/动画、团团语音、机械手动作、儿童输入 |
| 阶段三 | `core/state_machine_stage3.py`、`core/prompts_stage3.py`、`stages/stage3.py` | 森林地图找野餐布，中性接纳非目标探索 |
| 阶段四 | `core/state_machine_stage4.py`、`core/prompts_stage4.py`、`stages/stage4.py` | 团团先来/轮到你/一起做，三个回合，允许跳序与跳过 |
| 阶段五 | `core/state_machine_stage5.py`、`core/prompts_stage5.py`、`stages/stage5.py` | 六张状态卡表达需要，不做情绪识别 |
| 阶段六 | `core/state_machine_stage6.py`、`core/prompts_stage6.py`、`stages/stage6.py` | 完整野餐 + 现实延伸 + 成人建议 |
| 连续流程 | `core/full_game.py`、`app_full.py` | 阶段 1→6 共用 Session，支持暂停/停止/跳过/重玩单阶段 |

## 2. 统一的同步顺序

每个 `prompt_id` 的播放顺序固定：

1. 状态机切换状态并发 prompt；
2. 屏幕先渲染标题、字幕、动画与图卡；
3. 团团固定声线播报同一条语音（休息/停止不再起新声音）；
4. 同一 prompt 触发最多一个主要机械手动作（先显示「团团张开手掌」等提示，再下发）；
5. 动作完成回到稳定等待姿态；等待儿童触摸/语音/视觉输入。

停止 > 休息 > 不要 > 帮助/奖励。任何奖励手势、动画或掌声都不得覆盖停止/休息。

## 3. 动作识别

### 3.1 输入与输出

`VisionActionRecognizer.detect_once()` 抓取一帧，按 `roi` 裁剪后调用视觉模型；
返回 `VisionActionResult(action, confidence, region, item, roi, frame_png)`。

- `action`：`point_left / point_center / point_right / place_item / pick_up /
  raise_hand / ok_sign / thumbs_up / open_palm / none / uncertain`
- `region`：`left / center / right / tray / blanket / table / unknown`
- `item`：简短中文名词；拒绝人物/人脸/手/表情/情绪等标签
- `frame_png`：仅本轮内存使用，不落盘、不写日志

### 3.2 置信度与去抖

| 置信度 | 行为 |
|---|---|
| ≥ 0.80 | 自动应用（仍需连续 2 次同结果） |
| 0.50–0.79 | 出确认卡「是这个吗？」→ 是 / 换一个 |
| < 0.50 | 不改变状态，记录 fallback，图卡路径继续 |

`ActionDebouncer` 要求连续 `debounce_hits`（默认 2）次同 `(action, region, item)`
才输出；结果变化重新计数；同一稳定结果只触发一次。

### 3.3 与触摸/语音冲突

若最近 6 秒内儿童用触摸/语音选过物品或区域，而视觉给出不同选择，
系统不猜：显示「你想选哪个？」并同时给出两张图卡（例如“树叶 / 野餐布”）。
选择后按普通流程继续。阶段三只把物品选择视为冲突相关，阶段四只把“轮到我/轮到团团/一起做”视为冲突相关。

### 3.4 边界

- 不做人脸身份、情绪、专注度、能力或“是否配合”判断；
- 不保存原始视频/截图；
- 无摄像头/无凭据/请求失败时 `available=False`，图卡路径完整可玩；
- 运行路径绝不返回写死的识别结果；测试用注入 Fake。

## 4. 奖励手势

白名单：H01 挥手、H05 张开邀请、H07 小幅庆祝、H08 安全归位、H09/T01 击掌、
H10 OK、H11 竖大拇指；阶段五另有 T02 掌心安慰位。

触发节点：自主选择、放入道具、完成轮流回合、表达需要、与成人共同完成。
不是“答对”才奖励。

选择规则（`services/reward_gestures.py`）：

- 从配置池与桥接 `supported_actions`、屏幕可表达集合的交集中随机选；
- `seed` 固定时可复现；`max_per_stage` 默认 1；避免连续两次同一手势；
- 池全部不被支持时按 `H07 → H05 → H08` 降级，记录 `reward_gesture_fallback`；
- 无可用动作时记录 `reward_gesture_skipped`，屏幕字幕/动画照常，不伪造动作。

击掌/触摸复用 `hand_worker` 的 `high_five / touch_detected / highfive_result`
与 `services/applause.py`：四指缓慢伸收邀请、静止窗口采样、≥2 指接触、5 秒掌声、
10 秒超时降级图卡；触摸等待期间只接受停止/休息。

## 5. 各阶段要点

### 阶段三 一起探索
- 目标默认「蓝色野餐布」，可换树叶/小兔子；≥2 种目标与 ≥2 类桌面物品。
- 触摸地图、实体道具（视觉放入 ROI）、“我找到了”扫描三条路径。
- 找到非目标物品也说“你发现了树叶”，不判错；找到任意物品、自由探索超时或换一个都可推进。
- 提示先停顿，再由 H02/H03/H04 指向目标区域并高亮。

### 阶段四 轮流合作
- 三个回合：团团先放一角 → 自动轮到孩子 → 孩子/成人共同完成。
- 图卡「轮到我 / 轮到团团 / 一起做 / 放好啦 / 已经很好 / 跳过」。
- 允许抢先、跳序、跳过、成人共同完成，不扣分不报错。
- 视觉只确认“物件在野餐布 ROI”，不推断是谁放的；儿童手进入安全区立即 H08。

### 阶段五 我的心情
- 六张状态卡：我想继续 / 我想休息 / 我需要帮助 / 我想换一个 / 我不喜欢 / 我现在还不知道。
- 不做情绪识别；休息立即降低动画/声音并 H08；帮助可选 T02 掌心安慰。
- 每种选择进入对应路径；“还不知道”不追问；状态卡可随时重新选择。

### 阶段六 走进生活
- 完整野餐场景 + 汇总篮子食物、找到的物品、布置进度、心情。
- 幼儿园 / 家里 / 和朋友 / 今天结束；每个延伸给成人一句可执行建议。
- 随机庆祝手势一次、可选击掌、结束 H08；“今天结束”是完整有效结果。

## 5.1 手部关键点提前量（默认关闭，阶段 3~6）

| 阶段 | 允许信号 | 行为 | 明确不做 |
|---|---|---|---|
| 三 | `point` + 左/中/右 | `propose_found(source="hand_point")` → 确认卡；冲突两张卡 | 不直接 `discover()`、不判错 |
| 四 | `open_palm`；`approach/near/very_near` | 高亮“准备好了”+ `S4_HAND_READY_01`；H09 等待中只记 `highfive_visual_approach` + 轻提示 | 不完成回合、不播掌声、不标记击掌成功 |
| 五 | `ok` / `thumbs_up` | 未选卡：`S5_HAND_CHOOSE_01` + 高亮六卡；选后 2 秒内只记 `hand_confirm_bonus` | 不设置 `mood`、不做情绪推断 |
| 六 | `wave`；`approach/near/very_near` | 挥手 `S6_HAND_WAVE_01` + 可选 H01；靠近邀请 H09（需成人开触摸） | 不选现实场景、视觉不确认成功；成人可 `confirm_real_highfive()` |

实现分层：

- `services/hand_gesture_rules.py`：纯逻辑判定（连续帧 + 持续时间 + 抖动 + 冷却 + 重新武装），
  输出边沿触发的 `HandSignal` 和稳定 `HandState`；可直接注入 `now` 单测。
- `services/hand_vision_runtime.py`：持久摄像头流/按阶段 Hz 采样/缓存/失败退避；
  UI 定时器只 `poll()`，阶段切换只 `set_stage()`，不重建。
- `stages/game_stage.py`：统一限流（每阶段 6 次、每分钟 3 次）与 `hand_vision_signal` 日志；
  子类只实现 `_handle_hand_signal()`。

隐私与降级：只绑 `127.0.0.1`；不保存画面/关键点；日志只写 gesture/zone/motion/proximity；
`landmarks/palm_center/frame/score/face/emotion` 由 `FORBIDDEN_FIELDS` 拦截。
服务/摄像头不可用、超时、空结果 → 无任何手部事件，图卡与机械手路径完全不变。

## 6. 连续流程与会话状态

`core/session.py` 的 `Session.game` 保存：

```text
foods          篮中食物
found_items    阶段三找到的物品
layout         阶段四已放置回合
mood           阶段五心情选择
extension      阶段六现实延伸
skipped        跳过记录
highfive       击掌成功记录
comfort        掌心安慰记录
```

`app_full.FullGameApp` 提供 `pause()`、`stop()`、`skip()`、`replay_stage(n)`；
阶段一/二复用原有 build 与控制器，阶段三~六复用 `app_stages.build_stage`。
`progress_full.json` 是本地进度文件，不含任何媒体或推断。

## 7. 配置与开关

`config_full.yaml` 主要新增：

```yaml
stage3.vision_actions / stage4.vision_actions  # ROI、阈值、去抖、冲突窗口
stage5.vision_actions.enabled: false           # 不做情绪识别
stage6.vision_actions.enabled: false           # 默认不持续开摄像头
reward_gestures: {enabled, pool, seed, max_per_stage}
parent_mode:
  vision_enabled / hand_enabled / touch_enabled / asr_enabled / tts_enabled
```

`parent_mode.touch_enabled` 默认 false：T02 实体触摸必须完成实机安全验证后由成人打开；
关闭时只保留屏幕安慰流程。

## 8. 测试与验收

```bash
# 全部自动化测试
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -p 'test_*.py'

# 单阶段验收
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage3.py --runs 1
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage4.py --runs 1
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage5.py --runs 1
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage6.py --runs 1

# 手部关键点无头验收（阶段 3~6）
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_handvision.py --stage 3 --manual-tick --script tools/fixtures/hand_sequences/stage3_point_left.json
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_handvision.py --stage 4 --manual-tick --script tools/fixtures/hand_sequences/stage4_ready_highfive.json
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_handvision.py --stage 5 --manual-tick --script tools/fixtures/hand_sequences/stage5_ok.json
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_handvision.py --stage 6 --manual-tick --script tools/fixtures/hand_sequences/stage6_wave.json

# 六阶段连续验收
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_full_game.py --runs 1
```

- 每个阶段验收使用 `QT_QPA_PLATFORM=offscreen`、`FakeHandBridge`、`FakeVision`；
  保存 `logs/stageN_acceptance.png`；
- 连续验收打印 ✅ 清单，任一失败退出码非 0；
- 新增测试覆盖：状态机、提示词校验、控制器、UI smoke、视觉动作 Fake、
  奖励手势可复现/不连续重复/不支持时回退、击掌复用、连续流程状态汇总。

## 9. 已知限制（未验证项必须如实标注）

- 真实摄像头、真实机械手、T02 触摸掌面、MediaPipe sidecar：**未验证**。
  本轮在服务器用 offscreen + FakeHandBridge + FakeVision + FakeHandVision 做模拟验收；
  真机步骤见 `docs/MAC_ACCEPTANCE.md` 第 9 节。
- 视觉动作识别的准确率/延迟/光照鲁棒性需要真机测试集评估；本轮只验证管线、
  阈值分级、去抖、冲突确认与降级。
- 桥接是否支持 H02–H07/H10/H11/T02 取决于硬件；未上报时按配置尝试，
  失败只记录 fallback，不伪造。
- 阶段三/四的视觉 ROI、桌面区域与高度需要在现场重新标定。
- 语音输入仍为按键说话、有限词表；不持续监听、不做声纹/情绪分析。
