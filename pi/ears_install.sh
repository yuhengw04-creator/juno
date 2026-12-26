#!/bin/bash
# Juno: the speech programs for the Pi's own ears and voice. Run once on the Pi, online:   bash ~/juno/ears_install.sh
# Downloads about 360 MB:  sherpa-onnx (Apache 2.0)  +  SenseVoice recognition (228 MB)  +  Silero voice detection  +  two Piper voices (English, Chinese).
# Nothing is changed in the system's own Python: the packages go into ~/juno/venv, the models into ~/juno/models.
set -e
cd "$(dirname "$0")"
REL=https://github.com/k2-fsa/sherpa-onnx/releases/download
echo "== 1/3  Python packages (into ./venv)"
[ -x venv/bin/python3 ] || python3 -m venv --system-site-packages venv
venv/bin/python3 -c "import numpy" 2>/dev/null || venv/bin/pip install numpy
# below version 2: sherpa-onnx 2 took out the part that reads English for the Piper voice (espeak-ng), and that voice then makes no sound
venv/bin/pip install --only-binary :all: 'sherpa-onnx<2'
venv/bin/python3 -c "import sherpa_onnx, numpy; print('sherpa-onnx', sherpa_onnx.__version__, ' numpy', numpy.__version__)"
echo "== 2/3  models (into ./models)"
mkdir -p models && cd models
fetch(){ # fetch <file> <url>: download unless it is already here; a broken download never keeps the final name
  if [ -e "$1" ]; then echo "have $1"; else wget -q --show-progress -O "$1.part" "$2" && mv "$1.part" "$1"; fi; }
unpack(){ # unpack <folder> <archive name> <url>
  if [ -d "$1" ]; then echo "have $1"; else fetch "$2" "$3" && tar xjf "$2" && mv "$2" "$2.done"; fi; }
fetch silero_vad.onnx $REL/asr-models/silero_vad.onnx
unpack sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17 sense-voice.tar.bz2 $REL/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2
unpack vits-piper-en_US-lessac-medium piper-en.tar.bz2 $REL/tts-models/vits-piper-en_US-lessac-medium.tar.bz2
unpack vits-piper-zh_CN-xiao_ya-medium piper-zh.tar.bz2 $REL/tts-models/vits-piper-zh_CN-xiao_ya-medium.tar.bz2
cd ..
du -sh models venv | sed 's/^/   /'
echo "== 3/3  self-test (the Pi speaks test phrases to itself and listens to them)"
venv/bin/python3 ears_selftest.py
echo
echo "Done. Start Juno with the new Python:   cd ~/juno && venv/bin/python3 brain.py"
