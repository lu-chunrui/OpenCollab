# Docker 开发环境

这个目录为 OpenCollab 实验仓库提供 Linux 开发容器。它沿用交叉检查项目的轻量镜像思路，容器只安装系统工具和 uv，项目源码从宿主机挂载进来。Python 虚拟环境与 uv 下载缓存分别放在 Docker volume 中，重建镜像时不需要重新安装全部 Python 依赖。

## 目录

```text
docker/
├── README.md                 Docker 资源索引
├── dev/                      源码挂载式开发与实验环境
│   ├── Dockerfile            Linux 工具链与 Python 运行时
│   ├── compose.yaml          源码和持久卷挂载
│   └── README.md             构建、依赖安装、测试和实验命令
└── lu/                       已归档的 OpenCollab 分发镜像
    ├── baseline/             基线镜像及其锁定依赖
    └── shared/               共享预算 Team 镜像构建脚本
```

`dev/` 面向开发和复现实验，`lu/` 保存可分发镜像及其构建材料，两者用途不同。

## 快速开始

在仓库根目录运行：

```bash
docker compose -f docker/dev/compose.yaml build
docker compose -f docker/dev/compose.yaml run --rm dev bash
```

进入容器后，项目根目录是 `/workspace`。首次创建或更新实验依赖环境：

```bash
python -m pip install -r table-rule-review/requirements.txt
```

虚拟环境位于 `/venv`，缓存位于 `/uv-cache`。源码、配置和实验结果仍位于宿主仓库，通过 `/workspace` 实时共享。

## 运行测试

```bash
docker compose -f docker/dev/compose.yaml run --rm dev \
  python -m pytest -p no:cacheprovider table-rule-review/tests
```

## 运行固定草稿实验

先复制 `table-rule-review/config/.env.example` 为 `table-rule-review/config/.env` 并填写模型配置。该文件位于挂载目录中，不会写入镜像。然后在仓库根目录执行：

```bash
docker compose -f docker/dev/compose.yaml run --rm dev bash -lc '
  cd /workspace/table-rule-review && \
  LU_EXPERIMENT_ROOT="$PWD" \
  python -B \
    main_experiment/run_main.py \
    --project "$PWD" \
    --budget 150000 \
    --parallel 5 \
    --repeats 1 \
    --team-seat-budget shared
'
```

运行脚本、题目、计划和结果均保持在 `table-rule-review/` 原有层次中。Docker 负责 Linux 运行环境，不改变实验目录和结果格式。

## 停止与清理

`docker compose run --rm` 会在命令结束后移除临时容器。依赖环境与缓存卷会保留。需要重新安装依赖时，可再次运行 `uv sync`。若确实需要删除缓存卷，先确认卷中没有需要保留的环境，再运行：

```bash
docker compose -f docker/dev/compose.yaml down --volumes
```
