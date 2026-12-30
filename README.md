# Embodied RL

**给机器人强化学习实验做离线复盘的 Codex Skill，也可以单独用 Python 运行。**

Offline review for robot reinforcement learning experiments. Check a test plan, compare policies case by case, find recurring failures, and challenge proposed reward terms against recorded outcomes. The included examples are synthetic. Reports and authoring guidance are in Chinese.

有两版策略都过了 2 道题，能直接换新的吗？先看它们各自丢了哪道题、有没有新触发保护，再看这几道题有没有考到你想改进的动作。这个工具把这些检查放在一起，生成一份本地就能打开的交互报告。

## 轮足动作复核 V3.1

[embodied-rl-v3](skills/embodied-rl-v3/SKILL.md) 是可独立使用的离线分析工具。原有复盘命令继续可用。V3.1 复核每个轮子的卸载、抬起、换位和落地，分别统计连续的左右交替及对角交替。它还能检查新模型是否只调整轮速，以及新动作改善时旧能力有没有退步。

Run the standalone V3.1 motion and checkpoint analysis with Python 3.10+ and the standard library. It does not start a simulator, train a model or control hardware.

从仓库根目录运行测试。将 [输入示例](skills/embodied-rl-v3/references/format.md) 中的 history JSON 保存为仓库外的 `history.json`，即可试跑第二行。

```sh
python -B -m unittest discover -s skills/embodied-rl-v3/tests
python -B skills/embodied-rl-v3/scripts/review.py history ../history.json --out ../v3-demo
```

要在 Codex 里单独调用 `$embodied-rl-v3`，把 `skills/embodied-rl-v3` 目录完整复制到个人 Skills 目录下。分析真实动作时保留原始采样频率。只有轮速或低频视频时，无法确认四条腿是否交替承重。

## 两分钟试用

需要 Python 3.10 或更高版本。运行命令只用标准库，无需 GPU、仿真器或 API 密钥。以下命令在 PowerShell 和常用 Unix shell 中都可使用。系统只有 `python3` 时把 `python` 替换为 `python3`。

```sh
git clone https://github.com/Huangty-xixi/embodied-rl.git
cd embodied-rl
python scripts/review.py preflight examples/plan.json
python scripts/review.py audit examples/study.json --out ../review-demo --memory ../my-ledger.jsonl
```

打开 `../review-demo/review.html`。在失败工况表里点编号，查看哪一批在什么阶段遇到什么问题。重新运行请给 `--out` 一个没用过的目录。

用示例可以核对三件事。

- 新计划覆盖了两个目标，旧成绩里缺少高速反向测试。
- `trial-b` 和 `reference` 的通过总数相同。前者多过了 `bend:0`，却在 `bend:3` 新触发了保护。
- 只查早期共同失败的项目会漏掉后续的一次保护，仍应做完整回归。

## 跟 Codex 一起用

想把它装在另一台电脑上，可以把仓库克隆到那台电脑的个人 Skills 目录。以下假设使用默认目录。设置了 `CODEX_HOME` 时用它代替 `$HOME/.codex`。已安装的电脑只需执行更新命令。

```sh
git clone https://github.com/Huangty-xixi/embodied-rl.git "$HOME/.codex/skills/embodied-rl"
git -C "$HOME/.codex/skills/embodied-rl" pull --ff-only
```

在新会话里输入类似下面的话，并给出实际文件位置。

> 用 $embodied-rl 看这份 study.json。先看上次的经验，找出新版退步的动作，告诉我下一次只改一个变量该测什么。先不开训。

[SKILL.md](SKILL.md) 给智能体安排检查顺序。Python 负责算数和生成报告，智能体结合项目背景解释现象，提出下一组能验证假设的实验。命令行可以完全离线使用。若让联网智能体阅读资料，应先确认允许共享的范围。

## 换成自己的数据

1. 按 [输入约定](references/format.md) 将测试条件和成绩导出成 JSON。从 [计划](examples/plan.json) 和 [已测实验](examples/study.json) 起步。真实项目的原始日志需要单独适配。
2. 用 `preflight` 检查新动作有没有题。用 `audit` 对比相同工况，查看 `review.md` 和逐项结果 `review.json`。需要时用 `--html PATH.html` 指定单独的页面路径。
3. 要预筛奖励，把统一时间窗的运动量放入 `windows`。看 [候选配置](references/reward_candidates.json) 和 [怎么决定下一步](references/decisions.md)。
4. 经验保存在输出目录的 `memory.jsonl` 中。指定 `--memory` 会额外写入一个本地汇总文件，可用 `python scripts/review.py recall ../my-ledger.jsonl 停车` 检索。

**同步工具与同步实验记录分开进行。** Git 只用于更新程序。请把真实输入、报告、经验库和项目适配器放在仓库外，按需要私下迁移。HTML 文件内含实验数据。

工具不加载权重、不发硬件指令、不启动训练。历史相关性不能证明因果，离线奖励排序也不能保证训练提速。结论依赖输入中测试协议、标签和单位的可信度。

## 测试与许可

```sh
python -B -m unittest discover -s scripts -p "test_*.py"
```

[MIT License](LICENSE) · [输入格式](references/format.md) · [评审规则](references/decisions.md)
