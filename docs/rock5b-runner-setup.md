# ROCK 5B+ Self-Hosted Runner 部署与运维手册

本手册记录硬件测试宿主机接入 GitHub Actions Self-Hosted Runner 的账号权限、安全隔离、安装注册及日常运维方法。

## 安全与网络架构

- **纯出站连接，不暴露内网 IP**：Runner 以常驻 `systemd` 服务通过 HTTPS 443 主动长轮询连接 `api.github.com`，仓库、Workflow、Secrets 与路由器上均无任何内网 IP、入站 SSH 或端口映射。
- **独立低权限运行账号**：创建专用账号 `github`（家目录 `/home/github`，Runner 安装在 `/home/github/actions-runner`），仅加入 `board-access` 与 `dialout` 组，无 `sudo` 权限，仅可调用 `minilab` 的 `board` 命令操作受控板卡。
- **公开仓库触发门禁**：
  - [`rock5b-hw-test.yml`](../.github/workflows/rock5b-hw-test.yml) 通过 `workflow_dispatch` 启动，仅允许 `main` 在实机上执行。全量构建完成后传入构建编号和镜像包 SHA-256。Runner 优先获取本次构建的 Artifact，失败时从 Release 断点续传并核对 SHA-256。使用自定义下载地址时请通过 `--bundle-sha256` 指定校验值。
  - 真机 Job 绑定 GitHub Environment `rock5b-hw`（Deployment branch policy 限定仅允许 `main` 分支）；
  - 真机 Job 声明 `permissions: { contents: read, actions: read }` 与 `persist-credentials: false`，不持有仓库写令牌；
  - 通过 `concurrency: { group: rock5b-hw-board, cancel-in-progress: false }` 串行排队占用 `radxa-rock-5b-plus-00`，并依赖 `minilab` 锁机制与人工调试互斥。

## 首次安装与注册

以下操作在 硬件测试宿主机执行（需先在有 `repo` 权限的机器通过 `gh` 获取一次性注册令牌）。

### 1. 获取一次性注册令牌

在本地开发机执行：

```bash
gh api -X POST repos/zevorn/zvisor-cases/actions/runners/registration-token --jq .token
```

### 2. 创建 `github` 专用用户并验证 `board` 权限

```bash
sudo useradd -m -s /bin/bash github
sudo usermod -aG board-access,dialout github
id github
sudo -u github board list
```

### 3. 下载并注册 Linux ARM64 `actions/runner`

```bash
sudo -u github mkdir -p /home/github/actions-runner
sudo -u github bash -c '
  set -euo pipefail
  cd /home/github/actions-runner
  VER="$(curl -fsSL https://api.github.com/repos/actions/runner/releases/latest | jq -r .tag_name)"
  PKG="actions-runner-linux-arm64-${VER#v}.tar.gz"
  curl -fsSL "https://github.com/actions/runner/releases/download/${VER}/${PKG}" -o runner.tar.gz
  tar -xzf runner.tar.gz
  rm -f runner.tar.gz
'

# 将 <TOKEN> 替换为第 1 步生成的令牌
sudo -u github env RUNNER_TOKEN="<TOKEN>" bash -c '
  set -euo pipefail
  cd /home/github/actions-runner
  ./config.sh --unattended \
    --url https://github.com/zevorn/zvisor-cases \
    --token "$RUNNER_TOKEN" \
    --name rock5b-hw \
    --labels rock5b-hw \
    --work _work \
    --replace
'
```

### 4. 安装并启动 `systemd` 服务

```bash
cd /home/github/actions-runner
sudo ./svc.sh install github
sudo ./svc.sh start
sudo ./svc.sh status
```

### 5. 配置 GitHub Environment 保护规则

确保仓库的 `rock5b-hw` 与 `github-pages` 环境均只允许 `main` 分支部署：

```bash
gh api -X PUT repos/zevorn/zvisor-cases/environments/rock5b-hw --input - <<'EOF'
{
  "deployment_branch_policy": {
    "protected_branches": false,
    "custom_branch_policies": true
  }
}
EOF
gh api -X POST repos/zevorn/zvisor-cases/environments/rock5b-hw/deployment-branch-policies \
  -f name="main" -f type="branch"
```

## 日常运维命令

在硬件宿主机上检查与维护 Runner 服务：

```bash
# 查看服务状态与日志
sudo systemctl status actions.runner.zevorn-zvisor-cases.rock5b-hw.service
sudo journalctl -u actions.runner.zevorn-zvisor-cases.rock5b-hw.service -n 50 --no-pager

# 重启 Runner（建议先确认板卡空闲）
board list
sudo systemctl restart actions.runner.zevorn-zvisor-cases.rock5b-hw.service

# 清理残留工作目录（仅在 Runner 空闲时执行）
sudo -u github rm -rf /home/github/actions-runner/_work/zvisor-cases/zvisor-cases/.work-ci-*
```

在本地开发机检查 Runner 在线状态：

```bash
just runners
```

## 常见故障排查

| 现象 | 排查方式与处理 |
| --- | --- |
| `just runners` 显示 `offline` | 登录硬件宿主机 执行 `sudo systemctl status actions.runner.zevorn-zvisor-cases.rock5b-hw.service` 并确认 `curl -I https://api.github.com` 正常 |
| 真机任务报错 `Board radxa-rock-5b-plus-00 is currently BUSY` | 在硬件宿主机执行 `board list` 查看当前占用者；确认是已结束的残留会话后由对应用户或管理员执行 `board release radxa-rock-5b-plus-00` |
| 需要重新注册或升级 Runner | 停止并卸载服务（`sudo ./svc.sh stop && sudo ./svc.sh uninstall`），删除 `.runner*` 与 `.credentials*` 后按“首次安装与注册”重新执行 |
