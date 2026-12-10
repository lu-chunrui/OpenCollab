# 在 OpenCollab 上的多智能体协作编码中的依赖变更提醒

## 研究动机

 上游代码已经更新，下游草稿还没提交。应该保留草稿，还是叫回正在写代码的智能体？本项目在 OpenCollab 0.9.6 上，用同一份三文件任务比较 Single2、Duo V8、Team 和项目实现的**Dependency Checkpoint**工作流。

## 设计思路

**Dependency Checkpoint** 在下游草稿提交前提取它实际调用的上游函数。只有这些函数或其依赖发生变化，才提醒 C 检查草稿。实验同时记录最终代码是否正确和工作流是否正常结束，这两个指标的差异帮助定位了 Team 的预算分配问题。

## 三文件任务

| 文件 | 在题目中的作用 |
| --- | --- |
| `a.py` | 提供 `read_value`、`bump` 等共享助手。B 和 C 根据同一版接口起草代码。 |
| `b.py` | B 的下游实现。B 在交付时可以同时更新 `a.py`，这次上游改动可能影响 C。 |
| `c.py` | C 根据旧版接口写出的草稿。`produce_c(value)` 必须调用共享助手，并返回整数 `value + 10`。 |

题库 `three-file-checkpoint-v2` 有 **60 道本地构造题，12 类各 5 道**，涵盖函数重命名、参数或返回结构变化、边界行为变化、等价改写和双依赖等情况。主实验从中选取下列 **5 道题**。每题都从 B 已更新上游、C 尚未提交的时刻开始，四组拿到相同的新版代码和旧草稿。[题库定义](table-rule-review/three_file_cases.py)

| 主实验题目 | 上游发生了什么 | 原草稿在新版上 |
| --- | --- | --- |
| `b-only` | 只修改 B 使用的助手 | 仍然正确 |
| `required-keyword` | 原助手新增必填关键字参数 | 已失效 |
| `edge-behavior-minus-two` | 只有输入为 `-2` 时返回值改变 | 已失效 |
| `branch-equivalent-negative` | 负数分支的写法改变，结果等价 | 仍然正确 |
| `dual-dependency-uplift` | 草稿调用两个助手，其中只有 `bump` 改变 | 已失效 |

## 四种工作流

| 方法 | 框架入口 | 在这项任务中怎样交付 |
| --- | --- | --- |
| Single2 | `client.agent(profile="single2")` | 一个智能体检查上游差异、读取草稿、按需修改并验证最终代码。 |
| Duo V8 | `client.workflow("duo", …)` | 两个候选在各自独立的工作区处理同一份草稿，由内置 Duo 工作流比较并交付结果。 |
| Team | `client.team(…, config=team.collab.yaml)` | 预先建立 Analyst、Coder 和 Tester 三个席位，在各自的 Git 工作树上分工、交接和验证。 |
| **Dependency Checkpoint** | `client.workflow(apply_policy, …)`，策略为 `draft-impact` | 从 `c.py` 提取实际调用的助手，检查这些助手及其依赖的变更。有相关差异时让 C 复核草稿；没有相关差异时直接保留草稿。 |

例如，在 `dual-dependency-uplift` 中，C 同时调用 `read_value` 和 `bump`。上游只改了 `bump`。从草稿提取两个调用入口，就能检测到这次变更并提醒 C 修订。[三条官方基线的调用代码](table-rule-review/main_experiment/official_worker.py) · [项目工作流实现](table-rule-review/three_file.py)

## 五题实跑结果

四组工作流在 32,000、100,000 和 150,000 token 三档每题预算下各跑一轮。这三轮的 Team 使用等额席位上限。每轮使用相同的 5 份固定草稿，每组每题运行一次，三轮共 60 条记录。模型为 `deepseek-flash`，温度 0.2，整题限时 180 秒，并发数为 5。验收要求保留已交付的 `a.py`、`b.py`，并检查最终 `c.py` 在 9 个整数输入上的返回值和类型。

**从预算中止记录定位 Team 的等额分配缺陷。** 在 150,000 token 的原始配置下，Team 只有 1/5 正常结束且通过。四次预算中止中，有三次留下的代码已通过验收，全队用量中位数为 114,197 token。因此继续检查中止前的角色轨迹，并与调度器代码交叉核对。[逐题运行记录](table-rule-review/three-file-results/main-live-5x1-150k.json)

以 `branch-equivalent-negative` 为例，Coder 和 Tester 已提交，Analyst 也已把候选切到交付工作区并跑过测试。处理最后一条验证消息前，团队总池仍有 35,803 token。三个席位各自的上限是 50,000 token，Analyst 只剩 7,220 token，下一次模型请求需预留 12,340 token。调度器以席位余额和总池余额的较小值限制请求，导致剩余总预算无法用于收尾。[原配置的席位预算逻辑](OpenCollab-main/opencollab/application/_scheduler_persistence.py)

为缓解这个问题，Team 改用共享总池（`--team-seat-budget shared`），三个席位按实际使用量扣减同一笔预算。先按 150,000 token 复跑，实际用量中位数为 **138,840 token**，仍有 2 次因总池余额不足中止。随后把共享预算提到 **500,000 token**，用同样的五题、模型和限时再跑一次。等额与共享两种配置使用的框架和角色提示有更新，以下结果按历史对照呈现。

| Team 预算设置 | 预算中止 | 最终代码通过 | 正常结束且通过 | 实际 token 中位数 | 耗时中位数（秒） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 150,000 token，等额席位上限 | 4/5 | 4/5 | 1/5 | 114,197 | 47.56 |
| 150,000 token，共享总池 | 2/5 | 5/5 | 3/5 | 138,840 | 52.24 |
| 500,000 token，共享总池 | 2/5 | 5/5 | 3/5 | 225,217 | 72.34 |

共享总预算提高到 500,000 token 后，最终代码仍为 **5/5 通过**，正常结束且通过仍为 **3/5**，预算中止仍有 **2 次**。必填参数题这次正常交付，双依赖题这次因预算停止。两道中止题的最终代码都已通过验收。

- `edge-behavior-minus-two` 用了 490,730 token，总池剩 9,270 token，下一次请求需要预留 17,302 token。
- `dual-dependency-uplift` 用了 481,318 token，总池剩 18,682 token，下一次请求需要预留 28,150 token。

两次都由共享总池的余额触发停止。每档每题各运行一次，不能据此判断提高预算对正常交付率的稳定影响。

### 逐题结果

下表是 Team 在 150,000 和 500,000 token 共享总预算下的逐题结果。

| 题目 | 15 万共享预算 | 实际 token | 50 万共享预算 | 实际 token | 50 万耗时（秒） |
| --- | --- | ---: | --- | ---: | ---: |
| `b-only` | 通过（正常结束） | 110,069 | 通过（正常结束） | 108,847 | 45.63 |
| `required-keyword` | 通过（预算中止） | 138,840 | 通过（正常结束） | 225,217 | 72.34 |
| `edge-behavior-minus-two` | 通过（预算中止） | 138,863 | 通过（预算中止） | 490,730 | 118.13 |
| `branch-equivalent-negative` | 通过（正常结束） | 109,766 | 通过（正常结束） | 93,069 | 40.01 |
| `dual-dependency-uplift` | 通过（正常结束） | 144,100 | 通过（预算中止） | 481,318 | 113.60 |

每档预算每题只运行一次，单题的模型输出可能波动。耗时与 token 均从固定草稿检查点起算。 [32,000 token 逐题记录](table-rule-review/three-file-results/main-live-5x1.json) · [100,000 token 逐题记录](table-rule-review/three-file-results/main-live-5x1-100k.json) · [150,000 token 逐题记录](table-rule-review/three-file-results/main-live-5x1-150k.json)

## 复跑实验

在 Ubuntu 或 WSL 中进入 `table-rule-review/`，使用同级框架的 Python 环境。运行器从框架的 `configs/.env` 读取 DeepSeek 配置，并使用 Git 和 `bwrap` 建立实验工作区。要得到新的一轮记录，请指定新的输出目录。[运行入口](table-rule-review/main_experiment/run_main.py)

~~~bash
../OpenCollab-main/.venv-wsl/bin/python -B main_experiment/run_main.py --project "$PWD" --budget 150000 --parallel 5 --out ./main-live-150k-new
~~~

当前 Team 按初版的角色提示交接，由 Analyst 在交付工作区检出 Coder 的提交。预算仍默认共享，实验仍在结束后统一评分。这与上文使用自动验收交付的历史运行不同，请指定新的输出目录。只运行 Team 的两档共享预算配置时，可用以下命令。

~~~bash
../OpenCollab-main/.venv-wsl/bin/python -B main_experiment/run_main.py --project "$PWD" --budget 150000 --parallel 5 --arms Team --team-seat-budget shared --out ./team-150k-shared
../OpenCollab-main/.venv-wsl/bin/python -B main_experiment/run_main.py --project "$PWD" --budget 500000 --parallel 5 --arms Team --team-seat-budget shared --out ./team-500k-shared
~~~

60 道题的离线回放用于检查项目内部提醒逻辑。完整题库的回放结果可按题查看是否提醒、是否漏报以及最终代码是否通过。[60 题离线记录](table-rule-review/three-file-results/replay-design-60.json)
