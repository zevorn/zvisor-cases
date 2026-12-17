# zvisor-cases

<p align="center">
  <strong>面向 Zephyr AArch64 EL2 的 ZVisor 树外回归测试集与每日看板</strong>
</p>

<p align="center">
  <a href="https://github.com/zevorn/zvisor-cases/actions/workflows/daily-pages.yml">
    <img src="https://github.com/zevorn/zvisor-cases/actions/workflows/daily-pages.yml/badge.svg" alt="Daily Regression &amp; GitHub Pages" />
  </a>
  <a href="https://github.com/zevorn/zvisor-cases/actions/workflows/pr-ci.yml">
    <img src="https://github.com/zevorn/zvisor-cases/actions/workflows/pr-ci.yml/badge.svg" alt="PR Verification" />
  </a>
  <a href="https://zevorn.github.io/zvisor-cases/?lang=zh">
    <img src="https://img.shields.io/badge/Dashboard-GitHub%20Pages-0969da?logo=githubpages&amp;logoColor=white" alt="每日回归看板" />
  </a>
  <a href="https://github.com/processmission/zephyr/tree/zvisor">
    <img src="https://img.shields.io/badge/Zephyr-zvisor%20branch-7829d1?logo=zephyr&amp;logoColor=white" alt="processmission/zephyr@zvisor" />
  </a>
  <a href="https://www.apache.org/licenses/LICENSE-2.0">
    <img src="https://img.shields.io/badge/License-Apache--2.0-3fb950" alt="License Apache-2.0" />
  </a>
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong> · <a href="https://zevorn.github.io/zvisor-cases/?lang=zh">在线看板</a> · <a href="docs/zephyr-case-evaluation.md">全量用例评估报告</a>
</p>

---

**zvisor-cases** 是面向 [processmission/zephyr（`zvisor` 分支）](https://github.com/processmission/zephyr/tree/zvisor) 的 Zephyr 树外（out-of-tree）模块与 Sysbuild 回归测试框架。它无需修改上游 Zephyr 测试源码，直接将上游 `tests/`、`samples/` 与 `benchmarks/` 封装为 `zvisor_vm` Guest 镜像，通过 Twister 在 QEMU AArch64 SMP EL2（`qemu_cortex_a53/smp_el2`）上自动构建与运行，并每日发布静态回归看板至 GitHub Pages。

## 整体架构

```mermaid
flowchart LR
    U["上游 Zephyr<br/>tests / samples / benchmarks"] --> S["Sysbuild 封装层<br/>zvisor_case_sysbuild.cmake"]
    P["Guest 配置档<br/>1/2/4 vCPU · MMU · Userspace · FPU · UART IRQ"] --> S
    H["极简 ZVisor 宿主机<br/>qemu_cortex_a53/smp_el2"] --> S
    S --> T["Twister + QEMU AArch64 EL2<br/>17 路并行 CI 分片 + ccache"]
    T --> R["twister.json 报告"]
    R --> D["GitHub Pages 静态看板<br/>近 30 日趋势 · 分域统计 · 中英双语"]
```

## 核心特性

- **零侵入封装上游用例**：通过 [`cmake/zvisor_case_sysbuild.cmake`](cmake/zvisor_case_sysbuild.cmake) 中的参数化 Sysbuild 宏直接引用上游 `tests/`、`samples/` 与 `benchmarks/`。
- **动态 West 清单**：[`west.yml`](west.yml) 动态跟踪 `processmission/zephyr@zvisor` 分支，并通过 `name-allowlist` 自动导入所需软件模块，不写死提交哈希。
- **静态核分配**。Host 使用 Zephyr SMP 和 `CONFIG_SCHED_CPU_MASK_PIN_ONLY=y`。大多数套件将 CPU0 留给 Host。`host_cpu0_handoff` 和 `host_service_conflict` 将 CPU0 分配给 Guest。`zvisor_cases.multi_vm.independent_restart` 检查两台 VM 轮流停止和重启时，另一台能否继续运行。
- **全核分配**。`all_cpus` 套件不启动 Host Shell 或观察线程。VM0 在 CPU0 持续计算，检查 VM1 定时唤醒、通过 PSCI 复位、再次唤醒的全过程，成功后由 VM0 通过直通串口输出 `ALL_CPUS_PASS`。`vm_isolation_reset` 让 VM1 使用原生 WFI，`trapped_wfi_reset` 则由 EL2 处理等待。
- **板卡覆盖**。QEMU 为两台 VM 各分配一个核。ROCK 5B+ 将四个 Cortex-A55 和三个 Cortex-A76 分给 VM0，最后一个 Cortex-A76 分给 VM1。VM0 检查每个次级 vCPU 的身份和复位期间的执行进度。
- **分层缓存加速 CI**：采用 17 路均衡矩阵分片，结合静态 `ccache 4.14.4`（按分片持久化编译缓存）、Python 虚拟环境缓存、`west` 模块目录缓存以及 Zephyr SDK `1.0.1` 缓存。
- **中英双语在线看板**：部署于 [zevorn.github.io/zvisor-cases](https://zevorn.github.io/zvisor-cases/?lang=zh)，提供中英文即时切换、近 30 日通过率趋势图、可点击筛选的分域汇总及全量用例明细检索。

## 分域测试套

| 测试套 | 目录 | 覆盖范围 | 目标宿主机平台 |
| --- | --- | --- | --- |
| `arch` | [`suites/arch`](suites/arch) | ARM64 架构、异常与底层原语测试 | `smp_el2`, `rock_5b_plus` |
| `benchmarks` | [`suites/benchmarks`](suites/benchmarks) | 内核、延迟、数据结构与 IPI 性能基准 | `smp_el2`, `rock_5b_plus` |
| `drivers` | [`suites/drivers`](suites/drivers) | 虚拟与模拟驱动（UART、Flash 模拟器、熵源等） | `smp_el2`, `rock_5b_plus` |
| `kernel` | [`suites/kernel`](suites/kernel) | 调度器、定时器、IPC、内存保护、SMP 与用户态 | `smp_el2`, `rock_5b_plus` |
| `lib` | [`suites/lib`](suites/lib) | C 标准库、密码学、JSON、CBOR、数据结构与基础库 | `smp_el2`, `rock_5b_plus` |
| `net` | [`suites/net`](suites/net) | IPv4/IPv6、TCP/UDP、HTTP/TLS、DNS、CoAP 与回环网络 | `smp_el2`, `rock_5b_plus` |
| `samples` | [`suites/samples`](suites/samples) | 上游 Zephyr 示例（Shell、日志、pytest、SMP 等） | `smp_el2`, `rock_5b_plus` |
| `subsys` | [`suites/subsys`](suites/subsys) | 日志、Shell、Settings、文件系统、IPC、追踪与 Coredump | `smp_el2`, `rock_5b_plus` |
| `ztest` | [`suites/ztest`](suites/ztest) | ZTest 测试框架自测 | `smp_el2`, `rock_5b_plus` |

## 仓库目录

| 路径 | 说明 |
| --- | --- |
| [`.github/actions/setup-zvisor-env/`](.github/actions/setup-zvisor-env/) | 复用 CI 环境 Action：拉取 `processmission/zephyr@zvisor`，缓存 Python 虚拟环境、`west` 模块、Zephyr SDK `1.0.1` 与静态 `ccache 4.14.4` |
| [`.github/workflows/pr-ci.yml`](.github/workflows/pr-ci.yml) | PR 门禁工作流：先执行 `hello_world` 冒烟测试，随后运行 17 路分片回归并生成 Job Summary |
| [`.github/workflows/nightly.yml`](.github/workflows/nightly.yml) | 北京时间 22:07 启动 QEMU 和 ROCK 5B+ 全量构建，23:37、次日 01:37 和 04:37 检查并补跑缺失的任务。 |
| [`.github/workflows/daily-pages.yml`](.github/workflows/daily-pages.yml) | 执行 QEMU 全量回归，发布 GitHub Pages 时保留已有真机结果。 |
| [`.github/workflows/rock5b-build.yml`](.github/workflows/rock5b-build.yml) | 17 路分片云端编译 `rock_5b_plus/rk3588/smp` 镜像包并发布至滚动 Release `rock5b-latest` |
| [`.github/workflows/rock5b-hw-test.yml`](.github/workflows/rock5b-hw-test.yml) | 每日与手动在 `ulan-rock5b` Runner 执行 ROCK 5B+ 真机测试并直接合并发布至 GitHub Pages |
| [`justfile`](justfile) | 基于 `just` + `gh` 封装的本地快速命令（单用例、批量、日志、Runner 查询与本机运行） |
| [`docs/`](docs/README.md) | 操作手册（[`ci-and-just-guide.md`](docs/ci-and-just-guide.md)、[`rock5b-runner-setup.md`](docs/rock5b-runner-setup.md)）与基线评估报告 |
| [`west.yml`](west.yml) | West 清单，动态引入 `processmission/zephyr@zvisor` 与软件模块 |
| [`zephyr/module.yml`](zephyr/module.yml) | Zephyr 树外模块声明（`dts_root: .`） |
| [`cmake/zvisor_case_sysbuild.cmake`](cmake/zvisor_case_sysbuild.cmake) | 上游 Guest 用例参数化 Sysbuild 封装宏 |
| [`conf/`](conf/) | 可复用 Guest Kconfig 片段（MMU、Userspace、FPU、SMP、UART IRQ、QEMU 时钟） |
| [`dts/common/`](dts/common/) | 宿主机与 Guest 通用 DTS 模板（1/2/4 vCPU、16 MiB RAM、PL011 直通、模拟 Flash） |
| [`host/`](host/) | 极简 ZVisor 宿主机入口与基础配置 |
| [`cases/smoke/hello_world/`](cases/smoke/hello_world/) | 独立冒烟用例（封装 `samples/hello_world`） |
| [`cases/arm64_el2/`](cases/arm64_el2/) | 独立 EL2 内核测试，覆盖各核启动、定时器、异常、跨核 TLB 刷新及 FP/SIMD 迁移 · [测试矩阵与复现](docs/arm64-el2.md) |
| [`cases/arm64_virt/`](cases/arm64_virt/) | Guest 等待与唤醒、寄存器及内存隔离、PSCI、vGIC 和 Host 线程绑核冲突 · [测试矩阵与复现](docs/arm64-el2.md) |
| [`cases/multi_vm/`](cases/multi_vm/) | 宿主机 ZTest 控制的双 VM ivshmem 门铃通信、Stage-2 隔离/定时抖动与独立重启测试（宿主机留 CPU0，双 VM 在从核） |
| [`cases/all_cpus/`](cases/all_cpus/) | 全核分配双 VM 回归（QEMU 1+1 核，ROCK 5B+ 7+1 核）：VM0 在 CPU0 持续忙算，VM1 在自身 CPU 上经虚拟定时唤醒并执行 PSCI `SYSTEM_RESET` |
| [`suites/`](suites/) | 自动生成的 9 域测试套（共 1,072 项配置） |
| [`scripts/`](scripts/) | 用例评估、测试套生成、Twister 汇总、CI 摘要与 Pages 静态站点生成脚本 |
| [`docs/zephyr-case-evaluation.md`](docs/zephyr-case-evaluation.md) | 上游全量用例评估与实测基线报告 |

## 快速开始

### 1. 初始化独立 West 工作区

```bash
mkdir zvisor-workspace && cd zvisor-workspace
west init -m https://github.com/zevorn/zvisor-cases.git --mr main
west update --narrow -o=--depth=1
```

### 2. 运行冒烟用例与分域测试套

```bash
export ZEPHYR_BASE=$PWD/zephyr

# 运行 hello_world 冒烟用例与双核全分配回归
python3 zephyr/scripts/twister -v \
  -O twister-smoke \
  -p qemu_cortex_a53/qemu_cortex_a53/smp_el2 \
  -T zvisor_cases/cases/smoke/hello_world

python3 zephyr/scripts/twister -v \
  -O twister-all-cpus \
  -p qemu_cortex_a53/qemu_cortex_a53/smp_el2 \
  -T zvisor_cases/cases/all_cpus

# 运行单个分域测试套（例如 kernel 或 benchmarks）
python3 zephyr/scripts/twister -j "$(nproc)" \
  -O twister-kernel \
  -p qemu_cortex_a53/qemu_cortex_a53/smp_el2 \
  -T zvisor_cases/suites/kernel \
  --no-detailed-test-id

# 运行全量 9 个分域测试套
python3 zephyr/scripts/twister -j "$(nproc)" \
  -O twister-all \
  -p qemu_cortex_a53/qemu_cortex_a53/smp_el2 \
  -T zvisor_cases/suites \
  --no-detailed-test-id
```

## CI 与 GitHub Pages

- **PR 自动验证（[`pr-ci.yml`](.github/workflows/pr-ci.yml)）**：先运行 `cases/smoke/hello_world`、`cases/arm64_el2`、`cases/arm64_virt`、`cases/multi_vm` 与 `cases/all_cpus` 门禁，随后按 17 路矩阵并行跑完 9 域测试套，与每日回归共享 `ccache` 命名空间，并在 Job Summary 汇总结果。
- [每日回归](.github/workflows/nightly.yml) 为两个平台选定同一份 `processmission/zephyr@zvisor` 提交。[QEMU 工作流](.github/workflows/daily-pages.yml) 汇总 Twister 结果并发布 GitHub Pages。以下命令单独执行 QEMU 回归或刷新页面。

```bash
# 全量回归并更新看板
gh workflow run daily-pages.yml -R zevorn/zvisor-cases

# 仅重渲染并部署看板界面（复用已发布数据）
gh workflow run daily-pages.yml -R zevorn/zvisor-cases -f pages_only=true
```

## Radxa ROCK 5B+ 真机运行与看板同步

`zvisor-cases` 支持在 Radxa ROCK 5B+（`rock_5b_plus/rk3588/smp`）上以 EL2 Hypervisor 形态运行 Guest 用例（通过直通 RK3588 `uart2` NS16550 串口 1500000 bps 输出），并配合 `ulan` 宿主机 `minilab` 与 GitHub Actions Self-Hosted Runner 自动完成烧录、测试与 Pages 合并发布（仓库仅保留 `main` 单分支）：

- **云端构建镜像包（[`rock5b-build.yml`](.github/workflows/rock5b-build.yml)）**：使用 [`scripts/build_rock5b_bundle.py`](scripts/build_rock5b_bundle.py) 按 17 路分片编译 `rock_5b_plus/rk3588/smp` sysbuild 镜像与 `manifest.json`，打包为 `zvisor-rock5b-bundle.tar.gz` 发布至滚动 Release `rock5b-latest`。
- **远端真机回归与单用例测试（[`rock5b-hw-test.yml`](.github/workflows/rock5b-hw-test.yml)）**：在 `ulan` 的专用低权限 `github` 用户 Runner（`ulan-rock5b`，纯出站 HTTPS）上执行，结果通过 Artifact 交由云端 `publish-pages` 任务直接合并进 GitHub Pages。
- **使用 `just` 快速操作**（完整手册见 [`docs/ci-and-just-guide.md`](docs/ci-and-just-guide.md) 与 [`docs/rock5b-runner-setup.md`](docs/rock5b-runner-setup.md)）：

```bash
# 查看所有封装命令
just

# 云端现编并真机测试单个用例，结果合并至 GitHub Pages
just hw-case zvisor.arch.arm64.irq_affinity arch

# 直接使用 rock5b-latest 批量测试指定 suite
just hw-suite "smoke arch"

# 实时查看真机测试进度与 Runner 状态
just watch
just runners
```

## 许可证

采用 [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) 开源许可协议。
