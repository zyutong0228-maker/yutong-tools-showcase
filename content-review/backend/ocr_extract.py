"""
从小红书创作者后台截图中自动提取数据指标（macOS Vision 框架 OCR）
"""
import re
import sys
import tempfile
import os


def is_ocr_available():
    """检查当前系统是否支持 OCR（仅 macOS）"""
    if sys.platform != "darwin":
        return False
    try:
        import Vision  # noqa: F401
        return True
    except ImportError:
        return False


def extract_text_from_image(image_bytes):
    """
    通用 OCR：从图片中识别所有原始文字。
    返回 (texts, error_msg)。
    texts: ["第一行文字", "第二行文字", ...]（从上到下顺序）
    """
    try:
        import Vision
        import Quartz
        from Foundation import NSURL
    except ImportError:
        return [], "需要安装 pyobjc-framework-Vision（pip install pyobjc-framework-Vision pyobjc-framework-Quartz）"

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(image_bytes)
        tmp_path = f.name

    try:
        url = NSURL.fileURLWithPath_(tmp_path)
        source = Quartz.CGImageSourceCreateWithURL(url, None)
        if source is None:
            return [], "无法读取图片"
        image = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
        if image is None:
            return [], "无法解析图片"

        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLanguages_(["zh-Hans", "en"])
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)

        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(image, None)
        success, error = handler.performRequests_error_([request], None)
        if not success:
            return [], f"OCR 识别失败：{error}"

        # 收集识别结果，按垂直位置排序（Vision 坐标系：左下角为原点）
        text_items = []
        for obs in request.results():
            candidates = obs.topCandidates_(1)
            if candidates and len(candidates) > 0:
                text = candidates[0].string()
                bbox = obs.boundingBox()
                text_items.append({
                    "text": text,
                    "cy": bbox.origin.y + bbox.size.height / 2,
                })

        if not text_items:
            return [], None

        # 按垂直位置从下到上排序（Vision 坐标系）→ 转换为从上到下
        text_items.sort(key=lambda x: x["cy"], reverse=True)
        texts = [item["text"] for item in text_items]
        return texts, None

    finally:
        os.unlink(tmp_path)


def extract_metrics_from_image(image_bytes):
    """
    从截图中识别文字并提取数据指标。
    返回 (metrics_dict, error_msg)。
    metrics_dict: {'followers': 1234, 'new_followers': 56, ...}
    """
    try:
        import Vision
        import Quartz
        from Foundation import NSURL
    except ImportError:
        return None, "需要安装 pyobjc-framework-Vision（pip install pyobjc-framework-Vision pyobjc-framework-Quartz）"

    # 写入临时文件供 Vision 读取
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(image_bytes)
        tmp_path = f.name

    try:
        url = NSURL.fileURLWithPath_(tmp_path)
        source = Quartz.CGImageSourceCreateWithURL(url, None)
        if source is None:
            return None, "无法读取图片"
        image = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
        if image is None:
            return None, "无法解析图片"

        # 创建 OCR 请求
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLanguages_(["zh-Hans", "en"])
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)

        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(image, None)
        success, error = handler.performRequests_error_([request], None)
        if not success:
            return None, f"OCR 识别失败：{error}"

        # 收集识别结果（文字 + 位置）
        text_items = []
        for obs in request.results():
            candidates = obs.topCandidates_(1)
            if candidates and len(candidates) > 0:
                text = candidates[0].string()
                bbox = obs.boundingBox()
                text_items.append({
                    "text": text,
                    "cx": bbox.origin.x + bbox.size.width / 2,
                    "cy": bbox.origin.y + bbox.size.height / 2,
                })

        metrics = _match_labels_to_numbers(text_items)
        return metrics, None

    finally:
        os.unlink(tmp_path)


# ── 数字解析 ──

def _parse_number(text):
    """将文本转为数值，支持逗号分隔、万、百分号等"""
    text = text.strip().replace(",", "").replace("，", "").replace(" ", "")

    # 百分比 → 浮点数（如 5.3% → 5.3）
    if "%" in text or "％" in text:
        text = text.replace("%", "").replace("％", "")
        try:
            return float(text)
        except ValueError:
            return None

    # 万 → 整数
    if "万" in text:
        text = text.replace("万", "")
        try:
            return int(float(text) * 10000)
        except ValueError:
            return None

    # 普通整数
    try:
        return int(float(text))
    except ValueError:
        return None


# ── 标签 → 字段映射 ──

_LABEL_MAP = {
    "粉丝": "followers",
    "涨粉": "new_followers",
    "新增粉丝": "new_followers",
    "净涨粉": "new_followers",
    "净涨": "new_followers",
    "点赞": "total_likes",
    "获赞": "total_likes",
    "点赞数": "total_likes",
    "收藏": "total_saves",
    "收藏数": "total_saves",
    "评论": "total_comments",
    "评论数": "total_comments",
    "主页访客": "profile_visits",
    "主页访问": "profile_visits",
    "笔记数": "notes_count",
    "笔记总数": "notes_count",
    "曝光": "impressions",
    "曝光数": "impressions",
    "观看": "views",
    "观看数": "views",
    "观看量": "views",
    "阅读": "views",
    "阅读数": "views",
    "封面点击率": "cover_click_rate",
    "新增关注": "new_followers",
}


def _match_labels_to_numbers(text_items):
    """将 OCR 识别的文字与数据指标匹配"""
    metrics = {}

    # ── 粉丝数专项修复 ──
    # 小红书创作者后台 header 里有合并文本 "1514 获赞与收藏"，
    # 这块文本数字离"粉丝"标签的距离可能比真实"186 粉丝数"那块更近，
    # 导致策略2空间匹配时把 1514 错填到粉丝数字段。
    # 规则：凡是同时包含 "获赞" 或 "收藏" 字样的文本块，一律不作为"粉丝"标签的候选。
    def _is_valid_follower_text(text):
        """判断一段文本是否可以作为粉丝字段的候选"""
        if "获赞" in text or "收藏" in text:
            return False
        return True

    # 策略 1：同一行内 "标签 数字" 直接提取
    for item in text_items:
        text = item["text"]
        for label, field in _LABEL_MAP.items():
            if label in text and field not in metrics:
                # 粉丝字段特判：排除"获赞与收藏"这类合并文本
                if field == "followers" and not _is_valid_follower_text(text):
                    continue
                remaining = text[text.index(label) + len(label):]
                numbers = re.findall(r"[\d,，]+\.?\d*[万%％]?", remaining)
                if numbers:
                    val = _parse_number(numbers[0])
                    if val is not None:
                        metrics[field] = val

    # 策略 2：标签和数字分属不同行，按空间位置匹配
    # Vision 坐标系：左下角 (0,0)，右上角 (1,1)
    number_items = []
    for item in text_items:
        val = _parse_number(item["text"])
        if val is not None:
            number_items.append({**item, "value": val})

    for item in text_items:
        text = item["text"]
        for label, field in _LABEL_MAP.items():
            if label in text and field not in metrics:
                # 粉丝字段特判：如果标签所在文本本身包含"获赞/收藏"，跳过
                if field == "followers" and not _is_valid_follower_text(text):
                    continue
                # 找最近的数字（优先正下方，其次右侧）
                best = None
                best_dist = float("inf")
                for num_item in number_items:
                    # 粉丝字段特判：候选数字所在文本含"获赞/收藏"则跳过（防止 1514 被抓）
                    if field == "followers" and not _is_valid_follower_text(num_item["text"]):
                        continue
                    dx = abs(item["cx"] - num_item["cx"])
                    dy = item["cy"] - num_item["cy"]  # 正值 = 数字在标签下方
                    # 数字应在标签下方或同行右侧
                    if dy > -0.02 and dx < 0.20 and dy < 0.12:
                        dist = dx * 0.5 + abs(dy)  # 垂直距离权重更高
                        if dist < best_dist:
                            best_dist = dist
                            best = num_item
                if best is not None:
                    metrics[field] = best["value"]

    # ── 粉丝数合理性兜底 ──
    # 用户三个账号粉丝数都在 1000 以内，但 OCR 容易把 "317 ①" 黏成 "3170"、
    # "186" 黏成 "1860" 之类。
    # 规则：若识别到的粉丝数 ≥ 1000 且末位是 0，尝试去掉末位 0，
    # 并验证去掉后的值是否在其他非"获赞/收藏"文本块里独立出现过——
    # 若是，说明真值就是去掉末位 0 的那个。
    if "followers" in metrics:
        f = metrics["followers"]
        while f >= 1000 and f % 10 == 0:
            stripped = f // 10
            found = False
            for item in text_items:
                if "获赞" in item["text"] or "收藏" in item["text"]:
                    continue
                # 匹配独立出现的数字（前后不是其他数字）
                if re.search(rf"(?<!\d){stripped}(?!\d)", item["text"]):
                    found = True
                    break
            if found:
                f = stripped
            else:
                break
        metrics["followers"] = f

    return metrics
