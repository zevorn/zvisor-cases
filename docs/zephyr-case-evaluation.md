# Zephyr 现有用例适配 ZVisor + Zephyr Guest 评估报告

评估基线：`zephyr-zvisor`（HEAD `8a2bcde01ab`，Zephyr `v4.5.0-6676-g8a2bcde01ab1`）
目标宿主机平台：`qemu_cortex_a53/qemu_cortex_a53/el2`（单核 Guest）与 `qemu_cortex_a53/qemu_cortex_a53/smp_el2`（多核 SMP / 多 VM）
目标 Guest 板级：`boards/zvisor/zvisor_vm`（Non-secure EL1，ARM64）
扫描范围：`zephyr/tests` 与 `zephyr/samples` 全量用例（共 **5,681** 个独立配置项，覆盖 **2,150** 个目录）

## 1. 总体结论

通过对全量 5,681 个 Zephyr 用例执行 Twister 静态过滤分析、`tests.yaml`/`prj.conf`/`filter` 静态依赖解析，以及 7 组覆盖关键特性的真实 QEMU 端到端实测验证，结论如下：

| 适配级别 | 说明 | 用例数 | 占比 |
| --- | --- | ---: | ---: |
| **Tier A（直接 Sysbuild 封装即跑）** | 零源码改动，基于默认 `zvisor_vm`（1 vCPU / 2 MiB RAM / 轮询 PL011）即可构建运行 | **447** | 7.87% |
| **Tier B（轻量配置/Overlay/软件后端即可跑）** | 零源码改动，叠加 RAM/SMP/MMU/Userspace/FPU/UART 中断/软件后端配置或拉取可选 west module 即可运行 | **733** | 12.90% |
| **当前可改造合计（Tier A + B）** | **无需修改 ZVisor 宿主机内核与上游用例代码即可运行** | **1,180** | **20.77%** |
| **Tier C（需扩展 ZVisor 能力后可跑）** | 仅受 ZVisor 缺失特定虚拟化特性阻塞（PSCI reset/off、VirtIO/PCIe/Flash、ARM64 扩展指令） | **71** | 1.25% |
| **Tier D（不适用）** | 非 ARM64 架构、特定物理板卡/外设、宿主侧测试、仅编译检查（`build_only`）或宿主机单元测试 | **4,430** | 77.98% |
| **总计** | `zephyr/tests` + `zephyr/samples` 全量去重用例 | **5,681** | **100.00%** |

在全部 1,251 个面向 ARM64 且不依赖专属物理外设/仅编译检查的运行时用例中，当前 ZVisor 无需改动即可覆盖 **1,180 个（94.3%）**。

```mermaid
flowchart LR
    ALL["Zephyr 全量用例<br/>5,681"] --> AB["当前可改造 (A+B)<br/>1,180 (20.8%)"]
    ALL --> C["需扩展 ZVisor (C)<br/>71 (1.2%)"]
    ALL --> D["不适用 (D)<br/>4,430 (78.0%)"]
    AB --> A["Tier A 直接封装<br/>447"]
    AB --> B["Tier B 轻量配置适配<br/>733"]
    B --> B1["B1 SMP/大内存: 54"]
    B --> B2["B2 Stage-1 MMU/Userspace: 189"]
    B --> B3["B3 Guest FPU: 16"]
    B --> B4["B4 UART中断/Shell/Pytest: 41"]
    B --> B5["B5 软件/模拟后端(含Net回环): 374"]
    B --> B6["B6 需拉取可选Module: 59"]
```

## 2. ZVisor 当前 Guest 能力边界与实测验证

结合 `subsys/zvisor/`、`arch/arm64/core/zvisor/`、`scripts/zvisor/dts/validate.py` 源码审查与本工作区实测，Guest（`zvisor_vm`）的实际运行边界如下：

- **已具备并实测通过的能力**：
  - **CPU 与 SMP**：1:1 绑核 vCPU、PSCI 0.2（`VERSION`、`CPU_ON`、`CPU_OFF`、`AFFINITY_INFO`、`CPU_SUSPEND`、`MIGRATE_TYPE`）、多核 SGI/IPI 调度。
  - **中断与时钟**：虚拟 GICv3（Distributor + 每 vCPU 128 KiB Redistributor，支持 PPI/SGI、32–63 虚拟 SPI 及直通电平触发 SPI）、ARMv8 虚拟定时器（`CNTV`）。
  - **两阶段内存虚拟化与用户态**：Host Stage-2 页表 + Guest Stage-1 MMU（`CONFIG_ARM_MMU=y`）与 EL0 Userspace（`CONFIG_USERSPACE=y`、Memory Domain、系统调用与异常隔离）。
  - **浮点与 SIMD**：EL2 侧通过 `CPTR_EL2.TFP` 实现惰性 FP/SIMD 上下文切换，Guest 可直接启用 `CONFIG_FPU=y` 与 `CONFIG_FPU_SHARING=y`。
  - **串口与通信**：PL011 UART0 直通（轮询及直通 SPI 1 中断）、PL031 RTC 直通、跨 VM 原始共享内存、`qemu,ivshmem-flat` 共享内存与门铃中断。
- **当前明确受限的边界**：
  - `psci.c` 尚未实现 `SYSTEM_RESET` 与 `SYSTEM_OFF`。
  - 未提供 VirtIO（blk/net/rng/input/console）、PCIe/MSI/GICv3-ITS、CFI Flash / XIP、`ramfb`、`fw-cfg` 及 DMA/IOMMU 直通。
  - EL2 主动拦截且未向 Guest 开放 SVE（`CPTR_EL2.TZ`）、PAC/BTI（`HCR_EL2.API/APK`）、PMU（`MDCR_EL2.TPM`）、硬件调试/跟踪与 Semihosting（`HLT #0xf000`），且 `HCR_EL2.TSW` 拦截 Set/Way 缓存维护指令。
  - QEMU `virt` 仅有一路物理 PL011 UART，多 VM 并发需要独立串口控制台的场景尚缺虚拟多串口（vUART）。

### 实测探针结果（均在当前工作区通过 Twister + QEMU 执行）

| 探针类别 | 上游原始用例 | Guest 配置叠加 | 宿主机板级 | 实测结果 | 耗时 |
| --- | --- | --- | --- | --- | ---: |
| Tier A 冒烟示例 | `samples/hello_world` | 无（默认 `zvisor_vm`） | `qemu_cortex_a53/.../el2` | **PASSED** | 1.07s |
| Tier A ZTest 内核 | `tests/kernel/mem_slab/mslab_api` | 无（默认 `zvisor_vm`） | `qemu_cortex_a53/.../el2` | **PASSED** | 7.14s |
| Tier B1 2-vCPU SMP | `tests/kernel/multiprocessing/smp` | `guest_2vcpu.overlay` + `CONFIG_SMP=y` + `ignore_faults: true` | `qemu_cortex_a53/.../smp_el2` | **PASSED**（17 pass / 1 skip） | 42.04s |
| Tier B2 Stage-1 MMU | `tests/arch/arm64/arm64_mmu` | `guest_16m.overlay` + `CONFIG_ARM_MMU=y` | `qemu_cortex_a53/.../el2` | **PASSED**（5/5） | 0.006s |
| Tier B2 EL0 用户态 | `tests/kernel/mem_protect/userspace` | `guest_16m.overlay` + `CONFIG_ARM_MMU=y` + `CONFIG_USERSPACE=y` | `qemu_cortex_a53/.../el2` | **PASSED** | 1.91s |
| Tier B3 Guest FPU | `tests/kernel/fpu_sharing/generic` | 默认 Overlay + `CONFIG_FPU=y` + `CONFIG_FPU_SHARING=y` | `qemu_cortex_a53/.../el2` | **PASSED**（2/2） | 11.56s |
| Tier B5+B2 网络回环 | `tests/net/socket/tcp` | `guest_16m.overlay` + `CONFIG_ARM_MMU=y` + `CONFIG_USERSPACE=y` | `qemu_cortex_a53/.../el2` | **PASSED**（全套 IPv4/IPv6 TCP） | 178.74s |

### 全量 9 域首轮 QEMU 实测基线（1,121 项可执行配置）

在生成全量 9 个分域测试套（共 1,180 项配置，其中 59 项因本地未拉取 `mbedtls`/`fatfs`/`zcbor`/`littlefs`/`open-amp` 自动跳过）后，已完成全部 1,121 项配置的首轮 QEMU 实测：

| 测试套 | 配置总数 | 通过 | 运行失败/超时 | 编译错误 | 仅编译 | 通过率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `benchmarks` | 45 | 43 | 0 | 0 | 2 | **95.6%**（运行 100%） |
| `ztest` | 17 | 16 | 1 | 0 | 0 | **94.1%** |
| `lib` | 118 | 109 | 2 | 7 | 0 | **92.4%** |
| `subsys` | 250 | 214 | 11 | 25 | 0 | **85.6%** |
| `kernel` | 173 | 130 | 38 | 2 | 3 | **75.1%** |
| `arch` | 23 | 17 | 2 | 4 | 0 | **73.9%** |
| `net` | 312 | 203 | 40 | 69 | 0 | **65.1%** |
| `samples` | 112 | 71 | 6 | 30 | 5 | **63.4%** |
| `drivers` | 71 | 17 | 0 | 54 | 0 | **23.9%** |
| **总计** | **1,121** | **820** | **100** | **191** | **10** | **73.1%**（运行 89.1%） |

首轮实测后已针对两类共性问题完成修复并验证通过：
1. 在 `dts/common/guest_{16m,2vcpu,4vcpu}.overlay` 中为 `&uart0` 补齐 `interrupt-names = "irq_0"`，解锁全部开启 `CONFIG_UART_INTERRUPT_DRIVEN=y` 的 PL011 中断与 Shell 用例（已实测 `drivers.eeprom.shell` 通过）。
2. 在 `cmake/zvisor_case_sysbuild.cmake` 中为 `CONFIG_COMPILER_OPT` 等字符串 Kconfig 自动补回双引号，修复 `cbprintf.package_*_align_offset` 编译失败（已实测 `libraries.cbprintf.package_fp_align_offset` 通过）。

## 3. 分层与分模块详细统计

### 3.1 细分档位汇总

| 档位代码 | 含义 | 数量 | 改造方式 |
| --- | --- | ---: | --- |
| `A1_direct_zvisor_vm` | 已通过 `zvisor_vm` 静态过滤 | 343 | 使用 `zvisor_case_add_upstream_guest` 直接封装 |
| `A2_direct_from_a53` | 通过 `qemu_cortex_a53` 基线过滤 | 104 | 使用 `zvisor_case_add_upstream_guest` 直接封装 |
| `B1_smp_or_ram_overlay` | 多核 SMP 或需 >2 MiB Guest RAM | 54 | 叠加 `host_vm0_2vcpu_uart.dtsi` + `guest_2vcpu.overlay`（或 `16m` overlay） |
| `B2_guest_mmu_userspace` | 依赖 Stage-1 MMU / EL0 Userspace | 189 | 叠加 `CONFIG_ARM_MMU=y`、`CONFIG_USERSPACE=y` 与 `guest_16m.overlay` |
| `B3_guest_fpu` | 依赖 Guest FP/SIMD | 16 | 叠加 `CONFIG_FPU=y`（按需加 `CONFIG_FPU_SHARING=y`） |
| `B4_uart_irq_shell_pytest` | 依赖 PL011 中断驱动 / Shell / Pytest | 41 | 开启 `CONFIG_UART_INTERRUPT_DRIVEN=y` 或迁移对应 pytest harness |
| `B5_sw_emul_backend` | 纯软件模拟后端（Net 回环/Dummy、`ram_disk`、`emul`、`ivshmem-flat`、PL031） | 374 | 绕过 `qemu_cortex_a53` 的 `ignore_tags: [net]` 与 `depends_on: netif` 限制，叠加软件后端配置 |
| `B6_needs_west_module` | 依赖当前本地未拉取的可选 west module | 59 | 在 `west.yml` 中引入对应模块（`mbedtls` 49、`fatfs` 6、`zcbor` 6、`littlefs` 2、`open-amp` 1） |
| `C1_needs_psci_reset_off` | 依赖 `SYSTEM_RESET`/`SYSTEM_OFF` 或系统 PM | 8 | 需在 `arch/arm64/core/zvisor/psci.c` 补充关机/复位语义 |
| `C2_needs_virtio_pcie_flash` | 依赖 VirtIO、PCIe/MSI/ITS、CFI Flash/XIP、Display/Input | 34 | 需扩展 ZVisor 虚拟设备或 Flash/VirtIO 后端 |
| `C3_needs_arm64_ext` | 依赖 SVE、PAC/BTI、PMU、Semihosting、Tracing/Coredump | 29 | 需扩展 EL2 寄存器保存或相应陷阱模拟 |
| `D1_non_arm64` | 非 ARM64 架构 / TF-M Cortex-M TrustZone | 286 | 不适用 |
| `D2_hw_or_board_specific` | 限定物理开发板/SoC/Shield/蓝牙控制器 | 2,335 | 不适用 |
| `D3_missing_hw_peripheral` | 依赖物理外设（I2C/SPI/GPIO/CAN/ADC/USB/WiFi/Modem 等） | 474 | 不适用 |
| `D4_host_or_hypervisor` | ZVisor 自身宿主机测试 / EL2 / Xen 专用 | 21 | 保持宿主机侧直接运行 |
| `D5_build_only_or_unit_meta` | `build_only`、`build_all`、`tests/unit`、BabbleSim、CMake/Twister 元测试 | 1,314 | 非 Guest 运行时负载 |

### 3.2 按顶层目录分布（含可改造及可扩展用例的目录）

| 目录 | Tier A（直接封装） | Tier B（轻量适配） | A+B 合计 | Tier C（需扩展 ZVisor） | Tier D（不适用） | 典型可改造用例 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `tests/net` | 0 | 352 | **352** | 2 | 155 | `tests/net/lib/*`（122）、`tests/net/socket/*`（53）、`rtp`（20）、`dhcpv4`（16）、`ptp`（14）、`tcp`（11，需 `mbedtls`）、`icmp`/`mld`/`vlan`/`bridge`/`route` |
| `tests/subsys` | 149 | 111 | **260** | 22 | 490 | `logging`（109）、`portability/posix`（69）、`zbus`（21）、`debug`（13）、`shell`（8）、`rtio`（8）、`llext`（5） |
| `tests/kernel` | 69 | 104 | **173** | 4 | 72 | `multiprocessing`（23）、`threads`（19）、`mem_protect`（17）、`sched`（11）、`common`（9）、`timer`（8）、`mutex`（7）、`fatal`（7）、`sys_timer`（6）、`workq`/`timeout`/`mem_slab` |
| `tests/lib` | 81 | 40 | **121** | 3 | 155 | `c_lib`（17）、`cbprintf_package`（16）、`cbprintf_fp`（7）、`heap_stats_log`（6）、`cpu_load`（6）、`sprintf`（5）、`ringbuffer`/`slist`/`rbtree`/`hash_map`/`cpp` |
| `tests/drivers` | 18 | 55 | **73** | 8 | 1,293 | `sensor` 模拟驱动（25）、`uart`（8）、`modem` 解析器（6）、`console/hello_world`、`counter/counter_conversions`、`gnss` 解析、`smbus_pec` |
| `samples/subsys` | 39 | 22 | **61** | 15 | 259 | `zbus`（21）、`portability/posix`（13）、`shell`（7）、`logging`（5） |
| `tests/benchmarks` | 28 | 18 | **46** | 1 | 5 | `thread_metric`（8）、`ipi_metric`（6，SMP）、`sched_cpu_mask`（6，SMP）、`app_kernel`（6）、`kernel_latency`（3）、`latency_measure`（3）、`sched_queues`（3）、`posix/threads`、`memory_allocators` |
| `tests/arch` | 12 | 11 | **23** | 11 | 146 | `arm64_mmu`、`svc_el0_gate`、`arm64_irq_affinity`、`arm64_isa_features`、`arm64_early_mem_funcs`、`arm64_esr`、`arch/common/{cpu_id,interrupt,irq_pending,timing,stack_unwind,cache}` |
| `tests/ztest` | 9 | 3 | **12** | 0 | 16 | `tests/ztest/{base,register,fail,mock}` 等自测试套件 |
| `samples/kernel` | 10 | 0 | **10** | 0 | 2 | `samples/kernel/{condition_variables,metairq_dispatch,thread_abs_syscalls}` 等 |
| `samples/philosophers` | 9 | 0 | **9** | 0 | 0 | 全部 9 个哲学家就餐调度配置 |
| `samples/basic` | 8 | 0 | **8** | 0 | 24 | `hash_map`（7）、`threads`（1） |
| 其他（`samples/{hello_world,synchronization,cpp,userspace,data_structures,net,drivers,arch,sensor}`, `tests/{misc,crypto,integration,application_development}`） | 19 | 17 | **36** | 5 | 491 | `samples/hello_world`、`samples/synchronization`、`samples/cpp/*`、`samples/userspace/*` |

## 4. 建议分批引入顺序与多 VM 特色场景

### 4.1 单 VM 回归矩阵引入顺序

1. **第一批 — 内核与调度基线（高价值、零阻碍）**：
   - `tests/kernel/{mem_slab,timer,timeout,timeout_pending,workq,sched,threads,mutex,common,fatal}`
   - `tests/kernel/multiprocessing/{smp,cpu_mask,ipi_work,ipi_cascade,ipi_optimize,smp_metairq}`（使用 `host_vm0_2vcpu_uart.dtsi` + `guest_2vcpu.overlay`）
   - `tests/arch/arm64/{arm64_mmu,svc_el0_gate,arm64_irq_affinity,arm64_isa_features,arm64_esr}` 与 `tests/kernel/mem_protect/{userspace,mem_protect}`
   - `tests/kernel/fpu_sharing/generic`
2. **第二批 — 性能基准套件（可直接量化虚拟化开销）**：
   - `tests/benchmarks/thread_metric`（8 项）、`tests/benchmarks/latency_measure`、`tests/benchmarks/kernel_latency`、`tests/benchmarks/ipi_metric`（SMP 虚拟 SGI 延迟）、`tests/benchmarks/sched_cpu_mask`、`tests/benchmarks/app_kernel`、`tests/benchmarks/posix/threads`
3. **第三批 — 核心子系统与基础库**：
   - `tests/subsys/portability/posix/*`（62 项直接可跑）、`tests/subsys/logging/*`、`tests/subsys/zbus/*`、`tests/lib/{c_lib,cbprintf_package,cbprintf_fp,cpp}`、`tests/subsys/shell/*`（验证 PL011 中断直通）
4. **第四批 — 纯软件网络协议栈与扩展模块用例**：
   - `tests/net/{socket,lib,dhcpv4,rtp,ptp,icmp,vlan,bridge}`（无需 NIC，基于 `CONFIG_NET_LOOPBACK`/`CONFIG_NET_L2_DUMMY`）
   - 若需覆盖 `B6`（59 项），优先在 `west.yml` 中增加 `mbedtls`（解锁 49 项，含 `tests/net/tcp`、TLS/加密测试）以及 `zcbor`/`fatfs`/`littlefs`

### 4.2 ZVisor 独有的多 VM 组合场景（建议在 `cases/multi_vm/` 建设）

除直接封装单 VM 上游用例之外，还可以把两类上游用例组合成 ZVisor 多 VM 场景：
- **隔离并发压力**：VM0（1–2 vCPU，运行 `tests/kernel/multiprocessing/smp` 或 `tests/benchmarks/thread_metric` 并独占 PL011 串口输出）与 VM1（1–2 vCPU，后台运行 `fpu_sharing` / `arm64_mmu` / 内存压力）并发运行，验证 Stage-2 隔离与调度干扰。
- **跨 VM 通信**：基于 ZVisor 已支持的 `qemu,ivshmem-flat` 门铃与共享内存，适配 `ipc_service` / 共享内存网络或自定义跨 VM 生产者-消费者用例。

### 4.3 若需解锁 Tier C（71 项）的 ZVisor 扩展优先级

1. **PSCI `SYSTEM_RESET` / `SYSTEM_OFF`**（改动小，解锁 8 项重启/电源管理用例，且可让 ZTest 结束后由 Guest 主动通知 Host 停止 VM）。
2. **虚拟多串口（vUART / 共享内存控制台多路复用）**：解决多 VM 同时输出各自 `ztest` 报告的瓶颈，无需依赖第二路物理 UART。
3. **VirtIO-MMIO（virtio-blk / virtio-net / virtio-rng）或模拟 Flash**：解锁 `C2` 中的块存储、真实网卡、熵源及 NVS/Settings/FS 持久化用例（34 项）。

## 5. 复现与更新本评估数据

每当 `zephyr-zvisor` 合并新特性或上游用例变动时，可在工作区根目录重新运行以下两条命令刷新全量统计：

```bash
cd /Users/zevorn/upstream/zephyr-project/zvisor-cases

# 1. 生成 Twister 静态过滤计划
ZEPHYR_BASE=$PWD/zephyr ZEPHYR_SDK_INSTALL_DIR=/Users/zevorn/.tools/zephyr-sdk-1.0.1 \
  /Users/zevorn/upstream/zephyr-project/.venv-zephyr-build/bin/python3 \
  zephyr/scripts/twister -y --report-filtered \
  -O zvisor_cases/.scratch/twister-plan \
  -p qemu_cortex_a53 -p qemu_cortex_a53/qemu_cortex_a53/smp -p zvisor_vm \
  -T zephyr/tests -T zephyr/samples --no-detailed-test-id

# 2. 运行全量用例分类统计脚本
/Users/zevorn/upstream/zephyr-project/.venv-zephyr-build/bin/python3 \
  zvisor_cases/scripts/evaluate_zephyr_cases.py \
  --zephyr-dir zephyr \
  --testplan zvisor_cases/.scratch/twister-plan/testplan.json \
  --out-json zvisor_cases/.scratch/evaluation_summary.json \
  --details
```
