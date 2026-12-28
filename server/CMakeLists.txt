cmake_minimum_required(VERSION 3.16)
project(fishao_sync_server VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

find_package(Threads REQUIRED)
find_package(SQLite3 REQUIRED)
find_package(CURL REQUIRED)
find_package(ZLIB REQUIRED)

add_library(fishao_sync_core STATIC
    src/store.cpp
    src/pricing_config.cpp
    src/upstream.cpp
    src/http_server.cpp
    src/scheduler.cpp
)

target_include_directories(fishao_sync_core PUBLIC src)
target_compile_options(fishao_sync_core PRIVATE -Wall -Wextra -Wpedantic)
target_link_libraries(fishao_sync_core PUBLIC
    SQLite::SQLite3
    CURL::libcurl
    ZLIB::ZLIB
    Threads::Threads
)

add_executable(fishao-sync-server src/main.cpp)
target_compile_options(fishao-sync-server PRIVATE -Wall -Wextra -Wpedantic)
target_link_libraries(fishao-sync-server PRIVATE fishao_sync_core)

enable_testing()
add_executable(test_server tests/test_server.cpp)
target_compile_options(test_server PRIVATE -Wall -Wextra -Wpedantic)
target_link_libraries(test_server PRIVATE fishao_sync_core)
add_test(NAME server_unit_and_http_tests COMMAND test_server)
