# 公网部署说明

当前项目可以通过 Docker 部署为网站，但公开之前需要先处理以下问题：

1. API Key 只能配置在部署平台的环境变量中，不能放进 Git 或 Docker 镜像；
2. 当前使用 SQLite，部署平台必须提供持久化磁盘，否则重启或重新部署可能丢失报告；
3. 公开演示必须把 `ALLOW_LIVE_MODE=false`，先只开放 Mock，避免陌生访问者消耗模型额度；代码默认值也已关闭 Live。
4. 注册目前对所有访问者开放，且所有账号共用同一个本地 SQLite 数据空间。实现并核实按账号隔离前，不要将服务公开给陌生用户。

## 本地构建检查

```powershell
docker build -t careerpilot .
docker run --rm -p 8000:8000 `
  -e ALLOW_LIVE_MODE=false `
  -e DATABASE_URL=sqlite:////app/runtime/careerpilot.db `
  careerpilot
```

## Render 部署思路

1. 将项目提交到 GitHub 等 Git 仓库。
2. 在 Render 创建 Docker Web Service，使用项目根目录的 `Dockerfile`。
3. 配置 `ALLOW_LIVE_MODE=false`、`DATABASE_URL=sqlite:////app/runtime/careerpilot.db`。
4. 为服务挂载持久化磁盘到 `/app/runtime`。
5. 只有在准备好账号数据隔离、限流和隐私说明后，才考虑公开服务；只有在控制好模型额度后，才考虑打开 `ALLOW_LIVE_MODE=true` 并在平台环境变量中填写 `MODEL_API_KEY`、`MODEL_NAME`、`MODEL_BASE_URL`。

当前版本提供本地注册和登录，但属于共享数据空间：所有账号都能访问同一批文档、报告和任务。尚未提供按账号数据隔离、公开 API 限流和生产级数据库，因此不适合直接开放给陌生用户。
