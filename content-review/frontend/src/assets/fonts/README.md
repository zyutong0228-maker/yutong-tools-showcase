# 字体

`NotoSansSC-subset.woff2` 是思源黑体（Noto Sans SC）的裁剪版，保留了字重轴，一个文件就能显示 100–900 所有粗细。

- 来源：Google Fonts 仓库 `ofl/notosanssc/NotoSansSC[wght].ttf`（2026-11-10 下载）。
- 授权：SIL Open Font License 1.1，全文见同目录 `OFL.txt`。授权允许修改和随软件分发；保留名称“Source”没有使用。
- 裁剪了什么：只留下 GB2312 的 6763 个常用汉字、ASCII 和常用标点符号、全角符号，再加上项目源码里出现过的所有字符，共 8141 个字符，去掉了字形微调信息（hinting）。不在里面的字会自动用系统字体显示。
- 重新生成（需要 fonttools 和 brotli，建议装在临时虚拟环境里，不要装进项目）：

```bash
python -m fontTools.subset "NotoSansSC[wght].ttf" --text-file=chars.txt \
  --flavor=woff2 --layout-features='*' --no-hinting \
  --output-file=NotoSansSC-subset.woff2
```

`chars.txt` 的生成方法：GB2312 一、二级汉字（字节 0xB0A1–0xF7FE 按 gb2312 解码），加上 U+0020–007E、U+00A0–00FF、U+2000–206F、U+2190–22FF、U+2460–257F、U+25A0–25FF、U+3000–303F、U+FF00–FFEF，再加上 `frontend/src` 与 `backend` 里出现过的全部非 ASCII 字符。以后界面新增了生僻字，按这个方法重新生成一次即可。
