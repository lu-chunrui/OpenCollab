# 在 OpenCollab 上的多智能体协作编码中的依赖变更提醒

## 验收入口

Dependency Checkpoint 研究的是上游代码在协作中途变化时，下游智能体何时需要收到通知。B 交付上游变更，C 登记自己要用的函数并继续写下游代码。工作流按登记筛选变更，在 C 交稿后用新版上游验收。多角色的意义在于让上游交付和下游开发有各自的上下文和进度，从而检验有限信息下的交接机制。

| 验收项 | 代码和证据 |
| --- | --- |
| 自主设计与端到端实现 | 输入是旧版上游、B 的变更和 C 的任务。输出为通知记录和最终的下游代码。验收检查返回值、类型、共享助手的实际使用，以及已交付文件是否保持原样。[项目实现](table-rule-review/live_dependency.py) · [运行入口](table-rule-review/main_experiment/run_live_dependency.py) · [通知与补修测试](table-rule-review/tests/test_live_dependency.py) |
| 对照实验 | 五道代表题覆盖无关变更、必填参数、边界变化、等价改写和双依赖。主实验比较 Single2、Duo V8、Team 与 Dependency Checkpoint，保存通过数、耗时和模型 token。五题主对照每组每题每档一次。另有 Team 两道关键题每个预算模式三次的独立重复，以及 Shared 修复后的同题重复。[五题计划](table-rule-review/plans/main-live-5x1-150k.txt) · [重复对照](table-rule-review/results/team-budget-key-2x2x3-150k/summary.json) · [单次运行索引](table-rule-review/results/runs.jsonl) |
| 框架问题与复现 | 预建 Team 中，Tester 已发出的 PASS 可能在 Analyst 开始模型调用时仍留在收件箱，从而触发重复验收。模型是否重派取决于它看到的上下文。本次 Team 实验也出现了 Bash 调用问题。在共享容器中，Tester 通过 Bash 进入了 Analyst 的工作区并运行测试。另一次复跑中，Tester 切换分支后，交付目录中的代码回到了旧版，公开测试再次失败。[Bash 调用实验记录](#从验收通过记录发现工作区越界) · [版本、时序与影响](#预建-team-的验收消息交付缺陷与-token-增量) · [原版默认 Team 对照](table-rule-review/results/evidence/required-keyword-default-team.json) |
| 改进与回归 | Shared 预建 Team 在进入模型调用前合批交付已排队消息。最小离线用例控制 Coder 和 Tester 的消息先后，断言 Analyst 首轮同时看到交接和 PASS，且只运行一轮。框架代码通过固定版本外部安装，改动作为补丁保存在项目仓库。[调度器补丁](table-rule-review/framework-patches/prebuilt-team-inbox-batching.patch) · [回归测试](table-rule-review/tests/) · [Shared 同题对照](table-rule-review/results/evidence/20261211T041526Z-bb70062a0c78/shared-inbox-rerun-comparison.json) · [MBPP+ 对照](table-rule-review/results/evidence/20261211T050136Z-72f195c6895d/mbpp-team-comparison.json) |

 [项目仓库](https://github.com/lu-chunrui/OpenCollab) 是本地配置的远程地址。预建 Team 消息延迟问题复现步骤、运行记录和改进方案见[上游 Issue 草稿](table-rule-review/issue-drafts/prebuilt-team-message-delivery.md)。15 万 token 五题主对照已补齐每题每种方法三次，见[三次重复结果](#15-万-token-主实验三次重复)。

## 研究动机

 上游代码已经更新，下游草稿还没提交。应该保留草稿，还是叫回正在写代码的智能体？本项目在 OpenCollab 0.9.6 上，用同一份三文件任务比较 Single2、Duo V8、Team 和项目实现的Dependency Checkpoint工作流。

## 设计思路

Dependency Checkpoint 在下游草稿提交前提取它实际调用的上游函数。只有这些函数或其依赖发生变化，才提醒 C 检查草稿。实验同时记录最终代码是否正确和工作流是否正常结束，这两个指标的差异帮助定位了 Team 的预算分配问题。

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

### 15 万 token 主实验三次重复

沿用五道固定草稿题及其第一轮记录，再独立补跑两轮，每题每种方法共三次（60 条记录）。固定 `deepseek-flash`、温度 0.2、每题每次 150,000 token、180 秒限时及 5 并发。Team 保持等额席位预算和原始三角色提示。第一轮沿用历史记录，补跑使用项目的 `500ea571` 实验脚本与框架快照及 `78ca8e37` 的原版角色配置。第 2 轮 Dependency Checkpoint 的有效记录在同版本的 `78ca8e37` 框架快照中生成。汇总核对了三轮的旧草稿内容、新版上游哈希与预算。[60 次逐条记录](table-rule-review/results/main-live-5x3-150k/runs.csv)

| 方法 | 最终代码通过 | 正常结束且通过 | 耗时均值（最小–最大，秒） | token 均值（最小–最大） | 通过结果有波动的题 |
| --- | ---: | ---: | ---: | ---: | --- |
| Single2 | 14/15 | 14/15 | 12.27（8.39–15.45） | 30,509.4（10,407.0–50,031.0） | `edge-behavior-minus-two` 2/3 |
| Duo V8 | 14/15 | 14/15 | 24.34（16.05–32.36） | 41,286.5（22,851.0–57,326.0） | `edge-behavior-minus-two` 2/3 |
| Team（等额） | 13/15 | 1/15 | 42.94（34.59–48.80） | 112,782.1（98,107.0–128,265.0） | `edge-behavior-minus-two` 1/3 |
| Dependency Checkpoint | 12/15 | 12/15 | 3.81（0.12–8.05） | 538.9（0.0–684.0） | 无 |
| Dependency Checkpoint（最终版，从空白草稿起算） | 14/15 | 14/15 | 3.70（1.45–7.85） | 1,942.3（1,655–2,671） | `branch-equivalent-negative` 2/3 |

同题三次运行给出了结果在重复调用中的变化。耗时和 token 的范围涵盖每组 15 次运行，包含题目难度和运行波动。最终代码通过以本地验收为准，正常结束且通过还要求框架报告 `completed`。

#### 最终版 Dependency Checkpoint 同题复跑

用最终版的中途依赖登记、按需通知和交稿后一次补修，在同样五个题名上各跑三次。模型为 `deepseek-flash`，温度 0.2，每次 150,000 token 上限，限时 180 秒。最终版从 C 尚未写出初稿时起算，并检查结果是否实际使用共享助手。上节从已有固定草稿起算，两表的时间、token 和通过数反映各自的实验设定。[15 次逐条记录](table-rule-review/results/evidence/final-main-five-150k.csv)

15 次中首稿通过 **11/15**，触发补修 **4 次**，最终通过 **14/15**。平均耗时 **3.70 秒**（1.45–7.85），平均用量 **1942.3 token**（1655–2671）。`edge-behavior-minus-two` 三次最终都通过。`branch-equivalent-negative` 第 2 轮补修后仍未通过，其余两次通过。

### 中途通知实验的 50 道题

这 50 道题的完整名单是实验代码里的 `LIVE_50`，都是本项目用 `a.py`、`b.py`、`c.py` 构造的小题。名单由三部分组成。[完整名单与构造代码](table-rule-review/live_dependency_cases.py)

| 数量 | 具体来源 |
| ---: | --- |
| 10 道 | 原样沿用第一次四工作流小规模对照使用的 `LIVE_10`。这 10 道的任务定义都来自 `three_file_cases.py` 的主库，例如 `required-keyword`、`b-only` 和 `dual-dependency-uplift`。[10 题实验计划](table-rule-review/plans/20261210T145259Z-e1fec58d5e15.json) |
| 31 道 | 从同一个 `three_file_cases.py` 补选。主库 `three-file-checkpoint-v2` 贡献 25 道，例如 `rename-discount` 和 `return-shape-negative-base`。另有 6 道来自单独定义的 `CHECKPOINT_HOLDOUT_CASES`，例如 `checkpoint-holdout-keyword` 和 `checkpoint-holdout-window`。[主库与补充题定义](table-rule-review/three_file_cases.py) |
| 9 道 | 在 `live_dependency_cases.py` 的 `UNRELATED_BUMP_CASES` 中新构造，题名都以 `unrelated-bump-` 开头。它们沿用同一份旧版 `a.py`，只改变 `bump` 的参数、返回结构或边界行为。B 用 `bump`，C 用 `read_value`，用来检查是否会误发提醒。[9 道题的构造代码](table-rule-review/live_dependency_cases.py) |

按参考调用和通知规则预检，50 道里有 25 道预期发送通知、25 道预期跳过。预期通知表示改动涉及 C 使用的函数。遇到等价改写，C 仍可以保留原写法。[逐题预检记录](table-rule-review/results/evidence/live-dependency-50-dataset-precheck.json)

每题开始时，`a.py` 是旧版，`c.py` 为空。C 先读旧版并登记准备调用的函数，实验脚本随后以 B 的身份提交题目预设的改动。C 在同一次会话里继续写，交稿后用新版 `a.py` 评分，检查返回值、类型及结果是否确实使用共享助手。首轮 50 道题由 Single2、Duo、Team 和 Dependency Checkpoint 各跑一次，共 200 次。之后两轮用同一批题，只复跑 Dependency Checkpoint。三轮均使用 `deepseek-flash`、温度 0.2、每题 150,000 token 上限，C 各交一次稿。[首轮四工作流计划](table-rule-review/plans/20261210T150027Z-4b4e2257ea79.json)

#### 首轮四工作流对照

四个工作流各做同一批 50 道题。表中「最终代码通过」按本地验收计数，「正常结束且通过」还要求框架返回 `completed`。「达到预定交接时机」按运行器的记录统计，即负责写 `c.py` 的一方登记调用后、交稿前触发 B 提交。[首轮逐题结果](table-rule-review/results/evidence/20261210T150027Z-4b4e2257ea79/four-way-summary.json)

| 工作流 | 最终代码通过 | 正常结束且通过 | 记录达到预定交接时机 | 每题平均 token |
| --- | ---: | ---: | ---: | ---: |
| Single2 | 45/50（90%） | 45/50 | 50/50 | 42,731.66 |
| Duo V8 | 43/50（86%） | 43/50 | 50/50 | 100,437.72 |
| Team（等额席位预算） | 22/50（44%） | 0/50 | 32/50 | 128,343.44 |
| Dependency Checkpoint（原始中途通知） | 40/50（80%） | 40/50 | 50/50 | 1,692.38 |

只看四组都记录为达到预定时机的 32 道同题，Single2、Duo V8、Team 和 Dependency Checkpoint 分别通过 27/32、26/32、17/32 和 23/32。下面的 40/50、38/50 和 41/50 对比的是 Dependency Checkpoint 三个版本在全量 50 道题上的结果。

#### Dependency Checkpoint 的三轮改动

| Dependency Checkpoint 的版本 | 本轮做法 | 最终通过 | 每题平均 token |
| --- | --- | ---: | ---: |
| 原始中途通知 | 只按 C 登记的旧函数名筛选变化。旧函数被删时，通知里只有删除差异。 | 40/50（80%） | 1,692.38 |
| 加入重命名映射 | B 声明旧名对应的新名，通知附上替代函数的名字和定义。 | 38/50（76%） | 1,782.50 |
| 按文件记录变更并补充提示 | 记录 `a.py`、`b.py`、`c.py` 的函数改动，在重命名通知里明确要求更新导入、调用和计算。 | 41/50（82%） | 1,722.14 |

最初的 **40/50** 来自四工作流对照中的 Dependency Checkpoint。10 道失败题里，有 3 道涉及重命名，3 道都没通过，这些错题促成了下一轮的改动。[首轮与重命名复跑逐题记录](table-rule-review/results/evidence/20261210T152347Z-c6618ad03daf/rename-50-comparison.json)

#### 从重命名错题补上通知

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

### Team 的席位预算

**从预算中止记录定位 Team 的等额分配缺陷。** 在 150,000 token 的原始配置下，Team 只有 1/5 正常结束且通过。四次预算中止中，有三次留下的代码已通过验收，全队平均用量为 112,330 token。因此继续检查中止前的角色轨迹，并与调度器代码交叉核对。[逐题运行记录](table-rule-review/results/three-file-results/main-live-5x1-150k.json)

以 `branch-equivalent-negative` 为例，Coder 和 Tester 已提交，Analyst 也已把候选切到交付工作区并跑过测试。处理最后一条验证消息前，团队总池仍有 35,803 token。三个席位各自的上限是 50,000 token，Analyst 只剩 7,220 token，下一次模型请求需预留 12,340 token。调度器以席位余额和总池余额的较小值限制请求，导致剩余总预算无法用于收尾。对应逻辑可在固定版本的上游源码中查阅。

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

每档预算每题只运行一次，单题的模型输出可能波动。耗时与 token 均从固定草稿检查点起算。 [32,000 token 逐题记录](table-rule-review/results/three-file-results/main-live-5x1.json) · [100,000 token 逐题记录](table-rule-review/results/three-file-results/main-live-5x1-100k.json) · [150,000 token 逐题记录](table-rule-review/results/three-file-results/main-live-5x1-150k.json)

### 15 万 token 下的 Team 重复对照

选取两道关键题。`required-keyword` 的原稿因上游新增必填参数而失效，`branch-equivalent-negative` 的原稿在上游等价改写后仍然正确。固定框架代码、角色提示、初始草稿和验收规则，使用 `deepseek-flash`（温度 0.2）、每次 150,000 token 上限和 180 秒限时，只切换 Team 的预算模式。每题每种模式独立运行 3 次，共 12 次。以框架正常结束且最终代码通过验收计为任务完成。

| 题目 | 预算模式 | 正常结束且通过 | 最终代码通过 | 耗时平均数（最小–最大，秒） | token 平均数（最小–最大） |
| --- | --- | ---: | ---: | ---: | ---: |
| `required-keyword` | 等额 `equal` | 1/3 | 3/3 | 42.05（39.35–45.64） | 112,059（105,113–122,764） |
| `required-keyword` | 共享 `shared` | 1/3 | 3/3 | 49.45（39.82–57.87） | 132,603（110,244–146,104） |
| `branch-equivalent-negative` | 等额 `equal` | 1/3 | 3/3 | 41.92（41.07–42.39） | 100,850（98,567–102,022） |
| `branch-equivalent-negative` | 共享 `shared` | 3/3 | 3/3 | 47.42（41.35–55.43） | 113,416（82,350–145,178） |

两组最终代码均为 **6/6 通过**。共享组正常完成 **4/6**，等额组为 **2/6**，差异集中在可保留原稿的等价改写题。必填参数题两组都只有 **1/3** 正常完成，其余运行在预算中止时已留下通过验收的代码。共享组在两题上的耗时和 token 平均数均较高。每个组合只有 3 次运行，两题的结果也不同，完成率差异只反映这一批运行。[实验计划](table-rule-review/plans/team-budget-key-2x2x3-150k.txt) · [12 次运行记录及统计](table-rule-review/results/team-budget-key-2x2x3-150k/summary.json)

### 预建 Team 的验收消息交付缺陷与 token 增量

这个调度缺陷出现在本实验启用 `prebuild_team=True` 的预建 Team 中。Coder 的交接消息已排好 Analyst 的轮次后，即使 Tester 在模型调用前已发出 `PASS`，报告也可能仍留在收件箱。Analyst 因此可能再次派验收。修复让启用共享预算的预建 Team 在 Analyst 开始模型调用前，合批交付已排队的提交和验收消息。[调度器补丁](table-rule-review/framework-patches/prebuilt-team-inbox-batching.patch) · [项目回归测试目录](table-rule-review/tests/)

在 150,000 token 的两题重复对照中，共享组的平均用量都更高。`required-keyword` 从 112,059 增到 132,603 token，`branch-equivalent-negative` 从 100,850 增到 113,416 token。

为看这个差距能否在其他任务上重现，随后补跑了 2 道 Django 派生题和 2 道 Exercism Python 题，每题每种预算模式各跑 2 次，共 16 次。逐轮检查这批运行时，发现有 **9 次**是 Tester 已经发出首条 `PASS`，Analyst 又派了一次验收。对照日志和 Analyst 保存的对话，发现这 9 次的首条 `PASS` 都是在重新派验收后才进入对话的，其中 8 次实际启动了 Tester 的后续模型调用。[扩展实验计划](table-rule-review/plans/20261210T111749Z-fc381d8222be.json)

回看最初的两题对照，`required-keyword` 的共享组第 1 轮也出现了这个顺序。Tester 在第 88 步报告候选提交通过，Analyst 在第 96 步开始模型调用，第 104 步又请 Tester 验收交付工作区。保存的 Analyst 对话显示，第一次 `PASS` 到这次请求发出后才进入对话。这条结果先到框架的收件箱，Analyst 在决定是否需要验收时还看不到它。Tester 随后调用模型 **5 次，消耗 41,437 token**。最终代码通过，整轮因预算不足中止。[该轮验收记录](table-rule-review/results/team-budget-key-2x2x3-150k/required-keyword/Team-shared/1/result.json)

**等额和共享两种预算模式都出现过这类重复验收。** 在最初的 15 万 token 两题对照中，`required-keyword` 的等额组有 **2/3** 次是 Tester 已发出 `PASS`，但 Analyst 还没读到就又派了验收。第 1 轮中，Tester 第 82 步发出 `PASS`，Analyst 第 98 步再次派单，Tester 随后实际多调用模型 **1 次，消耗 7,061 token**。第 3 轮也发出了复测请求，但因为预算token不足，Tester 没有启动后续模型调用。共享组在同一道题上有 **1/3** 次出现这一顺序，实际多跑了 **5 次、41,437 token**。
这两种预算规则决定角色怎样使用 token。消息能否在 Analyst 开始前进入对话，由调度器怎样从收件箱取消息决定。当前合批修复在 Shared Team 生效。修复后实跑的 6 次中，Tester 发出首份验收报告后，Analyst 均未再向 Tester 派验收。Equal 的上述结果来自修复前的原表。[逐轮对照与复测用量](table-rule-review/results/evidence/20261211T041526Z-bb70062a0c78/shared-inbox-rerun-comparison.json) · [修复补丁](table-rule-review/framework-patches/prebuilt-team-inbox-batching.patch)

用原版 OpenCollab 0.9.6 复跑 `required-keyword` 时，Tester 在第 169 步发出的 `PASS` 已进入 Analyst 第 172 步的模型调用，随后 Analyst 自己核对交付目录并收尾。同一轮中，Coder 在第 123 步发出了提交说明，Analyst 第 130 步的模型调用仍未收到这条消息，直到当前轮结束后才在下一轮读到。交接延迟取决于消息到达时接收方的轮次状态。[原版复跑记录](table-rule-review/results/raw/20261210T122024Z-d92effb3859f-75811eb6f1234fc1/record.json) · [完整轨迹](table-rule-review/results/raw/20261210T122024Z-d92effb3859f-75811eb6f1234fc1/trace.tar)

#### 原版默认 Team 的单题对照

**预建 Team 为什么会重复派验收。** 本实验的预建 Team 通过 `message_agent` 交接。Tester 发出的 `PASS` 先进入 Analyst 的收件箱。如果 Analyst 的本轮已被 Coder 的交接消息排好，后到的 `PASS` 可能要等下一轮才进入对话。Analyst 在本轮没看到验收结论，就可能又请 Tester 验一次。[预建 Team 配置](table-rule-review/config/team.collab.yaml)

**默认 Team 这次为什么没有重测。** 用固定的 OpenCollab 0.9.6（`78ca8e37`）在 `required-keyword` 上实跑，沿用内置角色配置和每题 150,000 token 上限。默认 Team 的 Analyst 用 `spawn_agent` 启动 Tester，并等待完成结果直接返回到当前对话。`docker-session` 复跑中，第 70 步启动 Tester，第 94 步 Tester 返回 `PASS`。第 99 步 Analyst 再调用模型时，工具结果已经包含 `PASS`，它引用了验收结论并收尾。整轮只启动了 **1 次 Tester**。[逐步证据摘要](table-rule-review/results/evidence/required-keyword-default-team.json)

第一次使用本地 worktree 时，动态子角色的 Bash 被禁用，运行卡在采纳 Coder 改动，Tester 未启动。换用 `docker-session` 后，Tester 在会话工作区验收通过。随后工作树清理失败，宿主交付目录仍是旧稿，最终评分失败。这轮用于核对验收交接和派单次数。[两次运行的状态与评分](table-rule-review/results/evidence/required-keyword-default-team.json)

#### MBPP+ 上的 Equal、Shared 修复前后对照

从 MBPP+ v0.2.0 选了 6 道公开 Python 题，涉及字符串、矩阵和列表处理等任务。每道题都在 Equal 修复前后、Shared 修复前后各跑一次，共 24 次。四组均用 `deepseek-flash`、温度 0.2、每题 150,000 token 上限，同样由 Analyst 收尾。Equal 修复组在实验副本里启用了与 Shared 相同的消息合批规则。团队只看到公开示例，其余评分用例和参考实现留在本地。[数据来源](https://github.com/evalplus/mbppplus_release/releases/tag/v0.2.0) · [实验计划](table-rule-review/plans/20261211T050136Z-72f195c6895d.json)

| Team 设置 | 最终代码通过 | 正常结束且通过 | 首次 PASS 后再次派验收 | 每题平均 token |
| --- | ---: | ---: | ---: | ---: |
| Equal，修复前 | 6/6 | 0/6 | 6/6 | 107,552.67 |
| Equal，修复后 | 6/6 | 6/6 | 0/6 | 92,748.50 |
| Shared，修复前 | 6/6 | 3/6 | 6/6 | 133,317.50 |
| Shared，修复后 | 6/6 | 6/6 | 0/6 | 90,379.00 |

修复后，Equal 平均每题少用 **14,804.17 token（13.8%）**，6 道中有 4 道减少。Shared 平均每题少用 **42,938.50 token（32.2%）**，6 道都减少。修复前的复测请求实际触发了 Equal 的 **10 次** Tester 模型调用和 Shared 的 **20 次**，分别消耗 69,916 和 151,363 token。修复后，两组各 6 次的首条 `PASS` 都和其他待处理消息合批交付，随后均未再派验收。[逐题配对与复测轨迹](table-rule-review/results/evidence/20261211T050136Z-72f195c6895d/mbpp-team-comparison.json)

每题每种条件各跑一次。上述降幅是这 6 道题的实跑结果，其中也包含模型用量的波动。

### 从验收通过记录发现工作区越界

为弄清这次验收为什么能通过，又核对了 Tester 发出 `PASS` 前后的命令记录。第一次 `PASS` 确认的是 Tester 自己工作树里的提交 `a06bc29`。为确认实际交付的代码，Tester 在第 183 步通过 Bash 进入 Analyst 的交付目录 `/run/task`，在里面跑了公开测试并清理缓存，之后于第 200 步确认交付目录也在同一提交上。正是在检查这次验收时，发现了 Tester 能操作其他角色工作区的问题。[这次运行的完整轨迹](table-rule-review/results/raw/20261210T122024Z-d92effb3859f-75811eb6f1234fc1/trace.tar)

这次为各角色分配了独立的 Git 工作树，但三个角色共用一个容器，实验开启了 `allow_unisolated_shell=True`。同一份轨迹中，Coder 尝试用 `file_write` 修改 Tester 工作树里的文件时被拒绝，Tester 通过 Bash 进入交付目录并运行命令则成功了。在另一次原版复跑里，Tester 在交付目录切回 `master`，使尚未提交的修复回到旧版。Analyst 发现公开测试重新失败后，重新应用修复，并再次请 Tester 验收。[固定版本的工作区策略](https://github.com/RISE-X-Lab/OpenCollab/blob/78ca8e374181f621e70e8d5436199182f8295cbf/docs/session-isolation.zh-CN.md) · [交付回退的完整轨迹](table-rule-review/results/raw/20261210T120536Z-e3bd7e5f73f6-461b669d4fed4333/trace.tar)

**Duo 的上游修复。** Issue #277 报告的是 Duo 候选的工作区隔离问题。上游在 PR #279 修复了 Duo 的候选 Bash：普通 Git worktree 模式下禁用 Bash，候选需要使用 Bash 时必须配备独立沙箱，例如 `docker-session`。该 PR 的改动范围是 Duo 候选。[上游 Issue #277](https://github.com/RISE-X-Lab/OpenCollab/issues/277) · [Duo 修复 PR #279](https://github.com/RISE-X-Lab/OpenCollab/pull/279)

**本次 Team 的实验配置。** 这次 OpenCollab 0.9.6 实验启用了 `use_worktrees=True` 和 `allow_unisolated_shell=True`。前者给各角色分配独立的 Git 工作树，后者允许 Bash 在共享的容器环境中运行，所以 Tester 能操作 Analyst 的交付工作区。这里记录的是全组共用一个容器时的隔离局限。[实验入口](table-rule-review/main_experiment/official_worker.py#L182) · [会话隔离说明](https://github.com/RISE-X-Lab/OpenCollab/blob/78ca8e374181f621e70e8d5436199182f8295cbf/docs/session-isolation.zh-CN.md)

### Duo 的边界情形

Duo 的 15 次运行均通过验收。原稿正确的 6 次运行中，两个候选都保留了原稿。只有一个候选提交补丁的 2 次运行中，补丁都修复了原稿错误。当前规则会直接采用唯一的非空补丁。本次实验未覆盖“原稿正确，只有一个候选修改且引入错误”这一边界情形。[Duo 选择规则](https://github.com/RISE-X-Lab/OpenCollab/blob/78ca8e374181f621e70e8d5436199182f8295cbf/opencollab/builtin_workflows/duo/_selection.py)

## 实验局限

- **任务规模和真实程度有限。** 中途通知主实验使用 50 道本地构造的三文件题。另有 16 道轻量题取材于 PyMigBench v2.2.0 的 9 条公开迁移记录，任务在小工作区里重建。它们覆盖函数改名、签名变化、返回类型变化等情况。面对大型仓库的多层间接依赖、多个文件同时变化或需要人工判断的行为约定，效果还有待验证。[50 题清单](table-rule-review/live_dependency_cases.py) · [16 题实验报告](table-rule-review/results/evidence/20261211T021153Z-235952566b2d/pymigbench-report.md)
- **同一道题多次运行仍是一道题。** 50 题的多个版本复用了同一批题。Shared 修复后是两道题各跑三次。这些重复能看到运行结果会怎样波动，独立题目数仍分别是 50 和 2。这里报告逐题通过数和平均 token，尚未做按题配对的显著性检验。
- **用来改方案的题容易高估效果。** 重命名通知是根据原来失败的 3 道重命名题调整的，交稿后补修也先在上一轮失败的 9 道题上复跑。同一批 50 题的 `40/50 → 38/50 → 41/50 → 50/50` 记录了方案逐步试改的结果。3 道和 9 道复跑说明具体错误能修到什么程度，整体效果还需要用未参与改动的新题验证。[重命名复跑](table-rule-review/results/evidence/20261210T152257Z-c445ce365bf5/rename-pilot-summary.json) · [交稿后补修复跑](table-rule-review/results/evidence/20261210T154259Z-c95e0b44c051/repair-50-comparison.json)
- **交接时机是实验安排出来的。** 实验用 C 登记依赖作为 B 提交的触发点，便于控制上游在交稿前更新。真实项目中，C 可能漏登记、改用别的函数，或者在同一个任务里收到多次更新。部分 Team 运行也没有按预定角色和时机交接。16 题实验中，四组的交接顺序都能核实的同题对照有 9 道，四组最终均为 9/9。[16 题逐轮时序](table-rule-review/results/evidence/20261211T021153Z-235952566b2d/pymigbench-comparison.json)
- **框架状态会影响结果。** Team 的预算规则、消息交付和候选提交验收都会改变调用次数与完成状态。Shared 消息修复的前后对照来自两个历史批次，每题各三次。修复后 6 次都正常结束且通过，Tester 发出首份报告后均未被再次派验收。Equal 使用修复前的历史记录，现有结果给出了这两题上的变化。[Shared 修复复跑](table-rule-review/results/evidence/20261211T041526Z-bb70062a0c78/shared-inbox-rerun-comparison.json)
- **模型和成本口径有限。** 主要对照使用 `deepseek-flash`。表里的 token 是运行器记录的模型用量，包含适用的补修调用，实际费用还取决于输入、输出和缓存计价。各工作流读取文件、生成候选和角色交接的次数也不同，因此整套流程的 token 差额还不能单独解释按需通知省了多少。
- **通过只说明满足了该题的验收条件。** 三文件题可以检查返回值、类型、助手结果和交付文件。16 题对照里，Team 有一次在交接时执行 `git apply` 报错，因此只有 15 次正式评分，表格的通过率和平均 token 均按这 15 次计算。其他仓库的测试覆盖和审核要求可能不同。[异常运行和离线复核](table-rule-review/results/evidence/20261211T021153Z-235952566b2d/team-interrupted-workspace.json)

## 实验归档

| 每次 token 上限 | 实验 | 运行数 | 计划或逐次结果 |
| ---: | --- | ---: | --- |
| 32,000 | 五题固定草稿，四种方法各跑一次 | 20 | [计划](table-rule-review/plans/main-live-5x1.txt) |
| 100,000 | 五题固定草稿，四种方法各跑一次 | 20 | [计划](table-rule-review/plans/main-live-5x1-100k.txt) |
| 150,000 | 五题固定草稿，四种方法各跑三次 | 60（首轮 20，补跑 40） | [首轮计划](table-rule-review/plans/main-live-5x1-150k.txt) · [三轮逐次记录](table-rule-review/results/main-live-5x3-150k/runs.csv) |
| 150,000 | 最终版 Dependency Checkpoint，同样五题从空白草稿起算 | 15 | [第一轮](table-rule-review/plans/20261211T074459Z-0f180abdb06a.json) · [第二轮](table-rule-review/plans/20261211T074507Z-8ccc057b3216.json) · [第三轮](table-rule-review/plans/20261211T074511Z-48b8d837f9ea.json) · [逐次记录](table-rule-review/results/evidence/final-main-five-150k.csv) |
| 150,000 | Team 共享预算，五题各一次 | 5 | [计划](table-rule-review/plans/team-shared-5x1-150k.txt) |
| 150,000 | Team 等额与共享预算，两题各三次 | 12 | [计划](table-rule-review/plans/team-budget-key-2x2x3-150k.txt) · [逐次统计](table-rule-review/results/team-budget-key-2x2x3-150k/summary.json) |
| 500,000 | Team 共享预算，五题各一次 | 5 | [计划](table-rule-review/plans/team-shared-5x1-500k.txt) |

15 万 token 主实验的首轮保存在 `table-rule-review/results/main-live-5x1-150k/<题目>/<方法>/1/result.json`，补跑保存在 `table-rule-review/results/main-live-5x3-150k/repeat-<轮次>/<题目>__<方法>/record.json`。最终版的三轮由归档器保存，逐次 CSV 的 `record` 列给出每条原始记录。CSV 均记录通过情况、运行状态、耗时和 token。历史的 Team 共享预算五题对照共 10 条，当时未保存最终交付源码，`changes.diff` 标为 `unavailable`。[首轮记录示例](table-rule-review/results/main-live-5x1-150k/b-only/Team/1/result.json)

## 复跑实验

从仓库根目录打开 Ubuntu 或 WSL 终端，先安装实验依赖并准备模型配置。OpenCollab 固定到 `78ca8e374181f621e70e8d5436199182f8295cbf`，依赖定义在 `table-rule-review/requirements.txt`。

~~~bash
cd table-rule-review
python -m pip install -r requirements.txt
cp config/.env.example config/.env
export LU_EXPERIMENT_ROOT="$PWD"
PY=python
~~~

| 目的 | 起点 | 运行规模 |
| --- | --- | --- |
| 检查题库和工作流能否跑通 | 离线回放 | 60 道题，无需模型密钥 |
| 比较四种方法 | B 已更新，C 有固定旧草稿 | 5 题 × 4 种方法 × 3 次，共 60 次 |
| 验证最终版 Dependency Checkpoint | C 从空白草稿开始，登记依赖后 B 提交 | 5 题 × 3 次，共 15 次 |

### 离线回放

选择一个尚不存在的输出目录。回放结果写入该目录。

~~~bash
"$PY" -B three_file.py --all-cases --output ./replay-design-60-new
~~~

### 在线对照：五题固定草稿

在线实验需要安装 `table-rule-review/requirements.txt` 中固定的 OpenCollab commit、Git 和 `table-rule-review/config/.env`。运行器读取 DeepSeek 服务地址、provider 和 API key，使用 `deepseek-flash`、温度 0.2。固定草稿实验中的官方基线还需要可运行的 `bwrap`。

下列命令按每题每方法 150,000 token 的上限复跑，Team 使用等额席位预算。历史三轮所用的代码快照见[主实验三次重复](#15-万-token-主实验三次重复)。

~~~bash
"$PY" -B main_experiment/run_main.py --project "$PWD" \
  --arms Single2 Duo Team draft-impact --budget 150000 \
  --parallel 5 --repeats 3 --team-seat-budget equal
~~~

只复跑共享预算 Team 的五题一轮时，使用下面的命令。复跑 50 万预算组时，将 `--budget` 改为 `500000`。

~~~bash
"$PY" -B main_experiment/run_main.py --project "$PWD" \
  --arms Team --team-seat-budget shared --budget 150000 --parallel 5 --repeats 1
~~~

### 在线验证：最终版 Dependency Checkpoint

这组实验沿用相同的五个题名，但从 C 编写首稿时开始计时和计费。C 登记依赖后，运行器以 B 的身份提交上游变更；C 收到相关通知后继续写，公开验收失败时有一次补修机会。以下命令为每一轮建立一个独立归档批次。

~~~bash
"$PY" -B - <<'PY'
import argparse
import asyncio
import sys

sys.path.insert(0, "main_experiment")
import run_live_dependency as runner

cases = (
    "b-only", "required-keyword", "edge-behavior-minus-two",
    "branch-equivalent-negative", "dual-dependency-uplift",
)
for repeat in range(1, 4):
    dataset = f"final-main-five-repeat-{repeat}"
    runner.DATASETS[dataset] = cases
    args = argparse.Namespace(
        dataset=dataset, method=runner.METHOD, budget=150_000, parallel=5,
        pilot=False, rename_pilot=False, repair_pilot=False,
        baselines_only=False, plan_only=False,
    )
    if asyncio.run(runner.main(args)):
        sys.exit(1)
PY
~~~

### 查看结果

在线运行的计划在 `plans/`，逐次索引在 `results/runs.jsonl`。根据索引中的运行 ID 打开 `results/raw/<run_id>/record.json`，可核对该次运行的状态、评分、耗时和 token。历史结果可直接查看[固定草稿 60 次对照](table-rule-review/results/main-live-5x3-150k/runs.csv)和[最终版 15 次运行](table-rule-review/results/evidence/final-main-five-150k.csv)。

## 项目目录

~~~text
.
├── table-rule-review/               Dependency Checkpoint 实验项目
│   ├── config/                      Team 配置与本地模型环境示例
│   ├── framework-patches/           Team 收件箱消息批量交付补丁及修复前参考文件
│   ├── issue-drafts/                上游 Issue 草稿，链接运行记录与时序证据
│   ├── requirements.txt             固定 OpenCollab 外部依赖 commit
│   ├── live_dependency.py           最终版：登记依赖、筛选变更、验收与补修
│   ├── live_dependency_cases.py     中途通知实验题库
│   ├── three_file.py                固定草稿工作流及离线回放入口
│   ├── three_file_cases.py          三文件题库和上游变更
│   ├── workflow.py                  早期规则工作流，配套 cases.py 和 model.py
│   ├── main_experiment/             在线运行入口、基线执行器和扩展实验
│   │   ├── run_main.py              固定草稿对照
│   │   ├── run_live_dependency.py   中途提交对照
│   │   ├── pymigbench_live/         轻量迁移任务
│   │   ├── depbench_live/           真实项目依赖升级任务
│   │   └── mbpp_team/               MBPP+ 上的 Team 修复对照
│   ├── tests/                       通知、补修与基线执行测试
│   ├── experiment_archive.py        生成计划并保存运行记录
│   ├── plans/                       题目、方法、预算和重复次数
│   └── results/                     逐次索引、原始记录及对照证据
│       ├── runs.jsonl               每次运行一行
│       ├── raw/                     按运行 ID 归档
│       └── evidence/                汇总、失败诊断与复跑对照
└── docker/
    ├── dev/                         源码挂载式开发环境
    └── lu/                          baseline 和 shared 镜像构建材料
~~~

`issue-drafts/` 保存待提交的上游问题草稿。预建 Team 消息交付问题见[Issue 草稿](table-rule-review/issue-drafts/prebuilt-team-message-delivery.md)。Team 在共享容器中启用 `allow_unisolated_shell=True` 时的 Bash 跨工作区访问，见[工作区越界记录](#从验收通过记录发现工作区越界)。收件箱补丁及回归参考见[补丁](table-rule-review/framework-patches/prebuilt-team-inbox-batching.patch)、[测试](table-rule-review/tests/)和[Team 配置](table-rule-review/config/team.collab.yaml)。容器构建和挂载步骤见[Docker 使用说明](docker/README.md)。
