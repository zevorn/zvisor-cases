# SPDX-License-Identifier: Apache-2.0

include(${ZEPHYR_BASE}/cmake/modules/zvisor_sysbuild.cmake)

zvisor_sysbuild_watch_dts(
  INPUTS
    "${APP_DIR}/boards/qemu_cortex_a53_qemu_cortex_a53_smp_el2.overlay"
    "${APP_DIR}/boards/rock_5b_plus_rk3588_smp.overlay"
)

set(_vm0_args)
set(_vm1_args)
if(BOARD MATCHES "^rock_5b_plus")
  set(_mod_dir "${APP_DIR}/../..")
  set(_vm0_args
    CONF_FILES
      "${_mod_dir}/conf/guest_rock5b.conf"
      "${_mod_dir}/conf/guest_smp7.conf"
      "${APP_DIR}/guest_vm0/rock5b.conf"
    OVERLAY_FILES
      "${_mod_dir}/dts/common/guest_7vcpu_rock5b.overlay"
      "${_mod_dir}/dts/common/guest_rock5b_uart.overlay"
  )
  set(_vm1_args
    CONF_FILES "${APP_DIR}/guest_vm1/rock5b.conf"
    OVERLAY_FILES "${APP_DIR}/guest_vm1/rock5b.overlay"
  )
endif()

zvisor_sysbuild_add_guest(
  APPLICATION all_cpus_vm0
  SOURCE_DIR ${APP_DIR}/guest_vm0
  BOARD zvisor_vm
  VM_IDS 0
  ${_vm0_args}
)

zvisor_sysbuild_add_guest(
  APPLICATION all_cpus_vm1
  SOURCE_DIR ${APP_DIR}/guest_vm1
  BOARD zvisor_vm
  VM_IDS 1
  ${_vm1_args}
)
