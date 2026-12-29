# 数据如何交给评审器

输入使用 UTF-8 JSON，字段名区分大小写。拒绝同名键、NaN 和无穷大。示例数据是人为构造的，没有真实机器人和训练信息。

## 先写计划

参考 [plan.json](../examples/plan.json)。运行 `python scripts/review.py preflight PLAN.json`。只检查计划，忽略成绩。

| 字段 | 含义 |
|---|---|
| `schema` | 整数 `1` |
| `project` | 项目名称，非空单行文本 |
| `matrix` | 工况编号到条件对象的映射，每个条件只用数字、字符串或布尔值 |
| `targets` | 要回答的问题列表。每项有单独的 `name` 以及 `bounds` |
| `required_checks` | 每批都应核对的能力名称，至少一项 |

例如 `{"name":"前进缓弯","bounds":{"speed":[0.55,0.95],"turn":[0.18,0.28]}}` 表示同一工况的两项都要落在闭区间内。缺一项或非数值算条件未知。每个目标至少匹配一个计划工况时退出码为 0，存在空白目标时为 3。覆盖区间不代表有实测成绩，也不保证采样足够。

用 `speed` 时默认单位 m/s，`yaw` 和 `abs_yaw` 为 rad/s，`delay` 和 `imu_ms` 为 ms，`mu` 为摩擦系数。自定义字段请在名称中带上单位。把随机种子、地面、姿态、控制器版本等可能影响可比性的条件保留下来。不要把变化中的测试协议写成同一个工况。

## 加入实验结果

参考 [study.json](../examples/study.json)。保留上述计划字段，另加以下内容。

- `baseline` 指向一个批次 ID。`runs` 按发生时间排序。每项都有唯一的 `id`、`checks` 和 `results`。
- `discovery` 是 `runs` 开头连续若干批的 ID 数组，至少选一批。用它们共同失败的工况生成快查清单。留出后续批次才能估计漏报。
- `checks` 将能力名称映射到 `true`、`false` 或 `null`。缺键或 `null` 记录为缺测。
- `results` 以工况编号为键。缺测请省略或写 `null`。每个有结果的条目都要写布尔 `passed` 及 `guard`。触发保护或 `completed: false` 的试次不能通过。失败时必填 `phase` 和 `reason`，可选非负 `offset_s` 记录相对阶段起点的秒数。
- 可选的 `condition` 在单项结果内，用于逐项核对工况。可选的 `matrix_hash` 在批次内，用于核对整个表。摘要算法见 [study.digest](../scripts/study.py)。想查出误配，须从实际测评记录独立导出。仅重复抄写计划不能证明实际执行过。
- 可选 `observations` 是项目适配器提供的一组单行说明。这些文字会展示并进入经验库，不改变判分。

下面是一个批次的片段。

```json
{
  "id": "trial-b",
  "checks": {"直行": true, "停车": true},
  "results": {
    "bend:0": {"passed": true, "guard": false},
    "bend:3": {"passed": false, "guard": true, "completed": false,
               "phase": "松杆", "reason": "跟踪误差超过测试阈值", "offset_s": 0.12}
  }
}
```

`audit` 按双方都有成绩的同一工况计得失。失去旧成绩、新触发保护、新丢失必查能力都优先标记退步。只有完整记录、没有退步和保护、必查项通过且每个目标都有新增通过，才建议独立复测。不能据此直接部署。返回 0 表示报告已写出，2 表示输入、路径或运行错误。

## 可选的奖励预筛

为每个时间窗提供一个 `windows` 条目，内含 `config`、`samples` 和可选的 `exclusions`。每个时间窗单独比较。用 [候选配置](reward_candidates.json) 中的加权和给轨迹打分。分数越高代表预期动作越好，绝对分差不超过 `epsilon` 计平局。`min_groups` 是最少可比工况数。

每条样本含 `run`、`suite`、非负整数 `index`、工况 `condition`、布尔 `passed` 和 `features`。工况编号由 `suite:index` 拼接。条件和验收标签须与成绩一致，同一工况数值表达请保持一致（如 `1` 与 `1.0`）。可选 `window` 必须与配置同名。重复试次可把种子写进工况。未进入窗口的失败也要留下记录，例如 `{"run":"trial-b","case":"bend:3","reason":"到达窗口前已终止"}` 放进 `exclusions`。

| 允许的非负特征 | 计算方式 |
|---|---|
| `yaw_mae` | 偏航角速度跟踪的平均绝对误差，rad/s |
| `vx_mae` | 纵向速度跟踪的平均绝对误差，m/s |
| `joint_peak` | 关节跟踪误差绝对值峰值，rad |
| `tilt_mean` | 机身倾角绝对值的平均值，度 |
| `speed_xy_mean` | 平面速率平均值，m/s |
| `yaw_abs_mean` | 偏航角速度绝对值的平均值，rad/s |

同套件同条件的成功与失败轨迹两两对照，先按工况分别计算，再对工况取平均。一个失败反而得分更高的例子就足以驳斥“总能正确排序”。有缺项、排除、平局或对照太少时不能给出“可研究”。所有模型都失败的工况无法做成败配对，仍应在失败表里检查。

取特征时固定相同起点和时长，只用结果判定之前的信号。不能把最终分数、终止标志或事后信息写进输入特征。程序无法从汇总值还原采集过程，需要适配器验证。单独运行 `python scripts/screen.py SAMPLES.json --config CONFIG.json` 时只传样本数组。独立模式无法发现所有批次都缺的工况，优先用完整 `audit`。

## 保存与迁移

每次 `audit` 写到新目录。用 `--memory` 指定目录外的 `.jsonl` 汇总文件，完全相同的记录去重。单次只允许一个写入者。复制前先等写入完成。`recall LEDGER.jsonl 关键词 --project 项目名` 在本地检索，原始输入和轨迹仍需自行保留。
