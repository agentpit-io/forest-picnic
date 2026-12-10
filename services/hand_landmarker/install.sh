#!/usr/bin/env bash
# 一键安装 MediaPipe Hand Landmarker sidecar（独立环境，不污染游戏主 .venv）
# 用法：cd services/hand_landmarker && ./install.sh
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3.12}"
MODEL_URL="https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
MODEL_SHA256="fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"

echo "== 1/4 检查 Python =="
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "❌ 未找到 $PYTHON。MediaPipe 0.10.21 只支持 Python 3.9–3.12，请安装 python3.12（brew install python@3.12）。" >&2
  exit 1
fi
"$PYTHON" - <<'PY'
import sys
if not ((3, 9) <= sys.version_info[:2] <= (3, 12)):
    raise SystemExit(f"❌ 需要 Python 3.9–3.12，当前 {sys.version.split()[0]}")
print("✅ Python", sys.version.split()[0])
PY

echo "== 2/4 创建独立虚拟环境 .venv =="
if [ ! -x .venv/bin/python ]; then
  "$PYTHON" -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip >/dev/null

echo "== 3/4 安装依赖（mediapipe 0.10.21，约 200MB）=="
# mediapipe 的间接依赖 sentencepiece 在 Intel Mac + Python 3.12 上没有轮子；
# 它只服务文本任务，视觉取点不需要，因此 mediapipe 用 --no-deps 安装，再补最小依赖。
.venv/bin/python -m pip install --no-deps mediapipe==0.10.21
.venv/bin/python -m pip install -r requirements.txt
# matplotlib 安装时可能把 numpy 升到 2.x，mediapipe 要求 <2，最后再钉一次。
.venv/bin/python -m pip install "numpy==1.26.4"

echo "== 4/4 检查模型 =="
mkdir -p models
if [ ! -s models/hand_landmarker.task ]; then
  echo "下载 hand_landmarker.task ..."
  curl -fL --retry 3 --connect-timeout 15 -o models/hand_landmarker.task "$MODEL_URL"
fi
actual="$(shasum -a 256 models/hand_landmarker.task | awk '{print $1}')"
if [ "$actual" != "$MODEL_SHA256" ]; then
  echo "❌ 模型校验失败：$actual" >&2
  exit 1
fi
echo "✅ 模型 sha256 校验通过"

echo "== 冒烟自检 =="
.venv/bin/python selftest.py
echo
echo "安装完成。启动服务："
echo "  .venv/bin/python server.py                 # 请求/响应模式（游戏传帧）"
echo "  .venv/bin/python server.py --camera 0      # 服务自己开摄像头，主动推送"
echo "实时预览：.venv/bin/python demo.py"
