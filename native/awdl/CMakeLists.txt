# SPDX-License-Identifier: GPL-3.0-or-later
# multidrop-awdl: OWL's AWDL core (owl/) on MultiDrop's radio (io/, compat*/).
# OWL is GNU C, hence GCC or Clang, MinGW-w64 on Windows. Based on the build of winawdl's awdl/
# (raph559/winawdl @ 0db7031, GPL-3.0-or-later). See README.md.
cmake_minimum_required(VERSION 3.20)
project(multidrop_awdl C)
if(MSVC)
  message(FATAL_ERROR "multidrop-awdl builds with GCC, on Windows from MinGW-w64")
endif()

# File names in log lines start here, not at the folder of whoever built it.
add_compile_options("-ffile-prefix-map=${CMAKE_CURRENT_SOURCE_DIR}=.")
set(OWL "${CMAKE_CURRENT_SOURCE_DIR}/owl")
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_EXTENSIONS ON)

add_library(owl_build INTERFACE)
target_include_directories(owl_build INTERFACE compat "${OWL}/src" radiotap io)
if(WIN32)
  # OWL's Unix includes resolve to the shims. -mno-ms-bitfields lays packed
  # structs out as GCC does on Linux.
  target_include_directories(owl_build INTERFACE compat-win)
  target_compile_options(owl_build INTERFACE
    -include "${CMAKE_CURRENT_SOURCE_DIR}/compat-win/owl_win.h" -mno-ms-bitfields)
  set(SYSTEM win)
  set(OWL_EXTRA compat-win/ether.c)
else()
  target_compile_definitions(owl_build INTERFACE _GNU_SOURCE)
  set(SYSTEM unix)
endif()

add_library(radiotap STATIC radiotap/radiotap.c)
target_link_libraries(radiotap PRIVATE owl_build)
target_compile_options(radiotap PRIVATE -Wno-address-of-packed-member)
if(WIN32)
  # Its bounds checks subtract pointers through unsigned long, 32 bits here.
  # The differences are small, so the truncation cancels out.
  target_compile_options(radiotap PRIVATE -Wno-pointer-to-int-cast)
endif()

set(OWL_SOURCES log state election sync channel schedule tx rx frame crc32 wire
  peers version hashmap siphash24 circular_buffer)
list(TRANSFORM OWL_SOURCES PREPEND "${OWL}/src/")
list(TRANSFORM OWL_SOURCES APPEND ".c")
add_library(awdl STATIC ${OWL_SOURCES} ${OWL_EXTRA})
target_link_libraries(awdl PUBLIC owl_build radiotap)
# multidrop-radio dates each frame with the clock that clock_gettime(MONOTONIC)
# reads as well, and OWL dates sync readings with it. Frames older than 10 s are
# dated when they are processed instead.
target_compile_definitions(awdl PRIVATE
  OWL_RADIOTAP_TSFT_IS_HOST_CLOCK OWL_RADIOTAP_TSFT_MAX_AGE_US=10000000ull)

# Kept clear of owl_build: -mno-ms-bitfields must not reach Windows' own structs.
add_library(radio_link STATIC ../link/radio_link.c)
target_include_directories(radio_link INTERFACE ../link)
add_library(host_if STATIC io/${SYSTEM}/host_if.c io/host_frame.c)
target_compile_definitions(host_if PRIVATE _GNU_SOURCE)
target_include_directories(host_if PUBLIC io PRIVATE compat)
target_compile_options(host_if PRIVATE -Wall -Wextra -Werror)
if(WIN32)
  target_link_libraries(host_if PRIVATE iphlpapi)
endif()

set(IO_SOURCES io/main.c io/io.c io/netutils.c io/${SYSTEM}/ev.c io/${SYSTEM}/radio_client.c
  io/redact.c io/frame_fixup.c io/tcp_merge.c io/service_bridge.c)
add_executable(multidrop-awdl "${OWL}/daemon/core.c" ${IO_SOURCES})
set_source_files_properties(${IO_SOURCES} PROPERTIES COMPILE_OPTIONS "-Wall;-Wextra;-Werror")
# daemon/ only here: its io.h would shadow the system's for everything else.
target_include_directories(multidrop-awdl BEFORE PRIVATE "${OWL}/daemon")
target_link_libraries(multidrop-awdl PRIVATE awdl host_if radio_link)
# The wrap routes OWL's log calls through main.c, which can redact them.
target_link_options(multidrop-awdl PRIVATE -Wl,--wrap=log_log)

if(MULTIDROP_TESTS)
  foreach(t host_frame tcp_merge frame_fixup service_bridge redact)
    add_executable(${t}_test tests/${t}_test.c)
    target_include_directories(${t}_test PRIVATE io)
    target_compile_options(${t}_test PRIVATE -Wall -Wextra -Werror)
    add_test(NAME ${t} COMMAND ${t}_test)
  endforeach()
  target_link_libraries(host_frame_test PRIVATE host_if)
  target_sources(tcp_merge_test PRIVATE io/tcp_merge.c)
  target_sources(frame_fixup_test PRIVATE io/frame_fixup.c)
  target_sources(service_bridge_test PRIVATE io/service_bridge.c io/frame_fixup.c)
  target_sources(redact_test PRIVATE io/redact.c)

  # OWL's own tests against the same build of OWL as the daemon.
  option(MULTIDROP_OWL_TESTS "Build OWL's tests (downloads googletest)" ON)
  if(MULTIDROP_OWL_TESTS)
    enable_language(CXX)
    set(CMAKE_CXX_STANDARD 14)
    include(FetchContent)
    FetchContent_Declare(googletest
      URL https://github.com/google/googletest/releases/download/v1.15.2/googletest-1.15.2.tar.gz
      URL_HASH SHA256=7b42b4d6ed48810c5362c265a17faebe90dc2373c885e5216439d37927f02926
      DOWNLOAD_EXTRACT_TIMESTAMP TRUE)
    set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
    set(BUILD_GMOCK OFF CACHE BOOL "" FORCE)
    FetchContent_MakeAvailable(googletest)
    add_executable(owl_tests
      owl/tests/test_wire.cpp owl/tests/test_awdl_sync.cpp owl/tests/test_awdl_peers.cpp
      owl/tests/test_awdl_election.cpp owl/tests/test_awdl_channel.cpp owl/tests/test_awdl_txgate.cpp
      owl/tests/test_awdl_rx.cpp tests/owl_rx_tsft_test.cpp tests/owl_frames_test.cpp)
    target_link_libraries(owl_tests PRIVATE awdl gtest gtest_main)
    add_test(NAME owl COMMAND owl_tests)
    # OWL's tests do not free what they set up.
    set_tests_properties(owl PROPERTIES ENVIRONMENT ASAN_OPTIONS=detect_leaks=0)
  endif()
endif()
