# zvisor-cases

面向 [zevorn/zephyr](https://github.com/zevorn/zephyr/tree/zvisor)（`zvisor` 分支）的 Zephyr 树外（out-of-tree）模块与回归用例集，用于在不修改上游 Zephyr 用例源码的前提下，通过 Sysbuild 将现有 `tests/`、`samples/` 与 `benchmarks/` 封装为 `zvisor_vm` Guest，在 QEMU AArch64 EL2 宿主机上自动化构建、跑测与每日看板发布。

- 每日回归看板（GitHub Pages）：<https://zevorn.github.io/zvisor-cases/>
- 全量用例评估与实测基线报告：[docs/zephyr-case-evaluation.md](docs/zephyr-case-evaluation.md)

## 目录结构

```text
zvisor_cases/
├── .github/
│   ├── actions/setup-zvisor-env/   # CI 复用环境安装（west + zevorn/zephyr@zvisor + SDK 1.0.1 + QEMU）
│   └── workflows/
│       ├── pr-ci.yml               # PR 触发冒烟门禁与 9 域并行回归
│       └── daily-pages.yml         # 每日定时全量回归并发布 GitHub Pages 静态看板
├── west.yml                        # West manifest（引入 zevorn/zephyr@zvisor 与基础模块）
├── zephyr/module.yml               # Zephyr 树外模块声明（dts_root: .）
├── cmake/
│   └── zvisor_case_sysbuild.cmake  # 参数化 Sysbuild 封装宏
├── conf/                           # Guest 特性 Kconfig 片段（MMU/Userspace/FPU/SMP/UART IRQ）
├── dts/common/                     # 宿主机与 Guest 通用 DTS 模板（1/2/4 vCPU、16 MiB RAM、PL011 直通）
├── host/                           # 通用极简宿主机入口与基础配置
├── cases/smoke/hello_world/        # 独立冒烟用例（封装 samples/hello_world）
├── suites/                         # 按域组织的 Tier A + Tier B 全量测试套（共 1,180 项配置）
│   ├── arch/
│   ├── benchmarks/
│   ├── drivers/
│   ├── kernel/
│   ├── lib/
│   ├── net/
│   ├── samples/
│   ├── subsys/
│   └── ztest/
├── scripts/
│   ├── evaluate_zephyr_cases.py    # 全量 Zephyr 用例静态评估脚本
│   ├── generate_suites.py          # 从评估结果生成分域 suites/ 测试套
│   ├── analyze_twister_runs.py     # 本地多批 twister.json 汇总工具
│   ├── summarize_ci.py             # GitHub Actions Job Summary 汇总脚本
│   └── build_pages.py              # GitHub Pages 静态回归看板生成器
└── docs/
    └── zephyr-case-evaluation.md   # 全量 5,681 项用例评估与首轮 1,121 项实测报告
```

## 快速开始

### 初始化独立 West Workspace

```bash
mkdir zvisor-workspace && cd zvisor-workspace
west init -m https://github.com/zevorn/zvisor-cases.git --mr main
west update --narrow -o=--depth=1
```

### 运行冒烟用例与分域测试套

```bash
export ZEPHYR_BASE=$PWD/zephyr

# 1. 运行 hello_world 冒烟用例
python3 zephyr/scripts/twister -v \
  -O twister-smoke \
  -p qemu_cortex_a53/qemu_cortex_a53/el2 \
  -T zvisor_cases/cases/smoke/hello_world

# 2. 运行单个分域测试套（例如 benchmarks 或 kernel）
python3 zephyr/scripts/twister -j "$(nproc)" \
  -O twister-benchmarks \
  -p qemu_cortex_a53/qemu_cortex_a53/el2 \
  -p qemu_cortex_a53/qemu_cortex_a53/smp_el2 \
  -T zvisor_cases/suites/benchmarks \
  --no-detailed-test-id

# 3. 运行全量 9 个分域测试套
python3 zephyr/scripts/twister -j "$(nproc)" \
  -O twister-all \
  -p qemu_cortex_a53/qemu_cortex_a53/el2 \
  -p qemu_cortex_a53/qemu_cortex_a53/smp_el2 \
  -T zvisor_cases/suites \
  --no-detailed-test-id
```

## GitHub Actions 与每日 GitHub Pages 看板

- **PR 自动验证（[pr-ci.yml](.github/workflows/pr-ci.yml)）**：每次向 `main` 提交 PR 时，先运行 `cases/smoke/hello_world` 冒烟门禁，随后按 11 个并行矩阵分片运行全部 9 个分域测试套，并在 Job Summary 输出汇总表与报告产物。
- **每日定时回归与 Pages 发布（[daily-pages.yml](.github/workflows/daily-pages.yml)）**：每天 UTC 18:00（北京时间 02:00）自动拉取 `zevorn/zephyr` 的 `zvisor` 分支最新提交，全量运行 9 域测试套，汇总生成静态 HTML 看板（包含总览指标、近 30 日通过率趋势图、分域分布及可检索的明细表）并自动部署至 GitHub Pages。
