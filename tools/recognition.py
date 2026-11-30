"""直接提交 MaaFramework 识别，并记录可确定的搜索区域。"""

from maa.pipeline import JRecognitionType

from recognition_debug import RECOGNITION_KINDS, current_trace, fixed_roi


def recognize(tasker, kind, param, image, *, label=None, source=None):
    """提交识别。放大图的 source 指定原图和原裁区。"""
    job = tasker.post_recognition(kind, param, image)
    operation = current_trace()
    if operation is not None and kind in RECOGNITION_KINDS:
        label = label or (", ".join(param.template) if kind == JRecognitionType.TemplateMatch else kind.value)
        category = RECOGNITION_KINDS[kind]
        if source is not None:
            original, roi = source
            operation.mark(operation.frame(original), roi, label, category)
        else:
            roi = fixed_roi(param.roi, param.roi_offset)
            if roi is not None:
                operation.mark_search(operation.frame(image), roi, label, category)
    return job
