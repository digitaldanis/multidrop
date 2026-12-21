# SPDX-License-Identifier: GPL-3.0-or-later
# MultiDrop's own AirDrop radio. See README.md.
cmake_minimum_required(VERSION 3.20)
project(multidrop_native C)
option(MULTIDROP_TESTS "Build the tests" ON)
if(MULTIDROP_TESTS)
  enable_testing()
endif()
if(MINGW)
  add_link_options(-static) # no MinGW DLLs next to the programs
endif()
add_subdirectory(mt7921)
add_subdirectory(mt7925)
add_subdirectory(radio)
if(NOT MSVC)
  add_subdirectory(awdl)
endif()
