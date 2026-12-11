# 在 OpenCollab 上的多智能体协作编码中的依赖变更提醒

## 研究动机

 上游代码已经更新，下游草稿还没提交。应该保留草稿，还是叫回正在写代码的智能体？本项目在 OpenCollab 0.9.6 上，用同一份三文件任务比较 Single2、Duo V8、Team 和项目实现的Dependency Checkpoint工作流。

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
| Dependency Checkpoint | `client.workflow(apply_policy, …)`，策略为 `draft-impact` | 从 `c.py` 提取实际调用的助手，检查这些助手及其依赖的变更。有相关差异时让 C 复核草稿；没有相关差异时直接保留草稿。 |

例如，在 `dual-dependency-uplift` 中，C 同时调用 `read_value` 和 `bump`。上游只改了 `bump`。从草稿提取两个调用入口，就能检测到这次变更并提醒 C 修订。[三条官方基线的调用代码](table-rule-review/main_experiment/official_worker.py) · [项目工作流实现](table-rule-review/three_file.py)

## 工作流实跑结果

四组工作流在 32,000、100,000 和 150,000 token 三档每题预算下各跑一轮。这三轮的 Team 使用等额席位上限。每轮使用相同的 5 份固定草稿，每组每题运行一次，三轮共 60 条记录。模型为 `deepseek-flash`，温度 0.2，整题限时 180 秒，并发数为 5。验收要求保留已交付的 `a.py`、`b.py`，并检查最终 `c.py` 在 9 个整数输入上的返回值和类型。

### 四种工作流对照

直接保留 C 的旧草稿时，5 道题中有 2 道通过。下表按各预算档的最终代码验收计数。「正常结束且通过」还要求工作流返回 `completed`。

| 工作流 | 32,000 预算通过 | 100,000 预算通过 | 150,000 预算通过 | 150,000 预算正常结束且通过 | 150,000 预算实际 token 平均数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 单智能体 Single2 | 5/5 | 5/5 | 4/5 | 4/5 | 24,877 |
| Team（原始等额席位预算） | 2/5 | 4/5 | 4/5 | 1/5 | 112,330 |
| Duo V8 | 5/5 | 5/5 | 5/5 | 5/5 | 39,513 |
| Dependency Checkpoint | 4/5 | 3/5 | 4/5 | 4/5 | 539 |

这批结果来自模型实跑。Team 使用原始等额席位规则。每档每题每种方法只运行一次，表中 token 从固定草稿检查点起算。[32,000 预算计划](table-rule-review/plans/main-live-5x1.txt) · [100,000 预算计划](table-rule-review/plans/main-live-5x1-100k.txt) · [150,000 预算计划](table-rule-review/plans/main-live-5x1-150k.txt)

在 `edge-behavior-minus-two` 中，Dependency Checkpoint 三次都识别到上游变化并提醒 C。C 三次都保留了原来的调用，输入 `-2` 时仍返回 `13`，预期值为 `8`。这批运行在 C 提交后评分，验收失败后该轮结束。Duo 在三个预算档都修复了这个边界问题。[草稿检查点记录](table-rule-review/results/main-live-5x1-150k/edge-behavior-minus-two/draft-impact/1/result.json) · [Duo 修复记录](table-rule-review/results/main-live-5x1-150k/edge-behavior-minus-two/Duo/1/result.json)

### 55 题四工作流对照

从 `three-file-checkpoint-v2` 的 60 道本地构造题中去掉前面五题主实验用过的题目，其余 55 道全部纳入。题目覆盖 12 类上游变化，其中 29 道旧草稿已失效，26 道仍然正确。四种工作流拿到相同的上游版本和下游草稿，每题各跑一次，共 220 次。模型为 `deepseek-flash`，温度 0.2，每次预算 150,000 token，限时 180 秒。统一由实验运行器检查最终文件，评分仍采用题库原有的 9 个整数输入，其中部分输入也可能出现在新版生成的公开检查里。[55 题实验计划](table-rule-review/plans/20261210T131354Z-ead3c205849a.json)

| 工作流 | 最终代码通过 | 正常结束且通过 | 修复失效草稿 | 初稿正确且最终仍通过 | 每题平均 token |
| --- | ---: | ---: | ---: | ---: | ---: |
| 单智能体 Single2 | 55/55（100.0%） | 55/55 | 29/29 | 26/26 | 32,516.8 |
| Duo V8 | 53/55（96.4%） | 53/55 | 28/29 | 25/26 | 44,820.7 |
| Team（等额席位预算） | 52/55（94.5%） | 9/55 | 26/29 | 26/26 | 111,837.8 |
| 新版 Dependency Checkpoint | 51/55（92.7%） | 51/55 | 25/29 | 26/26 | 785.8 |

前面的实验结果显示，C 收到上游变更提醒并完成第一次修改后，代码仍可能出错。因此，这版流程在 C 首次修订后，用 B 更新后的 `a.py` 再跑一遍公开检查。若检查失败，就把失败输入、预期值和实际结果或异常发回给 C，允许再修一次。

新版草稿方案有 7 道题触发第二次修订。其中 4 道在重试后仍未通过工作流内的检查。 该批结果反映在同一三文件题库上的表现，每种工作流在每题只跑了一次。[汇总及逐题记录](table-rule-review/results/evidence/20261210T131354Z-ead3c205849a/four-workflow-comparison.json)

### 从重命名错题补上通知

分析中途通知实验的错题后发现，原规则只按 C 已登记的函数名筛选差异。比如，C 登记了 `read_value`，B 把它改名为 `read_current`。C 会收到 `read_value` 被删除的差异，但新函数名没有登记，新增的 `read_current` 就没有进入通知。C 缺少替代函数的信息，仍可能保留旧导入，代码一运行就报错。

因此，B 提交时声明旧函数和新函数的对应关系，例如 `read_value -> read_current`。如果 C 已登记的旧函数被删除、对应的新函数确实在同一提交中新增，工作流就把新函数名和定义的差异一起发给 C，并提示它按新定义更新导入和调用，保持 `produce_c` 原有的行为要求。其他新增函数仍按原规则筛选。[重命名通知实现](table-rule-review/live_dependency.py)

#### 同一批 50 题复跑

加上重命名通知后，重命名题多通过了 2 道，另有 1 道非重命名题 `optional-default-decreased` 从失败变为通过。同时有 5 道非重命名题从通过变为失败，抵消了这 3 道增益。整批通过数因此从 **40/50（80%）降到 38/50（76%）**，每题平均 token 从 1,692.38 增至 1,782.50。

下面 5 道题都收到了相关函数的变更提醒。复查 C 提交的代码后，发现错误出在修订后的调用或计算。

| 题目 | C 收到提醒后怎么改错了 |
| --- | --- |
| `checkpoint-holdout-keyword` | C 加上了必填的 `reserve` 参数，但留了一个直接返回 `value + 10` 的分支。数值检查通过，助手返回值检查失败。 |
| `required-keyword` | C 加上了必填的 `bias` 参数，但在结果不符时直接返回 `value + 10`。数值检查通过，助手返回值检查失败。 |
| `return-shape-negative-base` | C 读到了新版返回的 `base` 和 `reserved` 字段，但有的分支仍直接返回 `value + 10`。数值检查通过，助手返回值检查失败。 |
| `dual-dependency-uplift` | C 收到了 `bump` 的变更，导入了共享助手，却直接返回 `value + 10`，实际没有调用助手。 |
| `checkpoint-holdout-record` | C 取出了新版返回的 `base` 和 `reserved`，却把两项相加后又加了 `10`。例如输入 `0` 时返回 `29`，预期是 `10`。 |

这 5 道题没有函数重命名，也没有收到新旧函数对应关系。每题每版只跑了一次，记录可以解释这 5 份代码为什么没通过，暂时无法确定它们为何恰好在这一轮复跑中出错。[50 题逐题对照](table-rule-review/results/evidence/20261210T152347Z-c6618ad03daf/rename-50-comparison.json)

#### 按文件记录函数变更后再跑 50 题

38/50 那轮之后，先把函数变更按文件记录下来。B 提交时，程序比较提交前后的 Python 文件，把新增、删除、修改的函数分别记到 `a.py`、`b.py` 名下。C 交稿后也记录 `c.py` 的函数变更，方便逐题核对它实际改了什么。中途通知仍只筛选 C 已登记的 `a.py` 函数。确认发生重命名时，通知会提示 C 更新导入和调用、按新定义调整计算，并保持 `produce_c` 原有的行为要求。这一轮 C 仍只交一稿。

用同一批 50 题复跑后，通过数从 **38/50（76%）升到 41/50（82%）**，每题平均 token 从 **1,782.50 降到 1,722.14**，少了 **60.36**。上一轮退步的 5 道非重命名题中，有 4 道这次通过。`checkpoint-holdout-keyword` 和 `required-keyword` 直接使用了助手返回值，`checkpoint-holdout-record` 和 `return-shape-negative-base` 正确使用了新版返回字段。`dual-dependency-uplift` 仍失败。`rename-discount` 则从通过变为失败，C 虽然改用新函数名，最后仍丢掉了它的返回值。合计 4 道转为通过、1 道转为失败，净增 3 道。

每题每版只跑了一次，逐题结果可以说明代码在哪些地方改对了，尚无法单独判断按文件记录或提示调整各带来了多少提升。后来加上交稿后验收和补修时，以这一轮的 41/50 为基线。[中间一轮的逐题记录](table-rule-review/results/evidence/20261210T153308Z-35f034c7d7c6/file-audit-50-comparison.json)

#### C 交稿后验收，失败再补修一次

前面的错题表明，C 收到相关差异后仍可能用错参数、返回字段或助手结果。中途通知继续按 C 登记的函数名筛选。C 交稿后，流程用 B 实际提交的新版 `a.py` 验收 `c.py`，检查返回值和类型，并检查结果是否实际依赖共享助手的返回值。通过就保留首稿。失败时，把首稿、之前的变更通知和具体失败结果发回给 C，让它补修一次，再用同一套公开检查验收。[验收与补修实现](table-rule-review/live_dependency.py)

两组复跑都以补修上线前最近一次 50 题记录为基线，那批通过了 41 道。先复跑其中未通过的 9 道，再对同一批 50 道题完整复跑。上文的 38/50 来自更早的重命名通知对照。[补修前的 50 题记录](table-rule-review/results/evidence/20261210T153308Z-35f034c7d7c6/file-audit-50-comparison.json)

| 复跑范围 | 加补修前通过 | 本次首稿通过 | 触发补修 | 本次最终通过 | 每题平均 token（前 → 后） | 每题平均 token 增量 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 上一轮的 9 道错题 | 0/9 | 2/9 | 7 | 8/9（88.9%） | 1,755.22 → 2,440.89 | +685.67 |
| 同一批 50 道题 | 41/50（82%） | 43/50 | 7 | 50/50（100%） | 1,722.14 → 2,007.58 | +285.44 |

9 题复跑中，有 2 道首稿就通过，另有 6 道靠补修通过。`checkpoint-holdout-window` 补修后仍算错，例如输入 `17` 时返回 `30`，预期为 `27`。7 次补修共用 6,176 token。[9 道错题复跑记录](table-rule-review/results/evidence/20261210T154137Z-003538f45e6b/repair-pilot-comparison.json)

50 题复跑中，首稿通过的 43 道直接保留，剩下 7 道都在一次补修后通过。与补修前相比，最终通过率提高了 **18 个百分点**。7 次补修共用 15,615 token，摊到整批后的每题平均总用量增加了 **285.44 token（约 16.6%）**。这批最终代码也全部通过了额外输入的离线复核。[50 题完整复跑记录](table-rule-review/results/evidence/20261210T154259Z-c95e0b44c051/repair-50-comparison.json)

### Team 的席位预算

**从预算中止记录定位 Team 的等额分配缺陷。** 在 150,000 token 的原始配置下，Team 只有 1/5 正常结束且通过。四次预算中止中，有三次留下的代码已通过验收，全队平均用量为 112,330 token。因此继续检查中止前的角色轨迹，并与调度器代码交叉核对。[逐题运行记录](table-rule-review/three-file-results/main-live-5x1-150k.json)

以 `branch-equivalent-negative` 为例，Coder 和 Tester 已提交，Analyst 也已把候选切到交付工作区并跑过测试。处理最后一条验证消息前，团队总池仍有 35,803 token。三个席位各自的上限是 50,000 token，Analyst 只剩 7,220 token，下一次模型请求需预留 12,340 token。调度器以席位余额和总池余额的较小值限制请求，导致剩余总预算无法用于收尾。[原配置的席位预算逻辑](OpenCollab-main/opencollab/application/_scheduler_persistence.py)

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

下表是 Team 在 150,000 和 500,000 token 共享总预算下的逐题结果。

| 题目 | 15 万共享预算 | 实际 token | 50 万共享预算 | 实际 token | 50 万耗时（秒） |
| --- | --- | ---: | --- | ---: | ---: |
| `b-only` | 通过（正常结束） | 110,069 | 通过（正常结束） | 108,847 | 45.63 |
| `required-keyword` | 通过（预算中止） | 138,840 | 通过（正常结束） | 225,217 | 72.34 |
| `edge-behavior-minus-two` | 通过（预算中止） | 138,863 | 通过（预算中止） | 490,730 | 118.13 |
| `branch-equivalent-negative` | 通过（正常结束） | 109,766 | 通过（正常结束） | 93,069 | 40.01 |
| `dual-dependency-uplift` | 通过（正常结束） | 144,100 | 通过（预算中止） | 481,318 | 113.60 |

每档预算每题只运行一次，单题的模型输出可能波动。耗时与 token 均从固定草稿检查点起算。 [32,000 token 逐题记录](table-rule-review/three-file-results/main-live-5x1.json) · [100,000 token 逐题记录](table-rule-review/three-file-results/main-live-5x1-100k.json) · [150,000 token 逐题记录](table-rule-review/three-file-results/main-live-5x1-150k.json)

### 15 万 token 下的 Team 重复对照

选取两道关键题。`required-keyword` 的原稿因上游新增必填参数而失效，`branch-equivalent-negative` 的原稿在上游等价改写后仍然正确。固定框架代码、角色提示、初始草稿和验收规则，使用 `deepseek-flash`（温度 0.2）、每次 150,000 token 上限和 180 秒限时，只切换 Team 的预算模式。每题每种模式独立运行 3 次，共 12 次。以框架正常结束且最终代码通过验收计为任务完成。

| 题目 | 预算模式 | 正常结束且通过 | 最终代码通过 | 耗时平均数（最小–最大，秒） | token 平均数（最小–最大） |
| --- | --- | ---: | ---: | ---: | ---: |
| `required-keyword` | 等额 `equal` | 1/3 | 3/3 | 42.05（39.35–45.64） | 112,059（105,113–122,764） |
| `required-keyword` | 共享 `shared` | 1/3 | 3/3 | 49.45（39.82–57.87） | 132,603（110,244–146,104） |
| `branch-equivalent-negative` | 等额 `equal` | 1/3 | 3/3 | 41.92（41.07–42.39） | 100,850（98,567–102,022） |
| `branch-equivalent-negative` | 共享 `shared` | 3/3 | 3/3 | 47.42（41.35–55.43） | 113,416（82,350–145,178） |

两组最终代码均为 **6/6 通过**。共享组正常完成 **4/6**，等额组为 **2/6**，差异集中在可保留原稿的等价改写题。必填参数题两组都只有 **1/3** 正常完成，其余运行在预算中止时已留下通过验收的代码。共享组在两题上的耗时和 token 平均数均较高。每个组合只有 3 次运行，两题的结果也不同，完成率差异只反映这一批运行。[实验计划](table-rule-review/plans/team-budget-key-2x2x3-150k.txt) · [12 次运行记录及统计](table-rule-review/results/team-budget-key-2x2x3-150k/summary.json)

### Team 的 token 增量与验收交接延迟

在 150,000 token 的两题重复对照中，共享组的平均用量都更高。`required-keyword` 从 112,059 增到 132,603 token，`branch-equivalent-negative` 从 100,850 增到 113,416 token。

为看这个差距能否在其他任务上重现，随后补跑了 2 道 Django 派生题和 2 道 Exercism Python 题，每题每种预算模式各跑 2 次，共 16 次。逐轮检查这批运行时，发现有 **9 次**是 Tester 已经发出首条 `PASS`，Analyst 又派了一次验收。对照日志和 Analyst 保存的对话，发现这 9 次的首条 `PASS` 都是在重新派验收后才进入对话的，其中 8 次实际启动了 Tester 的后续模型调用。[扩展实验计划](table-rule-review/plans/20261210T111749Z-fc381d8222be.json)

回看最初的两题对照，`required-keyword` 的共享组第 1 轮也出现了这个顺序。Tester 在第 88 步报告候选提交通过，Analyst 在第 96 步开始模型调用，第 104 步又请 Tester 验收交付工作区。保存的 Analyst 对话显示，第一次 `PASS` 到这次请求发出后才进入对话。这条结果先到框架的收件箱，Analyst 在决定是否需要验收时还看不到它。Tester 随后调用模型 **5 次，消耗 41,437 token**。最终代码通过，整轮因预算不足中止。[该轮验收记录](table-rule-review/results/team-budget-key-2x2x3-150k/required-keyword/Team-shared/1/result.json)

用原版 OpenCollab 0.9.6 复跑 `required-keyword` 时，Tester 在第 169 步发出的 `PASS` 已进入 Analyst 第 172 步的模型调用，随后 Analyst 自己核对交付目录并收尾。同一轮中，Coder 在第 123 步发出了提交说明，Analyst 第 130 步的模型调用仍未收到这条消息，直到当前轮结束后才在下一轮读到。交接延迟取决于消息到达时接收方的轮次状态。[原版复跑记录](table-rule-review/results/raw/20261210T122024Z-d92effb3859f-75811eb6f1234fc1/record.json) · [完整轨迹](table-rule-review/results/raw/20261210T122024Z-d92effb3859f-75811eb6f1234fc1/trace.tar)

### 从验收通过记录发现工作区越界

为弄清这次验收为什么能通过，又核对了 Tester 发出 `PASS` 前后的命令记录。第一次 `PASS` 确认的是 Tester 自己工作树里的提交 `a06bc29`。为确认实际交付的代码，Tester 在第 183 步通过 Bash 进入 Analyst 的交付目录 `/run/task`，在里面跑了公开测试并清理缓存，之后于第 200 步确认交付目录也在同一提交上。正是在检查这次验收时，发现了 Tester 能操作其他角色工作区的问题。[这次运行的完整轨迹](table-rule-review/results/raw/20261210T122024Z-d92effb3859f-75811eb6f1234fc1/trace.tar)

这次为各角色分配了独立的 Git 工作树，但三个角色共用一个容器，实验开启了 `allow_unisolated_shell=True`。同一份轨迹中，Coder 尝试用 `file_write` 修改 Tester 工作树里的文件时被拒绝，Tester 通过 Bash 进入交付目录并运行命令则成功了。在另一次原版复跑里，Tester 在交付目录切回 `master`，使尚未提交的修复回到旧版。Analyst 发现公开测试重新失败后，重新应用修复，并再次请 Tester 验收。[原版工作区策略](OpenCollab-main/docs/session-isolation.zh-CN.md) · [交付回退的完整轨迹](table-rule-review/results/raw/20261210T120536Z-e3bd7e5f73f6-461b669d4fed4333/trace.tar)

**Team 对照的局限**

- **框架的预算规则。** 在 `equal` 模式下，即使团队总池还有余额，单个角色的剩余额度也可能不足以发起下一次调用，导致流程提前中止。`shared` 允许角色继续使用团队余额，缓解了固定席位上限带来的中止。
- **本实验采用的交付流程。** 15 万 token 对照的两组均由 Analyst 收尾。程序核对同一提交并运行必要检查后直接交付，能否减少这些调用并维持验收通过率，仍需单独对照验证。
- **实验结论的适用范围。** 三文件任务可以用固定输入检查 `c.py` 的返回值和类型，并核对 `a.py`、`b.py` 是否保持原样。其他仓库任务可能只有部分公开测试，或者仍依赖人工审核。程序核验后能否直接交付，需按各任务的验收条件单独验证。

### Duo 的边界情形

Duo 的 15 次运行均通过验收。原稿正确的 6 次运行中，两个候选都保留了原稿。只有一个候选提交补丁的 2 次运行中，补丁都修复了原稿错误。当前规则会直接采用唯一的非空补丁。本次实验未覆盖“原稿正确，只有一个候选修改且引入错误”这一边界情形。[Duo 选择规则](OpenCollab-main/opencollab/builtin_workflows/duo/_selection.py)

### 16 道 PyMigBench 轻量题对照

从 PyMigBench v2.2.0 的 9 条公开迁移记录构造 16 道小型复现题，覆盖路径、IP 地址、数据类和 CSV。12 道题的上游改动会影响 C，另外 4 道只改 C 用不到的函数。四组各跑一遍同一批题，使用 `deepseek-flash`，每题上限 150,000 token，Team 使用共享预算。C 根据旧版代码登记依赖后，B 提交更新。首稿用更新后的依赖验收，公开验收失败时允许负责 C 的智能体补修一次。评分使用 1 个公开用例和 3 个本地独立用例。[数据来源](https://zenodo.org/records/12545916) · [实验计划](table-rule-review/plans/20261211T021153Z-235952566b2d.json)

| 工作流 | 首稿通过率 | 补修次数 | 最终通过率 | 每题平均 token |
| --- | ---: | ---: | ---: | ---: |
| Single2 | 16/16（100%） | 0 | 16/16（100%） | 45,672 |
| Duo | 16/16（100%） | 0 | 16/16（100%） | 84,425 |
| Team（shared） | 6/15（40%） | 9 | 15/15（100%） | 143,931 |
| Dependency Checkpoint | 15/16（93.75%） | 1 | 16/16（100%） | 1,714 |

平均 token 按各组有效评分计算，包含补修用量。Dependency Checkpoint 在 12 道受影响题都发送了函数差异，4 道无关题都未发送。唯一首稿失败的 `csv-sniffer-text` 收到了 `Sniffer` 的差异，也把输入改成了新版要求的字符串，但直接返回了新版的 CSV 格式对象。调用方仍需要分隔符字符串。C 根据公开验收反馈改为 `Sniffer(text).delimiter`，补修花了 665 token，随后通过。[CSV 首稿与补修记录](table-rule-review/results/raw/20261211T021153Z-235952566b2d-a1146185605549db/record.json)

Team 的第 16 次是 `ip-unaffected-version`，运行器在登记交接时执行 `git apply` 报错，流程没有生成正式评分。离线复核显示，归档里的 B 更新已经到位，原样保留的 C 通过了检查。该次单独记为运行异常。其余 15 次都有有效评分，首轮均因剩余预算不足以发起下一次模型调用而停止，其中 6 份首稿通过，另 9 份经一次补修后通过。[Team 异常记录](table-rule-review/results/raw/20261211T021153Z-235952566b2d-10236398f1a34cc0/record.json) · [工作区离线复核](table-rule-review/results/evidence/20261211T021153Z-235952566b2d/team-interrupted-workspace.json) · [逐题统计](table-rule-review/results/evidence/20261211T021153Z-235952566b2d/pymigbench-comparison.json)

## 实验归档

下表列出五题预算实验的 5 个批次及 70 条记录，以及 15 万 token 两题重复对照的 12 条记录。每份计划的文件名对应一个同名结果目录。计划开头的 `#` 注释列出模型、预算和限时等条件，之后每行按 `题目 方法 轮次` 记录一次运行。

| 每次运行的 token 预算 | 计划 | 工作流 | 运行数 |
| --- | --- | --- | ---: |
| 32,000 | [main-live-5x1.txt](table-rule-review/plans/main-live-5x1.txt) | Single2、Duo V8、Team、Dependency Checkpoint | 20 |
| 100,000 | [main-live-5x1-100k.txt](table-rule-review/plans/main-live-5x1-100k.txt) | 同上四种 | 20 |
| 150,000 | [main-live-5x1-150k.txt](table-rule-review/plans/main-live-5x1-150k.txt) | 同上四种 | 20 |
| 150,000 | [team-shared-5x1-150k.txt](table-rule-review/plans/team-shared-5x1-150k.txt) | Team，共享预算 | 5 |
| 150,000 | [team-budget-key-2x2x3-150k.txt](table-rule-review/plans/team-budget-key-2x2x3-150k.txt) | Team，等额与共享预算，两题各重复 3 次 | 12 |
| 500,000 | [team-shared-5x1-500k.txt](table-rule-review/plans/team-shared-5x1-500k.txt) | Team，共享预算 | 5 |

每次运行的结果位于 `table-rule-review/results/<批次>/<题目>/<方法>/<轮次>/`。例如，15 万预算主实验中的 `b-only Team 1` 对应[这一次运行](table-rule-review/results/main-live-5x1-150k/b-only/Team/1/result.json)。

- `result.json` 记录验收结果、运行状态、token 用量和可用的耗时数据。记录中的 `diffs` 字段（如有）说明每份差异的状态和来源。
- `upstream.diff` 展示题目中上游 `a.py` 的变化。`changes.diff` 对比下游 `c.py` 的草稿和最终交付代码。空文件表示已核实两版相同。
- 五题实验的 15 万和 50 万 Team 共享预算结果来自逐题统计表。原表缺少最终交付源码，因此这 10 条记录的 `changes.diff` 均标为 `unavailable`。

重新运行主实验时，脚本默认在仓库根目录生成 `plans/<batch_id>.json`，并将索引写入 `results/runs.jsonl`、单次原始记录写入 `results/raw/<run_id>/`。可通过 `LU_EXPERIMENT_ROOT` 指定新运行的归档目录。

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
