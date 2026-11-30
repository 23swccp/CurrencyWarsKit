"""执行 MaaFramework Pipeline，并在开启显示时记录实际尝试的搜索区域。"""

from maa.context import ContextEventSink

from recognition_debug import FULL_FRAME, Frame, RECOGNITION_KINDS, current_trace, fixed_roi
from service_log import logger as service_logger


logger = service_logger.getChild(__name__)


def search_regions(pipeline):
    regions = {}
    for name, node in pipeline.items():
        # Maa 默认使用 DirectHit，也允许显式写成字符串。
        recognition = node.get("recognition")
        if not isinstance(recognition, dict) or recognition["type"] not in RECOGNITION_KINDS:
            continue
        param = recognition.get("param", {})
        roi = fixed_roi(param.get("roi", FULL_FRAME), param.get("roi_offset", FULL_FRAME))
        if roi is not None:
            regions[name] = (roi, RECOGNITION_KINDS[recognition["type"]])
    return regions


class PipelineRegions(ContextEventSink):
    def __init__(self, operation, controller, regions):
        self.operation = operation
        self.controller = controller
        self.regions = regions
        self.frame = None

    def mark(self, name):
        if self.frame is not None and name in self.regions:
            roi, kind = self.regions[name]
            self.operation.mark_search(self.frame, roi, name, kind)

    def on_raw_notification(self, context, msg, detail):
        if msg == "Node.NextList.Starting":
            # Maa 5.14.3 在这里已完成本轮截图，本轮候选共享该帧。服务使用截图原尺寸。
            width, height = self.controller.resolution
            # 防：Maa 未取得原始截图尺寸，无法把本轮搜索区域投影到窗口。
            self.frame = Frame(width, height) if width and height else None
        elif msg == "Node.Recognition.Starting":
            self.mark(detail["name"])
        elif msg in ("Node.Recognition.Succeeded", "Node.Recognition.Failed"):
            recognition = detail["reco_details"]
            if recognition["algorithm"] == "And":
                # Maa 5.14.3 把实际执行的 And 子识别附在父节点的完成事件里。
                for child in recognition["detail"]:
                    self.mark(child["name"])


def run_pipeline(tasker, entry, pipeline):
    operation = current_trace()
    if operation is None:
        return tasker.post_task(entry, pipeline).wait()

    sink = PipelineRegions(operation, tasker.controller, search_regions(pipeline))
    sink_id = tasker.add_context_sink(sink)
    if sink_id is None:
        # 防：Maa 未注册监听器，游戏任务仍可正常执行。
        logger.warning("任务 %s 未能注册 Maa 识别事件监听器", entry)
        return tasker.post_task(entry, pipeline).wait()
    try:
        return tasker.post_task(entry, pipeline).wait()
    finally:
        tasker.remove_context_sink(sink_id)
