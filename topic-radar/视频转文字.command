#!/bin/bash
# 视频转文字（第 1 步：机器识别初稿）：在访达里双击打开。不需要 AI，不需要联网。
cd "$(dirname "$0")" || exit 1
for PY in "$HOME/.workbuddy/binaries/python/envs/default/bin/python3" /usr/local/bin/python3 /opt/homebrew/bin/python3 /usr/bin/python3; do
  [ -x "$PY" ] && break
done
W="$PWD/维护用/源码/common/wxc.py"

echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "视频转文字（机器识别初稿）"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "只识别成文字，不整理。有 SenseVoice 时用它（快很多），没有就用 Whisper。已经识别过的会自动跳过，中途关掉下次会接着做。"
echo
folders=()
while IFS= read -r d; do folders+=("$d"); done < <(find "$PWD/视频号素材" -mindepth 1 -maxdepth 1 -type d ! -name '.*' | sort)
i=1
for d in "${folders[@]}"; do echo "  $i. $(basename "$d")"; i=$((i+1)); done
read -r -p "转哪个文件夹？输入数字：" n
folder="${folders[$((n-1))]}"
if [ -z "$folder" ] || [ ! -d "$folder" ]; then echo "没有这个选项"; read -r -p "按回车键关闭窗口……"; exit 1; fi
echo
echo "  1. 后台慢慢转（电脑不卡，更久）"
echo "  2. 正常（默认）"
echo "  3. 尽快（电脑会很卡）"
read -r -p "选哪个？（直接回车 = 2）：" s
case "$s" in 1) speed=slow ;; 3) speed=fast ;; *) speed=normal ;; esac
echo
echo "开始：$(basename "$folder")，速度 $speed。可以去做别的，别合上笔记本盖子。"
echo
/usr/bin/caffeinate -i "$PY" "$W" transcribe run --input "$folder" --speed "$speed" 2>&1 \
  | grep --line-buffered -E "正在转写|\"识别引擎\"|\"本次完成\"|\"已做过跳过\"|\"还没做\"|\"失败\"|\"原因\"|错误" \
  | sed -u -e 's/^ *//' -e 's/"本次完成"/本次完成/' -e 's/"已做过跳过"/以前做过、跳过/' -e 's/"还没做"/还没做/' -e 's/"失败"/失败/' -e 's/"原因"/原因/'
echo
echo "结束。识别稿在每条作品文件夹里的“原始识别稿.txt”（机器原文，有错字，还要整理）。"
read -r -p "按回车键关闭窗口……"
