# SPDX-License-Identifier: Apache-2.0

# Match RK3588 host CPU ISA codegen (Cortex-A76/A55, ARMv8.2-A) when building
# zvisor_vm Guests for Radxa ROCK 5B+ so Guest vs Bare benchmarks share
# identical instruction scheduling and SIMD/LSE code generation.
if(CONFIG_ZVISOR_CASES_GUEST_ROCK5B)
  zephyr_compile_options(-mcpu=cortex-a76.cortex-a55)
endif()

add_subdirectory(benchmarks)
