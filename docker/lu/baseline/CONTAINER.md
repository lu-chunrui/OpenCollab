# lu 初版容器

这里的镜像配置对应 OpenCollab 0.9.6。实验依赖固定 commit 为 `78ca8e374181f621e70e8d5436199182f8295cbf`，见 `table-rule-review/requirements.txt`。镜像标签为 `lu:baseline`。

在 PowerShell 中通过已安装的 WSL Docker 引擎构建并验证。

```powershell
wsl.exe -d Ubuntu-24.04 -u root -- docker build --build-arg PYTHON_IMAGE=public.ecr.aws/docker/library/python:3.12-slim-bookworm@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d -t lu:baseline /mnt/d/OpenCollab-main/docker/lu/baseline
wsl.exe -d Ubuntu-24.04 -u root -- docker run --rm lu:baseline workflow list --workspace /workspace
```

这台机器访问 Docker Hub 超时，因此上面的命令从 AWS Public ECR 获取官方 Python 基础镜像，并固定到 Linux x86-64 的镜像摘要。项目里归档的镜像在同一基础镜像上使用现有 uv 缓存离线安装了 `uv.lock` 锁定的依赖。

归档使用 `docker save` 导出。在支持 Linux x86-64 容器的 Docker 环境可用 `docker load -i lu-baseline.tar` 导入。归档由本地保存，Git 忽略该文件。模型配置在运行时传入，镜像只包含示例配置。
