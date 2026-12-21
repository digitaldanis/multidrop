# SPDX-License-Identifier: GPL-3.0-or-later
# MultiDrop's own AirDrop radio. See README.md.
cmake_minimum_required(VERSION 3.20)
project(multidrop_native C)
option(MULTIDROP_TESTS "Build the tests" ON)
if(MULTIDROP_TESTS)
  enable_testing()
endif()
add_subdirectory(mt7921)
add_subdirectory(mt7925)
add_subdirectory(radio)
