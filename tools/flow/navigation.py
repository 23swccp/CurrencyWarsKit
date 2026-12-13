"""货币战争首页导航、最高职级复位与开始对局。"""

import re
from time import monotonic, sleep

from maa.pipeline import JOCR, JRecognitionType
from maa.resource import Resource
from maa.tasker import Tasker

from ocr import MODEL
from maa_pipeline import run_pipeline
from recognition import recognize

# 1920×1080 画面的点击坐标。
START = (1590, 973)
STANDARD = (260, 260)
ENTER_STANDARD = (1634, 960)
RANK_DOWN = (960, 843)
HIGHEST_RANK = (1380, 966)
START_GAME = (1690, 966)
NEXT = (1400, 984)
CONTINUE = (960, 965)
OPTIONS = ((440, 530), (960, 530), (1480, 530))
CONFIRM = (960, 984)
DISMISS_INTRO = (100, 1000)
# 两组首领页样本的词条文字均从 x=355 开始，避开难度和首个图标。
AFFIX_ROI = (347, 958, 850, 51)
AFFIX_COUNT = 4
START_PAGE_ATTEMPTS = 3
START_PAGE_INTERVAL = 0.5
HOME_START_ATTEMPTS = 3
MODE_BUTTON_ATTEMPTS = 3


def observe_entry(session, navigator):
    """入场动画后独立检查奇遇遮挡，限定完整观察次数。"""
    sleep(1.5)
    dismissed = False
    for attempt in range(3):
        # 防：等待入场时停止服务，不再观察或关闭介绍。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止"}
        scene = session.observe()
        if scene["result"] == "failed":
            return scene
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止"}
        # 防：介绍遮挡槽位时仍可能读出备战标题和金币。
        if not dismissed:
            intro = navigator.dismiss_adventure_intro()
            if intro is not None:
                if intro["result"] != "success":
                    return intro
                # 防：关闭介绍期间停止服务，不再重新观察。
                if session.stopping:
                    return {"result": "failed", "message": "服务正在停止"}
                dismissed = True
                scene = session.observe()
        if scene["result"] != "uncertain" or scene["screen"] not in {"备战", "未知"}:
            return scene
        if attempt < 2:
            sleep(0.5)
    return scene


class NavigationStopped(RuntimeError):
    def __init__(self, result):
        super().__init__(result["message"])
        self.result = result


class Navigator:
    def __init__(self, session, *, preserve_on_timeout=False):
        from game.equipment import Equipment
        self.session = session
        self.clicked = False
        self.stop_at_boss = False
        self.preserve_on_timeout = preserve_on_timeout
        self.equipment = Equipment()
        self.resource = Resource()
        if not self.resource.use_cpu() or not self.resource.post_ocr_model(MODEL).wait().succeeded:
            raise RuntimeError(f"OCR 模型加载失败：{MODEL}")
        self.tasker = Tasker()
        if not self.tasker.bind(self.resource, session.controller) or not self.tasker.inited:
            raise RuntimeError("无法初始化导航文字识别")

    def capture_image(self):
        job = self.session.controller.post_screencap().wait()
        # 防：截图失败或尺寸不是样例的 1920×1080。
        if not job.succeeded:
            raise RuntimeError("导航截图失败")
        image = job.get()
        if image.shape[:2] != (1080, 1920):
            raise ValueError("导航仅支持 1920×1080 截图")
        return image

    def read(self, image, roi):
        detail = recognize(self.tasker, JRecognitionType.OCR, JOCR(roi=roi), image, label="导航 OCR").wait().get()
        # 防：OCR 未返回详情，与「没有匹配文字」区分。
        if detail is None or not detail.nodes or detail.nodes[0].recognition is None:
            raise RuntimeError("导航 OCR 未返回识别详情")
        return [{"text": item.text, "box": item.box, "score": item.score}
                for item in detail.nodes[0].recognition.filtered_results]

    def texts(self, image, roi):
        return [item["text"] for item in self.read(image, roi)]

    def observe(self):
        image = self.capture_image()
        return self.texts(image, (1250, 900, 640, 145)), self.texts(image, (40, 130, 490, 410))

    def opening_start_page(self):
        """限次识别起点，每次判断使用同一帧。"""
        for attempt in range(START_PAGE_ATTEMPTS):
            # 防：识别等待期间用户停止服务，不再发起后续截图和识别。
            if self.session.stopping:
                return {"result": "failed", "message": "服务正在停止"}
            image = self.capture_image()
            button = self.texts(image, (1250, 900, 640, 145))
            header = self.texts(image, (40, 70, 300, 145))
            modes = self.texts(image, (40, 130, 490, 410))
            boss = self.texts(image, (450, 170, 270, 65))
            matches = []
            if (any("货币战争" in text for text in header)
                    and any("开始" in text and "货币战争" in text for text in button)):
                matches.append("货币战争首页")
            if (any("标准博弈" in text for text in modes)
                    and any("进入标准博弈" in text or "进入超频博弈" in text for text in button)):
                matches.append("模式选择")
            if (any("".join(text.split()) == "本场对局首领" for text in boss)
                    and any("下一步" in text for text in button)):
                matches.append("首领信息")
            # 防：同一帧命中多个页面标志，无法确定应使用哪组操作。
            if len(matches) == 1:
                return {**self.session.save_image(image), "result": "success", "screen": matches[0],
                        "buttons": button, "modes": modes}
            # 防：实机页面或 OCR 尚未就绪，限次重读而不发送输入。
            if attempt + 1 < START_PAGE_ATTEMPTS:
                sleep(START_PAGE_INTERVAL)
        return {**self.session.save_image(image), "result": "uncertain", "screen": "未知",
                "buttons": button, "modes": modes, "message": f"已识别 {START_PAGE_ATTEMPTS} 次，开局页面未确认"}

    def click(self, x, y):
        from game.input import InputUncertain
        # 防：节点方案在导航识别期间收到停止请求，不再点击。
        if self.preserve_on_timeout and self.session.stopping:
            raise NavigationStopped({"result": "failed", "message": "服务正在停止"})
        # 防：点击失败时游戏可能已收到输入。
        self.clicked = True
        if not self.session.controller.post_click(x, y).wait().succeeded:
            raise InputUncertain("导航点击失败，输入结果不确定；请重新观察")

    def run(self, option=None, targets=None, patterns=None, stop_at_boss=False):
        from game.input import ERRORS, InputUncertain
        self.stop_at_boss = stop_at_boss
        try:
            if targets is not None:
                return self.choose_environment_priority(targets)
            if patterns is not None:
                return self.choose_environment_priority(patterns, regex=True)
            return self.navigate() if option is None else self.choose_environment(option)
        except NavigationStopped as error:
            return error.result
        except InputUncertain:
            raise
        # 防：点击已发出后截图或识别失败，改判 uncertain。
        except ERRORS as error:
            if self.clicked:
                raise InputUncertain(f"导航点击后出错，结果不确定：{type(error).__name__}: {error}") from error
            raise

    def navigate(self):
        if self.preserve_on_timeout:
            page = self.opening_start_page()
            # 防：识别起点与发起导航之间页面发生变化，不按旧页面坐标操作。
            if page["result"] != "success":
                return page
            if page["screen"] == "首领信息":
                return self.opening()
            button, modes = page["buttons"], page["modes"]
        else:
            button, modes = self.observe()
        if not self.preserve_on_timeout and any("下一步" in t for t in button):
            return self.opening()
        if not self.preserve_on_timeout and any("开始对局" in t for t in button):
            return self.reset_rank()
        if ((self.preserve_on_timeout and page["screen"] == "货币战争首页")
                or (not self.preserve_on_timeout and any("开始" in t and "货币战争" in t for t in button))):
            for attempt in range(HOME_START_ATTEMPTS if self.preserve_on_timeout else 1):
                self.click(*START)
                deadline = monotonic() + 8
                mode_confirmed = False
                while True:
                    # 防：等待页面时收到停止请求，不再继续识别或发输入。
                    if self.preserve_on_timeout and self.session.stopping:
                        return {"result": "failed", "message": "服务正在停止"}
                    button, modes = self.observe()
                    if any("标准博弈" in t for t in modes):
                        if not self.preserve_on_timeout:
                            mode_confirmed = True
                            break
                        # 防：实机过渡期间模式文字可能先于按钮出现，核对完整页面后再操作。
                        page = self.opening_start_page()
                        if page["result"] != "success":
                            return page
                        if page["screen"] == "模式选择":
                            button, modes = page["buttons"], page["modes"]
                            mode_confirmed = True
                            break
                        if page["screen"] == "首领信息":
                            return self.opening()
                        button, modes = page["buttons"], page["modes"]
                    if monotonic() >= deadline:
                        break
                    sleep(0.3)
                if mode_confirmed:
                    break
                if not self.preserve_on_timeout:
                    self.timeout("未能确认模式选择页面")
                page = self.opening_start_page()
                if page["result"] != "success":
                    return page
                if page["screen"] == "模式选择":
                    button, modes = page["buttons"], page["modes"]
                    break
                if page["screen"] == "首领信息":
                    return self.opening()
                # 防：实机点击后仍在首页，确认同一界面后限次重试。
                if attempt + 1 == HOME_START_ATTEMPTS:
                    return {**page, "result": "uncertain", "message": f"首页开始按钮点击 {HOME_START_ATTEMPTS} 次后仍未进入模式选择"}
        if not any("标准博弈" in t for t in modes):
            image = self.capture_image()
            if any("投资环境" in t for t in self.texts(image, (850, 65, 240, 75))):
                return self.read_environment(image)
            return {**self.session.save_image(image), "result": "uncertain", "message": "未能确认模式选择页面"}
        if any("进入标准博弈" in t for t in button):
            return self.enter_rank()
        # 防：实机过渡期间左侧模式文字先出现、右下按钮尚未渲染（12-10 实机帧 2.png），
        # 限次重读同一页面后再判定，不把动画中间帧当作模式未知。
        for _ in range(MODE_BUTTON_ATTEMPTS):
            if any("进入标准博弈" in t or "进入超频博弈" in t for t in button):
                break
            sleep(0.3)
            button, modes = self.observe()
            if not any("标准博弈" in t for t in modes):
                break
        if any("进入标准博弈" in t for t in button):
            return self.enter_rank()
        # 防：模式按钮文字漏读。
        if not any("进入超频博弈" in t for t in button):
            return {**self.session.capture(), "result": "uncertain", "message": "无法确认当前模式"}
        self.click(*STANDARD)
        deadline = monotonic() + 8
        while True:
            button, modes = self.observe()
            if any("进入标准博弈" in t for t in button) and any("标准博弈" in t for t in modes):
                return self.enter_rank()
            if monotonic() >= deadline:
                self.timeout("未能确认切换至标准博弈")
            sleep(0.3)

    def wait_button(self, predicate, message):
        deadline = monotonic() + 8
        while True:
            button, _ = self.observe()
            if predicate(button):
                return
            # 防：8 秒未确认结果，按用户指定步骤 Esc 一次。
            if monotonic() >= deadline:
                self.timeout(message)
            sleep(0.3)

    def timeout(self, message):
        if self.preserve_on_timeout:
            image = self.capture_image()
            texts = self.texts(image, (35, 55, 1850, 980))
            # 防：导航超时后界面可能已变化，保留当前页面供核对，不再按键。
            raise NavigationStopped({**self.session.save_image(image), "result": "uncertain",
                                     "screen": current_screen(texts), "texts": texts, "needs_ai": True,
                                     "message": f"{message}；已保留当前页面"})
        from game.input import KEYS, execute

        def capture_after_escape():
            image = self.capture_image()
            # 防：Esc 后第一帧仍是职级页（实机观察），补截两帧。
            for _ in range(2):
                sleep(0.3)
                image = self.capture_image()
            return image

        self.clicked = True
        image = execute("导航超时 Escape", lambda: self.session.controller.post_click_key(KEYS["escape"]),
                        capture_after_escape)
        texts = self.texts(image, (35, 55, 1850, 980))
        screen = current_screen(texts)
        # 防：Esc 可能改变页面，返回重新识别的现场。
        raise NavigationStopped({**self.session.save_image(image), "result": "uncertain",
                                 "screen": screen, "texts": texts, "needs_ai": True,
                                 "message": f"{message}；已按一次 Esc 并重新识别当前页面"})

    def enter_rank(self):
        self.click(*ENTER_STANDARD)
        self.wait_button(lambda texts: any("开始对局" in t for t in texts), "未能确认职级选择页面")
        return self.reset_rank()

    def reset_rank(self):
        self.click(*RANK_DOWN)
        deadline = monotonic() + 4
        reset = False
        while True:
            button = self.texts(self.capture_image(), (1250, 900, 640, 145))
            if any("返回最高职级" in t for t in button):
                self.click(*HIGHEST_RANK)
                self.wait_button(lambda texts: any("开始对局" in t for t in texts)
                                 and not any("返回最高职级" in t for t in texts), "未能确认最高职级复位")
                reset = True
                break
            if monotonic() >= deadline:
                # 防：已是最高职级（实机 A8/3 顶层带锁）时下移无效，页面只剩开始对局。
                if not any("开始对局" in t for t in button):
                    self.timeout("下移后未能确认返回最高职级按钮")
                break
            sleep(0.3)
        self.click(*START_GAME)
        sleep(5)  # 用户指定开始对局后等待 5 秒。
        return {**self.opening(), "rank_reset": reset}

    def wait_text(self, roi, text):
        deadline = monotonic() + 8
        while True:
            image = self.capture_image()
            if any(text in value for value in self.texts(image, roi)):
                return image
            # 防：过场 8 秒未到目标页面，按用户指定步骤 Esc 一次。
            if monotonic() >= deadline:
                self.timeout(f"未能确认页面文字：{text}")
            sleep(0.3)

    def opening(self):
        self.wait_text((470, 170, 240, 65), "本场对局首领")
        image = self.wait_text((1200, 940, 410, 90), "下一步")
        if self.stop_at_boss:
            return {**self.session.save_image(image), "result": "success", "screen": "首领信息",
                    "message": "已到达首领信息页，保留现场"}
        sleep(3)  # 实机页面文字出现后按钮尚未响应，按用户要求再多等两秒。
        self.click(*NEXT)
        self.wait_text((830, 930, 280, 80), "点击空白处继续")
        self.click(*CONTINUE)
        image = self.wait_text((850, 65, 240, 75), "投资环境")
        return self.read_environment(image)

    def read_environment(self, image):
        from screens.environment import recognize

        deadline = monotonic() + 8
        while True:
            result = recognize(image, self.read, self.equipment)
            if all("unknown" not in option for option in result["options"]):
                return {**self.session.save_image(image), **result, "result": "success"}
            # 防：标题先于卡片出现（实机），继续截图直到 8 秒。
            if monotonic() >= deadline:
                self.timeout("未能读全投资环境卡片文字")
            sleep(0.3)
            image = self.capture_image()

    def read_partner(self, branches):
        from screens.boss_info import read
        from flow.opening_rules import normalize

        class Reader:
            def text(self, image, label, roi):
                return "".join(self_outer.texts(image, roi))

        self_outer = self
        image = self.capture_image()
        result = read(Reader(), image)
        # 防：当前页面不是首领介绍，不能当作伙伴未出现。
        if result is None:
            return {**self.session.save_image(image), "result": "uncertain", "message": "未确认首领信息页"}
        if result["result"] != "success":
            return {**self.session.save_image(image), **result}
        partner = normalize(result["partner"])
        for index, branch in enumerate(branches):
            present = partner == normalize(branch["target"])
            if present == (branch["mode"] == "present"):
                return {**self.session.save_image(image), **result, "branch": index,
                        "message": f"伙伴 {result['partner']}，命中第 {index + 1} 条条件"}
        return {**self.session.save_image(image), **result, "branch": "otherwise",
                "message": f"伙伴 {result['partner']}，走其他情况"}

    def read_affixes(self, branches):
        from flow.opening_rules import catalog, read_affixes

        image = self.capture_image()
        # 防：词条区域坐标只适用于首领信息页。
        if not any("".join(text.split()) == "本场对局首领"
                   for text in self.texts(image, (450, 170, 270, 65))):
            return {**self.session.save_image(image), "result": "uncertain", "message": "未确认首领信息页"}
        names = {entry["name"] for entry in catalog()}
        deadline = monotonic() + 8
        attempts = 0
        while True:
            rows = self.texts(image, AFFIX_ROI)
            found, complete = read_affixes({"observed": rows, "complete": len(rows) == AFFIX_COUNT}, names)
            # 防：动画中只显示部分词条，重复文本也不能证明四项已读全。
            complete = complete and len(found) == AFFIX_COUNT
            attempts += 1
            # 按分支优先级判断。前面的目标尚未读全时不能越过它。
            selected = "otherwise"
            for index, branch in enumerate(branches):
                present = branch["target"] in found
                if not present and not complete:
                    selected = None
                    break
                if present == (branch["mode"] == "present"):
                    selected = index
                    break
            if complete or (branches and selected is not None) or attempts >= 3 or monotonic() >= deadline:
                break
            sleep(0.8)
            if self.session.stopping:
                return {"result": "failed", "message": "服务正在停止"}
            image = self.capture_image()
            # 防：重读期间离开首领页时，不能继续把该帧当作词条结果。
            if not any("".join(text.split()) == "本场对局首领"
                       for text in self.texts(image, (450, 170, 270, 65))):
                return {**self.session.save_image(image), "result": "uncertain", "message": "未确认首领信息页"}
        result = {**self.session.save_image(image), "screen": "首领信息", "affixes": sorted(found),
                  "affix_texts": rows, "affix_complete": complete}
        if selected is None:
            return {**result, "result": "uncertain", "message": f"首领词条未完整识别：{branch['target']}"}
        message = "首领词条走其他情况" if selected == "otherwise" else f"首领词条命中第 {selected + 1} 条条件"
        return {**result, "result": "success", "branch": selected, "message": message}

    def adventure_visible(self, image):
        title = self.texts(image, (700, 450, 250, 70))
        prompt = self.texts(image, (820, 680, 300, 65))
        return any("本局奇遇" in "".join(text.split()) for text in title) and any(
            "点击空白处继续" in "".join(text.split()) for text in prompt)

    def dismiss_adventure_intro(self):
        if not self.adventure_visible(self.capture_image()):
            return None
        # 防：识别介绍期间收到停止请求，不再关闭弹窗。
        if self.session.stopping:
            return {**self.session.save_image(image), "result": "failed", "message": "服务正在停止"}
        task = "DismissAdventureIntro"
        pipeline = {task: {"recognition": {"type": "OCR", "param": {
            "expected": ["点击空白处继续"], "roi": [820, 680, 300, 65]}},
            "action": {"type": "Click", "param": {"target": [960, 705, 1, 1]}},
            "post_delay": 800, "timeout": 8000, "next": ["AdventurePreparation"]},
            "AdventurePreparation": {"recognition": {"type": "OCR", "param": {
                "expected": ["备战阶段"], "roi": [390, 20, 150, 75]}}}}
        self.clicked = True
        job = run_pipeline(self.tasker, task, pipeline)
        # 防：Pipeline 未完成时点击可能已发送，保留节点详情和现场。
        if not job.succeeded:
            detail = job.get()
            nodes = [(node.name, node.completed) for node in detail.nodes] if detail else None
            return {**self.session.capture(), "result": "uncertain",
                    "message": f"奇遇介绍关闭待确认：{task}，节点：{nodes}"}
        image = self.capture_image()
        # 防：介绍背后的备战标题可命中到达节点，必须核对介绍已消失。
        if self.adventure_visible(image):
            return {**self.session.save_image(image), "result": "uncertain", "message": "关闭后仍显示本局奇遇介绍"}
        return {"result": "success"}

    def refresh_environment_count(self, image):
        text = "".join(self.texts(image, (700, 955, 155, 60)))
        match = re.fullmatch(r"剩余次数[:：](\d+)", "".join(text.split()))
        return int(match[1]) if match else None

    def refresh_environment(self, before):
        task = "RefreshEnvironment"
        pipeline = {task: {"recognition": {"type": "OCR", "param": {
            "expected": ["剩余次数"], "roi": [700, 955, 155, 60]}},
            "action": {"type": "Click", "param": {"target": [672, 984, 1, 1]}},
            "post_delay": 300}}
        self.clicked = True
        job = run_pipeline(self.tasker, task, pipeline)
        # 防：刷新任务未完成时无法确认是否已发出点击。
        if not job.succeeded:
            detail = job.get()
            nodes = [(node.name, node.completed) for node in detail.nodes] if detail else None
            return None, f"投资环境刷新任务未完成：{task}，节点：{nodes}"
        deadline = monotonic() + 8
        while True:
            image = self.capture_image()
            count = self.refresh_environment_count(image)
            if count == before - 1:
                # 实机刷新次数先于新卡片更新，等待动画后重新截图。
                sleep(1)
                return self.capture_image(), None
            # 防：刷新后的次数未读出或未减少，不能重复点击。
            if monotonic() >= deadline:
                return image, "投资环境刷新后的剩余次数待确认"
            sleep(0.3)

    def choose_environment_priority(self, targets, regex=False):
        from flow.opening_rules import normalize
        from screens.environment import CARDS

        image = self.capture_image()
        refresh_sent = False
        after_refresh = False
        matchers = [re.compile(target) for target in targets] if regex else None
        while True:
            # 防：实机刷新次数先于卡片出现，限次重读，不重复发送刷新。
            for read_attempt in range(3 if after_refresh else 1):
                page = any("投资环境" in value for value in self.texts(image, (850, 65, 240, 75)))
                names = []
                if page:
                    for x, y, width, _ in CARDS:
                        titles = self.texts(image, (x, y, width, 34))
                        if len(titles) != 1 or not normalize(titles[0]):
                            break
                        names.append(normalize(titles[0]))
                if len(names) == len(CARDS):
                    break
                if self.session.stopping:
                    return {**self.session.save_image(image), "result": "failed", "input_sent": False,
                            "refresh_sent": refresh_sent, "message": "服务正在停止"}
                if not after_refresh or read_attempt == 2:
                    return {**self.session.save_image(image), "result": "uncertain", "input_sent": False,
                            "refresh_sent": refresh_sent, "message": "投资环境候选名称未读全" if page else "当前未确认投资环境页面"}
                sleep(0.7)
                image = self.capture_image()
            after_refresh = False
            for index, target in enumerate(targets):
                matches = ([i for i, name in enumerate(names) if matchers[index].search(name)]
                           if regex else [i for i, name in enumerate(names) if name == normalize(target)])
                if matches:
                    # 防：读取候选期间服务停止，不再选择环境。
                    if self.session.stopping:
                        return {**self.session.save_image(image), "result": "failed", "input_sent": False,
                                "refresh_sent": refresh_sent, "message": "服务正在停止"}
                    option = matches[0] + 1
                    actual = names[matches[0]]
                    result = self.choose_environment(option, expected=actual)
                    return {**result, "target": actual if regex else target,
                            "observed_candidates": names, "refresh_sent": refresh_sent}
            count = self.refresh_environment_count(image)
            # 防：次数漏读时不能判断是否还有刷新机会。
            if count is None:
                return {**self.session.save_image(image), "result": "uncertain", "input_sent": False, "refresh_sent": refresh_sent,
                        "message": "投资环境刷新次数待确认"}
            if count == 0:
                return {**self.session.save_image(image), "result": "failed", "reason": "no_match",
                        "observed_candidates": names, "input_sent": False, "refresh_sent": refresh_sent,
                        "message": "投资环境未命中，刷新次数已用尽"}
            # 防：读取刷新次数期间服务停止，不再刷新环境。
            if self.session.stopping:
                return {**self.session.save_image(image), "result": "failed", "input_sent": False,
                        "refresh_sent": refresh_sent, "message": "服务正在停止"}
            refresh_sent = True
            refreshed, error = self.refresh_environment(count)
            if error:
                if refreshed is None:
                    refreshed = self.capture_image()
                return {**self.session.save_image(refreshed), "result": "uncertain", "input_sent": False, "refresh_sent": refresh_sent,
                        "message": error}
            image = refreshed
            after_refresh = True

    def choose_environment(self, option, expected=None):
        from screens.environment import CARDS, REVEAL_CONFIRM, random_reveal

        # 防：option 坐标只适用于投资环境页。
        if expected is None:
            image = self.wait_text((850, 65, 240, 75), "投资环境")
        else:
            image = self.capture_image()
            # 防：判断目标之后游戏已离开投资环境页。
            if not any("投资环境" in value for value in self.texts(image, (850, 65, 240, 75))):
                return {**self.session.save_image(image), "result": "uncertain", "input_sent": False,
                        "message": "目标选择前未确认投资环境页面"}
        x, y, width, _ = CARDS[option - 1]
        titles = self.texts(image, (x, y, width, 34))
        # 防：目标卡标题漏读，无法判断是否需要确认随机环境。
        if not titles:
            return {**self.session.save_image(image), "result": "uncertain", "needs_ai": True,
                    "action": "choose_environment", "option": option, "input_sent": False,
                    "message": "投资环境名称待确认"}
        # 防：识别候选后界面变化或标题 OCR 不一致时不能点击原槽位。
        if expected is not None:
            from flow.opening_rules import normalize
            if len(titles) != 1 or normalize(titles[0]) != normalize(expected):
                return {**self.session.save_image(image), "result": "uncertain", "input_sent": False,
                        "message": "目标投资环境已变化或名称待确认"}
        is_blue_sea = any("".join(value.split()) == "蓝海" for value in titles)
        self.click(*OPTIONS[option - 1])
        self.wait_text((770, 950, 385, 75), "确认")
        self.click(*CONFIRM)
        sleep(4)  # 用户指定确认投资环境后等待 4 秒，再点击左下角关闭说明。
        if is_blue_sea:
            image = self.capture_image()
            revealed = random_reveal(image, self.texts)
            # 防：蓝海的随机环境尚未显示或文字漏读，不重复确认。
            if revealed is None:
                return {**self.session.save_image(image), "result": "uncertain", "needs_ai": True,
                        "action": "choose_environment", "option": option, "input_sent": True,
                        "message": "已选择蓝海，随机环境页面待确认，请勿重复选择"}
            # 防：实机随机环境文字先于确认按钮生效，揭示后立即点击未进入备战。
            sleep(3)
            # 防：等待揭示期间停止服务，不再点卡和确认。
            if self.session.stopping:
                return {"result": "failed", "message": "服务正在停止", "input_sent": True}
            task = "SelectRandomEnvironment"
            pipeline = {
                "RandomEnvironmentHeader": {"recognition": {"type": "OCR", "param": {
                    "expected": ["投资环境"], "roi": [850, 65, 240, 75]}}},
                task: {"recognition": {"type": "And", "param": {
                           "all_of": ["RandomEnvironmentHeader", "ConfirmRandomEnvironment"]}},
                       "action": {"type": "Click", "param": {"target": [960, 390, 1, 1]}},
                       "post_delay": 600, "timeout": 8000, "next": ["ConfirmRandomEnvironment"]},
                "ConfirmRandomEnvironment": {"recognition": {"type": "OCR", "param": {"expected": ["确认"],
                         "roi": list(REVEAL_CONFIRM)}},
                       "action": {"type": "Click", "param": {"target": [960, 984, 1, 1]}},
                       "post_delay": 300, "timeout": 8000, "next": ["RandomEnvironmentArrived"]},
                "RandomEnvironmentArrived": {"recognition": {"type": "OCR", "param": {
                    "expected": ["备战阶段"], "roi": [390, 20, 150, 75]}}},
            }
            job = run_pipeline(self.tasker, task, pipeline)
            image = self.capture_image()
            detail = job.get()
            nodes = [(node.name, node.completed) for node in detail.nodes] if detail else None
            return {**self.session.save_image(image), "result": "uncertain", "needs_ai": True,
                    "action": "choose_environment", "option": option, "input_sent": True,
                    "random_environment": revealed, "target": titles[0],
                    "pipeline": {"succeeded": job.succeeded, "nodes": nodes},
                    "message": "随机环境确认后请查看备战和开场说明" if job.succeeded else "随机环境确认结果待核对"}
        self.click(*DISMISS_INTRO)
        return {**self.session.capture(), "result": "uncertain", "action": "choose_environment",
                "target": titles[0],
                "option": option, "input_sent": True,
                "message": "已确认投资环境，等待 4 秒后点击一次左下角；请查看截图确认备战页"}


def current_screen(texts):
    """超时按 Esc 后，用本次画面的明确文字识别已知页面。"""
    for marker, screen in (("挑战失败", "挑战失败"), ("投资环境", "投资环境"),
                           ("本场对局首领", "首领介绍"), ("点击空白处继续", "位面介绍"),
                           ("开始对局", "职级选择"), ("进入标准博弈", "模式选择"),
                           ("进入超频博弈", "模式选择")):
        if any(marker in text for text in texts):
            return screen
    if any("开始" in text and "货币战争" in text for text in texts):
        return "货币战争首页"
    return "未知"
