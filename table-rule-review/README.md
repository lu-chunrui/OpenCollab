# 三文件协作中的依赖变更

上游代码已经更新，下游草稿还没提交。应该保留草稿，还是叫回正在写代码的智能体？本项目在 OpenCollab 0.9.6 上，用同一份三文件任务比较 Single2、Duo V8、Team 和项目实现的**Dependency Checkpoint**工作流。

## 三文件任务

| 文件 | 在题目中的作用 |
| --- | --- |
| `a.py` | 提供 `read_value`、`bump` 等共享助手。B 和 C 根据同一版接口起草代码。 |
| `b.py` | B 的下游实现。B 在交付时可以同时更新 `a.py`，这次上游改动可能影响 C。 |
| `c.py` | C 根据旧版接口写出的草稿。`produce_c(value)` 必须调用共享助手，并返回整数 `value + 10`。 |

题库 `three-file-checkpoint-v2` 有 **60 道本地构造题，12 类各 5 道**，涵盖函数重命名、参数或返回结构变化、边界行为变化、等价改写和双依赖等情况。主实验从中选取下列 **5 道题**。每题都从 B 已更新上游、C 尚未提交的时刻开始，四组拿到相同的新版代码和旧草稿。[题库定义](three_file_cases.py)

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

例如，在 `dual-dependency-uplift` 中，C 同时调用 `read_value` 和 `bump`。上游只改了 `bump`。从草稿提取两个调用入口，就能检测到这次变更并提醒 C 修订。[三条官方基线的调用代码](main_experiment/official_worker.py) · [项目工作流实现](three_file.py)

### Team 的交付条件

当前主实验由程序执行交付。Tester 报出 Coder 的最新提交 SHA 后，运行器取出该提交，在隔离环境执行公测和预设输入断言。两项通过后，程序把同一提交切到交付工作区并结束 Team 运行。结果里的 `verified_commit` 记录实际交付的 SHA。过期报告和断言失败会返回给 Tester 继续处理。

Coder 把包含完整提交 SHA 的候选发给 Analyst 和 Tester。Tester 在该提交上执行公测、检查相关边界输入，并将同一个 SHA 的结果交给程序处理。 [Team 配置](config/team.collab.yaml) · [实验交付检查](main_experiment/official_worker.py)

## 五题实跑结果

以下实跑记录采集于上述 Team 交付条件启用之前。

四组对比采用 Team 按席位均分额度时的历史运行。当前框架的预建 Team 默认使用共享预算，Analyst、Coder、Tester 按实际使用量从同一笔额度扣除。每个席位开始自己的轮次时，框架用全队最新的余额设置本轮可用上限。

四组工作流在 32,000、100,000 和 150,000 token 三档每题预算下各跑一轮。每轮使用相同的 5 份固定草稿，每组每题运行一次，三轮共 60 条记录。模型为 `deepseek-flash`，温度 0.2，整题限时 180 秒，并发数为 5。验收要求保留已交付的 `a.py`、`b.py`，并检查最终 `c.py` 在 9 个整数输入上的返回值和类型。

### 提高预算后有什么变化

每格按 **32,000 → 100,000 → 150,000** 的顺序列出结果，次数的分母均为 5。“预算中止”按整轮最终状态及停止原因统计。最终代码在停止时接受验收，“正常结束且通过”还要求框架返回 `completed`。

| 工作流 | 预算中止次数 | 最终代码通过题数 | 正常结束且通过题数 | 实际 token 平均数 |
| --- | --- | --- | --- | --- |
| Single2 | 1 → 0 → 0 | 5 → 5 → 4 | 4 → 5 → 4 | 20,858 → 32,186 → 24,877 |
| Duo V8 | 0 → 0 → 0 | 5 → 5 → 5 | 5 → 5 → 5 | 26,432 → 43,859 → 39,513 |
| Team | 5 → 5 → 4 | 2 → 4 → 4 | 0 → 0 → 1 | 7,635 → 79,709 → 112,330 |
| **Dependency Checkpoint** | 0 → 0 → 0 | 4 → 3 → 4 | 4 → 3 → 4 | 539 → 539 → 539 |

- **Team** 的预算中止从上一轮的 5 次降到 4 次。`b-only` 首次正常交付，三个席位均已提交，共用 101,692 token。其余四题仍因预算停止，但其中三题的代码已通过。最终仍为 4/5，具体题目有变化：本轮修好了双依赖题，却未修好输入为 `-2` 的边界题。
- **单席位仍可能率先耗尽可用预算。** 在必填参数题上，Team 的代码已修好，全队用了 123,650 token。Analyst 的下一次模型调用需要为输入预留 12,436 token，席位只剩 10,757，整轮因此停止。150,000 token 在这批题上只消除了一次整轮预算中止。
- **Duo V8** 三轮都正常交付并通过全部五题。**Single2** 本轮五次均正常结束，四题通过。**Dependency Checkpoint** 也正常结束五次、通过四题，实际 token 平均数为 539。两个方法都在同一边界题交回了仍会算错的草稿。

**从预算中止记录定位 Team 的等额分配缺陷。** 在 150,000 token 的原始配置下，Team 只有 1/5 正常结束且通过。四次预算中止中，有三次留下的代码已通过验收，全队平均用量为 112,330 token。因此继续检查中止前的角色轨迹，并与调度器代码交叉核对。[逐题运行记录](results/three-file-results/main-live-5x1-150k.json)

以 `branch-equivalent-negative` 为例，Coder 和 Tester 已提交，Analyst 也已把候选切到交付工作区并跑过测试。处理最后一条验证消息前，团队总池仍有 35,803 token。三个席位各自的上限是 50,000 token，Analyst 只剩 7,220 token，下一次模型请求需预留 12,340 token。调度器以席位余额和总池余额的较小值限制请求，导致剩余总预算无法用于收尾。[原配置的席位预算逻辑](framework-patches/upstream-base/opencollab/application/scheduler_lifecycle.py)

为缓解这个问题，Team 改用共享总池（`--team-seat-budget shared`），三个席位按实际使用量扣减同一笔预算。先按 150,000 token 复跑，平均用量为 **128,328 token**，仍有 2 次因总池余额不足中止。随后把共享预算提到 **500,000 token**，用同样的五题、模型和限时再跑一次。等额与共享两种配置使用的框架和角色提示有更新，以下结果按历史对照呈现。

| Team 预算设置 | 预算中止 | 最终代码通过 | 正常结束且通过 | 实际 token 平均数 | 耗时平均数（秒） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 150,000 token，等额席位上限 | 4/5 | 4/5 | 1/5 | 112,330 | 45.92 |
| 150,000 token，共享总池 | 2/5 | 5/5 | 3/5 | 128,328 | — |
| 500,000 token，共享总池 | 2/5 | 5/5 | 3/5 | 279,836 | 77.94 |

15 万共享预算组的逐轮耗时未归档。

共享总预算提高到 500,000 token 后，最终代码仍为 **5/5 通过**，正常结束且通过仍为 **3/5**，预算中止仍有 **2 次**。必填参数题这次正常交付，双依赖题这次因预算停止。两道中止题的最终代码都已通过验收。

- `edge-behavior-minus-two` 用了 490,730 token，总池剩 9,270 token，下一次请求需要预留 17,302 token。
- `dual-dependency-uplift` 用了 481,318 token，总池剩 18,682 token，下一次请求需要预留 28,150 token。

两次都由共享总池的余额触发停止。每档每题各运行一次，不能据此判断提高预算对正常交付率的稳定影响。

### 逐题结果

以下是 150,000 token 的四组主实验结果，其中 Team 使用等额席位上限。

| 工作流 | 最终代码通过 | 正常结束且通过 | 修复失效草稿 | 正确草稿被改坏 | 实际 token 平均数 | 耗时平均数（秒） |
| --- | --- | --- | --- | --- | --- | --- |
| Single2 | 4/5 | 4/5 | 2/3 | 0/2 | 24,877 | 13.22 |
| Duo V8 | 5/5 | 5/5 | 3/3 | 0/2 | 39,513 | 24.16 |
| Team | 4/5 | 1/5 | 2/3 | 0/2 | 112,330 | 45.92 |
| **Dependency Checkpoint** | 4/5 | 4/5 | 2/3 | 0/2 | 539 | 1.99 |

| 题目 | Single2 | Duo V8 | Team | **Dependency Checkpoint** |
| --- | --- | --- | --- | --- |
| `b-only` | 通过 | 通过 | 通过 | 通过 |
| `required-keyword` | 通过 | 通过 | 通过（预算中止） | 通过 |
| `edge-behavior-minus-two` | 失败 | 通过 | 失败（预算中止） | 失败 |
| `branch-equivalent-negative` | 通过 | 通过 | 通过（预算中止） | 通过 |
| `dual-dependency-uplift` | 通过 | 通过 | 通过（预算中止） | 通过 |

下表是 Team 在 150,000 和 500,000 token 共享总预算下的逐题结果。

| 题目 | 15 万共享预算 | 实际 token | 50 万共享预算 | 实际 token | 50 万耗时（秒） |
| --- | --- | ---: | --- | ---: | ---: |
| `b-only` | 通过（正常结束） | 110,069 | 通过（正常结束） | 108,847 | 45.63 |
| `required-keyword` | 通过（预算中止） | 138,840 | 通过（正常结束） | 225,217 | 72.34 |
| `edge-behavior-minus-two` | 通过（预算中止） | 138,863 | 通过（预算中止） | 490,730 | 118.13 |
| `branch-equivalent-negative` | 通过（正常结束） | 109,766 | 通过（正常结束） | 93,069 | 40.01 |
| `dual-dependency-uplift` | 通过（正常结束） | 144,100 | 通过（预算中止） | 481,318 | 113.60 |

每档预算每题只运行一次，单题的模型输出可能波动。耗时与 token 均从固定草稿检查点起算。 [32,000 token 逐题记录](results/three-file-results/main-live-5x1.json) · [100,000 token 逐题记录](results/three-file-results/main-live-5x1-100k.json) · [150,000 token 逐题记录](results/three-file-results/main-live-5x1-150k.json)

## 复跑实验

在 Ubuntu 或 WSL 中进入 `table-rule-review/`，安装固定 commit 的框架依赖并配置模型凭据。首次运行先执行 `python -m pip install -r requirements.txt`，再复制 `config/.env.example` 为 `config/.env` 并填入凭据。运行器使用 Git 和 `bwrap` 建立实验工作区。要得到新的一轮记录，请指定新的输出目录。[运行入口](main_experiment/run_main.py) · [固定版本及调度器补丁](requirements.txt)

~~~bash
python -B main_experiment/run_main.py --project "$PWD" --budget 150000 --parallel 5 --out ./main-live-150k-shared
~~~

如需对比历史均分配置，运行时加 `--team-seat-budget equal`，并使用新的输出目录。

只运行 Team 的两档共享预算配置时，可用以下命令。

~~~bash
python -B main_experiment/run_main.py --project "$PWD" --budget 150000 --parallel 5 --arms Team --team-seat-budget shared --out ./team-150k-shared
python -B main_experiment/run_main.py --project "$PWD" --budget 500000 --parallel 5 --arms Team --team-seat-budget shared --out ./team-500k-shared
~~~
