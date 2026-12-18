# 设计文档

本目录记录现有操作、结果判定和待验证情况。使用与命令示例见 [README](../README.md)；未验证的行为以各页说明为准。

## 刷开局

- [桌面通知](notifications.md) 说明通知渠道、截图、测试与远程控制边界。

- [刷局流程](native-reroll.md)：节点、词条、投资环境、角色条件与重开。
- [角色购买条件](auto-shop.md)：目标、数量、商店刷新和计数。
- [节点式开局方案](opening-rules.md)：编辑、离线演练和单节点现场判断；整张方案尚不能驱动游戏。
- 自动推进：[一轮备战](auto-round.md)、[一场战斗](auto-advance.md)、[上阵](auto-lineup.md)、[选择](auto-choice.md)、[开箱](auto-armament.md)、[放弃对局](withdraw.md)。

## CLI 与共享操作

- 备战：[备战阶段](preparation.md)、[统一备战入口及后台补领](prepare.md)、[行动按钮](actions.md)、[羁绊识别](traits.md)。
- 商店与角色：[购买角色](buy.md)、[购买经验](experience.md)、[开拓商店](trail-shop.md)、[装备合成](equipment-synthesis.md)、[特殊道具](special-items.md)、[武装箱](armament.md)。
- 选择界面：[投资环境](environment.md)、[投资策略](strategy.md)、[补给](supply.md)、[遭遇](encounter.md)、[主角与光环](protagonist.md)、[幕后茶歇](tea-break.md)、[双龙吟](double-dragons.md)、[梦境交织](dreamweave.md)。
- 战斗：[战斗阶段](battle.md)、[整局结算](settlement.md)。

`act auto-shop` 目前没有目标参数，独立调用只观察；角色购买条件通过 `reroll` 或 `native-reroll` 配置。
