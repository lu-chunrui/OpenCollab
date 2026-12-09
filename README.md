基于 OpenCollab 0.9.6 实现的多智能体编码项目。C 根据上游函数的 v1 起草调用代码，B 在 C 提交前更新依赖。项目比较不同提醒策略能否让 C 及时适配新版，同时减少对仍然有效的草稿的打扰。

## 自主设计并完成项目

### 目标、输入输出与验收标准

**研究问题**是上游更新后，能否在下游提交前判断旧草稿是否受到影响。项目同时关注修复旧接口造成的失败和减少无关提醒，因为一次多余的复核也可能让模型把正确代码改错。

| 要素 | 定义 |
| --- | --- |
| 输入 | 案例 ID、提醒策略、上游函数的 `v1` 和 `v2`、调用方要满足的行为，以及每题 3 至 4 组验收输入和预期输出。C 从 `v1` 开始起草，工作流在检查点引入 `v2`。 |
| 输出 | 是否提醒、提醒原因和代码差异、复核结论、C 的最终调用方案与生成代码、首次及修订后的验收结果。 |
| 任务验收 | C 必须先在 `before_write` 提交草稿，再提交有效的结构化方案。用 `v2` 执行生成的调用代码，全部用例的返回值和类型都符合预期才算通过。首轮失败时最多修订一次。 |
| 协作验收 | 分别记录首次通过、最终通过、修订次数、需要修改却未提前提醒的次数，以及旧调用仍然有效时发出的无关提醒次数。 |

### 角色与分工

| 角色 | 职责 | 交接内容 |
| --- | --- | --- |
| 上游修改者 B | 提供依赖变化。200 题实验用固定补丁模拟 B 的提交，让各策略面对相同的更新。 | 工作流在检查点接收上游 `v2`。 |
| 下游调用者 C | 根据 `v1` 编写调用草稿，读取检查点返回的信息，再提交最终方案。 | 草稿和最终方案包含函数名、是否传 `strict=True`、是否从返回值提取 `value`。 |
| 影响复核员 | 混合策略遇到相关函数体变化时，在独立会话里核对 C 的草稿、原依赖和差异。 | 提交 `notify`、`skip` 或 `uncertain`，并给出理由。只有明确判为 `skip` 时才省略提醒。 |

**为什么引入第二个智能体。** C 负责根据已有信息写调用方案。复核员专门判断变更是否破坏这份草稿依赖的行为，例如返回值换了结构，还是只改了等价实现。AST 可以定位变化，语义复核可以进一步判断调用是否仍然成立。项目把复核设为按需启动，并用「按函数提醒」与「AST 加复核」对照，衡量独立复核能少发多少无关提醒，以及增加了多少模型调用。

### 从官方示例到项目实现

OpenCollab 0.9.6 的 `examples/dw-handoff/workflows/handoff.py` 展示了用 `ctx.agent()` 启动各角色、用结构化输出交接、根据验证结果决定是否修订。本项目沿用这些框架接口，增加了用于依赖变更实验的 `before_write` 检查点、基于 AST 的依赖筛选、按需复核和统一的 `v2` 验收。 [OpenCollab 官方仓库](https://github.com/RISE-X-Lab/OpenCollab) · [项目工作流](table-rule-review/workflow.py)

用 [`run.py`](table-rule-review/run.py) 可以从案例输入一直跑到验收和报告。另一个入口 [`three_file.py`](table-rule-review/three_file.py) 把同一问题扩展到实际的 `a.py`、`b.py`、`c.py`。A 先交上游文件，B 和 C 基于同一版本并行起草，B 提交时可以再次更新 A 的文件。三种提醒策略共用这一轮生成的 A、B 和 C 草稿，在 C 最终提交前作出各自的通知决定。详见[三文件协作实验](#三文件协作实验)。

## 数据集

默认数据集为 `stale-helper-changes-v2`，共 200 个案例。20 种 Python 调用任务各有 10 个案例，其中 5 个需要调整旧调用，5 个旧调用仍然有效。任务包括电话号码转换、换行和文件名处理，以及 CSV 字段格式化、发货重量分档、排班、进度换算、列表去重、版本号和校验位等。

- 18 个破坏性案例按 [STALE-bench 的公开样本](https://github.com/illinoisdata/STALE-bench/blob/main/results/realstale_batch.jsonl) 选取任务及变化类型，覆盖函数重命名、新增必填关键字参数和返回值改为封装类型。这里为它们重新编写了可独立运行的辅助函数、调用模板与验收用例，报告中的 source_id 对应原样本编号。
- 182 个本地案例包括 82 个破坏性变更和 100 个兼容对照。破坏性变更还覆盖签名不变但默认行为发生变化，以及重命名与返回值封装同时发生。对照涵盖无改动、注释、无关函数、等价重构、兼容的新入口、辅助函数提取、可选参数、模块常量、装饰器和间接调用。报告中的 `source_id` 对这些案例为空。

每题固定 v1、v2、调用方要求、v1 草稿和验收输入输出。模型选择上游函数名、是否传 strict=True，以及是否提取返回值中的 value。测试先确认 v1 草稿可以通过，再用 v2 核对旧草稿是否失效和参考方案能否通过。每种调用任务有 3 至 4 个正常或边界检查。

## 工作流

1. C 读取 `v1` 并通过 `before_write` 提交草稿。各策略都在这个检查点收到同一份预设更新。
2. 按文件策略发送文件差异，按函数策略先用 AST 过滤，混合策略在相关函数体变化时另开复核会话。签名变化直接提醒，重命名发送包含新旧定义的完整差异，复核不确定时保留提醒。
3. C 提交方案，所有策略统一用 `v2` 验收。首次失败时，修订会话收到最新版、上一版方案和验收错误，再提交一次。

## 运行

在 `table-rule-review` 目录打开 PowerShell，使用同级 OpenCollab 0.9.6 的虚拟环境。

~~~powershell
$python = '..\OpenCollab-main\.venv\Scripts\python.exe'

# 跑三个案例，观察重命名、必填参数和返回类型变化
& $python -B run.py --case phone2numeric__rename slugify__signature base36_to_int__rettype

# 跑全量离线对照，在终端查看汇总并保存逐次记录
& $python -B run.py --compare --output comparison.json

# 跑真实模型，可用 --case 选择固定的小批案例
& $python -B run.py --live --compare --repeats 3 --case phone2numeric__rename slugify__signature base36_to_int__rettype shift_weekday__default-behavior version_major__rename-and-wrap clamp_percent__equivalent-extraction capfirst__equivalent-refactor --output model-comparison.json

& $python -B -m unittest -v
~~~

--live 默认读取相邻框架的 configs/.env，也支持 OPENCOLLAB_API_KEY。输出文件必须是新文件。四组每次工作流运行的上限均为 32,000 token 和 180 秒。--review-only 可以单独用固定 v1 草稿评估复核员。

## 对照实验指标

- **首次通过率**衡量 C 第一次正式提交的方案有多少能用，用首次通过次数（`first_pass`）除以运行次数（`runs`）。
- **最终通过率**衡量允许一次修订后，有多少题最后做完了，用最终通过次数（`final_pass`）除以运行次数。
- **修订次数**（`repair_sessions`）记录首次验收失败后，工作流叫 C 回来重改了多少次。
- **漏报次数**（`relevant_changes_without_early_notice`）记录旧调用确实会在新版失效、C 却没收到提前提醒的案例数。
- **无关提醒次数**（`irrelevant_notices`）记录旧调用在新版仍然有效、C 却收到了提醒的案例数。
- **复核次数、耗时和 token**分别看每组启动了多少次独立复核（`impact_reviews`）、运行耗时中位数（`median_elapsed_s`）和 token 消耗中位数（`median_tokens`），用来衡量少发提醒需要付出多少额外开销。耗时和 token 通过 `--live` 测量，离线回放中的这两项为 `null`。

## 离线对照

本次使用 `stale-helper-changes-v2` 的全部 200 个案例。每种策略对每题回放一次，共 800 次。 [汇总与逐次记录](table-rule-review/replay-results.json)

| 策略 | 首次通过 | 最终通过 | 修订次数 | 漏报次数 | 无关提醒 | 复核次数 
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 提交后检查 | 100/200 | 200/200 | 100 | 100 | 0 | 0 
| 按文件提醒 | 200/200 | 200/200 | 0 | 0 | 99 | 0 
| 按函数提醒 | 200/200 | 200/200 | 0 | 0 | 60 | 0 
| AST 加复核 | 200/200 | 200/200 | 0 | 0 | 40 | 60 

按函数提醒与 AST 加复核都覆盖了 100 个需要提前提醒的案例。混合策略把无关提醒减少了三分之一（60 次降至 40 次），增加了 60 次复核。剩余的无关提醒中，20 次来自等价的辅助函数提取，17 次来自新增可选参数，另 3 次来自模块常量、装饰器和间接调用变更。

## 真实模型对照

同一批 200 道题使用 `deepseek-flash`（API 响应记录的模型标识），每种策略每题运行一次，共 800 次。运行环境为 OpenCollab 0.9.6 和 Python 3.11.15。每次工作流的上限为 32,000 token 和 180 秒，四组交错启动，最多同时运行 24 个工作流。 [汇总与逐次记录](table-rule-review/live-results-200.json)

| 策略 | 实测样本 | 耗时中位数（秒） | token 中位数 |
| --- | ---: | ---: | ---: |
| 提交后检查 | 200/200 | 5.558 | 2,338.5 |
| 按文件提醒 | 200/200 | 4.721 | 2,063.5 |
| 按函数提醒 | 200/200 | 4.783 | 2,105.5 |
| AST 加复核 | 200/200 | 5.213 | 2,257.5 |

耗时从工作流启动到结束，包含模型请求、复核和验收，排除启动前排队。token 是该题所有角色的 API 输入和输出用量之和。中位数按 API 用量齐全且无请求错误的样本计算，包含业务验收失败的样本。每个题目和策略只测一次，耗时也受这次并发与服务负载影响。

从按函数提醒切换到 AST 加复核，无关提醒从 60 次降到 41 次，漏报从 0 次变为 1 次。耗时中位数增加 0.430 秒，token 中位数增加 152。

在项目目录复跑同一实验。

~~~powershell
$python = '..\OpenCollab-main\.venv\Scripts\python.exe'
& $python -B measure_live_200.py --project . --output ./live-200-run --parallel 24
~~~

## 协作轨迹与失败案例

200 题逐次记录位于 [`replay-results.json`](table-rule-review/replay-results.json) 的 `runs`。按 `case` 和 `arm` 可以找到原草稿、所读和当前版本、变更差异、通知原因、复核结论和 `gate_attempts`。离线记录中的模型决策由预设响应提供。

- **漏传必填参数。** 在 `slugify__signature` 的 `late` 运行中，C 首次方案省略了 `strict`。`v2` 验收报错，修订后传入 `strict=True`，三组文件名用例全部通过。查看[逐次记录](table-rule-review/replay-results.json)中该案例的两次 `gate_attempts`。
- **多余提醒引发回归。** 三文件真实模型试跑的 `b-only` 案例中，B 只改了自己用的助手，C 草稿在新版上已经通过。全量提醒后，C 又加了一次 `+10`，使验收失败。记录中保留同一份草稿和[改错的 `c.py`](table-rule-review/three-file-results/live/b-only/1/always/c.py)。 [真实试跑记录](table-rule-review/three-file-results/live/report.json)

## 文件

| 文件 | 用途 |
| --- | --- |
| [cases.py](table-rule-review/cases.py) | 200 个案例、调用模板、基准样本编号和验收预期 |
| [workflow.py](table-rule-review/workflow.py) | OpenCollab 工作流、AST 筛选、影响复核和最终验收 |
| [run.py](table-rule-review/run.py) | 离线回放、复核分析、策略对比及汇总 |
| [model.py](table-rule-review/model.py) | DeepSeek 会话适配 |
| [test_workflow.py](table-rule-review/test_workflow.py) | 验证案例标签、提醒、漏报、兜底和修订 |
| [replay-results.json](table-rule-review/replay-results.json) | 800 次离线对照的汇总和逐次记录 |
| [three_file_cases.py](table-rule-review/three_file_cases.py) | 三文件实验的 60 个案例、参考源码和验收输入 |

## 三文件协作实验

使用 three_file.py 可以比较一项新情形。A 先发布 a.py v2，B 和 C 都根据这一版起草。B 提交 b.py 时也可以附上对 a.py 的修改。工作流在接收 C 的最终提交前采用这份更新，形成 v3。C 始终用准备阶段读到的 v2 产生初稿，初稿还未交付。参与者完成模型请求的先后会写入记录，实验固定的是 B 的更新先于 C 的最终提交。

每个案例先运行一次共同的 A、B 和 C 起草阶段。三种策略都从同一份 a.py、b.py 和 C 草稿开始，分别对比：

- `late` 直接用当前 `a.py` 验收 C 的草稿。
- `always` 每次 `a.py` 更新都把差异交给 C，启动一次检查或修订。
- `impact` 用 AST 跟踪 `read_value` 及其内部依赖。等价函数体重写仍可能触发提醒。

### 数据集

`three-file-checkpoint-v2` 有 60 个本地构造案例，12 类各 5 题，包含原先的 6 个案例。每题用 9 个整数验收，涵盖负数、零、触发条件的边界、常规输入和较大值。

| 关注点 | 案例类型 |
| --- | --- |
| 哪些改动可以跳过 | 只改 B 使用的函数、无二次更新、仅改格式 |
| 接口改动是否破坏调用 | 函数重命名、必填关键字参数、仅限位置参数、返回值字典封装 |
| 输出行为是否变化 | 默认值变化、只在边界输入上变化、算式等价改写、分支等价改写 |
| 是否覆盖 C 的全部依赖 | C 分别调用 `read_value` 和 `bump`，对照只改 `bump` 与同时改两个函数 |

报告保存 `a.py` 的 v1/v2 快照与当前版本、`b.py`、C 草稿和最终的 `c.py`，以及 B 的验收、C 草稿在两个版本上的验收和提醒原因。漏报指草稿在 v2 通过、在最新版失败、C 却没有收到提醒。无关提醒指草稿在两个版本都通过、C 仍被叫回检查。真实模式按策略记录耗时与 token，共同生成阶段的用量保存在 `setups` 中。

~~~powershell
$python = '..\OpenCollab-main\.venv\Scripts\python.exe'

# 全部 60 题和三种策略，共 180 条离线回放
& $python -B three_file.py --output three-file-replay-60

# 单独复现 C 同时调用两个上游函数时的漏报
& $python -B three_file.py --case dual-dependency-uplift --output three-file-dual

# 真实模型用同样的检查点与测试，可先跑两类更新
& $python -B three_file.py --live --case b-only return-shape --output three-file-live

& $python -B -m unittest -v test_three_file
~~~

### 60 题离线结果

离线回放使用预设源码，衡量工作流是否通知以及指定修订能否通过验收。真实模式由模型提交各角色的源码和二次更新。 [60 题逐次记录](table-rule-review/three-file-results/replay-60.json)

| 策略 | 通过数 | C 收到提醒 | 无关提醒 | 漏报 |
| --- | ---: | ---: | ---: | ---: |
| 提交后检查 | 28/60 | 0 | 0 | 32 |
| 每次更新都通知 | 60/60 | 55 | 23 | 0 |
| 按影响通知 | 56/60 | 41 | 13 | 4 |

按影响通知比每次更新都通知少发了 10 次无关提醒，同时漏掉了 4 次必要提醒。这 4 题里，C 分别调用 `read_value` 和 `bump`，B 只改了 `bump`。例如 `dual-dependency-uplift` 输入 `5` 时，旧草稿的结果从 `15` 变为 `18`。提醒策略只从 `read_value` 的函数体追踪依赖，未覆盖 C 单独调用的 `bump`。

### 两题真实模型试跑

| 策略 | 两题真实试跑通过 | C 复核或修订次数 |
| --- | ---: | ---: |
| 提交后检查 | 1/2 | 0 |
| 每次更新都通知 | 1/2 | 2 |
| 按影响通知 | 2/2 | 1 |

真实试跑使用 `deepseek-flash`，在扩充数据集之前对两题各运行一次。在 `b-only` 中，C 草稿在 v3 上仍然有效，全量通知后的 C 却多加了 10，导致回归。在 `return-shape` 中，B 把共享助手改成返回字典，原草稿在 v3 上失败，收到通知后的 C 从字典里取出原本需要的字段。 [真实试跑逐次记录](table-rule-review/three-file-results/live/report.json)
