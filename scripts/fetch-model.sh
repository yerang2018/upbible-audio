#!/usr/bin/env bash
# 공개 목소리 모델(Supertonic 3)과 공식 예제 코드를 정해 둔 판에서 내려받고, 파일이 그대로인지 검사합니다.
set -euo pipefail
cd "$(dirname "$0")/.."
REV=aafc6e32416a594460b32413efc49d7fe4ce6d46
BASE="https://huggingface.co/supertone-oss-archive/supertonic-3/resolve/$REV"
mkdir -p model/onnx model/voice_styles
for f in onnx/duration_predictor.onnx onnx/text_encoder.onnx onnx/tts.json onnx/unicode_indexer.json \
         onnx/vector_estimator.onnx onnx/vocoder.onnx \
         voice_styles/F1.json voice_styles/F5.json voice_styles/M2.json voice_styles/M5.json; do
  curl -fsSL --retry 5 --retry-delay 5 -o "model/$f" "$BASE/$f"
done
curl -fsSL --retry 5 --retry-delay 5 -o model/helper.py \
  "https://raw.githubusercontent.com/supertone-oss-archive/supertonic/912c54b435276d68d41c7347c9aac5cf4f8aa4b7/py/helper.py"
sha256sum -c model.sha256
