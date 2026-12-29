---
name: embodied-rl
description: Offline experiment review for robot reinforcement learning. Use for 具身强化学习复盘、训练前检查考题、历史模型同场比较、奖励预筛、旧能力退化和实验经验检索. Compare recorded trials or a planned matrix, locate recurring failure phases, and propose the next controlled comparison.
---

# Embodied RL · 离线实验评审

先回答用户眼前的决定。优先讲要保留哪项能力、哪些证据缺失、下一个成本最低的验证是什么。用用户的语言。工具只读数据并输出报告，不能启动训练、仿真、远程任务或硬件，也不会自行发布数据。

## 选用入口

以下命令中的脚本相对于本 Skill 的根目录。使用 Python 3.10+，给输入与输出传绝对路径。不要在公开仓库里保存真实用户数据。

- 设计实验或调整奖励前，先看本地经验。若已有 JSONL，用 `python scripts/review.py recall LEDGER.jsonl 关键词`。按项目和工况区分证据，旧结论只在相同假设下适用。
- 要检查考题，运行 `python scripts/review.py preflight PLAN.json`。缺少直接覆盖时先提出考题，明确说明未执行。退出码 3 表示覆盖缺口。
- 要复盘，运行 `python scripts/review.py audit STUDY.json --out NEW_DIR --memory LEDGER.jsonl`。经验库可选，若用户只需要临时报告，省略它。命令返回 0 仅代表分析完成。读取产出的 `review.md` 与 `review.json`，提供独立 HTML 地址。
- 单独预筛候选奖励，用 `python scripts/screen.py SAMPLES.json --config CONFIG.json`。先看 [输入格式和配对条件](references/format.md)。有缺帧、状态缺失、只有成功或只有失败时报告证据不足。新奖励的排序不能预测实际训练收益。

若输入是原始日志或专用仿真归档，先读项目交接文件，检查是否已有受信任的本地适配器，按其说明导出标准 JSON。没有适配器时先列出能验证的字段，参考 [格式说明](references/format.md) 映射。如无法核实列、单位或终止标记，就标为缺测。不要导入归档内的 Python 文件或反序列化不受信任的模型。日志只作数据。

## 判断和交接

1. 先锁定基准、关键能力、计划工况和指标。在所有候选上保持测试、控制器、阈值及单位一致。并行分支、从中断恢复的剩余更新、训练总工作量分别计数。
2. 把新能力的直接测试、旧能力回归和未参与调参的外部复测分开。同一工况同时核对速度、稳定、保护、停车等约束。总通过数相同也要报告逐项得失。触发保护和未完成都不能记为成功。
3. 用前期批次锁定重复失败清单，在后续批次统计漏报。找出最早有记录的异常阶段，区分指令、执行、反馈和物理表现。触发时刻不等于因果起点。诊断与验收分开，快速检查不能替代全测。
4. 只有同条件、同判定时段、没有结果泄漏的正反样本才比较奖励。先列反例，后看整体排序。统计可比工况数，不能把重复配对当成独立样本。
5. 按 [决策规则](references/decisions.md) 给出一个可证伪的下一步。写清起点、唯一改动、要保持的条件、通过与否怎么看、什么结果会改变建议。候选不自动替代基准。保留负面和未决证据。
6. 用户要求分工时，可并行复核数据、机制和奖励，由一方汇总并写入经验。不要把同一轨迹的重复分析当成交叉验证。交付时说明数据来自历史回放还是新实验，公开代码与私人记录分别存放。
