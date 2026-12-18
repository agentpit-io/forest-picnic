# 第 2～6 阶段 · 本地手部关键点接入详细方案

> 适用版本：2026-12-09  
> 目标仓库：`/home/support/work/forest-picnic`，分支 `main`  
> 本文只写方案，不改游戏代码。第 4 章的接口是 M1～M4 实施时的施工图。  
> 新能力：`services/hand_vision.py` + `services/hand_landmarker/`（本机 MediaPipe，21 点，`ws://127.0.0.1:8766/hand`）。

---

## 0. 先说结论

1. **手部关键点只做“提前量”和“加分项”**：提前知道手在哪、在靠近还是在离开、比了什么手势，让屏幕更早给出温和提示；它不替代触摸、语音、图卡，也不单独决定孩子“选了什么/做到了没有”。
2. **默认关闭**：`hand_vision.enabled: false`，并且还要家长模式 `hand_hints_enabled: true`、`camera.enabled: true`、本阶段允许，四件事同时成立才启用。和现在 `camera.enabled` 的低刺激策略一致。
3. **本地、低延迟、隐私友好**：只绑 `127.0.0.1`；不保存画面、不写关键点、不做人脸/情绪/注视/能力判断；手不在画面就完全不提示。
4. **物品识别仍是主路径**：阶段二“篮子里是什么”仍由 `vision_stage2` 的图像模型回答；手部只负责“我看到手进篮子了 → 触发一次看看”，不猜物品。
5. **阶段三指向只出确认卡**：`point` + 掌心 x 只用来把“可能是哪一边”提前告诉屏幕，仍然显示“是这个吗？”，孩子/成人确认后才算找到。
6. **阶段四击掌仍以触觉为唯一成功确认**：视觉只能提前提示“手伸过来了”，不能播放“击掌成功”、不能替代 H09 的触觉判定。
7. **阶段五绝不做情绪识别**：`ok` / `thumbs_up` 只是“我看到了，你想选哪张”的提示，或在孩子已经选完后做一个确认加分；绝不把手势映射成心情。
8. **阶段六默认不开摄像头**：真实世界挥手/击掌只在成人主动开启后做视觉提前量，最终由成人确认，不自动记录孩子与同伴。

---

## 1. 总体架构

### 1.1 为什么要加一个“判定层”

`HandVisionClient.detect_png()` 每次只回答一帧：这一帧里有几只的手、什么手势、掌心在哪、掌心多大。它不知道：

- 这个手势连续出现了几帧，是不是孩子挥手时扫过；
- 手是在靠近镜头还是离开；
- 手在画面左边还是右边，是否在篮子区域里；
- 同一个“张开手掌”在阶段二、四、六分别应该怎么用。

如果每个阶段自己写一套计数、冷却、阈值，很快就会互相打架。所以新增一个**纯逻辑判定层**，把连续帧变成稳定的“手在哪 / 在做什么 / 靠近还是离开”，阶段控制器只消费稳定信号。

### 1.2 三个角色，各管一件事

| 角色 | 文件（拟） | 只做什么 | 不做什么 |
|---|---|---|---|
| 客户端 | `services/hand_vision.py`（已有） | 连本机 WebSocket，发一帧，收 `HandObservation` 列表；失败返回 `None` | 不导入 mediapipe、不取帧、不判断手势含义、不写日志里的画面 |
| 采样运行时 | `services/hand_vision_runtime.py`（新增） | 管摄像头流、按频率取帧、调一次客户端、缓存最新 `HandState`、失败退避 | 不决定游戏状态、不直接发 prompt |
| 判定层 | `services/hand_gesture_rules.py`（新增） | 多帧去抖、冷却、区域、靠近/离开、手势稳定段；输出 `HandSignal` | 不取帧、不连服务、不碰 UI/状态机 |

这样分层的好处：判定层可以纯单测；假服务可以替换客户端；服务没开时运行时静默降级，游戏照常走图卡和机械手。

### 1.3 数据流

```text
摄像头（persistent CameraStream，新增）
        │  一帧 JPEG/PNG（同一 tick 只取一次）
        ▼
HandVisionRuntime.sample_once()
        │  同一帧只调用一次 HandVisionClient.detect_png()
        ▼
HandRuleEngine.update(list[HandObservation], now)
        │  多帧去抖 / 冷却 / 区域 / 尺寸变化
        ▼
HandState（最新稳定状态，加锁缓存）
        │  UI 定时器每 100 ms 读一次，不做 I/O
        ▼
阶段控制器 on_hand_state(state)
        │
        ├─ 非状态性反馈：高亮、字幕提示、自动 request_scan、H01 挥手
        └─ 需要改变游戏状态时：一律走确认卡（或交给触觉/触摸）
```

关键点：

- **一次 tick 只取一帧、只调一次手部服务**。同一帧可以同时给物品识别模型复用（`take_frame(max_age_ms=300)`），不重复开摄像头。
- **阶段切换不重建 runtime**：`app_full.py` 在整局开始时创建一个 runtime，阶段 2→6 一直复用；单阶段入口 `app_stage2.py` / `app_stages.py` 各自创建一个。这样不会每换一幕就重连 WebSocket、重开摄像头。
- **UI 线程只读缓存**：控制器不直接调用 WebSocket，避免界面卡顿；后台线程负责采样。

### 1.4 和现有 `vision_actions` 的主次关系

| 问题 | 主路径 | 手部关键点的角色 |
|---|---|---|
| 篮子里是什么物品 | `vision_stage2` 图像模型 | 只触发“看一眼”，不猜物品 |
| 画面左/中/右有什么 | `vision_actions` 图像模型 | 用 `point` + 掌心 x 做区域提前量，仍出确认卡 |
| 道具是否放到野餐布 | `vision_actions` 的 `place_item` / 状态机 | 只提示“手在目标区附近”，不确认放置 |
| 孩子是否准备好 | 触摸“准备好了”图卡/语音 | `open_palm` 只做高亮和提示，不自动推进 |
| 击掌是否成功 | H09 + 触觉 ≥2 指 + 掌声 5 秒 | 只做“手伸过来了”的提前提示，不确认成功 |
| 孩子的心情 | 状态卡/图卡/语音/AAC | 不做任何情绪推断；`ok`/`thumbs_up` 只做确认加分 |

一句话：**图像模型负责“是什么”，手部关键点负责“手在哪、动没动、快不快”**。两者冲突时，物品身份以模型为准；是否推进以孩子/成人的明确选择为准。

### 1.5 一次取帧、一次调用、多阶段复用

具体做法：

1. `HandVisionRuntime` 持有唯一的 `CameraStream`（持久 `cv2.VideoCapture`，打开一次，按需读帧，不再每帧 `open/release`）。
2. 每个采样 tick：
   - `frame = CameraStream.read_jpeg(quality=80)`；
   - `hands = client.detect_png(frame, timeout_s=0.8)`；
   - `state = judge.update(hands, now=time.monotonic())`；
   - 缓存 `last_frame`、`last_frame_at`、`state`。
3. 阶段控制器要触发物品识别时：
   - 先 `runtime.take_frame(max_age_ms=300)`；
   - 有新鲜帧就传给 `Stage2Vision.scan_once(png=frame)` 或 `VisionActionRecognizer.detect_once(png=frame)`；
   - 没有才走原来的 `CameraService.capture_png()`。
4. 阶段切换只调用 `runtime.set_stage("S3", active=True)`，不重建对象；PAUSE/END 时 `active=False`，采样降到 0。

> 注意：现有 `CameraService.capture_png()` 每次都会打开摄像头、预热 6 帧、再释放，单次约 0.2～0.4 秒，不适合 8 Hz。所以新增持久流 `CameraStream`；原 `capture_png()` 保留不动，保证旧路径零回归。

### 1.6 采样频率建议

| 场景 | 建议频率 | 说明 |
|---|---|---|
| 阶段二 `S2_BASKET / S2_AFTER_ADD / S2_NONE / S2_HELP` | 5 Hz（200 ms） | 只需要知道手有没有进篮子，不需要很细 |
| 阶段三 `S3_EXPLORE / S3_CONFIRM / S3_HELP` | 8 Hz（125 ms） | 指向要 3 帧确认，8 Hz 约 375 ms 稳定 |
| 阶段四 `S4_TURN_CHILD / S4_HELP` | 8 Hz（125 ms） | `open_palm` 准备和击掌靠近 |
| 阶段五 `S5_ASK / S5_HELP / S5_COMFORT` | 5 Hz（200 ms） | 只认 `ok` / `thumbs_up`，默认不采样也行 |
| 阶段六 `S6_CHOOSE / S6_SCENE` | 5 Hz（200 ms） | 默认关闭；成人开启后才采样 |
| `PAUSE / TRANSITION / NEXT / END` | 0 Hz | 立即停，省 CPU，也避免休息时还在看手 |
| 服务启动检查 | 只 ping 一次 | 不取帧、不推理 |

补充：

- 8 Hz 是默认上限；低功耗档 4 Hz，最高不建议超过 10 Hz。
- 自适应退避：连续 3 次超时/异常 → 降到 2 Hz；再连续 3 次 → 本阶段停用，30 秒后重试一次。恢复后从 2 Hz 爬回 8 Hz。
- CPU 保护：如果进程 CPU >85% 持续 10 秒，自动降一档（8→5→4→2）；回到 70% 以下 30 秒再升一档。
- 按实测估算：Mac 双人 640×960 服务约 42 ms/帧，8 Hz 约 34% 单核；Linux 空帧 27 ms，8 Hz 约 22%。加上读帧/编码，整体控制在单核 30%～50%，4 核机器可用。

### 1.7 配置开关与不可用降级

配置示意（三个 yaml 都加同一段，默认关闭）：

```yaml
parent_mode:
  hand_hints_enabled: false     # 家长/老师明确同意才开

camera:
  enabled: true                 # 现有开关，仍要开

hand_vision:
  enabled: false                # 技术总开关，默认关
  url: "ws://127.0.0.1:8766/hand"
  timeout_s: 0.8
  sample_hz: 8
  low_power_hz: 4
  frame_max_side: 960
  jpeg_quality: 80
  max_frame_age_ms: 300
  stage_enabled: {2: true, 3: true, 4: true, 5: true, 6: false}
  stage_hz: {2: 5, 3: 8, 4: 8, 5: 5, 6: 5}
  rules:
    min_hand_score: 0.60
    min_action_score: 0.70
    min_gesture_confidence: 0.60
    point_confidence: 0.65
    ok_confidence: 0.65
    # 其余数值见 2.3 表
```

有效启用条件（四个都为真）：

```text
camera.enabled
and parent_mode.hand_hints_enabled
and hand_vision.enabled
and hand_vision.stage_enabled[当前阶段]
```

不可用/降级顺序：

1. `websockets` 没装、服务没启动、端口不对、超时 → `HandVisionClient` 返回 `None`，runtime 标记 `available=False`；孩子界面不显示任何“摄像头坏了/识别失败”。
2. 摄像头打不开/没权限 → runtime 停止采样，物品识别仍走原来的 `CameraService` 路径；图卡完整可玩。
3. 画面里没有手 → `state.seen=False`，所有规则重置；**不提示“看不到手”**。
4. 手出画 500 ms → 视为无手；正在等待的手势提示 800 ms 内自动撤回，不惩罚、不追问。
5. 连续失败 → 退避/停用；家长状态栏显示“手部提示：关/不可用”，儿童界面不显示。
6. 任何视觉结果都不扣分、不阻止继续、不影响奖励；孩子随时可以休息/停止。

### 1.8 生命周期

```text
app_full / app_stage2 / app_stages 启动
   └─ 读配置，条件满足才创建 HandVisionRuntime
        ├─ ping 服务（成功才继续）
        ├─ 打开 CameraStream（失败则 runtime.available=False）
        └─ 启动采样线程（默认暂停，进入阶段后 set_stage 激活）
阶段进入 → runtime.set_stage(stage_id, active=True)
阶段暂停/转场/结束 → runtime.set_stage(stage_id, active=False)
应用关闭 → runtime.close()：停线程、关摄像头、关 WebSocket
```

---

## 2. 通用交互规则（全部给明确数值）

### 2.1 用哪些字段

只用 `HandObservation` 里这些字段：

| 字段 | 用途 | 备注 |
|---|---|---|
| `score` | 这只手“是不是手”的置信度 | ≥0.60 才算看见；动作要求 ≥0.70 |
| `gesture` | `open_palm / fist / point / victory / three / ok / thumbs_up / unknown` | 只使用 `open_palm / point / ok / thumbs_up`；`fist / victory / three / unknown` 一律忽略 |
| `gesture_confidence` | 手势几何规则的把握程度 | 动作门槛 ≥0.60～0.65 |
| `open_palm` / `fist` | 布尔快捷字段 | `gesture` 为 `unknown` 时可作兜底，但不单独触发动作 |
| `palm_center` | 归一化掌心坐标 `(x, y)`，原点左上 | 用于区域、篮子 ROI、画面边缘保护 |
| `palm_size` | 掌心尺寸，手离镜头越近越大 | 用于靠近/离开、近/远；**必须做基线标定** |
| `landmarks` | 21 点 | 只在运行时内存里用于调试/未来扩展；**不写日志** |
| `handedness` | 左手/右手 | **不用于识别“是谁”**；镜像/侧手时不可靠 |

不看、不推断：人脸、身份、年龄、性别、情绪、注视、专注度、能力、是否配合、是否理解规则。

### 2.2 手势与位置的使用范围

| 阶段 | 允许使用 | 允许的位置/尺寸 | 明确不用 |
|---|---|---|---|
| 二 | 手进入篮子 ROI；`open_palm` 作为“松手”候选；掌心尺寸变小作为“手在收回” | `basket_roi`，`palm_size` 变化 | 不用 `point` 选物品；不用手势猜物品；不用手判断“分享” |
| 三 | `point` + 掌心 x 区域 | 左/中/右三分区；`point` 稳定段 | 不用 `fist`/`victory`/`three`；不用指向单独确认 |
| 四 | `open_palm` 作为“准备好了”；`open_palm + 靠近` 作为击掌提前量 | 游戏 ROI；`palm_size` ≥ 基线 1.25 倍 | 不用视觉确认放置；不用视觉确认击掌 |
| 五 | `ok` / `thumbs_up` 作为“我看到了/选好了”的提示或加分 | 不做区域/尺寸判断 | 不用任何手势推断心情；不用 `fist`/`point` |
| 六 | `open_palm` 挥手（x 往复）+ `open_palm + 靠近` 击掌提前量 | 游戏 ROI；x 往复幅度、尺寸变化 | 不识别孩子/同伴；不自动记录真实活动 |

### 2.3 通用去抖、冷却、超时、误触保护

所有规则都遵循同一套“稳定门”：

```text
稳定门 = 连续 N 帧 AND 持续 ≥ T ms AND 关键量抖动 ≤ J AND 冷却已过
```

默认采样 8 Hz 时，1 帧 = 125 ms；阶段二 5 Hz 时，1 帧 = 200 ms。下面的 N 和 T 同时满足才触发。

| 规则 | 触发条件（全部满足） | 冷却 | 重新武装 | 误触保护 |
|---|---|---|---|---|
| 看见手 `present` | `score ≥ 0.60`，连续 2 帧，持续 ≥200 ms | — | 手消失 500 ms 后重置 | 画面边缘 `x<0.05 / x>0.95 / y<0.05 / y>0.95` 的手只算“看见”，不触发动作 |
| 无手 `absent` | 连续 500 ms 没有满足 `present` 的手 | — | 再次看见手 | 不提示、不追问、不惩罚 |
| 主手选择 | 多手里 `score` 最高；若第二高与最高差 `<0.10` 且两人在不同区域 → `ambiguous` | — | 差值 ≥0.10 或只剩一只手 | `ambiguous` 时只记录，不触发任何动作/提示 |
| 区域 `zone` | 掌心 x 落在同一区，连续 3 帧，持续 ≥250 ms，窗口内 x 抖动 ≤0.04 | 3 秒/区 | 连续 3 帧离开该区或 500 ms 无手 | 区域边界加 0.02 滞回：进入左区 `<0.38`，退出左区 `>0.40`；右区对称 |
| `point` 指向 | `gesture=="point"`，`gesture_confidence ≥0.65`，`score ≥0.70`，连续 3 帧，持续 ≥250 ms，区域稳定，窗口内 x 移动 ≤0.06 | 3 秒/区 | 连续 3 帧不是 `point`，或换区，或 500 ms 无手 | 指向时手快速扫过（x 移动 >0.06）不算；低置信不算；侧手 `unknown` 不算 |
| `open_palm` 准备 | `gesture=="open_palm"`，`gesture_confidence ≥0.60`，`score ≥0.70`，连续 4 帧，持续 ≥400 ms，掌心移动 ≤0.03 | 5 秒 | 连续 3 帧不是 `open_palm` 或 500 ms 无手 | 只在“轮到孩子/帮助”状态生效；转场/暂停/团团回合不生效 |
| `ok` / `thumbs_up` | 对应手势，`gesture_confidence ≥0.65`，`score ≥0.70`，连续 4 帧，持续 ≥400 ms | 5 秒 | 连续 3 帧手势变化或 500 ms 无手 | 只作为提示/加分；不映射成心情；每阶段最多 2 次 |
| 挥手 `wave` | `gesture=="open_palm"`，1.2 秒窗口内掌心 x 方向反转 ≥3 次，单次幅度 ≥0.03，连续 5 帧，持续 ≥600 ms | 8 秒 | 停止挥手 1 秒 | 走路/伸手拿东西的单调移动不算；只在阶段六成人开启后生效 |
| 手进篮子 `basket_enter` | 掌心中心在 `basket_roi` 内，`score ≥0.70`，连续 3 帧，持续 ≥250 ms | 8 秒 | 连续 5 帧在 ROI 外，或 500 ms 无手 | 只在阶段二篮子状态生效；只触发“看一眼”，不添加物品 |
| 手出篮子 `basket_exit` | 已进入后，连续 2 帧在 ROI 外，或 400 ms 无手 | 与进入共用 | 下次进入重新武装 | 用于安排“手离开后再看一眼”，避免手挡住物品 |
| 靠近 `approach` | 800 ms 窗口内 `palm_size` 增加 ≥18%，且绝对增加 ≥0.012，连续 2 帧确认 | 3 秒 | 尺寸回落到基线 ±10% | 必须已有基线；手在画面边缘不算；只在阶段四/六使用 |
| 离开 `retreat` | 800 ms 窗口内 `palm_size` 减少 ≥15%，且绝对减少 ≥0.010，连续 2 帧确认 | 3 秒 | 尺寸回到基线 ±10% | 同上 |
| 近 `near` | `palm_size ≥ 1.25 × baseline`，连续 3 帧 | — | 降到 `<1.15 × baseline` 才退出 | 进入/退出用不同阈值，防止抖动 |
| 很近 `very_near` | `palm_size ≥ 1.45 × baseline`，连续 3 帧 | — | 降到 `<1.30 × baseline` 才退出 | 只用于击掌提前量，不作为成功确认 |
| 远 `far` | `palm_size ≤ 0.85 × baseline`，连续 3 帧 | — | 回到 `>0.95 × baseline` 才退出 | 只用于日志/提示，不触发游戏动作 |
| 基线 `baseline` | 手稳定 1.5 秒（掌心移动 ≤0.02，尺寸波动 ≤8%），取中位数；之后 `alpha=0.10` 缓慢更新 | — | 无手 >5 秒或尺寸变化 >30%/10 秒 → 重新标定 | 只接受 `0.04 ≤ palm_size ≤ 0.20` 的样本；超出视为太近/太远，不更新基线 |

补充数值：

- 动作统一要求 `score ≥ 0.70`；仅“看见手”允许 0.60。
- 手势统一要求 `gesture_confidence ≥ 0.60`；`point`/`ok`/`thumbs_up` 要求 ≥0.65。
- 单阶段手部提示总限额：**每分钟最多 3 次、每阶段最多 6 次**（只对语音/字幕提示计数；高亮和日志不计）。超过后只高亮/记录，不再说话，避免过度刺激。
- 同一信号冷却期内重复出现只更新日志计数，不重复提示。
- 所有确认卡 10 秒无选择 → 回到主提示，不判失败，不重复追问。
- 手部触发的提示优先级低于“停止/休息/不要”；这三类意图出现时立即取消手部提示和采样。

### 2.4 掌心尺寸怎么换算成“靠近/离开”

`palm_size` 是腕部到四个掌指关节的平均距离，已经按画面宽高比校正；同一台摄像头、同一个孩子，手离镜头越近数值越大。但它**不是绝对距离**，不同摄像头、分辨率、孩子身高、坐姿都会变，所以不能写死一个数。

推荐做法：

1. **先标定基线**：孩子正常坐在游戏位置，把手放在桌面游戏区 1.5 秒不动，记录 `baseline` 中位数。
2. **再标定“近”**：让孩子把手伸到击掌位置（离镜头约 0.4～0.5 m）1.5 秒，记录 `near_ref`。
3. 运行时用比例判断：
   - 近：`palm_size ≥ 1.25 × baseline`；
   - 很近：`≥ 1.45 × baseline`；
   - 远：`≤ 0.85 × baseline`；
   - 靠近：800 ms 内从基线附近涨到 ≥1.18 倍，且绝对增量 ≥0.012；
   - 离开：800 ms 内跌回 ≤0.85 倍，且绝对减量 ≥0.010。
4. 如果没有标定，临时兜底（只用于 640×480/720p 正面摄像头，且必须尽快标定）：
   - 正常：0.07～0.11；
   - 近：≥0.11；
   - 很近：≥0.14；
   - 远：≤0.07。
5. 标定办法（建议做成 `tools/hand_calibrate.py`）：
   - 终端实时打印 `palm_size / x / y / gesture`；
   - 成人按提示分别保持“正常坐姿”和“击掌位置”各 2 秒；
   - 工具输出建议 YAML：`baseline`、`near_ref`、`near_enter_ratio`、`near_exit_ratio`；
   - 换摄像头、换房间、换桌子高度后重新跑一次。
6. 差异说明：同一距离下，广角镜头 `palm_size` 偏小，长焦偏大；分辨率变化由归一化抵消一部分，但宽高比仍会影响。**比例法 + 现场标定**比绝对阈值稳。

### 2.5 多手、侧手、逆光、手出画

| 情况 | 判定 | 处理 |
|---|---|---|
| 画面里两只手，分数接近且在不同区域 | `ambiguous` | 只记录，不触发动作；不猜“是哪只手/哪个人” |
| 两只手，一只明显更清楚 | 选最高 `score` 为主手 | 只用主手；另一只手不参与规则 |
| 侧手/手背对镜头 | `gesture` 常为 `unknown` | 不触发手势动作；仍可用于“手在篮子区域”这种位置规则（要求 `score`） |
| 逆光/昏暗 | `score` 低或手时有时无 | 低于 0.60 视为没看见；不提示；连续失败记录一次 `hand_vision_low_quality` 给成人 |
| 手出画 | 500 ms 无 `present` | 重置所有规则；撤回未完成提示；不判失败 |
| 手离镜头太近（出画/巨大） | `palm_size >0.25` 或关键点贴边 | 只算“看见”，不算靠近；不触发动作 |
| 手在画面边缘 | `x<0.05 / x>0.95 / y<0.05 / y>0.95` | 只算“看见”，不算区域/手势；避免半只手误触 |
| 多人入镜 | 不识别身份 | 只取最高分手；两人分数接近时 `ambiguous`；绝不记录“谁是谁” |

### 2.6 和触摸、语音、图卡冲突时以谁为准

沿用现有原则：**不猜，给确认卡**。

优先级从高到低：

```text
停止 > 休息 > 不要
> 孩子/成人的触摸或语音明确选择
> 图像模型识别出的物品身份
> 手部关键点的区域/手势提前量
```

具体：

1. 手部信号与最近 6 秒内的触摸/语音选择**一致**：视为确认，不再重复出卡；记录 `hand_confirmed_by`。
2. 手部信号与最近 6 秒内的触摸/语音选择**不一致**：不自动改状态；显示现有“我看到两个不一样的想法。你想选哪个？”并同时给两张图卡（`_show_clarify`）。
3. 手部信号与图像模型冲突：物品身份以模型为准；手部只保留“区域/靠近”的描述，不覆盖物品名。
4. 手部信号与“停止/休息/不要”冲突：立即停止手部提示、停止采样、执行停止/休息；手部不得覆盖高优先级意图。
5. 手部信号本身**永远不能单独完成**：添加物品、确认找到、完成放置、击掌成功、选择心情、选择现实延伸，都必须再经过触摸/语音/触觉/成人确认。
6. 手部信号可以单独做的只有非状态性反馈：高亮、字幕提示、自动触发一次“看看”、H01 挥手、记录日志。

### 2.7 安全与隐私红线

必须做到：

- 只监听 `127.0.0.1`，不暴露局域网/公网；不接受远程连接。
- 不保存原始画面、不保存视频、不保存截图；帧只在内存里解码一次，返回关键点后丢弃。
- 不把 `landmarks`、`palm_center` 原始坐标、`frame_png` 写进日志/进度文件。
- 日志只写：`hand_present`、`gesture`、`zone`、`motion`、`proximity`、`signal`、`confidence_bucket`、`source="hand_vision"`。
- 字段名不要用 `score`（现有 `FORBIDDEN_FIELDS` 会拦截）；用 `hand_score` / `gesture_confidence`。
- 不做人脸、身份、年龄、性别、情绪、注视、专注度、能力、是否配合、是否理解的判断。
- 不根据手部动作给孩子打分、排名、贴标签；不生成“参与度/情绪/能力”报告。
- 手不在画面就不提示；不反复说“把手伸出来”“看这里”。
- 视觉失败绝不扣分、绝不阻止继续、绝不影响奖励；孩子随时可以休息/停止。
- 家长模式可一键关闭；关闭后运行时立即停采样、关摄像头流、清空缓存状态。

### 2.8 低刺激限额

- 每阶段手部语音/字幕提示 ≤6 次；每分钟 ≤3 次。
- 同一手势/区域 3～8 秒冷却（见 2.3 表）。
- 不用突发音效、蜂鸣、连续奖励音；手部提示只复用现有温和语音/字幕。
- 阶段五休息、阶段二/三/四/六暂停时立即停采样；不在休息时继续“看手”。
- 手部提示不覆盖主提示超过 2.6 秒（沿用 `asr_retry_ms` 的恢复节奏）。

---

## 3. 阶段 2～6 逐阶段设计

> 下面每条“台词”都可以直接进对应 `core/prompts_stageN.py` 的 `PROMPTS` 表。新增 prompt 一律标 `transient`（临时提示，2.6 秒后恢复主提示），不改变状态机。

### 3.0 阶段一｜挥手回应（新增）

> 本节是 2026-12-09 开发补充：手部关键点第一次进入阶段一，只做“挥手 = 你好”的
> 同一条路径，不新增任何台词分支。

#### 生效状态

- 只在阶段一 `S1_INVITE`（团团问完“你愿意和我一起玩吗”、四张图卡已出现、
  孩子还没选）等待状态生效。
- 进入 `S1_APPEAR / S1_HELLO / S1_HIGHFIVE / S1_HELP / S1_TRANSITION /
  S1_PAUSE / S1_END / S2_STUB` 一律不触发。

#### 识别规则（复用 2.3 通用挥手）

- `gesture == "open_palm"`，`gesture_confidence ≥ 0.60`，`score ≥ 0.70`；
- 1.2 秒窗口内掌心 x 方向反转 ≥ 3 次，单次幅度 ≥ 0.03；
- 连续 5 帧，持续 ≥ 600 ms；
- 画面边缘（x/y 5% 内）或 `palm_size > 0.25` 只算“看见”，不触发；
- `fist / point / victory / three / unknown` 一律不认。

#### 触发路径

- 复用“孩子点了「你好」”的同一条路径：`controller.choose("hello", channel="hand")`
  → `Stage1Machine._hello()` → 同一个 `S1_HELLO_01` prompt、同一句语音、同一个 H01 挥手。
- 不新增 prompt、不改状态机、不新增机械手动作。
- 图卡保留；孩子仍可点「看一看 / 跳过 / 休息 / 帮助」，语音/触摸优先。

#### 防误触

- 同一阶段只回应一次（`_wave_responded`）。
- 8 秒冷却（`_wave_cooldown_until`）；冷却内再次挥手只记录、不回应。
- 孩子已用触摸/语音做过主选择（hello/highfive/skip）后不再触发。
- 手部服务不可用、超时、`hands=None`、空结果、`seen=False`、`ambiguous` →
  什么都不发生，不提示、不追问。
- 家长关闭 `hand_hints_enabled` 或 `hand_vision.enabled=false` → 与现在完全一致。

#### 事件日志

- `hand_wave_greeting`：只写 `gesture`、`zone`、`source="hand_vision"`；
- 不写画面、关键点、掌心坐标、置信度分数或任何身份/情绪推断。

#### 配置

- 跟随 `hand_vision.enabled` 总开关；`stage_enabled[1]` 默认 true。
- 采样 8 Hz；阶段一默认只在该等待状态采样，进入其他状态立即停。

#### 验收点

1. 假服务回放挥手序列 → 恰好一次 `hand_wave_greeting`；状态进入 `S1_HELLO`，
   屏幕/语音/H01 与点「你好」完全一致。
2. 同一次等待里再挥手 → 不重复回应（同一阶段一次）。
3. 8 秒冷却内人为重置“只回应一次”标记 → 仍不回应；冷却结束后才可再次触发。
4. 孩子先点「你好」再挥手 → 不再回应。
5. 服务关闭/超时/空结果 → 邀请页、图卡、事件日志零变化。
6. 只认 `open_palm`；`fist` 等手势不触发。

---

### 3.1 阶段二｜表达自己：野餐篮里放什么

#### 场景目标

给孩子一个真实、有意义的选择：篮子里放什么、先放什么、要不要帮助、要不要先不放。重点是“表达选择、拒绝、求助、休息都有效”，不是识别准确率。

#### 现有主路径（保持不变）

1. 屏幕出现空野餐篮，图卡“放好啦 / 先不放”。
2. 孩子把实体玩具放进篮子，点“放好啦”。
3. `Stage2Vision.scan_once()` 抓一帧、裁剪 `stage2.vision.roi`、交给图像模型。
4. 高/中置信度 → `propose_confirm(item)` 出确认卡“是这个吗？”；低置信度 → 回退图卡。
5. 确认后加入篮子；第一件给奖励手势 + 5 秒低音量掌声；第二件邀请 H09 击掌（触觉确认后才掌声）。

**手部接入不改变这条主路径**：物品名仍来自模型，加入篮子仍要确认卡。

#### 新增视觉规则

只在 `S2_BASKET / S2_AFTER_ADD / S2_NONE / S2_HELP` 生效，5 Hz 采样。

1. **手进篮子**
   - 掌心中心进入 `basket_roi`（默认沿用 `stage2.vision.roi`：`[0.18, 0.45, 0.50, 0.45]`，可单独配置 `hand_vision.rules.basket_roi`）；
   - `score ≥0.70`，连续 3 帧，持续 ≥250 ms；
   - 触发一次 `basket_enter`：屏幕轻提示“我看到你的手在篮子这里”，**不说“放进去了”**；同时开始“等手离开”计时。
2. **放入候选（只用于触发看一眼）**
   - 进入后 1.5 秒内出现以下任一：
     - `open_palm` 稳定 2 帧（像松手）；
     - `palm_size` 比进入时减少 ≥10%（手在收回）；
     - 手离开 ROI（`basket_exit`）。
   - 满足后延迟 300 ms（让物品露出来），调用一次 `request_scan(channel="hand")`。
   - 自动 scan 受 `_vision_scanning` 保护，同一时间只跑一次；每 8 秒最多一次；每阶段最多 6 次。
3. **不触发的情况**
   - 手一直在篮子里 >3 秒：不自动 scan（手挡住物品），只保留轻提示；孩子仍可点“放好啦”。
   - 手只是从篮子旁边经过、没停留 3 帧：不触发。
   - 服务不可用/无手：不触发，不提示，图卡照常。
4. **和现有 scan 的关系**
   - 手部只负责“提前触发一次看”，结果仍进 `on_vision_result`；高/中置信度仍出确认卡，低置信度仍回退。
   - 如果孩子已经点了“放好啦”正在 scan，手的触发直接跳过。

#### 台词（可直接进 prompts 表）

新增：

```python
S2_HAND_IN_01 = "S2_HAND_IN_01"

PROMPTS[S2_HAND_IN_01] = Prompt(
    prompt_id=S2_HAND_IN_01,
    voice_text="我看到你的手在篮子这里。放稳一点，我来看看。",
    subtitle="我看到啦",
    animation="basket_wait",
    options=PRIMARY_CHOICES,
    title="野餐篮放什么？",
)
```

复用现有：

| 时点 | prompt | 台词 |
|---|---|---|
| 手进篮子 | 新增 `S2_HAND_IN_01`（transient） | “我看到你的手在篮子这里。放稳一点，我来看看。” |
| 自动看一眼 | 现有 `S2_LOOK_01` | “我看看篮子里有什么。” |
| 识别成功 | 现有 `S2_APPLE_01` / `S2_BANANA_01` / `S2_COOKIE_01` / `S2_ITEM_ADDED_01` | “苹果放进篮子里啦。”等 |
| 中置信度 | 现有 `S2_CONFIRM_*` | “是这个吗？” |
| 识别失败 | 现有 `S2_SCAN_RETRY_01` / `S2_VISION_FALLBACK_01` | “把玩具放稳一点，再点放好啦。” |
| 先不放 | 现有 `S2_NONE_01` | “可以，我们等一会儿。” |

#### 交互流程

```text
孩子把玩具放进篮子
   ├─ 手部：进入 ROI → 轻提示 + 等手离开 → 自动 scan
   └─ 触摸：点「放好啦」→ 立即 scan
        ↓
图像模型给 item + confidence
   ├─ 高/中：确认卡「是这个吗？」→ 是/换一个
   └─ 低/无：回退图卡，孩子可再放/点图卡/先不放
        ↓
确认后加入篮子；第一件奖励 + 掌声；第二件 H09 击掌（触觉确认）
```

#### 机械手动作

- 不因手部信号新增任何机械手动作。
- 第一件成功：现有奖励手势（默认 H10）。
- 第二件成功：H09 张掌邀请；触觉确认后掌声 5 秒 + H08 归位；10 秒无接触回退图卡（沿用现有）。
- 选择“不要/休息/停止”：H08，不做庆祝。

#### 转场

篮子至少一件，或“先不放/跳过” → 现有 `S2_TRANSITION_01` → 阶段三。

#### 验收点

1. 手进入篮子 3 帧 → 事件日志恰好一条 `hand_vision_signal(signal=basket_enter)`；屏幕出现一次 `S2_HAND_IN_01`；不添加任何物品。
2. 手在 1.5 秒内离开 → 自动触发一次 scan；`stage2_scan_requested.input_channel="hand"`；同一时间不重复 scan。
3. 模型返回高置信度“小汽车” → 仍出确认卡；确认后加入；不确认不加入。
4. 手一直放在篮子里 5 秒 → 不自动 scan，不重复提示。
5. 手在篮子旁边经过（<3 帧）→ 不触发。
6. 手部服务关闭/超时 → 无 `hand_vision_signal`，`S2_START_01` 和图卡路径完全不变。
7. 连续两次手进篮子间隔 <8 秒 → 第二次不触发（冷却）。
8. 触摸“放好啦”与手部自动 scan 同时发生 → 只 scan 一次。

#### 视觉能看到也绝不做

- 不根据手的形状/大小猜“拿的是苹果还是香蕉”。
- 不根据手进篮子判断“孩子愿意分享/主动/配合”。
- 不在确认前说“你放进去了”。
- 不因为手没进篮子就提示“把手放进去”或“再试一次”。
- 不因为视觉失败而阻止“先不放/帮助/休息”。

---

### 3.2 阶段三｜一起探索：森林里找一找

#### 场景目标

孩子和团团一起发现物品，分享一个有趣的观察焦点。重点是共同探索，不是速度竞赛，也不是视觉注意力测试。

#### 现有主路径（保持不变）

- 触摸地图物品、实体道具、指向后成人点“确认”三条路径都能找到物品。
- 找到目标说“你发现了蓝色野餐布！”；找到别的物品也用中性语言命名，不判错。
- 视觉模型 `vision_actions` 识别 `point_left/center/right`、物品、区域；高置信度仍连续 2 次去抖，中置信度出确认卡。

#### 新增视觉规则

只在 `S3_EXPLORE / S3_CONFIRM / S3_HELP` 生效，8 Hz 采样。

1. **指向区域**
   - `gesture=="point"`，`gesture_confidence ≥0.65`，`score ≥0.70`；
   - 连续 3 帧，持续 ≥250 ms；
   - 窗口内掌心 x 移动 ≤0.06，区域不跳变；
   - 按掌心 x 分区：`x<0.38` 左，`0.38≤x≤0.62` 中，`x>0.62` 右（边界 0.02 滞回）。
2. **区域 → 候选物品**
   - 现有 `TARGETS` 的区域映射：左→树叶，中→野餐布，右→小兔子；
   - 如果该物品已经找到 → 复用 `S3_ALREADY_01`，不重复确认；
   - 如果指向的是非当前目标 → 仍作为“发现别的物品”候选，确认后走 `S3_FOUND_OTHER_01`，不判错。
3. **仍给确认卡**
   - 调用 `machine.propose_found(candidate, source="hand_point")` → 现有 `S3_CONFIRM_01`（“是这个吗？”）→ 是/换一个；
   - 手部信号本身不调用 `discover()`，不直接进入 `S3_FOUND`。
4. **冲突**
   - 最近 6 秒内触摸/语音选了另一个区域/物品 → `_show_clarify(最近选择, hand候选)`，显示“我看到两个不一样的想法。你想选哪个？”并给两张卡；
   - 孩子选哪个就按哪个继续。
5. **退出**
   - 确认卡出现后，手部规则暂停，直到卡被“是/换一个”解决；解决后 2 秒重新武装。
   - 10 秒无选择 → 恢复主提示，不判失败；手可以再次指向。
   - 指向后手放下/出画 → 已出的确认卡保留 10 秒，不追着孩子问。

#### 台词（可直接进 prompts 表）

新增（可选，用来替代通用确认卡的“你指的这一边”）：

```python
S3_HAND_CONFIRM_01 = "S3_HAND_CONFIRM_01"

PROMPTS[S3_HAND_CONFIRM_01] = Prompt(
    prompt_id=S3_HAND_CONFIRM_01,
    voice_text="你指的这一边。是这个吗？",
    subtitle="是这个吗？",
    animation="map_in",
    options=CONFIRM_CHOICES,
    title="一起找一找",
)
```

> 若不想新增 prompt，直接复用现有 `S3_CONFIRM_01` 也可以；M2 默认复用，减少改动。

复用现有：

| 时点 | prompt | 台词 |
|---|---|---|
| 指向后确认 | `S3_CONFIRM_01`（默认）或新增 `S3_HAND_CONFIRM_01` | “是这个吗？” / “你指的这一边。是这个吗？” |
| 确认找到目标 | `S3_FOUND_TARGET_01` | “你发现了蓝色野餐布！” |
| 确认找到其他 | `S3_FOUND_OTHER_01` | “你发现了树叶。树叶也很漂亮。” |
| 已找到 | `S3_ALREADY_01` | “这个我们已经找到啦。” |
| 冲突 | `S3_CLARIFY_01` | “我看到两个不一样的想法。你想选哪个？” |
| 低置信/无手 | 无提示 | 保持主提示，图卡照常 |

#### 交互流程

```text
孩子用食指指向桌面左/中/右
   ├─ 手部：point 稳定 3 帧 → 区域 → 候选物品
   │      ├─ 与最近触摸/语音冲突 → 两张确认卡（不猜）
   │      └─ 不冲突 → 「是这个吗？」确认卡
   └─ 图像模型：point_left/center/right + item → 现有去抖/确认流程
        ↓
孩子/成人点「是」→ 找到；点「换一个」→ 继续探索
```

#### 机械手动作

- 找到目标/其他物品：现有奖励手势（每阶段最多一次，默认 H10/H11/H07）。
- 请求提示：现有 H02/H03/H04 指向目标区域 + 屏幕高亮。
- 手部指向不新增机械手动作；**不用机械手追踪儿童手的方向**（V2 明确禁止）。
- 休息/停止：H08。

#### 转场

找到任意物品、自由探索 45 秒、或“换一个”后结束 → 现有 `S3_TRANSITION_01` → 阶段四。

#### 验收点

1. 指向左区 3 帧 → `propose_found("leaf", source="hand_point")`，显示确认卡；`machine.state` 仍是 `S3_EXPLORE/CONFIRM`，未直接 `S3_FOUND`。
2. 点“是” → 找到树叶；点“换一个” → 回探索；两种都不判错。
3. 指向中区/右区 → 分别候选野餐布/小兔子。
4. 指向时 x 快速扫过（>0.06）或只出现 2 帧 → 不触发。
5. 低置信度 `gesture_confidence<0.65` 或 `score<0.70` → 不触发。
6. 最近 6 秒触摸选了“右边”，手又指左 → 出现 `S3_CLARIFY_01` 两张卡，不自动应用。
7. 10 秒不选 → 回主提示，不出现“失败/超时/答错”。
8. 手部服务关闭 → 现有触摸/图像模型路径完全不变。
9. 同一区域 3 秒内重复指 → 只触发一次。

#### 视觉能看到也绝不做

- 不因为指向就替孩子说“你找到了/你选了这个”；必须确认。
- 不根据指向速度/次数判断“专注/犹豫/理解”。
- 不说“指错了/看错了”；指向非目标也只用中性语言命名。
- 不用机械手追着孩子的手摆动。
- 不因为孩子不指就提示“把手举起来”。

---

### 3.3 阶段四｜轮流合作：一起布置野餐

#### 场景目标

让孩子体验“我做一点、你做一点”的轮流和合作。轮流由状态机管理，不由摄像头推断。

#### 现有主路径（保持不变）

- 团团回合 H02/H03/H04 指向位置；儿童回合 H05 张开邀请并高亮。
- 孩子把道具放到野餐布 ROI，或点“放好了”，视觉模型确认物件在野餐布上。
- 每完成一个回合给一次奖励手势；全部完成后邀请一次 H09 击掌。
- 儿童手进入安全区 → H08 暂停。

#### 新增视觉规则

只在 `S4_TURN_CHILD / S4_HELP` 生效，8 Hz 采样。

1. **`open_palm` = “准备好了”的提前量**
   - `gesture=="open_palm"`，`gesture_confidence ≥0.60`，`score ≥0.70`；
   - 连续 4 帧，持续 ≥400 ms；掌心移动 ≤0.03；掌心在游戏 ROI 内；
   - 触发 `ready_cue`：
     - 高亮“准备好了/轮到我”图卡；
     - 显示临时提示 `S4_HAND_READY_01`；
     - **不调用任何状态机方法，不自动完成回合**；
   - 冷却 5 秒；每阶段最多 2 次。
2. **击掌提前量**
   - 只在 `_touch_hand_action == "high_five"`（H09 已下发、正在等待触觉）时生效；
   - 条件：`open_palm` + `approach`（800 ms 内 `palm_size` 增加 ≥18% 且 ≥0.012），或 `near/very_near` 连续 3 帧；
   - 触发 `highfive_approach`：
     - 屏幕轻提示“团团在等你”/“手再近一点”；
     - 记录 `highfive_visual_approach`；
     - **绝不播放掌声、绝不调用 `on_touch_detected`、绝不标记成功**；
   - 冷却 5 秒；每次 H09 等待最多提示 1 次。
3. **明确不做**
   - 不用 `open_palm` 确认“物品已放好”；
   - 不用视觉判断“是谁放的”（孩子/成人）；
   - 不用视觉判断“孩子理解轮流”；
   - 不用视觉替代 H09 触觉。

#### 台词（可直接进 prompts 表）

新增：

```python
S4_HAND_READY_01 = "S4_HAND_READY_01"

PROMPTS[S4_HAND_READY_01] = Prompt(
    prompt_id=S4_HAND_READY_01,
    voice_text="我看到你准备好了。放好了就点一下。",
    subtitle="准备好了",
    animation="coop_in",
    options=CHILD_CHOICES,
    title="我们一起布置",
)
```

复用现有：

| 时点 | prompt | 台词 |
|---|---|---|
| 儿童回合 | `S4_TURN_CHILD_01` | “现在轮到你。你可以放这里。” |
| 手张开准备 | 新增 `S4_HAND_READY_01`（transient） | “我看到你准备好了。放好了就点一下。” |
| 完成一块 | `S4_PLACED_01` | “我们一起完成了这一块。” |
| 全部完成 | `S4_ALL_DONE_01` | “野餐布布置好啦。” |
| 击掌邀请 | 现有 cue | “和团团击个掌” |
| 触觉成功 | 现有 cue | “击掌成功！” + 掌声 5 秒 |
| 10 秒无接触 | 现有回退 | “没关系，我们也可以点图片。” |

#### 交互流程

```text
团团回合：H02/H03/H04 指向 → 自动轮到孩子
孩子回合：
   ├─ 手张开稳定 → 高亮「准备好了」+ 轻提示（不推进）
   ├─ 孩子把道具放到野餐布 → 图像模型/触摸「放好了」确认
   └─ 全部完成 → H09 张掌邀请
        ├─ 视觉：手靠近 → 轻提示“团团在等你”（仅提前量）
        └─ 触觉：≥2 指接触 → 掌声 5 秒 + H08 归位（唯一成功确认）
```

#### 机械手动作

- 团团回合：H02/H03/H04 指向；完成后可 H07 小幅庆祝。
- 儿童回合：H05 张开邀请；物品放置后保持静止或轻微挥动。
- 全部完成：H09 张掌 + 四指缓慢伸收邀请（现有 0.42 秒伸出/0.42 秒收回）。
- 触觉确认：掌声 5 秒 + H08 缓慢归位。
- 10 秒无接触：H08 归位，回退图卡，不判失败。
- 手部视觉不新增任何机械手动作；不用视觉触发 H09 以外的动作。

#### 转场

完成一个摆放动作，或“已经很好/跳过” → 现有 `S4_TRANSITION_01` → 阶段五。

#### 验收点

1. `open_palm` 稳定 4 帧 → 高亮“准备好了”+ 一次 `S4_HAND_READY_01`；`machine.state`、`round_index`、`placed` 都不变。
2. 手放下 → 提示 2.6 秒后恢复主提示；不高亮残留。
3. 5 秒内重复张开 → 不重复提示。
4. 团团回合 `S4_TURN_TT` 张开手 → 不触发（只在儿童回合/帮助生效）。
5. H09 等待中，手掌靠近 → 只记录 `highfive_visual_approach` + 轻提示；不播放掌声、不写 `highfive_success`。
6. 假桥接触觉事件 → 掌声 5 秒 + `highfive_success`；触觉仍是唯一成功来源。
7. 视觉说“很近”但 12 秒无触觉 → 正常超时回退，不判失败。
8. 手进入安全区 → 现有 `safety_pause` + H08，优先于任何手部提示。
9. 手部服务关闭 → 现有回合、触摸、H09 路径完全不变。

#### 视觉能看到也绝不做

- 不判断“轮到谁”；轮次只由状态机决定。
- 不判断“孩子是否理解轮流/是否等待”。
- 不把 `open_palm` 当成“已放好”。
- 不把视觉靠近当成击掌成功；不播放“击掌成功”语音/掌声。
- 不记录“是谁放的”（孩子/成人/一起）。
- 不在孩子抢先/重复操作时给负面反馈。

---

### 3.4 阶段五｜我的心情：我们现在需要什么

#### 场景目标

支持孩子注意并表达自己的需要：继续、换一个、帮助、安静、休息、结束、还不知道。**不是情绪识别测试。**

#### 现有主路径（保持不变）

- 六张状态卡：`m_continue / m_rest / m_help / m_change / m_no / m_unknown`。
- 触摸、语音、AAC、图卡都可表达；任何选择都进入对应路径。
- 休息立即降低动画/声音，H08 安全归位；帮助可选 T02 掌心安慰位。
- 不做情绪推断，不生成情绪评分。

#### 新增视觉规则

只在 `S5_ASK / S5_HELP / S5_COMFORT` 生效，5 Hz 采样；**默认不采样也可以**。

1. **`ok` / `thumbs_up` 只做“我看到了”提示**
   - 手势为 `ok` 或 `thumbs_up`，`gesture_confidence ≥0.65`，`score ≥0.70`；
   - 连续 4 帧，持续 ≥400 ms；
   - 如果孩子还没有选卡：
     - 显示临时提示 `S5_HAND_CHOOSE_01`“我看到了。你想选哪一张？”；
     - 高亮所有状态卡；
     - **不设置 `machine.mood`，不调用 `choose()`**；
   - 冷却 5 秒；每阶段最多 2 次。
2. **选择后的确认加分**
   - 孩子已经用触摸/语音/AAC 选完（`_on_choice_accepted` 后 2 秒内），手部出现 `ok/thumbs_up`；
   - 只记录 `hand_confirm_bonus`，屏幕一个小对勾/温和字幕“我看到了”；
   - **不再额外发机械手动作**（避免和现有奖励手势重复）；不改变 mood，不影响转场。
3. **休息/不要/停止优先**
   - 孩子选 `m_rest / m_no / stop` 后立即停采样、取消手部提示；H08 保持。
   - 休息状态下不做任何手势推理。
4. **明确不做**
   - 不做表情、姿态、动作、声调的情绪推断；
   - 不把 `ok` 解释为“开心”，不把 `fist` 解释为“生气/拒绝”；
   - 不根据手势推荐心情；
   - 不生成“孩子情绪评分/参与度”。

#### 台词（可直接进 prompts 表）

新增：

```python
S5_HAND_CHOOSE_01 = "S5_HAND_CHOOSE_01"

PROMPTS[S5_HAND_CHOOSE_01] = Prompt(
    prompt_id=S5_HAND_CHOOSE_01,
    voice_text="我看到了。你想选哪一张？",
    subtitle="你想选哪一张？",
    animation="mood_in",
    options=MOOD_CHOICES,
    title="现在，你想怎样？",
)
```

复用现有：

| 时点 | prompt | 台词 |
|---|---|---|
| 开始 | `S5_START_01` | “我想休息一下。你现在想怎样？” |
| 手比 OK/竖拇指 | 新增 `S5_HAND_CHOOSE_01`（transient） | “我看到了。你想选哪一张？” |
| 选择继续 | `S5_CONTINUE_01` | “好，我们继续准备。” |
| 选择休息 | `S5_REST_01` | “好，我们一起安静一会儿。” |
| 选择帮助 | `S5_HELP_01` | “我在这里，可以帮你。” |
| 选择不要 | `S5_NO_01` | “知道了，我们不做这个。” |
| 选择不知道 | `S5_UNKNOWN_01` | “没关系，不知道也可以。” |
| 结束 | `S5_TRANSITION_01` | “谢谢你告诉我。我们可以按你的想法来。” |

#### 交互流程

```text
孩子比 OK / 竖大拇指
   ├─ 还没选卡 → 轻提示「你想选哪一张？」+ 高亮状态卡（不替孩子选）
   └─ 已经用图卡/语音选完（2 秒内）→ 只记确认加分 + 小对勾
        ↓
孩子用图卡/语音/AAC 真正选择 → 现有状态机路径
        ↓
休息/不要/停止 → 立即 H08、停采样、降低刺激
```

#### 机械手动作

- 继续：H05 张开手掌（轻柔，现有）。
- 休息/不要/停止：H08 安全归位，保持静止。
- 帮助：H05 张开手掌，等待；可选 T02 掌心安慰位（需家长 `touch_enabled` + 实机安全验证）。
- 手部信号不新增机械手动作；确认加分不再发 H10（避免重复奖励）。

#### 转场

- 继续 → 阶段六。
- 休息 → 暂停，恢复后回阶段五或六。
- 换一个 → 替代活动后阶段六。
- 不要/停止 → 保存进度并结束。

#### 验收点

1. `ok` 稳定 4 帧、尚未选卡 → `S5_HAND_CHOOSE_01` + 高亮；`machine.mood is None`，状态不变。
2. `thumbs_up` 同上；`fist/point/victory` 不触发。
3. 触摸选 `m_rest` 后 2 秒内比 OK → 只记 `hand_confirm_bonus`；休息路径、H08、静音不变。
4. `m_rest/m_no/stop` 后 → 采样停止，不再出现手部提示。
5. 手势低置信/侧手/未知 → 不触发。
6. 每阶段最多 2 次；第 3 次只记录不提示。
7. 日志中无 `emotion/gaze/attention/face/score` 等字段；无关键点/坐标。
8. 手部服务关闭 → 六张状态卡路径完全不变。

#### 视觉能看到也绝不做

- 绝不从表情、姿态、手势、动作推断“开心/难过/生气/焦虑/专注/理解”。
- 绝不把 OK/竖拇指映射成某一张心情卡。
- 绝不说“你看起来很开心/不想继续”。
- 绝不生成情绪评分、能力评分、参与度报告。
- 绝不在孩子选“休息/不要/停止”后继续劝继续或继续看手。

---

### 3.5 阶段六｜走进生活：把野餐带到真实世界

#### 场景目标

把游戏里的选择、探索、合作连接到一个真实的家庭/幼儿园活动。不是要求孩子复制动作，而是给成人一个自然延伸机会。

#### 现有主路径（保持不变）

- 完整野餐场景 + 前几阶段选择汇总。
- 三个现实延伸图卡：幼儿园 / 家里 / 和朋友；以及“今天结束”。
- 随机庆祝一次、可选击掌；今天结束 H08。
- 摄像头默认关闭；不拍摄儿童与同伴，不做人物识别。

#### 新增视觉规则

默认**阶段六不采样**（`stage_enabled[6]: false`）。只有成人在家长模式主动打开“现实延伸视觉提示”后，才在 `S6_CHOOSE / S6_SCENE` 以 5 Hz 采样。

1. **挥手提前量**
   - `gesture=="open_palm"`，1.2 秒窗口内掌心 x 方向反转 ≥3 次，单次幅度 ≥0.03；
   - 连续 5 帧，持续 ≥600 ms；
   - 触发 `wave`：临时提示 `S6_HAND_WAVE_01` + 可选 H01 挥手一次；
   - **不选择任何现实延伸场景**；孩子仍用图卡/语音/指向选择；
   - 冷却 8 秒；每阶段最多 1 次。
2. **击掌提前量**
   - 只在成人已开启触摸、H09 可用、且处于 `S6_CHOOSE / S6_SCENE` 时；
   - `open_palm` + `approach`（800 ms 内 `palm_size` +18% 且 +0.012）或 `near/very_near` 连续 3 帧；
   - 触发 `highfive_approach`：轻提示“来，和团团击个掌” + H09 邀请；
   - **触觉仍是唯一成功确认**；视觉不播放掌声、不标记成功。
3. **真实世界击掌/活动**
   - 孩子和成人/同伴的真实击掌，系统**不自动判断成功**；
   - 成人可在家长面板点“我看到了”，只记 `adult_confirmed_real_highfive`，可选一句“我看到你们击掌啦”；
   - 不拍照、不录像、不上传、不识别成人/同伴身份。
4. **明确不做**
   - 不识别孩子/成人/同伴身份；
   - 不判断真实活动是否完成；
   - 不自动记录“已尝试/未尝试”；
   - 不把视觉击掌当成游戏成功。

#### 台词（可直接进 prompts 表）

新增：

```python
S6_HAND_WAVE_01 = "S6_HAND_WAVE_01"
S6_HAND_HIGHFIVE_01 = "S6_HAND_HIGHFIVE_01"

PROMPTS[S6_HAND_WAVE_01] = Prompt(
    prompt_id=S6_HAND_WAVE_01,
    voice_text="我看到你在挥手。下次你想在哪里一起玩？",
    subtitle="下次在哪里？",
    animation="picnic_in",
    options=ASK_CHOICES,
    title="下一次，我们在哪里一起玩？",
)

PROMPTS[S6_HAND_HIGHFIVE_01] = Prompt(
    prompt_id=S6_HAND_HIGHFIVE_01,
    voice_text="来，和团团击个掌。",
    subtitle="来击掌吧",
    animation="picnic_in",
    options=ASK_CHOICES,
    title="下一次，我们在哪里一起玩？",
)
```

复用现有：

| 时点 | prompt | 台词 |
|---|---|---|
| 野餐完成 | `S6_START_01` / `S6_SUMMARY_01` | “我们的野餐准备好了！” |
| 邀请延伸 | `S6_ASK_01` | “下次你想在哪里一起玩？” |
| 手挥手 | 新增 `S6_HAND_WAVE_01`（transient） | “我看到你在挥手。下次你想在哪里一起玩？” |
| 击掌邀请 | 新增 `S6_HAND_HIGHFIVE_01`（transient） | “来，和团团击个掌。” |
| 选择幼儿园/家里/朋友 | 现有 `S6_KINDERGARTEN_01` / `S6_HOME_01` / `S6_FRIENDS_01` | “可以和老师一起准备点心。”等 |
| 结束 | `S6_END_01` / `S6_THANKS_01` | “好的，今天玩到这里。” / “谢谢你和我一起准备野餐。” |

#### 交互流程

```text
完整野餐场景
   ├─ 成人开启「现实延伸视觉提示」（默认关）
   │     ├─ 孩子挥手 → 轻提示 + H01（不选场景）
   │     └─ 手靠近 → H09 邀请（触觉确认才算击掌）
   ├─ 孩子用图卡/语音选择幼儿园/家里/朋友/今天结束
   └─ 成人可手动记录「已尝试/未尝试/孩子不想做/以后再试」
        ↓
结束：H08 归位，保存进度，不保存画面
```

#### 机械手动作

- 选择现实场景：H02/H03/H04 指向实体场景卡（如有）。
- 结束：H08 安全归位。
- 可 H07 一次轻微庆祝；孩子选“今天结束”不强制庆祝。
- 挥手提前量可 H01 一次；击掌提前量可 H09 邀请；触觉确认后掌声 5 秒。
- 不把机械手伸向儿童/成人。

#### 转场

完整野餐合影 → “今天的故事先放在这里。下次我们还可以继续。” → 再玩一个阶段 / 从上次继续 / 今天结束。

#### 验收点

1. 阶段六默认 `stage_enabled[6]=false` → 不采样、不取帧、无手部事件；现有流程不变。
2. 成人开启后，挥手 5 帧/3 次反转 → 一次 `S6_HAND_WAVE_01` + 可选 H01；不选择场景。
3. 手靠近但未触觉 → 只提示/H09 邀请；无掌声、无 `highfive_success`。
4. 触觉事件 → 掌声 5 秒 + 成功；视觉不替代。
5. 成人点“我看到了” → 只记 `adult_confirmed_real_highfive`；无照片/视频/身份字段。
6. 不识别孩子/成人/同伴；日志无 `face/emotion/gaze/attention`。
7. 选择“今天结束” → H08；不强制 H07。
8. 手部服务关闭 → 现有现实延伸路径完全不变。

#### 视觉能看到也绝不做

- 不识别孩子、成人、同伴的身份/年龄/关系。
- 不判断真实活动是否完成、孩子是否喜欢。
- 不自动拍照/录像/上传。
- 不把挥手/击掌视觉当成游戏选择或成功确认。
- 不因为孩子不挥手就提示“挥挥手”。

---

## 4. 工程改造清单

> 下面写到函数级接口。M1～M4 按此施工；本阶段不写代码。

### 4.1 新增文件

#### 4.1.1 `services/hand_gesture_rules.py`（纯逻辑，无摄像头/无网络）

```python
from dataclasses import dataclass
from typing import Optional, Sequence
from services.hand_vision import HandObservation


@dataclass(frozen=True)
class HandSignal:
    kind: str                  # present/absent/zone/point/open_palm/ok/thumbs_up/
                               # wave/basket_enter/basket_exit/approach/retreat/
                               # near/very_near/far/ambiguous
    gesture: str = "unknown"
    zone: str = "unknown"      # left/center/right/outside/unknown
    hand: str = "Unknown"      # 仅记录，不用于识别身份
    value: float = 0.0         # 尺寸/位移等，仅内存
    confidence: float = 0.0
    ts: float = 0.0


@dataclass(frozen=True)
class HandState:
    available: bool
    seen: bool
    ambiguous: bool
    primary: Optional[HandObservation]
    zone: str
    motion: str                # unknown/steady/approach/retreat
    proximity: str             # unknown/far/normal/near/very_near
    gesture: str
    palm_size: float
    baseline: float
    signals: tuple[HandSignal, ...]
    ts: float


@dataclass(frozen=True)
class HandRuleConfig:
    min_hand_score: float = 0.60
    min_action_score: float = 0.70
    min_gesture_confidence: float = 0.60
    point_confidence: float = 0.65
    ok_confidence: float = 0.65
    # ... 2.3 表全部数值，带默认值


def build_rule_config(raw: dict | None) -> HandRuleConfig: ...


class StableGate:
    """通用稳定门：连续帧 + 持续时间 + 冷却 + 重新武装。"""
    def __init__(self, frames: int, dwell_ms: int, cooldown_ms: int = 0): ...
    def feed(self, active: bool, now: float) -> bool: ...
    def reset(self) -> None: ...


def pick_primary(hands: Sequence[HandObservation],
                 min_score: float = 0.60,
                 ambiguous_gap: float = 0.10) -> tuple[Optional[HandObservation], bool]: ...


def classify_zone(center_x: float,
                  splits: tuple[float, float] = (0.38, 0.62),
                  hysteresis: float = 0.02,
                  previous: str = "unknown") -> str: ...


def in_roi(center: tuple[float, float],
           roi: tuple[float, float, float, float]) -> bool: ...


def classify_proximity(palm_size: float,
                       baseline: float,
                       previous: str = "unknown") -> str: ...


def detect_motion(samples: Sequence[tuple[float, float]],  # (ts, palm_size)
                  window_ms: int = 800,
                  approach_ratio: float = 0.18,
                  approach_abs: float = 0.012,
                  retreat_ratio: float = 0.15,
                  retreat_abs: float = 0.010) -> str: ...


class HandRuleEngine:
    def __init__(self, config: HandRuleConfig | dict | None = None): ...
    def update(self, hands: Optional[Sequence[HandObservation]],
               now: Optional[float] = None,
               *, context: str = "") -> HandState: ...
    def reset(self) -> None: ...
    def snapshot(self) -> HandState: ...
```

要点：

- `update()` 只返回**新出现**的 `signals`（边沿触发），不是每帧重复。
- `context` 用于阶段差异（如 `"stage2"` / `"stage4_highfive"`），但判定层不直接改游戏状态。
- 纯 Python，不导入 cv2/websockets/mediapipe；单测直接构造 `HandObservation`。

#### 4.1.2 `services/hand_vision_runtime.py`（采样运行时）

```python
from typing import Callable, Optional
from services.hand_vision import HandObservation, HandVisionClient
from services.hand_gesture_rules import HandRuleEngine, HandState


class CameraStream:
    """持久摄像头流：打开一次，按需读帧；不改现有 CameraService。"""
    def __init__(self, index: int = 0, width: int = 1280, height: int = 720,
                 max_side: int = 960, mirror: bool = False,
                 jpeg_quality: int = 80, logger=None): ...
    @property
    def available(self) -> bool: ...
    def open(self) -> bool: ...
    def read_jpeg(self) -> Optional[bytes]: ...
    def close(self) -> None: ...


class HandVisionRuntime:
    def __init__(self, config: dict, events=None,
                 client: Optional[HandVisionClient] = None,
                 camera: Optional[CameraStream] = None,
                 judge: Optional[HandRuleEngine] = None,
                 frame_provider: Optional[Callable[[], Optional[bytes]]] = None): ...
    @property
    def available(self) -> bool: ...
    def start(self) -> bool: ...
    def stop(self) -> None: ...
    def set_stage(self, stage_id: str, active: bool) -> None: ...
    def sample_once(self) -> Optional[HandState]: ...
    def poll(self) -> HandState: ...
    def take_frame(self, max_age_ms: int = 300) -> Optional[bytes]: ...
    def status(self) -> dict: ...
    def close(self) -> None: ...
```

要点：

- 后台 daemon 线程按 `stage_hz` 采样；`poll()` 只读缓存，不做 I/O。
- `sample_once()` 同步执行一次，供测试/验收手动 tick。
- `frame_provider` 用于无摄像头测试（返回假 JPEG）。
- 失败计数、退避、CPU 降压都在 runtime 内；阶段控制器不需要知道。
- 服务不可用但摄像头可用时，`take_frame()` 仍可给物品识别复用；`available` 只表示“手部信号可用”。

#### 4.1.3 `tools/fake_hand_vision.py`（假服务）

见 4.4。

#### 4.1.4 `tools/acceptance_handvision.py`（无头验收）

```python
def main(argv=None) -> int: ...
# --stage 2..6
# --script tools/fixtures/hand_sequences/stage2_place.json
# --runs N
# --manual-tick          # 不启后台线程，逐帧喂，测试稳定
# --real                 # 可选：连真实 8766 服务（默认假服务）
```

#### 4.1.5 `tools/hand_calibrate.py`（可选标定工具）

```python
def main(argv=None) -> int: ...
# 实时打印 palm_size / x / y / gesture
# --normal-seconds 2 --near-seconds 2
# 输出建议 YAML：baseline / near_ref / near_enter_ratio / near_exit_ratio
```

#### 4.1.6 测试文件

- `tests/test_hand_gesture_rules.py`
- `tests/test_hand_vision_runtime.py`
- `tests/test_fake_hand_vision.py`
- `tests/test_stage2_hand.py`
- `tests/test_stage3_hand.py`
- `tests/test_stage4_hand.py`
- `tests/test_stage5_hand.py`
- `tests/test_stage6_hand.py`
- `tests/test_hand_privacy.py`

### 4.2 修改文件

| 文件 | 改动 | 函数/接口 |
|---|---|---|
| `services/hand_vision.py` | 保持客户端；可加 `gesture_or_bool()` 辅助 | `HandObservation.from_payload` 不变 |
| `camera_service.py` | 新增持久流，不改 `capture_png` | `CameraStream`（见 4.1.2） |
| `model_client.py` | 支持 JPEG MIME，默认仍是 PNG | `vision(self, image: bytes, prompt: str, max_tokens: int = 64, mime: str = "image/png")` |
| `services/vision_stage2.py` | 允许复用外部帧 | `Stage2Vision.scan_once(self, png: Optional[bytes] = None)` |
| `services/vision_actions.py` | 允许复用外部帧 | `VisionActionRecognizer.detect_once(self, png: Optional[bytes] = None)`；`_crop_roi` 不变 |
| `stages/game_stage.py` | 接入 hand runtime + 通用限流/冲突 | `__init__(..., hand_runtime=None)`；`on_hand_state(state)`；`_handle_hand_signal(signal)`（子类覆写）；`_hand_prompt_allowed()`；`_hand_emit_prompt(prompt_id, ttl_ms)`；`_hand_log(...)`；`_reset_hand_rules(reason)` |
| `stages/stage2.py` | 篮子手部规则 | `attach_hand_runtime(runtime)`；`on_hand_state(state)`；`_handle_hand_signal(signal)`；`_hand_basket_scan(reason)`；`status()` 增加 `hand_hints` |
| `stages/stage3.py` | 指向确认 | `_handle_hand_signal`；`_hand_zone_choice(zone)`；`_hand_propose(candidate)` |
| `stages/stage4.py` | 准备/击掌提前量 | `_handle_hand_signal`；`_hand_ready_cue()`；`_hand_highfive_approach()` |
| `stages/stage5.py` | OK/竖拇指提示与加分 | `_handle_hand_signal`；`_hand_choice_bonus(choice)`；`_last_choice_at` / `_last_choice` |
| `stages/stage6.py` | 挥手/击掌提前量 | `_handle_hand_signal`；`_hand_wave()`；`_hand_highfive_approach()`；`confirm_real_highfive()` |
| `app_stage2.py` | 创建/注入 runtime + 定时读状态 | `build_stage2(..., hand_runtime_override=None)`；`_start_hand_timer(window, controller)`；`Stage2App.hand_timer` |
| `app_stages.py` | 创建/注入 runtime + 定时读状态 | `build_stage(..., hand_runtime_override=None)`；`_start_hand_timer`；`StageApp.hand_timer` |
| `app_full.py` | 整局只建一个 runtime，跨阶段复用 | `build_full_game(..., hand_runtime_override=None)`；`FullGameApp.hand_runtime`；`_build_current` 传入；`shutdown/finish` 关闭 |
| `core/config.py` | 默认配置 | `DEFAULTS["hand_vision"]` + `DEFAULTS["parent_mode"]["hand_hints_enabled"]` |
| `config.yaml` / `config_stage2.yaml` / `config_full.yaml` | 默认关闭配置 | 见 1.7 |
| `core/events.py` | 新事件类型登记 | `EVENT_TYPES` 增加 `hand_vision_signal`、`hand_vision_unavailable`、`hand_vision_backoff`、`hand_vision_scan_triggered`、`hand_ready_cue`、`hand_confirm_bonus`、`highfive_visual_approach`、`stageN_hand_signal` |
| `core/prompts_stageN.py` | 新增可选 prompt | `S2_HAND_IN_01`、`S3_HAND_CONFIRM_01`（可选）、`S4_HAND_READY_01`、`S5_HAND_CHOOSE_01`、`S6_HAND_WAVE_01`、`S6_HAND_HIGHFIVE_01`；加入对应 `TRANSIENT_PROMPTS` |

不改：

- 不改阶段状态机的状态枚举/转移逻辑；
- 不改现有触摸/语音/视觉主路径；
- 不改机械手桥接协议；
- 不改 `vision_actions` 的提示词和置信度分级。

### 4.3 控制器统一处理（伪代码）

```python
# stages/game_stage.py
def on_hand_state(self, state: HandState) -> None:
    if self._closed or not state.available or not state.seen:
        return
    if self.machine.state not in self.machine.ACTIVE_STATES:
        return
    for signal in state.signals:          # 只处理新信号
        if not self._hand_prompt_allowed(signal):
            self._hand_log(signal, "throttled")
            continue
        self._handle_hand_signal(signal)

def _hand_emit_prompt(self, prompt_id: str, ttl_ms: int = 2600) -> None:
    if not self._hand_prompt_allowed(...):
        return
    self.machine._emit_prompt(prompt_id)
    self.scheduler.after("hand_restore", ttl_ms, self._restore_subtitle)
    self._hand_prompt_count += 1
    self._last_hand_prompt_at = time.monotonic()
```

子类只覆写 `_handle_hand_signal`，不碰通用计数。

### 4.4 `tools/fake_hand_vision.py` 设计

目的：没有摄像头/没有 MediaPipe 也能自动验收。

协议与真服务一致：

- 连接先发 `{"type":"hello", ...}`；
- `ping` → `pong`；
- 二进制帧 → `{"type":"hands","hands":[...],"hands_count":N,...}`；
- JSON `detect`/`frame` + base64 → 同上。

脚本格式：

```json
{
  "name": "stage2_place",
  "mode": "per-frame",
  "frames": [
    {"repeat": 2, "hands": []},
    {"repeat": 3, "hands": [
      {"handedness": "Right", "score": 0.96, "gesture": "fist",
       "gesture_confidence": 0.82, "open_palm": false, "fist": true,
       "palm_center": [0.42, 0.65], "palm_size": 0.095}
    ]},
    {"repeat": 3, "hands": [
      {"handedness": "Right", "score": 0.96, "gesture": "open_palm",
       "gesture_confidence": 0.88, "open_palm": true, "fist": false,
       "palm_center": [0.44, 0.63], "palm_size": 0.088}
    ]},
    {"repeat": 4, "hands": []}
  ]
}
```

两种推进方式：

| 模式 | 行为 | 用途 |
|---|---|---|
| `per-frame`（默认验收） | 每收到一帧请求，前进一帧；`repeat` 控制该步重复几次 | 确定性测试，不依赖墙钟 |
| `timeline` | 按 `duration_ms` 随时间切换；`--loop` 循环 | 手工演示/真机调试 |

命令行：

```bash
.venv/bin/python tools/fake_hand_vision.py --port 0 \
  --script tools/fixtures/hand_sequences/stage3_point_left.json --mode per-frame
# 输出：FAKE_HAND_VISION ws://127.0.0.1:PORT/hand

.venv/bin/python tools/fake_hand_vision.py --port 8766 --script ... --mode timeline --loop
```

参数：

- `--port 0`：随机端口，测试用；
- `--script`：脚本文件；
- `--mode per-frame|timeline`；
- `--loop` / `--hold-last`；
- `--no-response`：模拟超时；
- `--error`：回 `{"type":"error"}`；
- `--latency-ms`：模拟慢服务；
- `--seconds N`：到时自动退出；
- `--json`：把收到的帧数/每步手数打到 stdout，便于验收断言。

类接口：

```python
class FakeHandVisionServer:
    def __init__(self, script: dict, mode: str = "per-frame",
                 latency_ms: int = 0, no_response: bool = False,
                 error: bool = False): ...
    def __enter__(self) -> "FakeHandVisionServer": ...
    def __exit__(self, *exc) -> None: ...
    @property
    def url(self) -> str: ...
    @property
    def frames_received(self) -> int: ...
    def advance(self) -> None: ...          # per-frame 手动推进
    def current_hands(self) -> list[dict]: ...
```

`HandObservation.from_payload` 允许 `landmarks` 为空；假服务只发规则需要的字段，不生成 21 点，减少脚本体积。

### 4.5 测试计划

#### 4.5.1 单元测试（纯逻辑，无 Qt/无网络）

`tests/test_hand_gesture_rules.py`：

1. `pick_primary`：单手、双手分数差、`ambiguous` 阈值 0.10、低分过滤。
2. `classify_zone`：0.38/0.62 边界、0.02 滞回、抖动。
3. `StableGate`：连续 3 帧/250 ms 才触发；中断重置；冷却；重新武装。
4. `point`：3 帧/250 ms；x 抖动 0.05 通过、0.07 拒绝；换区重置；3 秒冷却。
5. `open_palm`：4 帧/400 ms；移动 0.03 边界；5 秒冷却。
6. `ok/thumbs_up`：4 帧/400 ms；置信度 0.65 边界；每阶段 2 次限额。
7. `wave`：3 次反转/1.2 秒；幅度 0.03；单调移动不算。
8. `basket_enter/exit`：ROI 边界；3 帧；出区 5 帧重新武装；8 秒冷却。
9. `baseline`：1.5 秒稳定；alpha 0.10；0.04～0.20 有效；>30%/10 秒重标定。
10. `approach/retreat`：+18%/+0.012、-15%/-0.010；窗口 800 ms；2 帧确认。
11. `proximity`：1.25/1.15、1.45/1.30、0.85/0.95 滞回。
12. 无手 500 ms 重置；不规则采样（时间跳跃）不误触发；`now` 注入可复现。
13. `ambiguous` 不产生任何动作信号。

`tests/test_hand_vision_runtime.py`：

1. 一次 `sample_once()` 只调用一次 `client.detect_png`。
2. 服务返回 `None` → `available=False`，不抛异常，`poll()` 返回无手状态。
3. 连续 3 次失败 → 退避 2 Hz；再 3 次 → 停用；30 秒后重试。
4. `set_stage(active=False)` → 不取帧。
5. `take_frame(max_age_ms=300)`：新鲜返回、过期返回 `None`。
6. 物品识别复用同一帧：`Stage2Vision.scan_once(png=frame)` 不再调用摄像头。
7. 关掉 runtime → 摄像头/线程/WebSocket 都释放。

`tests/test_fake_hand_vision.py`：

1. `hello` 先到；`ping` → `pong`；二进制帧 → `hands`。
2. `per-frame` 按 `repeat` 前进；`timeline` 按时间前进。
3. `--no-response` 触发客户端超时返回 `None`；`--error` 返回 error。
4. 假服务不导入 mediapipe；只依赖 websockets。

#### 4.5.2 集成测试（假服务 + 假桥接 + 无头 Qt）

`tests/test_stage2_hand.py`：

- 手进篮子 → 一条 `basket_enter`；`S2_HAND_IN_01` 一次；无物品添加。
- 手离开 → 一次 `request_scan(channel="hand")`；模型 high → 确认卡；确认后加入。
- 手停留 5 秒 → 不 scan；冷却内二次进入 → 不 scan。
- 服务关闭 → 原有图卡路径不变。

`tests/test_stage3_hand.py`：

- point left 3 帧 → `propose_found("leaf","hand_point")`；状态 `S3_CONFIRM`。
- yes → found；change → explore；非目标也中性命名。
- 与触摸冲突 → `S3_CLARIFY_01`；低置信/2 帧 → 不触发。
- 10 秒不选 → 回主提示。

`tests/test_stage4_hand.py`：

- open_palm 4 帧 → 高亮 ready + `S4_HAND_READY_01`；状态/回合不变。
- 团团回合不触发；5 秒冷却。
- H09 等待中 approach → 只记 `highfive_visual_approach`，无掌声/无 success。
- 假桥接触觉 → 掌声 5 秒 + success；超时 → 回退不判失败。

`tests/test_stage5_hand.py`：

- ok/thumbs → `S5_HAND_CHOOSE_01`，`mood is None`。
- 触摸选 m_rest 后 2 秒内 ok → 只记 bonus；休息/H08 不变。
- m_rest/m_no/stop 后采样停止；fist/point 不触发。
- 无情绪字段。

`tests/test_stage6_hand.py`：

- 默认关闭 → 不采样。
- 开启后 wave → `S6_HAND_WAVE_01`，不选场景。
- approach → H09 邀请，无掌声；触觉才成功。
- 成人确认 → 只记日志，无媒体字段。

`tests/test_hand_privacy.py`：

- 所有 `hand_vision_*` 事件不含 `frame/image/landmarks/palm_center/face/emotion/gaze/attention/score`。
- 日志只有 `hand_score`/`gesture_confidence`/`zone`/`motion`/`proximity`/`signal`。
- 假服务/真服务都只绑 `127.0.0.1`。
- `StageEventLog.privacy_blocked` 在测试中为 0。

#### 4.5.3 现有测试零回归

当前基线：`tests/` 下 38 个测试文件，`unittest discover` 共 **326** 个测试（README 里写的 232+ 是旧数，实际以跑出来的为准）。

跑法：

```bash
cd /home/support/work/forest-picnic
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests
```

要求：

- 新增测试全部通过；
- 原有 326 个测试**一个不跳、一个不改期望**；
- 如果必须改现有测试，只允许加注入参数/假对象，不改变断言含义，并在 PR/提交说明里逐条列出。
- 所有验收脚本至少跑 1 轮；阶段二/三/四/五/六各 1 轮；六阶段连续 1 轮。

### 4.6 验收命令（headless）

```bash
cd /home/support/work/forest-picnic
export QT_QPA_PLATFORM=offscreen

# 1) 判定层纯单测
.venv/bin/python -m unittest tests.test_hand_gesture_rules -v

# 2) 运行时/假服务
.venv/bin/python -m unittest tests.test_hand_vision_runtime tests.test_fake_hand_vision -v

# 3) 阶段集成（假服务 + 假桥接，无摄像头）
.venv/bin/python tools/acceptance_handvision.py --stage 2 --manual-tick \
  --script tools/fixtures/hand_sequences/stage2_place.json
.venv/bin/python tools/acceptance_handvision.py --stage 3 --manual-tick \
  --script tools/fixtures/hand_sequences/stage3_point_left.json
.venv/bin/python tools/acceptance_handvision.py --stage 4 --manual-tick \
  --script tools/fixtures/hand_sequences/stage4_ready_highfive.json
.venv/bin/python tools/acceptance_handvision.py --stage 5 --manual-tick \
  --script tools/fixtures/hand_sequences/stage5_ok.json
.venv/bin/python tools/acceptance_handvision.py --stage 6 --manual-tick \
  --script tools/fixtures/hand_sequences/stage6_wave.json

# 4) 全量回归
.venv/bin/python -m unittest discover -s tests
.venv/bin/python tools/acceptance_stage2.py --runs 1
.venv/bin/python tools/acceptance_stage3.py --runs 1
.venv/bin/python tools/acceptance_stage4.py --runs 1
.venv/bin/python tools/acceptance_stage5.py --runs 1
.venv/bin/python tools/acceptance_stage6.py --runs 1
.venv/bin/python tools/acceptance_full_game.py --runs 1

# 5) 真服务冒烟（可选，需先起 sidecar）
# 终端 A
cd services/hand_landmarker && .venv/bin/python server.py
# 终端 B
cd /home/support/work/forest-picnic
.venv/bin/python tools/hand_landmarker_check.py --image /path/to/hand.jpg
.venv/bin/python tools/hand_landmarker_check.py          # 摄像头
```

通过标准：

- 每个 `acceptance_handvision.py` 最后打印 `PASS`，退出码 0；
- 截图/事件写到 `logs/acceptance_handvision_*`，可人工复核；
- 全量测试 `OK`，失败数 0；
- 所有既有验收脚本 `PASS`。

### 4.7 里程碑拆分

#### M1：接入层 + 阶段二（约 2～3 天）

产出：

- `services/hand_gesture_rules.py`（基础规则 + 单测）
- `services/hand_vision_runtime.py`（采样、缓存、退避、`CameraStream`）
- `camera_service.py` 新增 `CameraStream`
- `model_client.py` 支持 JPEG MIME
- `Stage2Vision.scan_once(png=None)` / `VisionActionRecognizer.detect_once(png=None)`
- `tools/fake_hand_vision.py` + `stage2_place.json`
- 阶段二控制器接入：手进篮子 → 轻提示 + 自动 scan；不替代模型
- 配置默认关闭 + 家长开关
- `tests/test_hand_gesture_rules.py`、`test_hand_vision_runtime.py`、`test_fake_hand_vision.py`、`test_stage2_hand.py`
- `tools/acceptance_handvision.py --stage 2`

验收：

- 假服务下阶段二 8 条验收点全过；
- 手部关闭时阶段二原有验收全过；
- 全量测试零回归；
- 真服务 `hand_landmarker_check.py` 能跑通（有摄像头/图片时）。

#### M2：阶段三 / 阶段四（约 2 天）

产出：

- 阶段三 `point` 区域 → `propose_found(source="hand_point")` → 确认卡；冲突走 `_show_clarify`
- 阶段四 `open_palm` → 准备高亮/提示；H09 等待中的视觉靠近 → 仅提示
- `stage3_point_left.json`、`stage4_ready_highfive.json`
- `tests/test_stage3_hand.py`、`test_stage4_hand.py`

验收：

- 指向不自动确认；确认卡 10 秒超时回主提示；
- 视觉靠近不产生掌声/`highfive_success`；
- 触觉仍是唯一击掌成功来源；
- 阶段三/四原有验收全过。

#### M3：阶段五 / 阶段六（约 1～2 天）

产出：

- 阶段五 `ok/thumbs_up` → 提示/加分；不映射心情；休息停采样
- 阶段六默认关闭；成人开启后 wave/approach 提前量；成人确认真实击掌
- `stage5_ok.json`、`stage6_wave.json`
- `tests/test_stage5_hand.py`、`test_stage6_hand.py`、`test_hand_privacy.py`

验收：

- 阶段五日志无情绪字段；OK 不改变 mood；
- 阶段六默认不取帧；开启后挥手不选场景；视觉不确认击掌；
- 隐私测试全过；
- 阶段五/六原有验收全过。

#### M4：回归 + Mac 真机清单（约 1～2 天）

产出：

- 全量 326+ 测试通过
- 六阶段 acceptance 各 1 轮 + `acceptance_full_game.py` 1 轮
- Mac 真机清单执行记录（见下）
- 性能记录：Mac 15/42 ms、Linux 27 ms 空帧；实际 8 Hz CPU 占用
- 文档更新：README、`docs/STAGE3_6_MULTIMODAL.md` 增补手部章节
- 提交：配置默认关闭、验收报告、真机记录

Mac 真机清单：

1. 系统设置 → 隐私与安全性 → 摄像头，给运行游戏的程序授权；重启程序。
2. `cd services/hand_landmarker && ./install.sh`；`.venv/bin/python selftest.py`。
3. 起服务；`tools/hand_landmarker_check.py` 用图片、再用摄像头各跑一次。
4. 正常坐姿 1.5 秒记录 `baseline`；击掌位置 1.5 秒记录 `near_ref`；写入配置。
5. 左/中/右手、侧手、逆光、手出画、两人同时入镜各试 1 分钟；确认不误触。
6. 阶段二：手进篮子 → 只提示/触发 scan；确认物品仍需确认卡。
7. 阶段三：指左/中/右 → 只出确认卡；触摸冲突 → 两张卡。
8. 阶段四：张开手 → 只高亮/提示；击掌 → 触觉才成功；视觉靠近不播掌声。
9. 阶段五：OK/竖拇指 → 只提示；休息后不再采样。
10. 阶段六：默认不取帧；成人开启后挥手/靠近；成人确认真实击掌。
11. 杀掉 sidecar → 游戏静默降级；图卡/机械手正常。
12. 家长关闭 `hand_hints_enabled` → 立即停采样、关摄像头流。
13. 查看日志：无画面/关键点/人脸/情绪字段；`privacy_blocked=0`。
14. 连续玩 15 分钟，记录 CPU/内存/温度；8 Hz 下不应卡顿。

---

## 5. 风险与边界

| 风险 | 表现 | 降级方案 |
|---|---|---|
| 侧手/手背/逆光 | 手势退化为 `unknown`，位置还行 | 只用手势高置信动作；位置规则仍可用；不提示“看不清” |
| 手出画/半只手 | 关键点贴边，容易误触 | 边缘 5% 只算“看见”；500 ms 无手重置；不提示 |
| 多人入镜/两只手 | 不知道是谁，可能误判 | 只取最高分；分数差 <0.10 且不同区 → `ambiguous`，不动作；绝不识别身份 |
| 摄像头差异/距离变化 | `palm_size` 阈值漂移 | 基线 + 比例法 + 现场标定；>30%/10 秒自动重标定 |
| CPU 占用 | 8 Hz + 服务推理占单核 | 持久流、JPEG、5/8 Hz 分阶段、低功耗 4 Hz、CPU>85% 自动降档、阶段五/六默认关 |
| 摄像头权限/被占用 | 取帧失败 | runtime 不可用；物品识别走原路径；图卡完整可玩；家长状态提示 |
| 儿童误触/快速挥动 | 误触发指向/挥手 | 多帧 + 停留 + 抖动/位移限制 + 冷却 + 确认卡；手部永不单独推进 |
| 服务未启动/端口冲突 | `None`/超时 | 静默降级；退避 2 Hz → 停用 → 30 秒重试；儿童界面无错误提示 |
| 阶段二自动 scan 误触发 | 重复看/重复确认卡 | 只触发 scan，不添加物品；8 秒冷却；`_vision_scanning` 防重入；每阶段 6 次 |
| 视觉与触摸/语音冲突 | 两个选择 | 6 秒冲突窗 + “两个不一样的想法”两张卡；不猜 |
| 视觉被当成成功确认 | 击掌/放置误判 | 明确写死：击掌只认触觉；放置只认模型/触摸；手部只提示 |
| 隐私越界 | 日志出现画面/关键点/情绪 | `FORBIDDEN_FIELDS` 拦截；只记 zone/gesture/motion/proximity；不存帧；本地回环 |
| 家长不知情 | 摄像头一直开 | 双开关 + 家长模式状态 + 一键关闭；阶段五/六默认关 |
| 镜像/左右混淆 | 指左显示右 | 不用 `handedness` 判人；`mirror_x` 配置 + 标定工具；区域边界可视化调试 |
| 时间戳/掉帧 | 规则计时不准 | 用 `time.monotonic()`；同时要求帧数和时间；时间跳跃 >2 秒重置规则 |
| 与物品识别抢摄像头 | 打不开/卡顿 | 一个 `CameraStream` 统一持有；模型复用 `take_frame`；旧 `capture_png` 只在没有 runtime 时用 |
| 过度提示 | 孩子被反复打断 | 每分钟 3 次/每阶段 6 次限额；冷却；休息/停止立即停 |

---

## 6. 开放问题（最多 5 条，附默认建议）

1. **演示版默认开还是关？**
   - 默认建议：**关**。产品默认 `hand_vision.enabled=false`、`parent_mode.hand_hints_enabled=false`；演示配置单独开，避免家长/评审误以为摄像头一直在看孩子。

2. **阶段四 `open_palm` 要不要自动把回合推进到“我准备好了”？**
   - 默认建议：**不自动**。只高亮“准备好了”+ 轻提示，仍要孩子点图卡/说“好了”。这样不会把“张手”误判成“完成放置”。

3. **阶段五 `ok/thumbs_up` 要不要允许“先比手势再选卡”？**
   - 默认建议：**不映射心情**。手势只提示“你想选哪一张”，真正选择仍用图卡/语音/AAC；选完后 2 秒内比手势只做确认加分，不改变选择。

4. **阶段六真实世界击掌要不要让视觉自动判断“成功了”？**
   - 默认建议：**不自动**。视觉只做提前量；真实击掌由成人点“我看到了”记录，避免把挥手/靠近误判为成功，也避免拍到/识别同伴。

5. **默认采样 8 Hz 还是更省电的 4 Hz？**
   - 默认建议：**活跃阶段 8 Hz，低功耗档 4 Hz**。阶段二/五/六用 5 Hz；阶段三/四用 8 Hz；如果 Mac 实测 CPU 超过 50%，整体降到 5 Hz，验收以不卡顿为准。

---

## 7. 交付前自检

- [x] 所有规则都有明确数值：帧数、持续时间、冷却、时间窗、超时、阈值。
- [x] 每个阶段都有场景目标、台词（可直接进 prompts 表）、交互、视觉规则、机械手、转场、验收点。
- [x] 每个阶段都写了“视觉能看到也绝不做”，防止规则越界。
- [x] 明确手部永远不是唯一判定；击掌只认触觉；物品只认模型/确认卡。
- [x] 明确默认关闭、家长开关、不可用降级、隐私红线。
- [x] 给出文件级/函数级改造清单、假服务设计、测试计划、验收命令、M1～M4 里程碑。
- [x] 给出 Linux 实测：MediaPipe 0.10.21，模型加载 1.21 s，640×480 空帧中位 27.1 ms、最慢 68.1 ms（CPU，无 GPU/EGL）；Mac 参考 15.6 ms 空帧、42.3 ms 双人图。
- [x] 不改游戏代码、不提交 `PROMPT_STAGE1.md` / `run-all.log` / `setup.log`。

---

## 8. 附：现有代码对照（方便开发时找入口）

| 现有能力 | 文件 | 入口 |
|---|---|---|
| 手部服务客户端 | `services/hand_vision.py` | `HandVisionClient.detect_png()` / `HandObservation` |
| 手部服务 | `services/hand_landmarker/server.py` | `ws://127.0.0.1:8766/hand` |
| 手势几何 | `services/hand_landmarker/gestures.py` | `analyze()` |
| 阶段二物品识别 | `services/vision_stage2.py` | `Stage2Vision.scan_once()` |
| 阶段三/四动作识别 | `services/vision_actions.py` | `VisionActionRecognizer.detect_once()`、`ActionDebouncer` |
| 阶段控制器基类 | `stages/game_stage.py` | `request_scan()`、`on_vision_action()`、`_show_clarify()`、`on_touch_detected()`、`_dispatch_reward()` |
| 阶段二控制器 | `stages/stage2.py` | `request_scan()`、`on_vision_result()`、`_dispatch_success_hand()` |
| 阶段三 | `stages/stage3.py` | `_vision_choice()`、`_propose_vision()`、`_apply_vision()` |
| 阶段四 | `stages/stage4.py` | `_vision_choice()`、`_propose_vision()`、`_apply_vision()`、`_highfive_invited` |
| 阶段五 | `stages/stage5.py` | `_on_choice_accepted()`、`on_touch_detected()` |
| 阶段六 | `stages/stage6.py` | `_on_prompt()`、`_highfive_done` |
| 机械手白名单 | `services/hand.py`、`services/hand_stage2.py` | `perform()`、`TOUCH_ACTIONS` |
| 奖励手势 | `services/reward_gestures.py` | `RewardGesturePicker.choose()` |
| 触觉/击掌 | `hand_worker.py` | `touch_detected`、`highfive_result`（12 秒硬超时） |
| 假机械手桥接 | `tools/fake_hand_bridge.py` | `FakeHandBridge` |
| 无头验收工具 | `tools/acceptance_common.py` | `FakeVision`、`FakeVisionActions`、`Checks` |
| 配置读取 | `core/config.py` | `DEFAULTS`、`load_config`、`cfg_get` |
| 事件隐私 | `core/events.py` | `FORBIDDEN_FIELDS`、`StageEventLog` |

---

**方案结束。** 本文件只做设计，未修改任何游戏代码；下一步按 M1 开始实施。
