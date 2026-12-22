# SPDX-License-Identifier: GPL-3.0-or-later
cmake_minimum_required(VERSION 3.20)
project(multidrop_radio C)
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

if(NOT TARGET mt792x)
  add_subdirectory(../mt7921 mt7921)
endif()
if(NOT TARGET mt7925)
  add_subdirectory(../mt7925 mt7925)
endif()

add_executable(multidrop-radio main.c serve.c log.c ../link/radio_link.c
  backend_mt7921.c backend_mt7925.c backend_loopback.c)
target_include_directories(multidrop-radio PRIVATE ../link)
target_link_libraries(multidrop-radio PRIVATE mt792x mt7925)
if(WIN32)
  target_sources(multidrop-radio PRIVATE link_win.c machine_win.c)
  target_link_libraries(multidrop-radio PRIVATE cfgmgr32 advapi32 ws2_32)
  target_compile_definitions(multidrop-radio PRIVATE _CRT_SECURE_NO_WARNINGS _WIN32_WINNT=0x0A00)
else()
  target_sources(multidrop-radio PRIVATE link_unix.c machine_vfio.c)
endif()
if(MSVC)
  target_compile_options(multidrop-radio PRIVATE /W4 /WX /utf-8 /experimental:c11atomics)
else()
  target_compile_options(multidrop-radio PRIVATE -Wall -Wextra -Werror)
endif()

if(MULTIDROP_TESTS)
  # The chips' stand-ins come from the tests next to the chip code.
  add_executable(backend_mt7921_test test/test_backend.c backend_mt7921.c ../link/radio_link.c log.c
    ../mt7921/test/rig.c ../mt7921/test/hal_mock.c ../mt7921/test/fake_chip.c
    ../mt7921/test/fw_builder.c ../mt7921/test/rx_builder.c)
  target_compile_definitions(backend_mt7921_test PRIVATE CARD_MT7921 _CRT_SECURE_NO_WARNINGS)
  target_include_directories(backend_mt7921_test PRIVATE ../link ../mt7921/test)
  target_link_libraries(backend_mt7921_test PRIVATE mt792x)
  add_test(NAME backend_mt7921 COMMAND backend_mt7921_test)
  add_test(NAME backend_mt7922 COMMAND backend_mt7921_test mt7922)

  add_executable(backend_mt7925_test test/test_backend.c backend_mt7925.c ../link/radio_link.c log.c ../mt7925/test/fake_chip.c)
  target_compile_definitions(backend_mt7925_test PRIVATE _CRT_SECURE_NO_WARNINGS)
  target_include_directories(backend_mt7925_test PRIVATE ../link)
  target_link_libraries(backend_mt7925_test PRIVATE mt792x mt7925)
  add_test(NAME backend_mt7925 COMMAND backend_mt7925_test ${MULTIDROP_FIRMWARE})
  set_tests_properties(backend_mt7925 PROPERTIES SKIP_RETURN_CODE 77)

  if(NOT WIN32)
    find_package(Python3 COMPONENTS Interpreter REQUIRED)
    add_test(NAME serve COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/test/test_serve.py
      $<TARGET_FILE:multidrop-radio>)
  endif()
endif()
