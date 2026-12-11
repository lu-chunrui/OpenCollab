# 当前框架的 Team 共享预算镜像

`lu:shared` 打包当前工作区的 OpenCollab 源码和三角色 Team 配置。默认入口预建 Analyst、Coder、Tester。团队共用一笔 token 预算，每个角色开始新一轮时读取最新余额。默认工作目录是 `/workspace`。

## 导入与运行

在有 Docker 的 Linux 环境中运行。使用本机 WSL 时可先在 PowerShell 输入 `wsl -d Ubuntu-24.04 -u root`。

```bash
docker load -i lu-shared.tar
docker run --rm lu:shared --help
```

进入要处理的、已有提交的 Git 仓库，将模型配置文件路径替换为自己的路径。容器用户 UID 为 1000，需要能写入挂载的仓库和 Git 工作树。下面这次运行使用 15 万共享 token。改为 `--budget 500000` 即使用 50 万。

```bash
docker run --rm --env-file /path/to/model.env \
  --mount "type=bind,src=$PWD,dst=/workspace" \
  lu:shared --budget 150000 --allow-unisolated-shell --prompt "检查并修复这个仓库里失败的测试"
```

`--allow-unisolated-shell` 允许角色在容器内执行 Git 和测试命令，并修改挂载的仓库。模型设置通过运行时传入的 `OPENCOLLAB_PROVIDER`、`OPENCOLLAB_MODEL`、`OPENCOLLAB_BASE_URL` 和 `OPENCOLLAB_API_KEY` 提供。要使用框架的普通 CLI，可以运行 `docker run --rm --entrypoint opencollab lu:shared --help`。

## 从源码重建

需要本地 `lu:baseline` 镜像、Docker 和 uv。脚本使用当前源码构建 wheel，复用 baseline 的锁定依赖，再安装新的框架包。在仓库根目录执行：

```bash
sh docker/lu/shared/build.sh
docker save -o lu-shared.tar lu:shared
```
