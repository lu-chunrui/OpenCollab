# Docker 资源

```text
docker/
├── dev/                      源码挂载式 Linux 开发/实验环境
│   ├── Dockerfile            Python 3.12、uv、Git、bubblewrap 等工具
│   ├── compose.yaml          将仓库挂载到 /workspace，持久化 venv 与缓存
│   └── README.md             使用和复现实验说明
└── lu/
    ├── baseline/             OpenCollab 0.9.6 基线发行镜像
    └── shared/               Team 共享预算发行镜像，从固定 commit 获取框架
```

`dev/` 用于在容器中开发、测试和运行实验，代码直接来自挂载的工作区。`lu/` 用于构建或分发已归档的框架镜像，构建脚本按实验仓库固定的 commit 获取上游源码。

从仓库根目录开始使用开发容器：

```bash
docker compose -f docker/dev/compose.yaml build
docker compose -f docker/dev/compose.yaml run --rm dev bash
```

细节见 [开发容器说明](dev/README.md)。
