# 森林小伙伴的彩虹野餐

> 六阶段温和互动游戏：认识朋友、表达自己、一起探索、轮流合作、我的心情、走进生活。  
> 面向 3–6 岁孤独症儿童的互动与沟通辅助工具；不是答题游戏，不判断孩子“会不会/对不对”。

阶段一「认识朋友」、第二幕「表达自己」保持原有独立入口；阶段三~六与六阶段连续入口
本轮已补齐。所有阶段都可以只用触摸/图卡完成，不依赖语音、摄像头或机械手。

阶段一只做一件事：让孩子知道**这个伙伴会等我、我可以拒绝、我可以重播、我可以随时休息**。
第二幕「表达自己：野餐篮里放什么」已有独立入口 `app_stage2.py`；
六阶段连续流程使用 `app_full.py`，阶段一结尾的独立占位页保持不变。

---

## 1. 快速开始

```bash
# 环境（服务器已建好 .venv）
QT_QPA_PLATFORM=offscreen .venv/bin/python -c "import PySide6, yaml, websockets; print('env ok')"

# 无头自检：启动 → 出现团团和四个图卡 → 截图 → 退出
QT_QPA_PLATFORM=offscreen .venv/bin/python app.py --selftest
# 截图：logs/stage1_skeleton.png

# 正常窗口（有显示器 / Mac）
.venv/bin/python app.py

# 不连真实手部（开发/演示）
.venv/bin/python app.py --mock-hand

# 关闭手部或配音
.venv/bin/python app.py --no-hand
.venv/bin/python app.py --no-voice

# 全屏
.venv/bin/python app.py --fullscreen
```

无显示器、无手部、无摄像头、无麦克风、无 TTS 凭据都能启动；图卡路径照常。

### 1.1 第二幕：野餐篮里放什么（独立入口）

```bash
# 无头自检：空野餐篮 + 团团 + 主卡 → 截图 → 退出
QT_QPA_PLATFORM=offscreen .venv/bin/python app_stage2.py --selftest

# 正常窗口 / 不连机械手 / 关闭配音
.venv/bin/python app_stage2.py
.venv/bin/python app_stage2.py --mock-hand
.venv/bin/python app_stage2.py --no-voice

# 无头三轮验收（假识别器返回小汽车/积木，假桥接只出现 H05/H08）
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage2.py --runs 3
```

- 首屏：空野餐篮 + 标题「野餐篮放什么？」+「放好啦 / 先不放」；
  固定沟通栏「帮助 / 不要 / 休息 / 停止」。
- **右上角实时预览**：显示摄像头画面和本次识别区域（绿色框），
  手部服务没开也会继续显示；把物品放进绿框即可。
- 视觉识别走 OneAPI 的 `gemini-3.8-flash`；启动脚本会自动读取
  项目根目录 `.env`（`ONEAPI_API_KEY` / `ONEAPI_VISION_MODEL`），
  不需要先 `source .env`。识别区域在 `config_stage2.yaml`
  的 `stage2.vision.roi` 调整（默认覆盖画面 5%~95% × 20%~95%）。
- 主路径：孩子把真实玩具/道具放进篮子 → 点「放好啦」（或自动扫描）→
  摄像头识别出中文物品（小汽车、玩偶、积木、手机、水杯……）→
  「你放了小汽车。对吗？」确认 → 篮子出现标签 + 对应台词。
- 识别后 → 继续放 / 够了 / 换一个；够了或先不放 → 转场台词
  → 阶段三占位页「下一站：一起探索」。
- 不要移除当前候选、不追问；帮助显示放大的「放好啦」+ 机械手 H05 张掌；
  休息可继续；停止保存进度并平静结束。
- 语音结果同样先变成确认图卡；低置信度回退图卡。
- 机械手：第一件 H10 OK 手势 + 掌声；第二件 H09 击掌 + 掌声；
  先不放 H11 碰拳；H05/H08 照旧。
- 摄像头识别需要 `ONEAPI_API_KEY` 与可用摄像头；无凭据/无摄像头时静默停用，
  孩子仍可用「先不放」继续。
- 交付说明：[`docs/STAGE2_DELIVERY.md`](docs/STAGE2_DELIVERY.md)；
  截图 `docs/screenshots/stage2_basket|added|help.png`。

### 1.2 阶段三~六（单阶段入口）

```bash
# 无头自检（默认读取 config_full.yaml）
QT_QPA_PLATFORM=offscreen .venv/bin/python app_stages.py --stage 3 --selftest
QT_QPA_PLATFORM=offscreen .venv/bin/python app_stages.py --stage 4 --selftest
QT_QPA_PLATFORM=offscreen .venv/bin/python app_stages.py --stage 5 --selftest
QT_QPA_PLATFORM=offscreen .venv/bin/python app_stages.py --stage 6 --selftest

# 正常窗口 / 不连机械手 / 关闭配音
.venv/bin/python app_stages.py --stage 3
.venv/bin/python app_stages.py --stage 3 --mock-hand
.venv/bin/python app_stages.py --stage 3 --no-voice
```

| 阶段 | 目标 | 主图卡 | 说明 |
|---|---|---|---|
| 三 一起探索 | 森林地图找蓝色野餐布（可换树叶/小兔子） | 我找到了 / 给我提示 / 换一个 | 触摸地图、实体道具、指向确认；非目标探索也中性命名 |
| 四 轮流合作 | 团团先来 → 轮到你，一起布置野餐 | 轮到我 / 轮到团团 / 一起做 / 放好啦 | 默认三个回合，允许跳序、跳过、成人共同完成 |
| 五 我的心情 | 六张状态卡表达需要 | 继续 / 休息 / 帮助 / 换一个 / 不要 / 还不知道 | 不做情绪识别；休息降低动画与声音；帮助可选 T02 掌心安慰 |
| 六 走进生活 | 完整野餐 + 现实延伸 | 幼儿园 / 家里 / 和朋友 / 今天结束 | 汇总前面阶段选择；给成人一句可执行建议 |

### 1.3 六阶段连续入口（带总目录）

```bash
# 无头自检（阶段一开场 + 截图）
QT_QPA_PLATFORM=offscreen .venv/bin/python app_full.py --selftest

# 正常窗口：先到「总目录」，选第 1–6 关
.venv/bin/python app_full.py
.venv/bin/python app_full.py --mock-hand

# 完整流程：第 1 关 → 奖励猜拳 → 第 2 关 → … → 第 6 关 → 结束
.venv/bin/python app_full.py --story
.venv/bin/python app_full.py --story --start-stage 3   # 从第 3 关插队开始

# --no-menu 是 --story 的旧名字，两者等价
.venv/bin/python app_full.py --no-menu --start-stage 3

# 阶段 1→6 连续验收（假桥接 + 假视觉，任一失败退出码非 0）
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_full_game.py --runs 1
```

**总目录与下一关**

- 启动先停在总目录：六张大卡「第 1 关 认识朋友 … 第 6 关 走进生活」，点一关开始。
- 每关右上角都有「目录」按钮，随时回到总目录换关。
- 一关结束不直接跳走：回到总目录，顶部显示「第 N 关完成！」，并出现
  「继续第 N+1 关」和「玩奖励：灵巧手猜拳」两个按钮；也可以直接点其它关卡。
  第 6 关完成后显示「六关都玩过啦」。
- 想一口气走完整故事，用 `--story`：没有目录，一关结束自动进奖励，奖励结束自动进
  下一关，第 6 关奖励结束后整局结束（结束原因 `complete`）。
- 程序化调用 `build_full_game(..., menu_mode=True)` 即总目录模式；
  不传 `menu_mode` 时保持原来的自动 1→6 连播，验收脚本不受影响。

连续流程共用一个 `Session`，携带：篮子食物、找到的物品、布置进度、心情、现实延伸、
跳过记录。`app_full.py` 复用阶段一/二的 `build_stage1` / `build_stage2` 与原有控制器/窗口，
阶段三~六复用 `app_stages.build_stage`，不重写既有阶段。控制器对象支持
`pause()` / `stop()` / `skip()` / `replay_stage(n)`。

### 1.4 每关奖励小游戏「灵巧手猜拳」（web_rps）

**入口与集成**

- 当前默认接入的是网页版灵巧手猜拳（`stages/web_rps_reward.py` + `assets/web_rps/`）：
  摄像头识别孩子手势，本地 9099 服务把团团的手势下发给 L6 左手。
- `--story` 完整流程：每关完成、收好故事状态之后自动进入猜拳；奖励结束/跳过/关闭后，
  再进入下一关或结束。
- 总目录模式：一关完成后出现「玩奖励：灵巧手猜拳」按钮，点开即玩，结束后回目录。
- 由 `config_full.yaml` 的 `reward_games.web_rps.enabled: true` 打开；
  `g01`（旧版屏幕猜拳）默认关闭。两个都关时流程与旧版完全一致。
- 9099 不在线时页面照常打开，只是团团不出手；摄像头不可用时页面自报
  `camera_unavailable` 并正常收尾，不会卡住整局。

**旧版 G01 独立入口**（默认不接入流程）

```bash
# 无头自检：介绍 → 开始 → 一回合 → 截图 → 退出
QT_QPA_PLATFORM=offscreen .venv/bin/python app_reward_g01.py --selftest

# 正常窗口；无摄像头时只用三张大按钮
.venv/bin/python app_reward_g01.py
.venv/bin/python app_reward_g01.py --no-camera --no-hand --no-voice
.venv/bin/python app_reward_g01.py --mock-hand      # 假机械手记录动作

# 端到端验收：假手势序列跑通 石头/剪刀/布/UNKNOWN + 纯触摸兜底
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_g01.py
```

**玩法（1–3 回合，随时可结束）**

1. 开场「我们来玩猜拳吧。」→ 三张手势图标示范（石头/剪刀/布）；
2. 「准备好了吗？我们一起玩。」→ 可配置 3-2-1 倒计时（`countdown_s: 0` 关闭）；
3. 儿童对摄像头做手势，或直接点屏幕上的三张大按钮；
4. 手部关键点先经规则分类器，再过连续 N 帧 + 停留 dwell 的稳定门；
   不确定/遮挡/手不在 ROI/超时都只提示“我没看清，你可以再做一次，也可以点屏幕。”；
5. 机器人从配置池均匀随机出拳，屏幕同时亮出双方手势卡、结果和一颗参与星星；
6. 赢「你赢啦，好厉害！」、平「我们一样，真巧！」、输「我赢啦，再来一次？」；
   每回合都发星星，不因输赢增减，也不会说“你做错了”。

固定沟通栏「帮助 / 不要 / 休息 / 停止」始终可用：休息立即静音并暂停采集/计时，
继续后按剩余时间恢复；停止立即静音并下发 H08 安全归位。

**识别与机械手**

- 规则分类器在 `services/rps_classifier.py`：只用指尖/指节到腕部的距离比、
  手指伸展、指尖间距等归一化几何特征，对尺度、平移、左右手和轻微旋转不敏感；
  手掌侧对镜头、关键点退化/遮挡、置信度不足 → `UNKNOWN`。
  多帧稳定复用 `StableGate` 的思路；单帧识别绝不会让机械手突然运动。
- 机械手只发白名单动作：布 → H05 张掌；石头 → H08 收拳/安全归位；
  剪刀没有对应动作 → 只做共同亮牌动作（H06）并记
  `g01_hand_unavailable(no_scissors_action)`，**不声称机械手摆了剪刀**。
- 默认 `robot_gesture_pool: ["ROCK", "PAPER"]`，机器人只出机械手能真实表达的
  石头/布，保证屏幕、语音、机械手三者一致。若配置把 SCISSORS 加进池子，
  仍按上面的“共同亮牌 + 如实记录”处理。
- 无摄像头/无识别服务 → 自动只走触摸，界面提示「我们用按钮玩」；不伪造识别结果。
  无机械手/动作被拒绝 → 静默降级，游戏照常，日志写 `g01_hand_unavailable`。

**配置（`reward_games.g01`，缺失字段有代码默认值）**

- `enabled`、`rounds`（1–3）、`countdown_s`、`capture_window_s`、`stability_frames`、
  `dwell_ms`、`cooldown_ms`、`roi`、`robot_gesture_pool`、`hand_actions`、
  `voice` / `sound`；
- 三档难度预设 `gentle`（1 回合、无倒计时、采集 18s）、
  `easy`（2 回合、无倒计时、采集 15s）、`standard`（3 回合、3-2-1、采集 12s）；
  切换 `difficulty` 即可，预设只调整回合数/倒计时/采集窗口/示范与提示量，
  不改评分、不扣奖励；
- 事件统一写 `StageEventLog`：`g01_start`、`g01_round_start`、`g01_child_choice`
  （`source=camera|touch`、`gesture`、`stable`）、`g01_unknown`、`g01_robot_choice`、
  `g01_round_result`、`g01_hand_action` / `g01_hand_unavailable`、`g01_end`；
  不保存音视频、不写关键点坐标、不做人脸/情绪推断。

**G01 已知限制**

- 服务器没有真实摄像头和机械手：本轮只做离屏 + 合成关键点序列 + MockHand 验证；
  三种手势在真实距离/光照/手掌朝向上的识别率、机械手实际动作时序，
  必须在 L6 真机环境按 `docs/MAC_ACCEPTANCE.md` 复测，README 不声称真机指标。
- 机械手没有“剪刀”动作，默认不让机器人出剪刀；如产品要求机器人也出剪刀，
  需要硬件侧新增动作后再把 SCISSORS 加入 `robot_gesture_pool`。
- 规则分类器对严重遮挡、手掌完全侧对/背对镜头、戴厚手套等情况会返回 `UNKNOWN`，
  这是预期行为，不是儿童失败。

---

## 2. 孩子看到什么

```text
状态栏（成人小字）：手部 / 配音 / 麦克风 / 摄像头
森林小屋 + 团团（缓慢出现 / 呼吸 / 开心跳）
字幕
┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐
│ 你好 │ │ 击掌 │ │ 跳过 │ │ 休息 │
└──────┘ └──────┘ └──────┘ └──────┘
再说一次   帮助        按住说话        休息   停止
```

- 主图卡 ≥ 220×130、文字 32px；一屏最多 4 个主选项。
- 工具栏「休息 / 停止」始终可达；「再说一次 / 帮助」在邀请与击掌页出现。
- 右上角是成人入口：静音、日志。默认无背景音乐。
- 键盘 1–4 是开发/无障碍备用：1 你好、2 击掌、3 跳过、4 休息；R 重播、H 帮助、Esc 停止。

状态流：

```text
IDLE → S1_APPEAR → S1_INVITE
S1_INVITE → 你好 / 击掌 / 跳过 / 休息 / 帮助
你好 → 回应 → 转场 → 阶段二占位
击掌 → 张掌等待触觉 → 掌声 5 秒 → 转场 → 阶段二占位
击掌 10 秒没碰到 → “可以点图片” → 回退图卡
休息 → PAUSE → 继续（回到邀请） / 今天到这里
停止 → 平静结束页（保存进度）
8 秒无选择 → 只说一次“我在这里。”
```

**优先级**：停止 > 休息 > 安全异常 > 成人暂停/结束 > 普通台词/动画。
休息/停止按下后：立即进入安静页、当前语音中断、机械手立即 stop + H08；普通动画不能阻挡。

---

## 3. 一个事件驱动三模态（V2 SY-01）

`core/prompts.py` 是唯一的台词/动作表。每条 prompt 同时绑定：

- 屏幕字幕 + 动画；
- 团团语音（固定声线 `tuantuan_zh_cn_v1` / 讯飞 `xiaoqi`）；
- 机械手动作（只允许 `None / H01 / H08 / H09`）。

控制器 `stages/stage1.py` 的顺序固定为：**先出字幕/动画 → 语音后到 → 机械手动作**。
测试 `tests/test_controller.py::test_hello_same_prompt_drives_ui_voice_hand` 验证三模态使用同一个
`S1_HELLO_01`。

阶段一的 prompt：

| prompt_id | 屏幕字幕 | 动画 | 手部 |
|---|---|---|---|
| S1_INTRO_01 | 你好，我是团团。 | 出现 | H08 |
| S1_INVITE_01 | 加入野餐小队？ | 图卡淡入 | H08 |
| S1_HELLO_01 | 你好！ | 开心跳 | **H01** |
| S1_HIGHFIVE_CUE_01 | 来击掌吧 | 张掌等待 | **H09** |
| S1_HIGHFIVE_OK_01 | 击掌成功！ | 星星 + 掌声 5 秒 | H08 |
| S1_HIGHFIVE_WAIT_01 | 可以点图片 | 图卡保持 | H08 |
| S1_SKIP_01 | 去看看野餐篮 | 转场 | H08 |
| S1_REST_01 | 休息中 | 静态 | **H08** |
| S1_HINT_01 | 我在这里。 | 轻亮 | 静止 |
| S1_REPEAT_01 | 重播当前字幕 | 轻闪 | 不动作 |
| S1_HELP_01 | 我来告诉你 | 图卡轻亮 | 静止 |
| S1_TRANSITION_01 | 谢谢你陪我 | 转场 | H08 |
| S1_END_01 | 今天到这里 | 平静 | **H08** |
| S1_ASR_RETRY_01 | 没听清，可以点图片 | 图卡保持 | 静止 |
| S2_STUB_01 | 野餐篮还空着 | 占位 | 无 |

休息/停止的台词标记 `voice_on_enter=False`：高优先级要求立即静音，**不再起新声音**，
但屏幕字幕和 H08 照常由同一条 prompt 触发。

---

## 4. 语音

### 4.1 团团说话（TTS）

- 固定声线：讯飞 `xiaoqi`（小琪），语速 45、音高 48、音量低刺激；六阶段不换音色。
- 优先级：`assets/audio/<prompt_id>.mp3|wav` → 讯飞在线合成 + 本地缓存 → macOS `say` → 静默只显示字幕。
- 字幕先出，语音后到；「再说一次」先停当前语音再重播，不叠加。
- 右上角「静音」/ 配置 `voice.playback_volume`；语速/音量/音色都在 `config.yaml`。
- 无凭据时 `Stage1Voice` 自动进入 silent provider，游戏照常。

预生成核心台词（需要讯飞凭据，Mac 上跑）：

```bash
set -a && . ./.env && set +a
.venv/bin/python tools/render_voice.py   # 写入 assets/audio/
```

### 4.2 按键说话（ASR）

- **默认不监听**；只有按住「按住说话」才采集，松开识别，录音只在内存里。
- 词表：`你好 / 击掌 / 拍手 / 跳过 / 不要 / 休息 / 停止 / 再说一次 / 帮助`。
- 高置信度（≥0.80）执行；中置信度（0.50–0.79）高亮候选图卡让成人点选确认；
  低置信度（<0.50）团团说“我没听清，我们也可以点图片”，图卡全保留。
- 停止/休息/不要具有最高优先级；中置信度也按安全方向执行。
- 团团说话时按键会先停 TTS 再开始录音（半双工，避免录进自己的声音）。
- 没有麦克风/没有凭据：麦克风按钮显示「麦克风」但不可用，四张图卡照常。
- Mac 上测真机 ASR 需要额外安装 `sounddevice`（服务器 venv 没有声卡，故意不装）；
  不装时只影响按键说话，不影响 TTS/图卡/手部。

---

## 5. 机械手

所有动作都通过语义动作 ID 白名单调用，游戏逻辑不下发任意关节值：

| 动作 ID | 桥接动作 | 含义/时机 | 要求 |
|---|---|---|---|
| H01 | `wave` | 你好、欢迎 | 低速、小幅、单次 |
| H02/H03/H04 | `point_left/center/right` | 指向左/中/右区域 | 先出屏幕高亮，再小幅指向 |
| H05 | `open_palm` | 轮到你、请选、帮助 | 张掌邀请，不追着孩子 |
| H06 | `retract` | 收回休息 | 动作结束回稳定等待姿态 |
| H07 | `celebrate` | 小幅庆祝（奖励手势） | 不遮挡儿童操作 |
| H08 | `stop` + `rest` | 休息/停止/不要/异常 | 最高优先级，立即回安全位 |
| H09/T01 | `high_five` | 成功节点击掌邀请 | 张掌定格、限力矩、等待轻触 |
| H10 | `ok_sign` | OK 手势（奖励手势） | 非接触、单次 |
| H11 | `thumbs_up` | 竖大拇指（奖励手势） | 非接触、单次 |
| T02 | `comfort_touch` | 掌心安慰位（阶段五可选） | 只由儿童主动选择；需成人开启触摸 |

- 动作前屏幕先出现提示（「团团要挥挥手」/「团团张开手掌」），再下发动作；
  一次播报最多一个主动作，完成后回到稳定等待姿态。
- 动作超时 2 秒；超时静默，不阻断游戏。桥接 busy 时短重试一次；
  休息用取消标记打断重试；桥接断连静默，游戏继续。
- 奖励手势（H10/H11/H07）只在“有意义的参与”节点触发：自主选择、放入道具、
  完成轮流回合、表达需要、与成人共同完成；不是“答对”才奖励。
  同一阶段最多一次、避免连续重复、固定 seed 可复现；硬件不支持时记录
  `reward_gesture_fallback` 并退回 H07/H05/H08，绝不伪造。
- H09/T01：张掌后完全停止再等待；≥2 指连续确认接触 → 掌声 5 秒；10 秒没碰到回退图卡；
  等待期间只接受停止/休息。无软包覆掌面或无法限力矩时，只做屏幕虚拟击掌。
- T02 只在阶段五儿童主动选择“摸摸手”后进入；`parent_mode.touch_enabled` 默认 false，
  未做真机安全验证前不会让机械手接触儿童。
- 触觉数据只记摘要（指数量/峰值/持续时间），不保存压力矩阵；不抓握、不追踪儿童手。

本地假桥接（开发/验收）：

```bash
.venv/bin/python tools/fake_hand_bridge.py --port 8765
# 可选：--busy-once-wave / --silent-wave / --no-touch / --touch-delay 0.6
```

---

## 6. 摄像头、动作识别与安全

- 阶段一默认关闭摄像头；不识别道具、不做人脸/情绪/注视/能力判断。
- 阶段二可识别篮子/托盘里的任意桌面物品（需 `ONEAPI_API_KEY` 与可用摄像头）。
- 阶段三/四可选动作识别（`services/vision_actions.py`，复用同一抓帧/ROI/模型管线）：
  指向左/中/右、放入 ROI、拿起、举手、OK、竖大拇指、张开手掌、无动作/不确定。
  ≥0.80 自动应用；0.50–0.79 出“是这个吗？”确认卡；<0.50 回退图卡；
  连续 2 次同结果才改变状态。
- 动作识别只输出结构化结果，`frame_png` 只在本轮内存中存在，不落盘、不写日志；
  不判断儿童身份、情绪、专注度、能力或“是否配合”。
- 触摸/语音与视觉冲突时不猜：显示“你想选哪个？”并同时给两张图卡。
- 无摄像头/无凭据/请求失败 → 静默停用，图卡路径完整可玩；运行路径绝不编造识别结果。
- 阶段五不做任何情绪识别；阶段六默认不持续开摄像头，不拍摄儿童与同伴。
- `services/safety.py` 保留机械手安全区占位：成人显式开启并注入“手是否靠近安全区”
  判断时，靠近立即 H08 暂停机械手；没有摄像头时恒为安全。
- 唯一允许的实体接触是儿童主动触碰固定掌面的「击掌/摸摸手」（安全条件见第 5 节）；
  不做握手、抓握、追踪；不涉及裸露关节的灵巧手触摸。

### 6.1 本地手部关键点（可选，默认关闭）

`services/hand_landmarker/` 是独立的 MediaPipe sidecar（`ws://127.0.0.1:8766/hand`）；
游戏侧 `services/hand_vision.py` 只负责收发，`services/hand_vision_runtime.py` 按阶段采样，
`services/hand_gesture_rules.py` 做多帧去抖/冷却/区域/远近判定。

- 四道开关同时为真才启用：`camera.enabled`、`parent_mode.hand_hints_enabled`、
  `hand_vision.enabled`、`hand_vision.stage_enabled[当前阶段]`。默认全部关闭，
  关闭时行为与没有这段代码完全一致。
- 手部只做**提前量/加分**：提前提示手在哪、在做什么；永不单独推进状态机。
  击掌只认触觉、物品只认模型/确认卡、心情只认图卡/语音/AAC。
- 阶段一：邀请页等待时挥手（1.2 秒内 3 次方向反转、只认 `open_palm`）→ 走“孩子点你好”
  的同一条路径；同一阶段只回应一次、冷却 8 秒。
- 阶段二：手进篮子只提示并触发一次“看一眼”，不添加物品。
- 阶段三：`point` + 左/中/右只出确认卡，冲突时给两张卡。
- 阶段四：`open_palm` 只高亮“准备好了”；H09 等待中手靠近只轻提示，掌声/成功仍只认触觉。
- 阶段五：`ok`/`thumbs_up` 只提示“你想选哪一张”或选后确认加分，不映射心情。
- 阶段六：默认不采样；成人打开后挥手/靠近只做提前量，真实击掌由成人点“我看到了”。
- 隐私：只绑 `127.0.0.1`；不保存画面/关键点；日志只写 gesture/zone/motion/proximity，
  `landmarks`、`palm_center`、`frame`、`score`、`face`、`emotion` 等字段会被日志层拦截。

```yaml
hand_vision:
  enabled: false
  url: "ws://127.0.0.1:8766/hand"
  stage_enabled: {1: true, 2: true, 3: true, 4: true, 5: true, 6: false}
  stage_hz: {1: 8, 2: 5, 3: 8, 4: 8, 5: 5, 6: 5}
parent_mode:
  hand_hints_enabled: false
```

无摄像头/服务未启动/超时/空结果 → 静默降级；不提示“看不到手”，不影响图卡/机械手。

---

## 7. 日志与隐私

- 结构化事件：`logs/events.jsonl`，一条一行；字段包含 `ts / session_id / stage_id /
  event_type / input_channel / choice_id / prompt_id / hand_action_id / result / error`。
- 事件类型：`session_start/end`、`stage_start/end`、`prompt_shown/repeated`、`choice_selected`、
  `hand_cue/hand_action/hand_action_timeout/hand_unavailable`、`voice_request/stop/suppressed`、
  `asr_started/result/asr_low_confidence/asr_medium_confidence`、`pause/resume/stop`、
  `hint_shown`、`progress_saved`、`log_viewed/log_cleared` 等。
- **不记录**原始摄像头画面、原始麦克风音频、人脸/声纹/情绪/注视/能力分数。
  `core/events.py` 会丢弃 `audio/frame/image/face/emotion/...` 等字段。
- 成人入口「日志」可查看最近 300 条并清空；清空会写一条 `log_cleared` 审计事件。
- 进度文件：`logs/progress.json`，只保存 session、选择过的图卡、停在哪一步，不含媒体。

---

## 8. 配置与低刺激

`config.yaml` 主要字段：

```yaml
stage1:
  appear_ms: 2200          # 出现+自我介绍
  look_ms: 8000            # 安静观察
  hint_ms: 8000            # 无选择轻提示（每次会话一次）
  hand_cue_ms: 600         # 挥手前提示
hand:
  enabled: true
  url: "ws://127.0.0.1:8765/hand"
voice:
  mode: "auto"             # auto / silent
  vcn: "xiaoqi"
  playback_volume: 0.25
voice_input:
  enabled: true
  high_confidence: 0.80
  medium_confidence: 0.50
ui:
  reduce_motion: false     # 关闭动画
  reduced_cards: false     # 主图卡 4 → 2（你好/休息）
camera:
  enabled: false
safety:
  enabled: false
```

环境变量（密钥不写进仓库）：

```bash
export XFYUN_APP_ID=... XFYUN_API_KEY=... XFYUN_API_SECRET=...
export FOREST_HAND_URL=ws://127.0.0.1:8765/hand
export FOREST_HAND_ENABLED=1
export FOREST_VOICE_MODE=silent|auto
export FOREST_VOICE_VOLUME=0.25
export FOREST_REDUCE_MOTION=1
export FOREST_REDUCED_CARDS=1
```

阶段三~六与连续流程使用 `config_full.yaml`（`config_stage2.yaml` 保持兼容）：

```yaml
stage3:
  explore_ms: 45000
  vision_actions:
    enabled: true            # 仍需 camera.enabled 与 ONEAPI_API_KEY
    roi: [0.05, 0.28, 0.90, 0.62]
    high_confidence: 0.80
    medium_confidence: 0.50
    debounce_hits: 2
    conflict_window_s: 6.0
stage4:
  intro_ms: 1400
  tt_turn_ms: 1600
  placed_ms: 2200
reward_gestures:
  enabled: true
  pool: ["H10", "H11", "H07"]
  seed: 20261209
  max_per_stage: 1
parent_mode:
  vision_enabled: true
  hand_enabled: true
  touch_enabled: false       # T02 实体触摸必须实机验证后由成人打开
  asr_enabled: true
```

---

## 9. 目录结构

```text
app.py                     # 阶段一入口（--selftest / --mock-hand / --no-hand / --no-voice / --fullscreen）
app_stage2.py              # 第二幕入口（野餐篮；与阶段一并存）
app_reward_g01.py          # G01 猜拳大挑战独立入口（--selftest / --mock-hand / --no-camera …）
config_stage2.yaml         # 第二幕配置（摄像头识别默认开启）
core/
  config.py                # YAML + 环境变量 + 默认值
  events.py                # 结构化 JSONL + 隐私字段白名单
  reward_game.py           # G01 纯状态机：回合/胜负/话术/事件（可单测）
  prompts.py               # 阶段一台词/动作表（唯一的 prompt_id 源）
  prompts_stage2.py        # 第二幕台词/动作/词表
  session.py               # session_id + 进度
  state_machine.py         # 阶段一纯状态机（不依赖 Qt）
  state_machine_stage2.py  # 第二幕纯状态机（不依赖 Qt）
stages/
  stage1.py                # 阶段一控制器：prompt → 屏幕/语音/手部
  stage2.py                # 第二幕控制器：图卡/确认/篮子/手部
  reward_g01.py            # G01 Qt 控制器：识别稳定门/计时器/语音/机械手
  stage2_stub.py           # 阶段一结尾的阶段二占位（保留）
  base.py                  # Stage 协议（后续阶段接口）
ui/
  main_window.py           # 阶段一固定布局 + 成人入口
  scene.py                 # 森林小屋/团团/野餐篮（QPainter）
  stage2_window.py         # 第二幕固定布局 + 固定沟通栏
  stage2_scene.py          # 野餐篮场景（QPainter）
  reward_window.py         # G01 窗口：三张大按钮 + 双方手势卡 + 沟通栏
  reward_scene.py          # G01 手势卡/倒计时/结果/星星（QPainter）
  cards.py                 # 大图卡（阶段一/第二幕共用）
services/
  tts.py                   # 固定声线/资产/缓存/silent
  asr.py                   # 按键说话 + 词表 + 置信度
  hand.py                  # H01/H08/H09 白名单适配
  hand_stage2.py           # H05/H08 白名单适配
  vision_stage2.py         # 摄像头任意玩具识别（主路径）
  hand_gesture_rules.py    # 连续手部关键点 → 稳定手势/区域/远近（纯逻辑）
  hand_vision_runtime.py   # 按阶段采样、缓存、退避（UI 只读缓存）
  rps_classifier.py        # G01 规则分类器 + 多帧稳定门（纯逻辑）
  safety.py                # 摄像头安全区占位（默认关闭）
tests/                     # 自动化测试（阶段一~六 + G01）
tools/
  acceptance_stage1.py     # 阶段一无头三轮验收
  acceptance_stage2.py     # 第二幕无头三轮验收
  acceptance_g01.py        # G01 端到端验收（假手势序列 + 纯触摸兜底）
  fake_hand_bridge.py      # 本地假手部桥接
  fake_hand_vision.py      # 本地假手部关键点服务（验收用）
  acceptance_handvision.py # 手部关键点无头验收（阶段 1~6）
  fixtures/hand_sequences/ # 手势脚本（挥手/指向/篮子/OK/靠近/G01 猜拳）
  render_voice.py          # 预生成核心台词音频
assets/audio/              # 可选预生成音频（按 prompt_id 命名）
docs/
  STAGE2_DELIVERY.md       # 第二幕运行/验收/限制
  STAGE3_6_MULTIMODAL.md   # 阶段 3–6 与多模态动作识别说明
  MAC_ACCEPTANCE.md        # Mac + L6 真机手动清单
  screenshots/             # 阶段一 4 张 + 第二幕 3 张交付截图
legacy_app.py / game.py / pet_brain.py / ...  # 旧「你好朋友」原型，保留参考，不参与阶段一入口
```

---

## 10. 测试与验收

```bash
# 全部自动化测试（服务器无头）
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests

# 三轮无头验收（触摸完整路径 + 假手部桥接 + 休息/停止优先级）
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage1.py --runs 3

# 第二幕三轮无头验收（首屏→放玩具→识别确认→够了→转场→帮助/休息/停止）
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage2.py --runs 3

# 阶段三~六无头验收（假桥接 + 假视觉，各保存 logs/stageN_acceptance.png）
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage3.py --runs 1
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage4.py --runs 1
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage5.py --runs 1
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage6.py --runs 1

# 手部关键点无头验收（假 WebSocket 服务，手动 tick，覆盖阶段 1~6）
for N in 1 2 3 4 5 6; do
  QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_handvision.py \
    --stage $N --manual-tick \
    --script tools/fixtures/hand_sequences/stage${N}_*.json
done

# 六阶段连续验收（阶段 1→6，任一失败退出码非 0）
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_full_game.py --runs 1

# G01 奖励游戏端到端验收（假手势序列 + 纯触摸兜底；截图写入 docs/screenshots/g01_*.png）
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_g01.py

# 自检截图
QT_QPA_PLATFORM=offscreen .venv/bin/python app.py --selftest
QT_QPA_PLATFORM=offscreen .venv/bin/python app_stage2.py --selftest
QT_QPA_PLATFORM=offscreen .venv/bin/python app_stages.py --stage 3 --selftest
QT_QPA_PLATFORM=offscreen .venv/bin/python app_reward_g01.py --selftest
QT_QPA_PLATFORM=offscreen .venv/bin/python app_full.py --selftest
```

交付截图在 `docs/screenshots/`：

- `stage1_invite.png` 邀请
- `stage1_hello.png` 你好回应（含“团团要挥挥手”提示）
- `stage1_highfive.png` 击掌
- `stage1_rest.png` 休息
- `stage2_basket.png` 第二幕首屏（空野餐篮 + 放好啦/先不放）
- `stage2_added.png` 篮子出现小汽车标签 + 继续放/够了/换一个
- `stage2_help.png` 帮助态（放好啦放大 + H05）

交付说明：`docs/STAGE2_DELIVERY.md`；
真机手动清单：`docs/MAC_ACCEPTANCE.md`。

---

## 11. 已知边界

- 阶段一/二保持独立入口；阶段三~六可用 `app_stages.py --stage N` 单阶段运行，
  六阶段连续流程用 `app_full.py`。
- 阶段三~六的摄像头动作识别、机械手动作、T02 触摸掌面均**未在真机上验证**：
  本轮只在服务器用 offscreen + FakeHandBridge + FakeVision 做模拟验收。
- 阶段二摄像头识别是主路径，需要 `ONEAPI_API_KEY` 与可用摄像头；服务器无摄像头时静默停用，仍可用「先不放」继续。
- 阶段三/四视觉动作识别需要 `ONEAPI_API_KEY` 与可用摄像头；低置信度/无凭据时图卡路径完整可玩。
- 阶段四视觉只确认“物件在野餐布 ROI”，不推断是谁放的、不推断儿童是否理解轮流。
- 阶段五不做情绪识别；六张状态卡只记录儿童的选择。
- 不做握手/抓握、自由对话大模型、家长后台；实体接触仅限儿童主动触碰固定掌面的「击掌/摸摸手」，
  且 T02 默认关闭（`parent_mode.touch_enabled: false`）。
- 机械手动作白名单为 H01–H11、T01、T02；具体桥接是否支持由硬件上报，
  不支持时记录 fallback，屏幕与字幕照常，不伪造动作。
- 语音输入只做按键说话，不持续监听。
- 摄像头默认关闭；阶段六默认不持续开摄像头，安全区暂停需成人显式启用。
- 服务器无显示器/声卡/真实手部/摄像头/麦克风：自动化验收用 offscreen + 假桥接 + silent TTS；
  真实硬件体验必须在 Mac + L6 上按 `docs/MAC_ACCEPTANCE.md` 手动确认。
- Linux 上 `voice.VoiceService` 的播放后端沿用 macOS 的 `afplay`/`say`；服务器没有音频输出，
  因此验收用 silent provider。Mac 上可正常播放讯飞音频/系统语音。
- 旧「你好朋友」原型（`legacy_app.py`、`game.py`、`pet_brain.py`、视觉抓取等）保留为参考，
  不在阶段一入口中调用；相关旧测试仍保留。
- G01 只在离屏 + 合成关键点序列 + MockHand 上验证过；真机摄像头识别率、
  机械手 H05/H08 的动作时序需在 L6 复测。机械手没有剪刀动作，默认机器人只出
  石头/布；如要机器人出剪刀，需先补硬件动作。规则分类器在严重遮挡、
  手掌侧对/背对镜头时返回 `UNKNOWN`，这是设计行为。

---

## 12. 阶段接口与后续

阶段三~六的通用能力：
- `services/vision_actions.py`：儿童游戏动作识别 + 去抖 + 置信度分级；
- `services/reward_gestures.py`：奖励手势池/seed/每阶段一次/不支持时 fallback；
- `stages/game_stage.py`：阶段三~六共用多模态控制器（屏幕/语音/机械手/触摸/ASR/视觉）；
- `core/full_game.py` + `app_full.py`：六阶段连续流程与故事状态汇总。

阶段一、第二幕的控制器保持不变，只在第二幕补强了 H02/H04 指向与奖励手势选择。
新阶段实现同一组控制器方法（`start` / `choose` / `rest` / `stop` / `shutdown`），
即可接入 `app_full.py` 的连续流程。
详见 [`docs/STAGE3_6_MULTIMODAL.md`](docs/STAGE3_6_MULTIMODAL.md)。

---

## 13. 许可

本项目以 **Apache License 2.0** 发布，全文见 [`LICENSE`](LICENSE)，归属声明见 [`NOTICE`](NOTICE)。

- `assets/web_rps/` 来自 dexterous-hand-rps，同样为 Apache License 2.0，保留其原始
  [`LICENSE`](assets/web_rps/LICENSE) 与修改说明；
- 其余第三方组件见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

密钥一律通过环境变量或本地 `.env` 注入，仓库内不含任何真实密钥。
