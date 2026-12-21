# SPDX-License-Identifier: BSD-3-Clause-Clear
cmake_minimum_required(VERSION 3.20)
project(mt7925 C)
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

add_library(mt7925 STATIC
  channel_control.c chip_control.c clc_power.c core.c efuse_type.c firmware.c
  mac_init.c mcu_runtime.c nic_caps.c pcie_mcu.c radio_memory.c radio_session.c
  raw_rx.c raw_tx.c regulatory.c rx_ring.c tx_init.c)
target_include_directories(mt7925 PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
if(MSVC)
  target_compile_options(mt7925 PRIVATE /W3 /WX)
else()
  target_compile_options(mt7925 PRIVATE -Wall -Wextra -Werror)
endif()

if(PROJECT_IS_TOP_LEVEL OR MULTIDROP_TESTS)
  enable_testing()
  add_executable(mt7925_tests test/test_mt7925.c test/fake_chip.c)
  target_link_libraries(mt7925_tests PRIVATE mt7925)
  # The bring-up test runs the real firmware images through the fake chip.
  set(MULTIDROP_FIRMWARE "" CACHE PATH "Folder with the MediaTek firmware images")
  add_test(NAME mt7925_tests COMMAND mt7925_tests ${MULTIDROP_FIRMWARE})
endif()
