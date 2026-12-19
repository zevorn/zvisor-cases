# SPDX-License-Identifier: Apache-2.0

cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(arm64_virt)

include(${ZEPHYR_BASE}/cmake/modules/zvisor.cmake)
zvisor_bind_sysbuild_guests(TARGET app)

target_include_directories(app PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}/common
  ${ZEPHYR_BASE}/kernel/include
  ${ZEPHYR_BASE}/arch/${ARCH}/include
)
if(CONFIG_ZVISOR_CASE_HOST_ADMISSION)
  target_sources(app PRIVATE src/host_admission.c)
else()
  target_sources(app PRIVATE src/main.c)
endif()
