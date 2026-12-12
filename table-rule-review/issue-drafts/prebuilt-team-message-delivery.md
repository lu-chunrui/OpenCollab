# [Bug] Team 消息可能未进入接收方已排程的下一次模型调用

## What happened?

在 OpenCollab 0.9.6 的预建 Team 运行中，一条消息触发接收方排程后，另一条消息可能在接收方开始模型调用前到达，但没有进入该次调用的上下文，而是留在收件箱等待后续轮次。

`required-keyword` 的原版 Equal 预算对照记录到一次具体情况：Tester 在第 82 步报告提交 `fe846bb` 验收通过，Analyst 在第 98 步、尚未看到该报告时再次请求 Tester 验收。Tester 因此额外执行一次模型调用，消耗 7,061 token。该组同题三次运行中有两次观察到 Analyst 在收到 PASS 前再次派验收。该次运行记录最终状态为预算耗尽，但代码评分通过。

运行汇总中记录的事件顺序如下：

```text
step 82  Tester -> Analyst  VERIFIED PASS: commit fe846bb — all 5 checks pass
step 98  Analyst -> Tester  Verify commit fe846bb (c.py fix)
PASS 在 Analyst 再次派单前尚未进入其上下文
Tester 额外模型调用 1 次，消耗 7,061 token
```

**预期行为**：接收方开始下一次模型调用前，调度器应交付当时已经排队的消息，使调用上下文包含所有已到达的消息。

**实际影响**：接收方可能基于不完整上下文重复派单，增加模型调用、token 消耗和延迟。

## Steps to reproduce

1. 使用 OpenCollab 0.9.6 运行预建 Analyst、Coder、Tester Team，并设置 Equal 预算。
2. 让 Coder 向 Analyst 发送提交交接，触发 Analyst 的下一轮排程。
3. 在 Analyst 首次模型调用前，让 Tester 向 Analyst 发送验收通过报告。
4. 检查 Analyst 该次模型调用的输入是否已包含 Tester 报告。
5. 观察 Analyst 是否在收到报告前再次请求 Tester 验收。

## Orchestration mode

Team，预建 Team（`prebuild_team=True`），Equal 预算。

## Interface

Python SDK。

## Model & provider

DeepSeek，`deepseek-flash`。

## Relevant logs

- [本次运行记录](../results/team-budget-key-2x2x3-150k/required-keyword/Team-equal/1/result.json) 记录任务、模型、预算模式、耗时、token、最终状态和评分。
- [三轮对照及消息时序汇总](../results/evidence/20261211T041526Z-bb70062a0c78/shared-inbox-rerun-comparison.json) 记录第 82 步 PASS、第 98 步复验请求、PASS 可见性和额外 Tester 调用。

运行记录和对照汇总未发现 API key、Authorization header 或类似凭据字段。详细原始轨迹文件未包含在这两个链接所指记录中，Issue 中引用的是对照汇总保存的逐步事件摘录。

## OpenCollab version / commit

OpenCollab 0.9.6，`78ca8e374181f621e70e8d5436199182f8295cbf`。

## Possible fix

在接收方即将开始模型调用时再次检查收件箱，并把调用开始前已经排队的消息一并加入本轮上下文。项目中有修复补丁和回归测试可供参考：[补丁与回归用例](../framework-patches/prebuilt-team-inbox-batching.patch)。
