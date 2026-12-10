# 本地手部关键点服务（MediaPipe Hand Landmarker）

给孩子游戏提供「看到了哪只手、几只手、什么手势、掌心在哪、离镜头多远」的本地能力。
游戏主程序通过一条本机 WebSocket 调用，摄像头画面不出本机、不落盘。

## 为什么不装进游戏主环境

`mediapipe 0.10.21` 要求 `numpy<2`，并会带上 opencv-contrib 4.11；游戏主 `.venv`
是 `numpy 2.x + opencv 5.x`。直接装进去会把主环境降级，影响已验收的摄像头识别。

所以这里是一个**独立小服务**：自己带 `.venv`，只做一件事——收一帧图，回手部关键点。
游戏侧 `services/hand_vision.py` 不导入 mediapipe，两边环境完全隔离，服务挂了游戏照常跑。

## 安装（一次性）

```bash
cd services/hand_landmarker
./install.sh
```

脚本会：建 `.venv` → 装 mediapipe（`--no-deps`，绕开 Intel Mac 上没有轮子的
sentencepiece）→ 装最小依赖并锁回 `numpy 1.26.4` → 下载模型并校验 sha256 → 跑自检。

模型：`models/hand_landmarker.task`（7.5 MB，sha256 `fbc2a300...07cde1`），
`.gitignore` 已排除，换机器重新跑 `install.sh` 即可。

## 启动

```bash
cd services/hand_landmarker

# 1) 请求/响应模式（推荐，游戏自己取帧）
.venv/bin/python server.py

# 2) 服务自开摄像头主动推送（省掉游戏取帧，15 fps）
.venv/bin/python server.py --camera 0

# 3) 摄像头时序跟踪（更稳，需递增时间戳，仅自开摄像头模式用）
.venv/bin/python server.py --camera 0 --mode video
```

默认只绑定 `127.0.0.1:8766`，不监听公网。`--port` 可改端口，
`--num-hands` 改最多识别几只手（默认 2）。

## 协议

连接建立后服务先发一条 `hello`。之后：

| 游戏发送 | 服务返回 |
|---|---|
| `{"type":"ping"}` | `{"type":"pong", ...}`（含版本/模式） |
| 二进制 PNG/JPEG 字节 | `{"type":"hands", "hands":[...]}` |
| `{"type":"detect","image_base64":"...","format":"png"}` | 同上 |

`hands` 里每只手：

```json
{
  "index": 0,
  "handedness": "Left",
  "score": 0.96,
  "gesture": "open_palm",
  "gesture_confidence": 0.85,
  "open_palm": true,
  "fist": false,
  "fingers": {"index": true, "middle": true, "ring": true, "pinky": true},
  "thumb_extended": true,
  "palm_center": [0.58, 0.39],
  "palm_size": 0.099,
  "landmarks": [[0.61, 0.52, -0.01], "...共 21 个"]
}
```

- 坐标是归一化的 `[0,1]`，原点左上；`z` 是相对腕部的深度。
- `palm_size` 是掌心尺寸（腕→各指根的平均距离），手离镜头越近数值越大，
  可直接当「手离摄像头多远」的代理量。
- 手势：`open_palm / fist / point / victory / three / ok / thumbs_up / unknown`，
  由 `gestures.py` 用 21 点纯几何判定，不依赖模型输出。

## 游戏里怎么用

```python
from services.hand_vision import HandVisionClient

client = HandVisionClient(logger=logger)   # 默认 ws://127.0.0.1:8766/hand
png = camera.capture_png()                 # 复用现有 CameraService
hands = client.detect_png(png, timeout_s=1.0)

if hands is None:
    ...        # 服务不可用/超时：静默降级，走图卡/机械手
elif not hands:
    ...        # 画面里没有手
else:
    for hand in hands:
        hand.open_palm, hand.palm_center, hand.palm_size, hand.gesture
```

失败一律返回 `None`，不抛异常，符合项目「不可用就降级」的约定。

验证：

```bash
# 用游戏主环境（不是 sidecar 环境）取图并调用，证明隔离生效
.venv/bin/python tools/hand_landmarker_check.py --image /tmp/hand.jpg

# 用摄像头实时验证
.venv/bin/python tools/hand_landmarker_check.py
```

## 性能（Intel Mac，CPU）

| 场景 | 耗时 |
|---|---|
| 640×480 空帧 | 中位 14.4 ms，最慢 21.7 ms |
| 640×960 双人双手图 | 41–45 ms |
| 单元测试 | 13/13 通过（纯几何，不加载模型） |

按 15–25 fps 取帧完全够用；如果只做「击掌/挥手」判定，不需要每帧都跑。

## 隐私与安全

- 只监听 `127.0.0.1`，局域网/公网访问不到。
- 服务不保存任何画面：二进制帧只在内存里解一次码，返回关键点后即丢弃。
- `demo.py --image` 会保存一张**标注图**到本目录 `logs/`，仅用于调试，已在 `.gitignore` 排除。
- 不做人脸、情绪、注视、能力判断；只输出手的位置和形状。

## 常见问题

**摄像头没画面 / 打开失败**
macOS 需要给终端（或运行游戏的 App）摄像头权限：
系统设置 → 隐私与安全性 → 摄像头 → 勾选对应程序。改完要重启该程序。

**`import mediapipe` 报 matplotlib**
mediapipe 顶层 `__init__` 会 import `solutions.drawing_utils`，所以依赖里有 matplotlib —
不要删，装了 matplotlib 后要确认 numpy 仍是 `1.26.4`（`install.sh` 最后一步会重新锁）。

**端口被占用**
`lsof -nP -iTCP:8766 -sTCP:LISTEN` 查进程，或 `server.py --port 8767`，游戏侧
`HandVisionClient(url="ws://127.0.0.1:8767/hand")` 对上即可。

**开机自启（可选）**
不想每次手动开服务，可以加一个 launchd plist，登录后自动跑
`server.py --port 8766`，崩溃自动拉起；只在本机使用，不对外暴露。

## 文件

```text
install.sh      # 一次性安装
server.py       # WebSocket 服务（请求/响应 + 摄像头推送）
core.py         # MediaPipe 封装：加载模型、推理、画骨架、开摄像头
gestures.py     # 21 点 → 手势（纯 Python，可单测）
demo.py         # 实时演示 / 单图验证 / 保存标注图
selftest.py     # 安装自检
tests/          # 手势单元测试
models/         # hand_landmarker.task（install.sh 下载，不进仓库）
```
