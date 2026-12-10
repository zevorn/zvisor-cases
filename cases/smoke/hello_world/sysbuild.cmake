# SPDX-License-Identifier: Apache-2.0

include(${CMAKE_CURRENT_LIST_DIR}/../../../cmake/zvisor_case_sysbuild.cmake)

zvisor_sysbuild_watch_dts(
  INPUTS
    "${APP_DIR}/boards/qemu_cortex_a53_qemu_cortex_a53_smp_el2.overlay"
    "${APP_DIR}/boards/rock_5b_plus_rk3588_smp.overlay"
)

zvisor_case_add_upstream_guest(
  UPSTREAM_PATH samples/hello_world
  VM_IDS 0
)
