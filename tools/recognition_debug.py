"""维护操作的识别区域和原图坐标。"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from weakref import ref


RECOGNITION_KINDS = {"TemplateMatch": "template", "OCR": "ocr", "ColorMatch": "color"}
FULL_FRAME = (0, 0, 0, 0)


@dataclass(frozen=True, slots=True, eq=False)
class Frame:
    """用于合并识别事件的原图标识和尺寸。"""

    width: int
    height: int


def _search_interval(start, length, limit):
    # Maa 把负起点相对边缘定位，并用零长度表示延伸到边缘。
    if start < 0:
        start += limit
    end = start + length if length else limit
    return max(0, min(start, end)), min(limit, max(start, end))


class RecognitionTrace:
    def __init__(self, observer):
        self.observer = observer
        self._image = None
        self._frame = None

    def frame(self, image):
        if self._image is None or self._image() is not image:
            height, width = image.shape[:2]
            self._image = ref(image)
            self._frame = Frame(width, height)
        return self._frame

    def mark(self, frame, roi, label, kind):
        self.observer.mark(frame, tuple(roi), label, kind)

    def mark_search(self, frame, roi, label, kind):
        x, y, width, height = roi
        left, right = _search_interval(x, width, frame.width)
        top, bottom = _search_interval(y, height, frame.height)
        # 防：实际搜索区域移出当前截图时，Maa 不会识别该区域。
        if left < right and top < bottom:
            self.mark(frame, (left, top, right - left, bottom - top), label, kind)


_trace = ContextVar("recognition_trace", default=None)


def current_trace():
    return _trace.get()


def fixed_roi(roi, offset):
    # 防：Maa 允许引用与偏移，当前只能确认无偏移的定长矩形。
    if isinstance(roi, (tuple, list)) and (offset == FULL_FRAME or offset == [0, 0, 0, 0]):
        return tuple(roi)
    return None


@contextmanager
def trace(observer):
    operation = RecognitionTrace(observer) if observer is not None else None
    if observer is not None:
        observer.begin()
    token = _trace.set(operation)
    try:
        yield operation
    finally:
        _trace.reset(token)
        if observer is not None:
            observer.end()


def mark_region(image, roi, label, kind):
    operation = current_trace()
    if operation is not None:
        operation.mark(operation.frame(image), roi, label, kind)


def crop(image, roi, label):
    x, y, width, height = roi
    columns = slice(x, x + width)
    rows = slice(y, y + height)
    patch = image[rows, columns]
    operation = current_trace()
    if operation is not None:
        height, width = patch.shape[:2]
        # 防：截图变小后，固定裁剪区可能只有部分可见或完全不在图内。
        if height and width:
            frame = operation.frame(image)
            x = columns.indices(frame.width)[0]
            y = rows.indices(frame.height)[0]
            operation.mark(frame, (x, y, width, height), label, "crop")
    return patch
