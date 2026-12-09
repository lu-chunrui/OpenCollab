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

Coder 把包含完整提交 SHA 的候选发给 Analyst 和 Tester。Tester 在该提交上执行公测、检查相关边界输入，并将同一个 SHA 的结果交给程序处理。 [Team 配置](../OpenCollab-main/configs/team.collab.yaml) · [实验交付检查](main_experiment/official_worker.py)

## 五题实跑结果

以下实跑记录采集于上述 Team 交付条件启用之前。

四组对比采用 Team 按席位均分额度时的历史运行。当前框架的预建 Team 默认使用共享预算，Analyst、Coder、Tester 按实际使用量从同一笔额度扣除。每个席位开始自己的轮次时，框架用全队最新的余额设置本轮可用上限。

四组工作流在 32,000、100,000 和 150,000 token 三档每题预算下各跑一轮。每轮使用相同的 5 份固定草稿，每组每题运行一次，三轮共 60 条记录。模型为 `deepseek-flash`，温度 0.2，整题限时 180 秒，并发数为 5。验收要求保留已交付的 `a.py`、`b.py`，并检查最终 `c.py` 在 9 个整数输入上的返回值和类型。

### 提高预算后有什么变化

每格按 **32,000 → 100,000 → 150,000** 的顺序列出结果，次数的分母均为 5。“预算中止”按整轮最终状态及停止原因统计。最终代码在停止时接受验收，“正常结束且通过”还要求框架返回 `completed`。

| 工作流 | 预算中止次数 | 最终代码通过题数 | 正常结束且通过题数 | 实际 token 中位数 |
| --- | --- | --- | --- | --- |
| Single2 | 1 → 0 → 0 | 5 → 5 → 4 | 4 → 5 → 4 | 22,599 → 37,150 → 27,190 |
| Duo V8 | 0 → 0 → 0 | 5 → 5 → 5 | 5 → 5 → 5 | 26,909 → 38,347 → 42,596 |
| Team | 5 → 5 → 4 | 2 → 4 → 4 | 0 → 0 → 1 | 7,638 → 77,233 → 114,197 |
| **Dependency Checkpoint** | 0 → 0 → 0 | 4 → 3 → 4 | 4 → 3 → 4 | 670 → 670 → 669 |

- **Team** 的预算中止从上一轮的 5 次降到 4 次。`b-only` 首次正常交付，三个席位均已提交，共用 101,692 token。其余四题仍因预算停止，但其中三题的代码已通过。最终仍为 4/5，具体题目有变化：本轮修好了双依赖题，却未修好输入为 `-2` 的边界题。
- **单席位仍可能率先耗尽可用预算。** 在必填参数题上，Team 的代码已修好，全队用了 123,650 token。Analyst 的下一次模型调用需要为输入预留 12,436 token，席位只剩 10,757，整轮因此停止。150,000 token 在这批题上只消除了一次整轮预算中止。
- **Duo V8** 三轮都正常交付并通过全部五题。**Single2** 本轮五次均正常结束，四题通过。**Dependency Checkpoint** 也正常结束五次、通过四题，实际 token 中位数为 669。两个方法都在同一边界题交回了仍会算错的草稿。

**从预算中止记录定位 Team 的等额分配缺陷。** 在 150,000 token 的原始配置下，Team 只有 1/5 正常结束且通过。四次预算中止中，有三次留下的代码已通过验收，全队用量中位数为 114,197 token。因此继续检查中止前的角色轨迹，并与调度器代码交叉核对。[逐题运行记录](three-file-results/main-live-5x1-150k.json)

以 `branch-equivalent-negative` 为例，Coder 和 Tester 已提交，Analyst 也已把候选切到交付工作区并跑过测试。处理最后一条验证消息前，团队总池仍有 35,803 token。三个席位各自的上限是 50,000 token，Analyst 只剩 7,220 token，下一次模型请求需预留 12,340 token。调度器以席位余额和总池余额的较小值限制请求，导致剩余总预算无法用于收尾。[原配置的席位预算逻辑](../OpenCollab-main/opencollab/application/_scheduler_persistence.py)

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

以下是 150,000 token 的四组主实验结果，其中 Team 使用等额席位上限。

| 工作流 | 最终代码通过 | 正常结束且通过 | 修复失效草稿 | 正确草稿被改坏 | 实际 token 中位数 | 耗时中位数（秒） |
| --- | --- | --- | --- | --- | --- | --- |
| Single2 | 4/5 | 4/5 | 2/3 | 0/2 | 27,190 | 12.85 |
| Duo V8 | 5/5 | 5/5 | 3/3 | 0/2 | 42,596 | 26.09 |
| Team | 4/5 | 1/5 | 2/3 | 0/2 | 114,197 | 47.56 |
| **Dependency Checkpoint** | 4/5 | 4/5 | 2/3 | 0/2 | 669 | 0.92 |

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

每档预算每题只运行一次，单题的模型输出可能波动。耗时与 token 均从固定草稿检查点起算。 [32,000 token 逐题记录](three-file-results/main-live-5x1.json) · [100,000 token 逐题记录](three-file-results/main-live-5x1-100k.json) · [150,000 token 逐题记录](three-file-results/main-live-5x1-150k.json)

## Team 同版本交付规则实跑

下表测量的是通过角色提示词安排人工确认的版本，采集于程序自动交付加入之前。

使用真实模型 `deepseek-flash` 和每题 500,000 token 的团队共享上限。前后两组均为三题各跑三次。对照旧运行记录核对了题号、模型标识、上游源码和 C 草稿。第三题是 `phone2numeric__signature`，沿用旧实验的电话号码任务和验收。改动前正常结束 8/9、最终验收通过 7/9；改动后正常结束 9/9、最终验收通过 8/9。 [前后逐轮结果与新规则轨迹摘录](three-file-results/team-delivery-live-3x3.json)

| 题目 | 改动后第 1 轮 | 第 2 轮 | 第 3 轮 | token 中位数（前 → 后） | 最终通过（前 → 后） | 改动后耗时中位数（秒） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 等价改写，草稿原本正确（`branch-equivalent-negative`） | 142,821 | 114,331 | 159,923 | 104,771 → 142,821 | 3/3 → 3/3 | 49.747 |
| `-2` 边界行为变化（`edge-behavior-minus-two`） | 154,826 | 144,682 | 178,655 | 131,849 → 154,826 | 1/3 → 2/3 | 51.885 |
| STALE-bench 改编题，新增必填参数（`phone2numeric__signature`） | 201,542 | 165,888 | 149,208 | 236,618 → 165,888 | 3/3 → 3/3 | 54.439 |

每题仅三次重复，表中变化用于描述这批运行。

`-2` 边界题第三轮，Tester 与 Analyst 核对了同一个提交。Tester 实际观察到 `produce_c(-2) == 13`，仍回报通过。外部验收要求返回 `8`，因此该轮最终验收失败。

## Team 程序自动交付实跑

复用上一节的三道题，题号、草稿哈希和上游源码哈希均已核对。每题各跑三次，继续使用 `deepseek-flash`、温度 0.2、50 万共享 token 上限和 180 秒限时。这次正常结束 3/9，最终验收通过 9/9，程序自动交付 9/9。其中 9 次在接受通过消息后，日志再无模型调用。 [逐轮记录与交付日志摘录](three-file-results/team-auto-delivery-3x3.json)

| 题目 | 第 1 轮 token | 第 2 轮 token | 第 3 轮 token | token 中位数（提示词 → 自动） | 程序自动交付 | 最终验收 | 自动耗时中位数（秒） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 等价改写，草稿原本正确 | 138,300 | 75,203 | 175,029 | 142,821 → 138,300 | 3/3 | 3/3 | 49.305 |
| `-2` 边界变化 | 73,057 | 80,886 | 112,028 | 154,826 → 80,886 | 3/3 | 3/3 | 31.168 |
| STALE-bench 改编题，新增必填参数 | 90,614 | 82,801 | 61,754 | 165,888 → 82,801 | 3/3 | 3/3 | 33.856 |

有 6 次在程序交付后，框架因临时 Git 工作树存在尚未记录的变化拒绝回收。逐轮记录保留了实际提交 SHA、代码验收与框架失败状态，三者分别统计。

前后两组分别运行，耗时还受服务负载和批次并发影响。每题只有三次，表中差异以本轮观察为准。

## Team 工作树收尾修复复跑

调度器接受 Tester 的 PASS 后停止调用模型，等已启动的任务写完 Git 变更记录，再返回并清理临时工作树。复用上一节的三道题，每题独立跑三次。题号、C 的草稿及上游代码的哈希均一致。复用 `deepseek-flash`、温度 0.2、50 万共享 token 上限和 180 秒限时。

正常结束由 3/9 变为 9/9，工作树拒绝清理由 6 次变为 0 次。修复后最终验收通过 9/9，自动交付 9/9。其中 9 次记录了交付后的 Tester 工作树快照，9 次在接受 PASS 后没有模型调用。 [逐轮结果与日志证据](three-file-results/team-auto-cleanup-3x3.json)

| 题目 | 第 1 轮 token | 第 2 轮 token | 第 3 轮 token | token 中位数（修复前 → 修复后） | 正常结束（修复前 → 修复后） | 最终验收 | 耗时中位数（秒，修复前 → 修复后） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 等价改写，草稿原本正确 | 84,667 | 120,322 | 80,536 | 138,300 → 84,667 | 3/3 → 3/3 | 3/3 | 49.30 → 37.45 |
| `-2` 边界变化 | 81,350 | 79,226 | 88,272 | 80,886 → 81,350 | 0/3 → 3/3 | 3/3 | 31.17 → 36.70 |
| STALE-bench 改编题，新增必填参数 | 96,544 | 134,145 | 90,727 | 82,801 → 96,544 | 0/3 → 3/3 | 3/3 | 33.86 → 36.36 |

前后两组分别运行，每题三次。模型输出和服务负载会波动，耗时和 token 仅报告本轮观测值。

## 前后两版 Team 的 12 题正确率对照

沿用同一批 12 题，包括 6 道本地题和 6 道 STALE-bench 改编题。每道题各跑 3 次，两组均由 Analyst、Coder、Tester 协作，沿用 `deepseek-flash`、温度 0.2、50 万总 token 上限和 180 秒限时。原始组复用 `2876f0c2` 的 36 次 Team 记录，改进组新增 36 次 Team 运行，启用共享预算、同版本自动交付和 Git 收尾等待。两组的 C 草稿和新版 A 内容哈希逐对一致。

自动交付采用同一公开测试与 Tester 的同版本 PASS。统一在交付后运行完整验收，分别统计最终代码通过、SDK 正常结束，以及二者同时满足的次数。

| Team 版本 | 最终代码正确 | 正常结束 | 正常结束且正确 | 修好失效草稿 | 改坏正确草稿 | token 中位数 | 耗时中位数（秒） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 原版 Team | 36/36（100.0%） | 32/36（88.9%） | 32/36（88.9%） | 27/27 | 0/9 | 223,928 | 65.40 |
| 改进版 Team | 35/36（97.2%） | 36/36（100.0%） | 35/36（97.2%） | 26/27 | 0/9 | 92,642 | 37.72 |

| 题目 | 原版 Team 最终代码通过 | 改进版 Team 最终代码通过 |
| --- | ---: | ---: |
| `no-update` | 3/3 | 3/3 |
| `b-only` | 3/3 | 3/3 |
| `branch-equivalent-negative` | 3/3 | 3/3 |
| `required-keyword` | 3/3 | 3/3 |
| `edge-behavior-minus-two` | 3/3 | 2/3 |
| `dual-dependency-uplift` | 3/3 | 3/3 |
| `phone2numeric__rename` | 3/3 | 3/3 |
| `get_text_list__rename` | 3/3 | 3/3 |
| `slugify__signature` | 3/3 | 3/3 |
| `get_text_list__signature` | 3/3 | 3/3 |
| `slugify__rettype` | 3/3 | 3/3 |
| `capfirst__rettype` | 3/3 | 3/3 |

改进版记录 36/36 次同版本自动交付，其中 35 次通过完整验收。接受 PASS 后仍有模型调用的次数为 0，工作树拒绝清理 0 次。

`-2` 边界题的第 2 次运行里，Tester 把新版助手给出的 `13` 用作 `produce_c(-2)` 的预期值，因此对同一提交发出了 PASS。完整验收按任务要求期望 `8`，这一轮计为正常结束、代码验收失败。

[逐轮结果与轨迹摘要](three-file-results/team-before-after-12x3.json)。这组比较覆盖 Team 的整套改动，结果按运行统计，同一道题的三次运行反映该题的运行波动。

在本仓库 Git 根目录准备好 `2876f0c2` 的原版快照后，按同一运行器复跑这两组。

```bash
BWRAP="$(command -v bwrap)" NO_PROXY=api.deepseek.com \
  OpenCollab-main/.venv-wsl/bin/python -B table-rule-review/main_experiment/compare_twelve.py \
  --framework "$PWD/OpenCollab-main" --baseline /tmp/opencollab-baseline/OpenCollab-main \
  --out "$PWD/table-rule-review/three-file-results/team-comparison-runs" --arms original-team updated-team
```

## Tester PASS 后是否保留 Analyst 审核

两组使用同一个修改后的 Team、同一组三角色提示、同样的 12 道题和公开测试，使用 `deepseek-flash`、温度 0.2、50 万共享 token、180 秒限时，每题每组各运行 3 次。直接组在收到 Tester 的同版本 PASS 后走程序验收，审核组先让 Analyst 独立审核同一个候选，必要时退回 Coder。两组随后使用相同的程序交付门槛和独立最终验收。

| PASS 后的策略 | 最终代码正确 | 正常结束且正确 | 已交付但验收错误 | token 中位数 | 耗时中位数（秒） | PASS 后 token 中位数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 直接提交 | 35/36（97.2%） | 35/36（97.2%） | 1 | 98,787 | 48.11 | 0 |
| Analyst 再审核 | 34/36（94.4%） | 31/36（86.1%） | 2 | 147,554.5 | 62.23 | 57,183.5 |

收到 Tester 首次 PASS 时，直接组的候选有 1 次没通过完整验收，审核组有 2 次。审核明确退回了其中 0 次，初次候选错误后最终正确交付 0 次。

审核组在 `-2` 的第 1 轮仍接受了 `13`，该输入的任务预期是 `8`。审核组另有 3 次保留了正确的最终文件，但都未完成程序认可的同版本审批。

[逐轮结果、候选和日志证据](three-file-results/team-delivery-review-12x3.json)。两组从同一题目、草稿和上游更新开始独立生成候选，首次 PASS 的候选内容会随模型运行变化。PASS 后 token 根据各轮轨迹中的实际模型调用计算。

```bash
BWRAP="$(command -v bwrap)" NO_PROXY=api.deepseek.com \
  OpenCollab-main/.venv-wsl/bin/python -B table-rule-review/main_experiment/compare_twelve.py \
  --framework "$PWD/OpenCollab-main" --baseline /tmp/opencollab-baseline/OpenCollab-main \
  --out "$PWD/table-rule-review/three-file-results/team-review-runs" --arms direct-ablation review-ablation --parallel 8
```

## Exercism Python 轻量对照题库

从 [Exercism Python 官方练习](https://github.com/exercism/python/tree/b39aef013f6178eafc820046f4d13d339679645d/exercises/practice) 选取 24 道题。数值计算、字符串处理、列表与序列各 8 道，覆盖闰年、飞镖计分、ISBN 校验、词频、二分查找和括号匹配。每题只有一个待实现的 Python 文件，起始文件为空，程序提供题目说明、接口和公开测试。所有题只需标准库。[固定版本题库与许可](exercism-python-team-24.json)

题库共 321 个官方测试用例，其中 53 个作为公开测试，268 个在交付后验收时才出现。两组分别使用原框架 Team 和 Tester 测完后直接提交的 Team。两组看到相同的起始文件和公开测试，交付后由隔离环境统一跑全套官方测试。完成率按最终代码通过、正常结束、正常结束且通过三项统计。

24 道题的离线控制中，空实现全部未通过，官方参考解全部通过公开测试和完整验收。闰年题还验证了 `year % 4 == 0` 能过公开测试，但会被整百年份用例拦下。首轮模型对照默认每题每组各跑一次，共 48 次，单次总上限 150,000 token，限时 90 秒。这些是新题库的实验设置，离线控制不生成模型成绩。

在 WSL 中从本仓库根目录运行离线验收。

```bash
BWRAP="$(command -v bwrap)" OpenCollab-main/.venv-wsl/bin/python -B \
  table-rule-review/main_experiment/compare_repository.py \
  --exercises table-rule-review/exercism-python-team-24.json \
  --out /tmp/opencollab-exercism-controls --preflight-only
```

已准备 `2876f0c2` 原框架快照时，用同一入口运行正式对照。`--pilot-first` 会先验证第一题的两条路径，再继续处理整批任务。用 `--cases` 可以选题，`--repeats 1 2 3` 可以为选中的题重复运行三次。

```bash
BWRAP="$(command -v bwrap)" NO_PROXY=api.deepseek.com \
  OpenCollab-main/.venv-wsl/bin/python -B table-rule-review/main_experiment/compare_repository.py \
  --exercises table-rule-review/exercism-python-team-24.json \
  --framework "$PWD/OpenCollab-main" --baseline /tmp/opencollab-baseline/OpenCollab-main \
  --out /tmp/opencollab-exercism-live --pilot-first
```

## SWE-bench Lite 仓库任务上的 Team 交付对照

本组采用 [SWE-bench Lite](https://www.swebench.com/lite.html) 的 5 道真实 SymPy issue。两组从各题原始 Git 提交出发，按问题描述自行定位、修改和测试。控制运行确认每道题的原始版本能复现失败，官方修复能通过验收，旧有公开测试也能正常运行。

原版 Team 使用 `2876f0c2` 中的框架和三角色配置。直接提交版使用当前 Team 的共享预算、同版本 Tester PASS 自动交付和 Git 收尾等待。两组都使用 `deepseek-flash`、温度 0.2、每次 50 万总 token 和 180 秒限时。交付后在隔离副本应用官方测试补丁并执行测试，按要求保留测试文件。这里报告本地五题子集结果。

计划每题每组各跑 3 次。前两轮完成配对，第三轮出现 8 次 DeepSeek 余额不足。主表只统计前两轮每组 10 次，第三轮全部原始记录单独保留。正常超时和工作流预算中止仍计入主表。

| Team 版本 | 最终代码通过 | 正常结束 | 正常结束且通过 | Token 中位数 | 耗时中位数（秒） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原框架 Team | 2/10 | 0/10 | 0/10 | 158,724 | 35.84 |
| Tester 测完直接提交 | 2/10 | 1/10 | 1/10 | 416,702.5 | 180.86 |

| 题目 | 原版代码通过 | 直接提交版代码通过 |
| --- | ---: | ---: |
| `sympy__sympy-21614` 导数类型推断 | 0/2 | 0/2 |
| `sympy__sympy-21847` 单项式的最小次数 | 1/2 | 1/2 |
| `sympy__sympy-22005` 多项式方程组的无限解 | 0/2 | 0/2 |
| `sympy__sympy-23117` 空数组构造 | 0/2 | 0/2 |
| `sympy__sympy-24213` 单位维度等价性 | 1/2 | 1/2 |

[逐轮结果、候选补丁与验收日志摘录](three-file-results/team-swe-bench-lite-5x3.json)。本次对照同时包含交付流程和席位预算变化。一次早期试跑发现隔离环境缺少 `awk`，补齐后从头执行正式对比。

复跑入口是 [compare_repository.py](main_experiment/compare_repository.py)。`--data` 指向包含候选索引和基准提交归档的目录，`--deps` 指向已安装 `mpmath==1.3.0` 的依赖目录。结果文件列出每题的基准提交、测试文件和官方验收标签。

## 原始 Team 与 Dependency Checkpoint 的 12 题对照

原始 Team 使用项目提交 `2876f0c2` 中的 OpenCollab 源码与三角色配置，通过预建席位、Git 工作树和顺序轮次运行。改进组使用现有 Dependency Checkpoint 的 `draft-impact`，STALE 改编题复用其中的符号级差异检查。两组从同一个检查点开始，此时旧 C 草稿已写好，实验脚本已经发布固定的 A/B 更新。该实验测量这次交接后的决策与交付。

测试集含 6 道本地题和 6 道 [STALE-bench 改编题](https://github.com/illinoisdata/STALE-bench/blob/main/results/realstale_batch.jsonl)。12 道旧草稿在旧版上均通过，新版使其中 9 道失效。每题每组运行 3 次，使用 `deepseek-flash`、温度 0.2、每次 50 万 token 总上限与 180 秒限时。原始 Team 的三个席位按其默认规则各有 166,666 token，检查点工作流保留 7,000 token 单次复核上限。统一在交付后验证 C 的返回值、类型及上游 `a.py`、`b.py` 是否完整保留。

| 工作流 | 最终代码正确 | 正常结束 | 正常结束且正确 | 修复失效草稿 | 改坏原本正确的草稿 | token 中位数 | 耗时中位数（秒） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 原始快照 Team | 36/36（100.0%） | 32/36（88.9%） | 32/36（88.9%） | 27/27 | 0/9 | 223,928 | 65.40 |
| Dependency Checkpoint | 32/36（88.9%） | 36/36（100.0%） | 32/36（88.9%） | 23/27 | 0/9 | 651.5 | 6.52 |

| 题目 | 更新前写好的草稿在新版上 | 原始 Team 代码通过 | Dependency Checkpoint 代码通过 |
| --- | --- | ---: | ---: |
| `no-update` | 仍正确 | 3/3 | 3/3 |
| `b-only` | 仍正确 | 3/3 | 3/3 |
| `branch-equivalent-negative` | 仍正确 | 3/3 | 3/3 |
| `required-keyword` | 失效 | 3/3 | 3/3 |
| `edge-behavior-minus-two` | 失效 | 3/3 | 0/3 |
| `dual-dependency-uplift` | 失效 | 3/3 | 2/3 |
| `phone2numeric__rename` | 失效 | 3/3 | 3/3 |
| `get_text_list__rename` | 失效 | 3/3 | 3/3 |
| `slugify__signature` | 失效 | 3/3 | 3/3 |
| `get_text_list__signature` | 失效 | 3/3 | 3/3 |
| `slugify__rettype` | 失效 | 3/3 | 3/3 |
| `capfirst__rettype` | 失效 | 3/3 | 3/3 |

原始 Team 的代码通过 36/36，检查点组通过 32/36。正常结束且通过均为 32/36。原始 Team 的四次非正常结束仍留下了通过验收的代码，其中三次在分配下一轮模型输入预算时中止，一次触发 45 秒单次模型调用限时。

检查点组对 27 次失效草稿运行漏报 0 次，对 9 次仍正确的草稿提醒了 3 次。`-2` 边界题通过 0/3，双依赖题通过 2/3。`-2` 的首次失败中，C 仍直接返回上游值，得到 `13`，预期为 `8`。报告差异后，工作流只派一次复核，最终验收失败时本轮结束。

分组结果和失败样例见[逐轮记录](three-file-results/original-team-vs-checkpoint-12x3.json)。两组采用各自原有的角色与交付流程，结果反映两套方案在此任务上的整体表现。每题三次，耗时和 token 表示本轮观测值。

复跑使用项目现有的 WSL Python 环境和 `bubblewrap`。先在 Git 根目录准备原始源码快照，再调用实验脚本。

```bash
mkdir -p /tmp/opencollab-baseline
git archive 2876f0c2 OpenCollab-main/opencollab OpenCollab-main/configs/team.collab.yaml | tar -x -C /tmp/opencollab-baseline
BWRAP="$(command -v bwrap)" NO_PROXY=api.deepseek.com \
  OpenCollab-main/.venv-wsl/bin/python -B table-rule-review/main_experiment/compare_twelve.py \
  --framework "$PWD/OpenCollab-main" --baseline /tmp/opencollab-baseline/OpenCollab-main \
  --out "$PWD/table-rule-review/three-file-results/comparison-runs" --parallel 6
```

## 复跑实验

在 Ubuntu 或 WSL 中进入 `table-rule-review/`，使用同级框架的 Python 环境。运行器从框架的 `configs/.env` 读取 DeepSeek 配置，并使用 Git 和 `bwrap` 建立实验工作区。要得到新的一轮记录，请指定新的输出目录。[运行入口](main_experiment/run_main.py)

~~~bash
../OpenCollab-main/.venv-wsl/bin/python -B main_experiment/run_main.py --project "$PWD" --budget 150000 --parallel 5 --out ./main-live-150k-shared
~~~

如需对比历史均分配置，运行时加 `--team-seat-budget equal`，并使用新的输出目录。

只运行 Team 的两档共享预算配置时，可用以下命令。

~~~bash
../OpenCollab-main/.venv-wsl/bin/python -B main_experiment/run_main.py --project "$PWD" --budget 150000 --parallel 5 --arms Team --team-seat-budget shared --out ./team-150k-shared
../OpenCollab-main/.venv-wsl/bin/python -B main_experiment/run_main.py --project "$PWD" --budget 500000 --parallel 5 --arms Team --team-seat-budget shared --out ./team-500k-shared
~~~

60 道题的离线回放用于检查项目内部提醒逻辑。完整题库的回放结果可按题查看是否提醒、是否漏报以及最终代码是否通过。[60 题离线记录](three-file-results/replay-design-60.json)
