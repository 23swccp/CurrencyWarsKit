"""首领信息页面的奇遇伙伴识别。"""

TITLE = (450, 170, 270, 65)
PARTNER = (1150, 660, 210, 55)
PARTNERS = {"珠珠鱼"}


def read(reader, image):
    title = reader.text(image, "首领信息标题", TITLE)
    if "".join(title.split()) != "本场对局首领":
        return None
    raw = reader.text(image, "奇遇伙伴", PARTNER)
    name = "".join(raw.split())
    # 防：伙伴名称漏读或不在已验证清单中，不能作为筛选依据。
    if name not in PARTNERS:
        return {"result": "uncertain", "screen": "首领信息", "partner": None,
                "partner_text": raw, "message": "奇遇伙伴待确认"}
    return {"result": "success", "screen": "首领信息", "partner": name}


def read_file(path):
    """离线识别首领截图，供刷开局阶段回放。"""
    import numpy as np
    from PIL import Image
    from maa.pipeline import JOCR, JRecognitionType
    from maa.resource import Resource
    from maa.tasker import Tasker
    from ocr import ImageController, MODEL
    from recognition import recognize

    with Image.open(path) as source:
        image = np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
    # 防：识别区域按提供的 1920×1080 游戏截图定位。
    if image.shape[:2] != (1080, 1920):
        raise ValueError("首领信息识别要求 1920×1080 截图")
    resource = Resource()
    if not resource.use_cpu() or not resource.post_ocr_model(MODEL).wait().succeeded:
        raise RuntimeError(f"OCR 模型加载失败：{MODEL}")
    controller = ImageController(image)
    if not controller.post_connection().wait().succeeded:
        raise RuntimeError("无法连接离线图片控制器")
    tasker = Tasker()
    if not tasker.bind(resource, controller) or not tasker.inited:
        raise RuntimeError("无法初始化首领信息 OCR")

    class Reader:
        def text(self, frame, label, roi):
            detail = recognize(tasker, JRecognitionType.OCR, JOCR(roi=roi), frame, label=label).wait().get()
            # 防：OCR 未返回详情时不能当成没有识别到文字。
            if detail is None or not detail.nodes or detail.nodes[0].recognition is None:
                raise RuntimeError(f"首领信息 OCR 详情缺失：{label}")
            return "".join(item.text for item in detail.nodes[0].recognition.filtered_results)

    result = read(Reader(), image)
    # 防：传入的图片可能不是首领信息页。
    return result if result is not None else {"result": "uncertain", "message": "未确认首领信息页"}
