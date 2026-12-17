# SPDX-License-Identifier: Apache-2.0

include(${ZEPHYR_BASE}/cmake/modules/zvisor_sysbuild.cmake)

zvisor_sysbuild_watch_dts(
  INPUTS
    "${APP_DIR}/boards/qemu_cortex_a53_qemu_cortex_a53_smp_el2.overlay"
    "${APP_DIR}/boards/rock_5b_plus_rk3588_smp.overlay"
    "${APP_DIR}/boards/guest_on_cpu0_qemu.overlay"
    "${APP_DIR}/boards/guest_on_cpu0_rock5b.overlay"
)

if(ZVISOR_CASE_GUEST_ON_CPU0)
  if(BOARD MATCHES "^rock_5b_plus")
    set(${DEFAULT_IMAGE}_EXTRA_DTC_OVERLAY_FILE
      "${APP_DIR}/boards/guest_on_cpu0_rock5b.overlay"
      CACHE STRING "" FORCE)
  else()
    set(${DEFAULT_IMAGE}_EXTRA_DTC_OVERLAY_FILE
      "${APP_DIR}/boards/guest_on_cpu0_qemu.overlay"
      CACHE STRING "" FORCE)
  endif()
endif()

set(_extra_args)
if(BOARD MATCHES "^rock_5b_plus")
  set(_extra_args
    CONF_FILES "${APP_DIR}/guest/prj.conf" "${APP_DIR}/guest/rock5b.conf"
    OVERLAY_FILES "${APP_DIR}/guest/rock5b.overlay"
  )
endif()

zvisor_sysbuild_add_guest(
  APPLICATION arm64_virt_guest
  SOURCE_DIR ${APP_DIR}/guest
  BOARD zvisor_vm
  VM_IDS 0
  ${_extra_args}
)
