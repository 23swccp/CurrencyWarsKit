# 统一备战入口

`prepare` 执行备战入场编排，实现在 `tools/flow/prepare.py`。`observe` 读取当前帧，由 `tools/flow/observe.py` 按界面返回识别结果。

备战入场、过场等待、只读观察及服务动作共用同一套页面判定。先识别武装箱、开拓商店、主角选择页、补给、遭遇、投资策略及幕后茶歇，再判断普通备战布局。普通商店收起后，`prepare` 和 `observe` 区分茶歇和主角入口。动作侧仍可从同帧取得普通备战和行动按钮状态。

## 战斗收尾

```mermaid
flowchart TD
    Finish["后台或 act continue-battle 确认继续挑战"] --> Click["点击一次，记录等待备战"]
    Click --> Tick["过场第 2、4、6 秒检查是否进入已知页面"]
    Tick -->|命中| Hold["停止空白点击，等到第 8 秒"]
    Tick -->|未命中且有额度| Blank["点击右下空白，推进节点说明"]
    Blank -->|仍在过场窗口| Tick
    Blank -->|等待满 8 秒| Check
    Hold --> Check{"第 8、10、12 秒最多确认三次"}
    Check -->|确认页面| Route["按当前页面分流"]
    Check -->|画面未知且仍有额度| Tap["点一次空白，再等下次确认"]
    Tap --> Check
    Check -->|次数用完| Pending["返回 uncertain、现场与已读内容"]
```

空白点为 `(1910, 1070)`，每次入场或选择恢复合计最多 3 次。确认阶段也等待选项文字、商店收起等实际结果。输入或识别任务出错时返回异常上下文和最近截图。

## 入场编排

```mermaid
flowchart TD
    Start["新一次 prepare 或战后入场"] --> Reset["开始新一轮收集"]
    Reset --> Scene
    Resume["完成本轮选择后恢复"] -->|沿用收集进度| Scene{"确认当前界面"}
    Scene -->|投资策略或其他选择页| Choice["读选项和截图，按对应流程处理"]
    Scene -->|右侧按钮为选择主角| OpenHero["复用同帧入口，自动打开选择页"]
    OpenHero --> Choice
    Scene -->|幕后茶歇| Tea["处理茶歇入口、对白及领奖"]
    Tea -->|选项已出现| Choice
    Tea -->|下一节点确认| Scene
    Scene -->|开拓商店| Trail["返回货架，等待 AI 处理"]
    Scene -->|备战布局| Shop{"普通商店已收起？"}
    Scene -->|重试耗尽| Pending["返回 uncertain 和最近截图"]
    Shop -->|否| Close["点收起一次，等 2 秒，再确认最多 3 次"]
    Close -->|已确认| Scene
    Close -->|仍展开或过场| Pending
    Shop -->|是| Done{"本轮已收集过？"}
    Done -->|否| Sweep["沿奖励区扫一轮，获取新截图"]
    Sweep --> Scene
    Done -->|是| Observe["同帧读取槽位、数值和库存"]
    Observe --> Synthesis["按配置优先级合成并核对，返回最新局势"]
    Observe -->|数值或后台布局待确认| Partial["保留已确认字段，返回 uncertain"]
```

右侧[按钮映射](actions.md)和最终观察复用同帧 OCR。「出战」标记可执行动作，其他 buff 名称保留原文。收起商店和继续挑战各点击一次，收集按本轮进度执行。扫奖后的画面若才发现商店展开，且本轮尚未点击过收起，则收起一次；若本轮已点击过，则等待确认并在仍展开时交回现场。

观察库存后按[装备自动合成](equipment-synthesis.md)配置逐次合成；合成后重新观察库存，结果待核对时停止并交回现场。`observe` 不发送输入。

| 分支 | 专用流程 |
|---|---|
| 选择主角 | [主角与光环](protagonist.md)，1-9、2-9 的入口及选择页优先于普通备战 |
| 投资策略、补给、遭遇、武装箱 | [投资策略](strategy.md)、[补给](supply.md)、[遭遇](encounter.md)、[武装箱](armament.md) |
| 开拓商店 | [开拓商店](trail-shop.md)，关店前暂停普通备战及后台补领 |
| 幕后茶歇 | [幕后茶歇](tea-break.md)，返回分支和委托，核对结算后进入下一节点 |
| 羁绊选择 | [梦境交织](dreamweave.md)双候选自动确认后核对同行金标；[双龙吟](double-dragons.md)等待 AI 指定一项并核对结果 |

后台收尾持有操作锁，`status` 显示 busy 和等待备战，`observe` 读取当前画面。停止服务时等待当前步骤结束。

## 备战席满与奖励暂存

同帧红色提示「备战席已满，请出售角色或提升等级」模板匹配达到 0.9 时，按约定判定「角色卡溢出」，独立于槽位识别结果。返回 `reason: "character_overflow"`、`needs_ai: true`、`required_action: "sell"`，要求 AI 指定售卖角色；额外小卡不参与识别，前后台 `unknown` 保留为识别信息。提示未命中且常规备战席 9 格均非空时返回 `bench_full`。后台补领在商店收起后先检查提示，命中即暂停；未命中再检查实际空位，售卖后按同一条件恢复补领。

录像确认满席时奖励可暂存，出售角色或打开已有武装箱后可腾位并继续领取。

```mermaid
flowchart TD
    Sweep["收集后读取新帧、槽位和满席提示"] --> Capacity{"红色溢出提示命中或备战席满？"}
    Capacity -->|否| Check["返回新局势，AI 核对是否已领完"]
    Capacity -->|是| AI["AI 查看槽位和截图"]
    AI -->|开已有武装箱| Container["AI 指定箱槽及四选一"]
    AI -->|售卖腾位| Sell["act sell 指定 bench_N"]
    AI -->|结束本轮收集| Stop["结束"]
    Container --> Verify{"动作结果和空位已确认？"}
    Sell --> Verify
    Verify -->|是| Queue["先返回动作结果，再排入一轮后台补领"]
    Verify -->|待确认| AI
    Queue -->|扫过一轮| Sweep
    Queue -->|选择页、满席或出错| AI
```

备战席容量包含角色与容器，容器用 `bench_N` 指定。扫过一轮记录手势完成，奖励是否领完由 AI 观察。

`PreparationFlow.collected` 表示入场时已扫过一轮，`Collector` 分别维护待补领任务、执行状态和最近一次结果。售卖腾位、后台补领、满席提示和武装箱选择已接入；满席购买触发自动升星仍待验证。

## 后台补领与 AI 决策

```mermaid
flowchart TD
    Verified["售卖或开箱结果确认并释放槽位"] --> Queue["合并尚未执行的触发，排入一轮"]
    Queue --> Lock{"前台操作和输入锁"}
    Lock -->|前台优先| Foreground["等前台操作释放输入锁"]
    Foreground --> Lock
    Lock -->|后台可执行| Ready{"普通备战，商店收起且有空位？"}
    Ready -->|否| Paused["暂停，等待队列唤醒"]
    Paused -->|商店收起等状态变更| Lock
    Ready -->|是| Sweep["持锁扫一轮，读取新画面"]
    Sweep --> Done["发布截图和局势，释放锁，状态 done"]
    Reset["服务停止、出战成功或新一轮入场"] --> Clear["清除待补领"]
```

领取开始后，前台请求等待本轮释放鼠标和操作锁。下一条动作以当前截图重新核对目标、金币和条件。

后台补领、独立售卖与商店开关已通过保存帧和模拟输入回放；游戏内表现待验证。

售卖确认或[武装箱](armament.md)装备到账后排入补领。服务停止、出战成功或进入新一轮备战时清除待领取。`status` 返回补领状态摘要，`rewards` 读取最近一次完整补领结果。领取期间到来的前台请求等待本轮释放操作锁，其他前台并发请求仍沿用 `busy`。后台结果保留当前截图和识别数据，`done` 表示这一轮补领任务完成。

## 验证依据

战后等待与空白点击依据实机及录像画面；当前封装的连续游戏内表现待验证。
