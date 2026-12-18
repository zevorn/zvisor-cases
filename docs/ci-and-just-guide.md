# `just` 与远端 CI 操作手册

本手册说明如何在本地开发机通过 `just` + `gh`（GitHub CLI）远程触发 QEMU 与 Radxa ROCK 5B+ 真机测试、跟踪执行日志以及刷新 GitHub Pages 看板。

## 整体流程

```mermaid
flowchart LR
    Dev["本地开发机<br/>just + gh"] -->|workflow_dispatch| GHA["GitHub Actions<br/>(main 分支)"]
    Cron["每日 22:07 北京时间<br/>nightly 启动全量构建<br/>构建完成后派发实机测试"] --> GHA
    GHA -->|source=build| Build["ubuntu-latest<br/>云端编译选定用例"]
    GHA -->|source=release| Rel["rock5b-latest Release<br/>预编译全量镜像包"]
    Build -->|Artifact| Runner["rock5b-hw<br/>Self-Hosted Runner (github 用户)"]
    Rel -->|HTTPS 下载| Runner
    Runner -->|board flash 选 1 块空闲板| Farm["Minilab 硬件农场<br/>自动挑选 1 块 FREE 板卡<br/>(5B+ / 5B-00 / 5B-01)"]
    Farm -->|Benchmark Nx 取均值| Runner
    Dev -->|just flow-bench 并行| Flow["双端并行 Flow<br/>1 块空闲真机<br/>+ 远端 QEMU (remote-qemu-host)"]
    Runner -->|Artifact| Pages["ubuntu-latest<br/>publish-pages"]
    Pages -->|合并已发布数据| Site["GitHub Pages<br/>zevorn.github.io/zvisor-cases"]
```

仓库仅保留 `main` 单分支：真机结果通过 Actions Artifact 交给云端 `publish-pages` 任务，与已发布 Pages 中的 `data/latest.json`、`data/history.json` 和 `data/logs.tar.gz` 合并后部署，硬件宿主机侧无需仓库写权限。

## 前置条件

1. 安装 `just` 与 `gh`：
   - macOS：`brew install just gh`
   - Ubuntu：`sudo apt install gh` 并按 [just 安装说明](https://github.com/casey/just#installation) 安装 `just`
2. 完成 GitHub CLI 登录：
   ```bash
   gh auth login
   gh auth status
   ```
3. 确认 `rock5b-hw` Runner 在线：
   ```bash
   just runners
   ```

## 常用 `just` 命令一览

在仓库根目录执行 `just` 查看完整分组列表：

| 命令 | 说明 |
| --- | --- |
| `just list-cases [suite]` | 列出仓库中定义的用例名（如 `just list-cases arch`） |
| `just hw-case <case> [suites] [source] [merge] [publish]` | 远端触发单个用例或通配符真机测试（默认 `source=build`，云端现编现测并合并到 Pages） |
| `just hw-cases "<cases>" [suites] [source] [merge] [publish]` | 远端触发多个空格分隔用例（默认 `source=release`，直接复用 `rock5b-latest`） |
| `just hw-suite "<suites>" [source] [merge] [publish]` | 远端批量跑一个或多个 suite（默认 `source=release`） |
| `just hw-all [merge] [publish]` | 远端触发全量 ROCK 5B+ 回归（默认 `merge=false`，整体刷新该平台结果） |
| `just hw-build [suites]` | 触发云端构建 `rock5b-build.yml`（不传参数时跑全量分片并更新 `rock5b-latest`） |
| `just hw-bench [suites] [runs] [source] [merge] [publish] [board]` | 远端触发 Benchmark 套件（自动挑选 1 块空闲板卡，每项跑 `runs=3` 次取算术均值） |
| `just farm-status` | SSH 查看硬件农场 3 块 RK3588 板卡的实时空闲状态与烧录规则 |
| `just flow-bench [suites] [runs] [board]` | **双端并行**：同时在硬件宿主机选 1 块空闲板卡跑 `runs=3` 次取均值 + 在 `remote-qemu-host` 跑远端 QEMU 模拟取均值 |
| `just flow-case <cases> [suites] [runs] [board]` | 双端并行跑指定用例（若为 Benchmark 自动跑多次取均值） |
| `just flow-suite "<suites>" [runs] [board]` | 双端并行跑指定套件（Benchmark 自动多次取均值） |
| `just flow-qemu [suites] [runs] [cases]` | 仅在远端服务器 `remote-qemu-host` 跑 QEMU 模拟（Benchmark 自动多次取均值） |
| `just flow-hw [suites] [runs] [board] [cases]` | 仅在硬件宿主机挑选 1 块空闲真机跑测试（Benchmark 自动多次取均值） |
| `just local-hw-bench [suites] [runs] [board]` | 在硬件宿主机本机挑选 1 块空闲板卡跑 Benchmark 并多次取均值 |
| `just qemu-daily` | 手动触发全量 QEMU 回归并发布 Pages |
| `just pages-rebuild` | 仅重渲染并部署 Pages 前端（复用已发布数据） |
| `just runs [limit]` | 查看仓库最近 Workflow 运行记录 |
| `just hw-runs [limit]` | 查看最近 ROCK 5B+ 真机测试运行记录 |
| `just watch [run_id]` | 实时跟踪指定运行（不传 `run_id` 时自动跟踪最新一次 `rock5b-hw-test.yml`） |
| `just log [run_id]` | 查看运行摘要与失败日志（不传 `run_id` 时查看最新一次 `rock5b-hw-test.yml`） |
| `just cancel <run_id>` | 取消指定运行 |
| `just runners` | 查看 Self-Hosted Runner 在线与忙碌状态 |
| `just release` | 查看 `rock5b-latest` Release 元信息与镜像包大小 |

## 典型操作场景

### 1. 修改代码后快速验证单个用例（云端现编 + 真机实测）

```bash
# 先查询准确用例名
just list-cases arch | grep irq_affinity

# 云端仅编译该用例并在硬件宿主机 真机执行，结果合并进现有 Pages 看板
just hw-case zvisor.arch.arm64.irq_affinity arch

# 实时跟踪执行进度
just watch
```

### 2. 直接用 `rock5b-latest` 快速重测指定用例或通配符

适合排查真机偶发问题、无需重新编译镜像的场景：

```bash
# 单个用例直接拉 release 跑
just hw-case zvisor.kernel.timer.timer kernel release

# 用通配符批量跑某类用例
just hw-cases "zvisor.arch.arm64.*" arch

# 仅跑真机验证、不更新公开 Pages
just hw-case zvisor_cases.smoke.hello_world smoke release true false
```

### 3. 批量测试指定 Suite 或全量真机回归

```bash
# 跑 smoke 与 arch 两个测试套并合并到看板
just hw-suite "smoke arch"

# 如需先刷新 rock5b-latest 预编译镜像包（17 分片全量构建）
just hw-build

# 全量真机回归并整体替换 Pages 上 rock_5b_plus/rk3588/smp 结果
just hw-all
```

### 4. 单块空闲真机 + 远端 QEMU 双端并行 Flow（Benchmark 多次取均值）

硬件测试宿主机接入了 3 块 RK3588 板卡（`radxa-rock-5b-plus-00`、`radxa-rock-5b-00`、`radxa-rock-5b-01`）。为避免独占公共硬件农场并保证对比基线一致：

- **仅占 1 块空闲板卡（`board_id=auto`）**：按 `radxa-rock-5b-plus-00 → radxa-rock-5b-00 → radxa-rock-5b-01` 顺序自动挑选**第 1 块 `FREE` 板卡**执行，其余 2 块板卡保持空闲；执行结束后或收到 `Ctrl+C` 时仅释放本次占用的会话。
- **Benchmark 默认单次执行（默认 `bench_runs=1`，可按需传参多次取均值）**：通过 `just` 执行任意命令时，脚本自动识别 Benchmark 用例，默认在该块空闲真机上运行 1 次；指定 `runs=N`（或 `--bench-runs N`）时连续运行 `N` 次并按算术平均值统计（记录 `min` / `max` / `stdev` 与单次原始日志）；非 Benchmark 用例仅运行 1 次。
- **同步在远端服务器跑 QEMU 模拟**：`just flow-bench` / `flow-case` / `flow-suite` 会通过 `scripts/run_bench_flow.py` **同时并发启动** 硬件宿主机单板真机测试与 `remote-qemu-host` 容器内 QEMU 模拟（QEMU 端第 2..N 轮自动复用 `--test-only` 避免重复编译），两端完成后自动输出真机 vs QEMU 均值汇总对比。

```bash
# 查看硬件农场板卡实时状态（只读）
just farm-status

# 双端并行：1 块空闲真机 (HW, 3x均值) + 远端 QEMU (remote-qemu-host, 3x均值)
just flow-bench
just flow-bench "el1_zvisor_bench zvisor_bench" 5
just flow-case "zvisor.zvisor_bench.vmexit" zvisor_bench 3

# 单独触发某一条腿
just flow-hw "zvisor_bench" 3          # 仅 1 块空闲真机
just flow-qemu "zvisor_bench" 3        # 仅 remote-qemu-host QEMU

# 通过 GitHub Actions 触发（同样仅占 1 块空闲板 + Benchmark 默认 3 次取均值）
just hw-bench
just hw-case zvisor.zvisor_bench.coremark zvisor_bench

# 在硬件宿主机 本机直接执行
just local-hw-case "zvisor.arch.arm64.irq_affinity" arch
just local-hw-bench "el1_zvisor_bench zvisor_bench" 3
```

## 实机超时与续跑

实机任务的总时限为 24 小时。每 25 项保存一次进度，收到终止信号后也会尝试保存。已经启动的任务沿用启动时的时限。

如果全量任务中断，在同一台 Runner 上手动启动 `rock5b-hw-test.yml`，填写原实机任务的 `resume_run_id`、原构建的 `build_run_id` 和镜像包的 `bundle_sha256`。选择 `source=release`，清空用例筛选并关闭 `merge_results`。工作流在检出代码前保留原结果。脚本核对构建、板卡、版本和用例顺序，保留已记录的通过和失败项，从下一项继续。检查点缺失或不匹配时会停止，避免从头重跑。

恢复全量任务时，`recovery` 的默认值为 `pending`，保留所有已记录的结果。`retry-and-complete` 同时复测失败项和补跑未执行项。`retry-and-complete-three-boards` 在原 ROCK 5B+ 复测失败项，把未测试的单 vCPU subsys、ztest 用例分配给两块 ROCK 5B。三块板使用同一份已校验的镜像包。看板保留镜像的构建平台，在每条详情中显示实际板卡编号。只有完整清单通过核对后，才替换网站上的实机结果。

## 定时任务时间表

| Workflow | 调度时间（UTC） | 北京时间（UTC+8） | 作用 |
| --- | --- | --- | --- |
| [`nightly.yml`](../.github/workflows/nightly.yml) | `7 14 * * *` 和 `37 15,17,20 * * *` | 每日 22:07，23:37、次日 01:37 和 04:37 补查 | 查找本轮已有的全量任务，跳过正在执行和成功的任务 |
| [`daily-pages.yml`](../.github/workflows/daily-pages.yml) | `workflow_dispatch` | 由 nightly 或手动启动 | 全量 QEMU 回归并发布 Pages，保留已有真机结果 |
| [`rock5b-build.yml`](../.github/workflows/rock5b-build.yml) | `workflow_dispatch` | 由 nightly 或手动启动 | 分片编译 ROCK 5B+ 镜像包并更新 `rock5b-latest` |
| [`rock5b-hw-test.yml`](../.github/workflows/rock5b-hw-test.yml) | `workflow_dispatch` | 全量镜像发布后自动触发 | 校验构建编号和镜像摘要，在 hardware runner 执行全量回归并更新 Pages |
