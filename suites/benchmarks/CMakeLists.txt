# SPDX-License-Identifier: Apache-2.0

cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(zvisor_suite_benchmarks)

include(${ZEPHYR_BASE}/cmake/modules/zvisor.cmake)
zvisor_bind_sysbuild_guests(TARGET app)

target_sources(app PRIVATE ${ZEPHYR_ZVISOR_CASES_MODULE_DIR}/host/src/main.c)
