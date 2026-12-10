# 第二幕交付说明：野餐篮里放什么

> 交付日期：2026-12-09  
> 分支：`stage1`（阶段一已交付，第二幕与其并存）  
> 入口：`app_stage2.py`，不替换阶段一 `app.py`

---

## 1. 如何运行

```bash
cd /path/to/forest-picnic

# 无头自检（启动 → 野餐篮首屏 → 截图 → 退出）
QT_QPA_PLATFORM=offscreen .venv/bin/python app_stage2.py --selftest
# 截图：logs/stage2_skeleton.png

# 正常窗口（有显示器 / Mac）
.venv/bin/python app_stage2.py

# 不连真实机械手（开发/演示）
.venv/bin/python app_stage2.py --mock-hand

# 关闭手部 / 配音
.venv/bin/python app_stage2.py --no-hand
.venv/bin/python app_stage2.py --no-voice

# 全屏
.venv/bin/python app_stage2.py --fullscreen
```

无显示器、无手部、无摄像头、无麦克风、无 TTS 凭据都能启动；图卡路径照常。
摄像头识别是主路径，默认开启；见第 5 节。

---

## 2. 孩子看到什么

```text
状态栏（成人小字）：手部 / 配音 / 麦克风 / 摄像头
森林草地 + 野餐篮（空篮 / 小汽车 / 积木等真实玩具标签）+ 团团
标题：野餐篮放什么？
字幕
┌──────┐ ┌──────┐
│放好啦│ │先不放│
└──────┘ └──────┘
      帮助    不要    休息    停止
```

- 主图卡 ≥220×130、文字 32px；「帮助」态「放好啦」放大到 300×180、42px。
- 主路径：孩子把真实玩具/道具放进篮子 → 点「放好啦」或自动扫描 →
  识别出中文物品 → 确认卡「你放了小汽车。对吗？」→ 是 / 换一个。
- 识别确认后：篮子出现对应标签，出现「继续放 / 够了 / 换一个」。
- 先不放：篮子保持空，不催促；可继续、够了或跳过。
- 不要：移除当前候选，不追问原因。
- 帮助：简化选项（放好啦放大）+ 机械手 H05 张开手掌；再点帮助收起。
- 休息：暂停，任意时候「继续」回到野餐篮，篮子保留。
- 停止：保存进度，平静结束；结束页可「回到开始」。

状态流与台词表见 `docs/STAGE2_PLAN.md`。

---

## 3. 语音与确认

- TTS 复用 `Stage1Voice`：固定团团声线 `tuantuan_zh_cn_v1` / 讯飞 `xiaoqi`；
  `assets/audio/<prompt_id>.mp3|wav` → 讯飞缓存 → 系统语音 → 静默字幕。
- 字幕先出，语音后到；休息/停止立即静音。
- 按键说话复用 `Stage1ASR`，第二幕词表：
  `苹果 / 香蕉 / 饼干 / 不要 / 帮帮我 / 休息 / 停止 / 够了 / 先不放 / 换一个 / 是 / 继续 / 跳过`。
- 识别出的任意物品、够了/先不放/跳过等结果**不直接执行**，先显示
  「你放了小汽车。对吗？」+「是 / 换一个」图卡；不确定或低置信度回退图卡。
- 「停止 / 休息 / 不要」是高优先级意图，识别到后立即响应（中置信度也执行）；
  低置信度不阻止屏幕按钮。
- 无麦克风/无凭据：麦克风按钮显示「麦克风」但不可用，图卡照常。

---

## 4. 机械手

| 动作 ID | 桥接动作 | 时机 | 说明 |
|---|---|---|---|
| H05 | `open_palm` | 孩子选择「帮助」 | 动作前屏幕提示「团团张开手掌」 |
| H08 | `stop` + `rest` | 休息 / 停止 / 关窗异常 | 立即安全归位 |
| H09 | `high_five` | 成功放入第二件物品 | 张掌邀请，触觉确认后播放 5 秒掌声 |
| H10 | `ok_sign` | 成功放入第一件物品 | OK 手势（非接触）+ 5 秒低音量掌声 |
| H11 | `fist_bump` | 孩子选择「先不放」 | 先缓慢握软拳停住，再邀请轻碰拳背 |

- 只允许 H05/H08/H09/H10/H11；适配器 `services/hand_stage2.py` 拒绝其他动作。
- V2 的苹果/香蕉指向 H02/H04 桥接尚不支持：**不伪造指向动作**，
  只记录 `hand_unavailable(reason=pointing_not_supported, target=apple/banana/cookie)`
  后继续；篮子图卡和台词照常。
- 手部未连接：动作进入后台队列，连上后补发；仍不可用则记录 `hand_unavailable`，
  界面无提示、游戏继续。
- H09/H11 等待 10 秒无接触自动回退，H08 归位，不出现失败提示。
- 验收用假桥接会收到 `open_palm` / `rest` / `stop` / `ok_sign` / `high_five` / `fist_bump`，
  没有 wave/H02/H04。

---

## 5. 摄像头物品识别（M2，主路径）

打开方式：

```bash
export ONEAPI_API_KEY=...            # 只从环境变量读取，不写进配置/日志
# config_stage2.yaml 已默认：
#   stage2.vision.enabled: true
#   camera.enabled: true
.venv/bin/python app_stage2.py
```

流程：孩子把真实玩具/道具放进篮子 → 点「放好啦」或自动扫描 →
`CameraService.capture_png()` → 内存中按 `stage2.vision.roi` 裁剪 →
`ModelClient.vision()` 返回
`{"objects":["小汽车"],"primary":"小汽车","confidence":0..1}`。

- 图片先裁剪到野餐篮/托盘区域，所以模型看到的物品按“已在框内”处理；
- 识别结果不写死类别，返回简短中文名词（小汽车、玩偶、积木、手机、水杯……）；
- 高/中置信度 → 通用确认卡「你放了小汽车。对吗？」+「是 / 换一个」；
- 确认后以中文标签放进篮子；已知苹果/香蕉/饼干仍复用原图卡，其余显示通用标签卡；
- 低置信度/unknown/人物或身体标签 → 不加入篮子，回到主提示；
- 无凭据/无摄像头自动停用；连续失败 3 次自动停用，避免反复请求；
- 只判断物品类别，不判断儿童、手、脸、情绪、注视；
- 画面只在内存中，不落盘、不写日志（日志只有类别/置信度档位/来源）。

无摄像头/无凭据时，「先不放」和语音路径仍可继续玩。

---

## 6. 事件与隐私

新增事件（`core/events.py`）：

```text
stage2_start / stage2_prompt / stage2_choice
stage2_basket_added / stage2_basket_removed
stage2_confirmation / stage2_confirm_result
stage2_help / stage2_pause / stage2_resume / stage2_stop / stage2_end
stage2_transition / stage2_vision_result / stage2_vision_fallback
```

复用：`session_start/end`、`stage_start/end`、`hand_cue/hand_action/
hand_unavailable`、`voice_request/stop/suppressed`、`asr_result`、`progress_saved`。

- 不记录原始音频、摄像头画面、人脸/声纹/情绪/注视/能力分数；
  `core/events.py` 会丢弃 `audio/frame/image/face/emotion/...` 字段；
- 语音识别日志只记意图、置信度档位、匹配词，不记原始文本；
- 进度文件 `logs/progress_stage2.json` 只保存 session、选择、篮内物品、停在哪一步。

---

## 7. 测试与验收结果

```bash
# 全部自动化测试（阶段一 + 第二幕）
cd tests && QT_QPA_PLATFORM=offscreen ../.venv/bin/python -m unittest discover -s . -p 'test_*.py'
# 244 tests, OK

# 第二幕无头三轮验收（假识别器 + 假桥接 + silent 语音）
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage2.py --runs 3
# 3/3 轮 PASS
# 明细：logs/acceptance_stage2_<时间>.json、每轮 *.events.jsonl / *.progress.json
```

验收覆盖：

- 首屏 3 秒内出现「放好啦 / 先不放」+ 固定沟通栏，尺寸/字号达标；
- 点放好啦 → 假识别器返回小汽车 → 确认卡 → 篮子出现 → 够了 → 转场 →
  阶段三占位 → 平静结束；
- 第二件积木 → H09 击掌；第一件小汽车 → H10 OK + 掌声；
- 回到开始 → 先不放（H11 碰拳）→ 帮助（H05 open_palm）→
  休息（H08 + 1 秒内 stop）→ 继续 → 停止（H08）；
- 机械手只有 H05/H08/H09/H10/H11；假桥接无 H02/H04/挥手；
- 日志无音视频字段；界面无失败/错误/倒计时文案；休息台词不再起新声音。

交付截图（`docs/screenshots/`）：

- `stage2_basket.png` 首屏：空野餐篮 + 放好啦/先不放 + 固定沟通栏
- `stage2_added.png` 篮子出现小汽车标签 + 继续放/够了/换一个
- `stage2_help.png` 帮助态：放好啦放大 + 固定沟通栏

---

## 8. 已知限制

- 服务器无显示器/声卡/真实机械手/摄像头/麦克风：自动化验收使用
  `QT_QPA_PLATFORM=offscreen` + 假桥接 + silent TTS；真机体验需在 Mac 上运行。
- 摄像头识别需要 `ONEAPI_API_KEY` 与可用摄像头；自动化验收用假识别器返回
  小汽车/积木，不依赖真实摄像头。真实识别效果需现场标定 ROI。
- H02/H04 指向动作桥接未支持：苹果/香蕉只做屏幕反馈 + 台词，不做机械手指向。
- 阶段三只做占位页「下一站：一起探索」，不含实际探索内容。
- 语音识别真实链路依赖讯飞凭据与麦克风；Mac 上测按键说话需安装 `sounddevice`
  （服务器 venv 故意不装，不影响图卡/TTS 验收）。
