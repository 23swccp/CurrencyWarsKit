"""梦境交织双候选的识别、确认与连携核对。"""

import re
from pathlib import Path
from time import monotonic, sleep

import numpy as np
from PIL import Image
from maa.pipeline import JOCR, JRecognitionType
from maa.resource import Resource
from maa.tasker import Tasker

from game.input import ERRORS, uncertain
from game.slots import SHOP
from maa_pipeline import run_pipeline
from recognition import recognize
from screens.preparation import ASSETS, layout

TITLE = (955, 55, 180, 43)
PANEL = (415, 110, 1250, 330)
LEFTS = (817, 1055)
CENTERS = ((927, 270), (1165, 270))
CONFIRM = (1490, 575)
WAIT = 5000
SCORE = 0.9
ASSET = Path(__file__).resolve().parents[2] / 'asset' / 'dreamweave'


def page(reader, image):
    return reader.score(image, 'dream_title.png', TITLE) >= SCORE


def lines(reader, image, roi):
    reader.load_ocr()
    detail = recognize(reader.tasker, JRecognitionType.OCR, JOCR(roi=roi), image, label="梦境交织 OCR").wait().get()
    if detail is None or not detail.nodes or detail.nodes[0].recognition is None:
        raise RuntimeError('梦境交织 OCR 详情缺失')
    return [(item.text, item.box) for item in detail.nodes[0].recognition.filtered_results]


def selected(reader, image, left):
    label = reader.score(image, 'dream_selected.png', (left, 175, 105, 45)) >= SCORE
    check = reader.score(image, 'dream_check.png', (left + 194, 165, 42, 40)) >= SCORE
    # 防：选中标签或勾其中一项被遮挡，不能确定是否已选中。
    return label if label == check else None


def read(reader, image):
    found = lines(reader, image, PANEL)
    instructions = [re.sub(r'\s+', '', text) for text, box in found if box[1] < 160]
    details = [box for text, box in found if text.strip() == '详情']
    names = [next((text.strip() for text, box in found
                   if left <= box[0] < left + 220 and 335 <= box[1] <= 375), '') for left in LEFTS]
    states = [selected(reader, image, left) for left in LEFTS]
    positions = sorted(box[0] for box in details)
    valid = (any('选择2个角色进行共舞' in text for text in instructions)
             and len(positions) == 2 and 840 <= positions[0] <= 970 and 1080 <= positions[1] <= 1210
             and all(names) and all(state is not None for state in states))
    return {'result': 'success' if valid else 'uncertain', 'screen': '梦境交织', 'needs_ai': True,
            'options': [{'name': name, 'selected': state} for name, state in zip(names, states)]}


def match(name, roi):
    return {'type': 'TemplateMatch', 'param': {'template': [name], 'roi': list(roi),
                                               'threshold': [SCORE], 'method': 5}}


def pipeline(controller, stages):
    resource = Resource()
    for name in ('title', 'selected', 'check', 'confirm'):
        with Image.open(ASSET / f'{name}.png') as image:
            resource.override_image(f'{name}.png', np.asarray(image.convert('RGB'))[:, :, ::-1].copy())
    with Image.open(ASSETS / 'preparation' / 'shop.png') as image:
        resource.override_image('shop.png', np.asarray(image.convert('RGB'))[:, :, ::-1].copy())
    tasker = Tasker()
    if not tasker.bind(resource, controller) or not tasker.inited:
        raise RuntimeError('梦境交织 Pipeline 初始化失败')
    task = run_pipeline(tasker, next(iter(stages)), stages)
    detail = task.get()
    nodes = [(node.name, node.completed) for node in detail.nodes] if detail else None
    # 防：Pipeline 未返回节点详情，无法判断是否已经发出点击。
    clicked = detail is None or not detail.nodes or any(node.action is not None for node in detail.nodes)
    return {'succeeded': task.succeeded, 'clicked': clicked, 'nodes': nodes}


def choose_pipeline(left, point):
    return {
        'Choose': {'recognition': match('title.png', TITLE),
                   'action': {'type': 'Click', 'param': {'target': [*point, 1, 1]}},
                   'post_delay': 350, 'timeout': WAIT, 'next': ['Label']},
        'Label': {'recognition': match('selected.png', (left, 175, 105, 45)),
                  'timeout': WAIT, 'next': ['Check']},
        'Check': {'recognition': match('check.png', (left + 194, 165, 42, 40))},
    }


def confirm_pipeline():
    return {
        'Confirm': {'recognition': match('confirm.png', (1300, 540, 380, 70)),
                    'action': {'type': 'Click', 'param': {'target': [*CONFIRM, 1, 1]}},
                    'post_delay': 350, 'timeout': WAIT, 'next': ['Board']},
        'Board': {'recognition': match('shop.png', SHOP)},
    }


def linked(reader, image):
    names = [(text, box) for text, box in lines(reader, image, (106, 229, 153, 538))
             if text.strip() == '梦境交织']
    # 防：左侧羁绊名称漏读或截断，不能确定金标所属行。
    if len(names) != 1:
        return False
    y = names[0][1][1]
    return any(reader.score(image, f'dream_{name}.png', (201, y, 50, 48)) >= SCORE
               for name in ('linked', 'linked_live'))


def run(session, image):
    """返回最近画面、结果和是否已发送或可能已发送输入。"""
    reader = session.preparation_reader()
    clicked = False
    result = read(reader, image)
    if result['result'] != 'success':
        return image, {**result, 'message': '共舞候选或选中状态待确认'}, clicked
    try:
        for index, left in enumerate(LEFTS):
            if result['options'][index]['selected']:
                continue
            task = pipeline(session.controller, choose_pipeline(left, CENTERS[index]))
            clicked = clicked or task['clicked']
            image = session.preparation_frame()
            if not task['succeeded']:
                return image, {'result': 'uncertain', 'screen': '梦境交织', 'needs_ai': True,
                               'message': f'候选 {index + 1} 选中待确认', 'pipeline': task}, clicked
            result = read(reader, image)
            if result['result'] != 'success':
                return image, {**result, 'message': '共舞候选或选中状态待确认'}, clicked
        # 防：选中过程中其他候选状态变化，不能确认两张均已选择。
        if not all(option['selected'] for option in result['options']):
            return image, {**result, 'result': 'uncertain', 'message': '两张候选尚未全部确认选中'}, clicked
        # 防：选择完成后按钮未点亮，Pipeline 将停止而不发出确认。
        task = pipeline(session.controller, confirm_pipeline())
        clicked = clicked or task['clicked']
        image = session.preparation_frame()
        if not task['succeeded']:
            return image, {'result': 'uncertain', 'screen': '梦境交织' if page(reader, image) else '未知',
                           'needs_ai': True, 'message': '共舞确认或备战画面待确认', 'pipeline': task}, clicked
        deadline = monotonic() + 5
        while True:
            scene = layout(image, reader)
            if scene and scene['shop'] == 'closed' and linked(reader, image):
                return image, {**scene, 'message': '已确认梦境交织共舞'}, clicked
            if monotonic() >= deadline:
                return image, {**(scene or {'screen': '未知'}), 'result': 'uncertain', 'needs_ai': True,
                               'message': '梦境交织连携图标待确认'}, clicked
            sleep(0.3)
            image = session.preparation_frame()
    except ERRORS as error:
        return image, uncertain(error, '梦境交织操作后出错，附最近画面'), True
