# 《森林小伙伴的彩虹野餐》第二幕开发方案

> 范围：**只做第二幕「表达自己：野餐篮里放什么」**  
> 与阶段一并存：阶段一入口 `app.py` 不改；第二幕独立入口 `app_stage2.py`  
> 日期：2026-12-09 · 分支：`stage1`（阶段一交付后继续开发）

---

## 1. 目标

给孩子一个真实、有意义的选择机会：野餐篮里放什么、要不要帮助、要不要休息。
核心体验一句话：

> 把真实玩具放进去会被接受，选「不要」会被接受，选「先不放」也会被接受；
> 摄像头/语音结果都必须经过图卡确认，任何能力坏了都能继续玩。

不做的事：不判断对错、不催促、不倒计时、不做阶段三内容（只做占位页）。

---

## 2. 里程碑

### M1（必须）图卡 + 语音 + 机械手

- 独立入口 `app_stage2.py`、`config_stage2.yaml`；
- `core/prompts_stage2.py`：一条 prompt 同时绑定字幕/动画/语音/手部；
- `core/state_machine_stage2.py`：纯逻辑状态机，不依赖 Qt；
- `stages/stage2.py`：控制器，顺序固定为「字幕 → 语音 → 手部」；
- `ui/stage2_window.py` + `ui/stage2_scene.py`：野餐篮场景、森林配色、低刺激；
- 首屏主卡「放好啦 / 先不放」+ 固定沟通栏「帮助 / 不要 / 休息 / 停止」；
- 真实玩具放进篮子 → 点「放好啦」/自动扫描 → 识别中文物品 →
  确认卡 → 篮子出现标签 + 对应台词 →「继续放 / 够了 / 换一个」；
- 够了/先不放/跳过 → 转场台词 → 阶段三占位页；
- 不要 → 移除当前候选、不追问；帮助 → 放大「放好啦」+ H05；休息 → 暂停可回；
  停止 → 保存进度、平静结束；
- 语音：复用 `Stage1Voice`；按键说话复用 `Stage1ASR`，注入第二幕词表；
  语音结果一律先变成「你放了小汽车。对吗？是 / 换一个」图卡确认；
- 机械手：只允许 H05（open_palm）与 H08（rest + stop）；H02/H04 指向不支持，
  只记录 `hand_unavailable(pointing_not_supported)`，不伪造动作；
- 事件：`stage2_start/prompt/choice/basket_added/basket_removed/confirmation/
  transition/vision_result/pause/resume/stop/end` 等；不记原始音视频；
- 测试：prompts / state machine / controller / UI smoke 全覆盖；
  `tools/acceptance_stage2.py` 用假桥接跑通主路径并出 3 张截图。

### M2（本阶段已完成）摄像头任意物品识别

- `services/vision_stage2.py`：`CameraService` 取帧 → ROI 裁剪（内存）→
  `ModelClient.vision()` → 返回 `{objects, primary, confidence, bucket}`；
- 识别结果不写死类别，返回简短中文名词：小汽车、玩偶、积木、手机、水杯等；
- 默认开启；需要环境变量 `ONEAPI_API_KEY` 与可用摄像头，缺失时静默停用；
- 高/中置信度 → 通用确认卡「你放了小汽车。对吗？」；
  低置信度/未知/失败 → 静默回到主提示，不加入篮子；
- 连续失败 3 次自动停用识别，避免反复请求；
- 识别只判断物品类别，不判断儿童、手、脸、情绪、注视；
- 单元测试覆盖中文解析、量词剥离、人物标签拒绝、置信度分档、无凭据、
  失败降级、隐私字段。

---

## 3. 状态流

```text
IDLE → S2_BASKET（空篮 + 放好啦/先不放）
S2_BASKET
  ├─ 放好啦 → 扫描识别 → S2_CONFIRM → 是 → S2_AFTER_ADD
  ├─ 先不放 → S2_NONE（继续选 / 够了 / 跳过，空篮不催促）
  └─ 够了   → S2_TRANSITION → S2_NEXT（阶段三占位）
S2_AFTER_ADD
  ├─ 继续放 → S2_BASKET（放好啦 + 够了）
  ├─ 够了   → S2_TRANSITION
  └─ 换一个 → 移除刚放的玩具 → S2_BASKET
S2_CONFIRM（语音/视觉结果）→ 是 / 换一个
S2_HELP（简化选项）→ 放好啦 / 先不放 / 继续选；再点帮助回到普通选项
任意普通状态 → S2_PAUSE（休息）→ 继续（保留篮子）/ 今天到这里
任意非结束状态 → S2_END（停止，保存进度）
```

优先级：**停止 > 休息 > 帮助/不要 > 普通选择**；任何普通动画不能覆盖休息/停止。

---

## 4. 台词与动作表（节选）

| prompt_id | 字幕 | 手部 |
|---|---|---|
| S2_START_01 | 把玩具放进篮子 | 无 |
| S2_LOOK_01 | 我看看… | 无 |
| S2_SCAN_RETRY_01 | 放稳一点，再试一次 | 无 |
| S2_ITEM_ADDED_01 | 小汽车放进篮子啦 | H10（第一件）/ H09（第二件） |
| S2_NONE_01 | 先不放 | H11 碰拳 |
| S2_HELP_01 | 一起看看 | **H05 open_palm** |
| S2_NO_01 | 不要也可以 | 无 |
| S2_CONFIRM_ITEM_01 | 你放了小汽车。对吗？ | 无 |
| S2_REST_01 | 休息中 | **H08** |
| S2_STOP_01 | 今天先结束 | **H08** |
| S2_TRANSITION_01 | 去找找还需要什么 | 无 |
| S2_NEXT_01 | 下一站：一起探索 | 无 |

休息/停止 `voice_on_enter=False`：立即静音，但字幕和 H08 照常由同一条 prompt 触发。

---

## 5. 工程结构

```text
app_stage2.py                  # 第二幕独立入口
config_stage2.yaml             # 第二幕配置（摄像头识别默认开启）
core/prompts_stage2.py         # 台词/动作/词表
core/state_machine_stage2.py   # 纯状态机
stages/stage2.py               # 控制器（屏幕/语音/手部/确认）
ui/stage2_window.py            # 第二幕窗口 + 固定沟通栏
ui/stage2_scene.py             # 野餐篮/团团 QPainter 场景
services/hand_stage2.py        # H05/H08 白名单
services/vision_stage2.py      # 摄像头道具识别（可选）
tools/acceptance_stage2.py     # 无头三轮验收
tests/test_stage2_*.py         # prompts / 状态机 / 控制器 / UI / 视觉
```

复用而不改行为：`core/config.py`、`core/events.py`（只新增事件类型）、
`core/session.py`、`services/tts.py`、`services/asr.py`（新增可选词汇参数）、
`ui/cards.py`（新增第二幕标签与可配置顺序）。

---

## 6. 验收标准

1. 首屏 3 秒内出现「放好啦 / 先不放」+ 固定沟通栏；主卡 ≥220×130、文字 32px；
2. 放玩具 → 识别 → 确认卡 → 篮子出现标签 + 台词 → 够了 → 转场 → 阶段三占位；
3. 先不放不催促；不要移除候选且不追问；帮助 H05 + 放大图卡；
   休息可回；停止保存进度并结束；
4. 视觉/语音结果必须图卡确认；低置信度回退；停止/休息/不要优先；
5. 机械手只出现 H05/H08/H09/H10/H11；H02/H04 只记录不可用；
6. 日志无原始音视频字段；界面无失败/错误/倒计时文案；
7. 全体单测全绿；`tools/acceptance_stage2.py --runs 3` 全绿。
