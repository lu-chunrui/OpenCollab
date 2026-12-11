# OpenCollab 调度器补丁

实验依赖固定在 `requirements.txt` 指定的 OpenCollab commit：
`78ca8e374181f621e70e8d5436199182f8295cbf`（0.9.6）。

`prebuilt-team-inbox-batching.patch` 保存预建 Team 收件箱批量交付的调度器修改和上游回归测试。补丁路径前缀含原打包目录名，应用时从 OpenCollab 源码根目录运行：

```bash
git apply -p2 /path/to/table-rule-review/framework-patches/prebuilt-team-inbox-batching.patch
```

`upstream-base/` 保存实验对照中修复前的两个调度器文件。它们只用于复现 MBPP+ 的修复前后对照，不是框架源码副本。
