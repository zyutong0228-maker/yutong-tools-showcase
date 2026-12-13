"""根据 Whisper 的语言代码和识别文本，初步判断是普通话还是粤语。

这只是给 AI 的参考，最终以 AI 读文本后的判断和用户确认为准：
- Whisper 的 zh 只表示“中文”，不区分普通话和粤语；
- 粤语口播有时会被 Whisper 直接写成普通话用字，文本里看不出粤语特征。
"""

import re

# 粤语书面用字，普通话文本里几乎不会出现。“呢”“今日”等两边都常见的字词不算。
CANTONESE_CHARS = set("嘅咗啲喺冇嚟唔佢哋噉乜嘢睇畀啱搵揾嗰係咩嘞囉冚俾攞嘥諗谂嚿")
CANTONESE_WORDS = ["点解", "點解", "边度", "邊度", "而家", "宜家", "琴日", "听日", "聽日", "乜嘢", "咁样", "咁樣", "唔该", "唔該", "系咪", "係咪"]


# 只在繁体里出现的常用字。粤语口播常被 Whisper 写成繁体中文，这是一个有用的旁证。
TRADITIONAL_CHARS = set("們個這說學會來為麼還時對話題點關幾樣經過動畫開發現讓長應該後間實隊區級"
                        "認識試習識選擇團與從數題課龍風險級後無萬兩電腦網頁")
# 粤语口播被写成普通话用字后仍常留下的说法
CANTONESE_HINTS = ["三间", "几间", "这间", "那间", "知不知", "有得选", "十分之", "亦可以", "稍为", "唔", "咁"]


def _hanzi_count(text):
    return len(re.findall(r"[\u4e00-\u9fff]", text))


def classify(text, whisper_code="unknown", probability=None):
    hanzi = _hanzi_count(text)
    char_hits = sum(1 for ch in text if ch in CANTONESE_CHARS)
    word_hits = sum(text.count(word) for word in CANTONESE_WORDS)
    hits = char_hits + word_hits
    density = (hits * 100.0 / hanzi) if hanzi else 0.0
    traditional = sum(1 for ch in text if ch in TRADITIONAL_CHARS)
    traditional_ratio = (traditional * 100.0 / hanzi) if hanzi else 0.0
    hint_hits = sum(text.count(word) for word in CANTONESE_HINTS)
    reasons = [f"Whisper 语言代码 {whisper_code}" + (f"（把握 {probability:.2f}）" if probability is not None else "")]
    reasons.append(f"粤语特征字词 {hits} 个，每百字 {density:.1f} 个")
    if traditional_ratio >= 2.0:
        reasons.append(f"识别稿是繁体字（每百字 {traditional_ratio:.1f} 个繁体字），粤语口播常这样")
    if hint_hits:
        reasons.append(f"有 {hint_hits} 处粤语常见说法（如“三间学校”“知不知”）")
    if not hanzi:
        result = "其他" if whisper_code not in ("zh", "yue", "unknown") else "不确定"
        reasons.append("文本里几乎没有汉字")
    elif whisper_code == "yue" or density >= 1.0:
        result = "粤语"
    elif density >= 0.3 or traditional_ratio >= 2.0 or hint_hits >= 2:
        result = "可能是粤语"
        reasons.append("文字写成了普通话用字，需要读稿判断，拿不准就问用户")
    elif whisper_code == "zh":
        result = "普通话"
        reasons.append("提醒：粤语口播有时会被写成普通话用字，听起来是粤语时请告诉我")
    else:
        result = "不确定"
    return {"判断": result, "依据": "；".join(reasons), "粤语特征数": hits, "繁体比例": round(traditional_ratio, 1), "汉字数": hanzi}


def parse_whisper_log(log):
    matches = re.findall(r"auto-detected language:\s*([\w-]+)\s*\(p\s*=\s*([0-9.]+)\)", log or "", re.IGNORECASE)
    if not matches:
        return "unknown", None
    code, probability = matches[-1]
    return code.lower(), float(probability)
