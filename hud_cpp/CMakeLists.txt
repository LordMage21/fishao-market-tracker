cmake_minimum_required(VERSION 3.16)
project(fishao_hud_cpp VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release)
endif()

find_package(Threads REQUIRED)

set(HUD_CAPTURE_SOURCES
    src/capture/file_replay.cpp
    src/capture/factory.cpp
)

set(HUD_CAPTURE_LIBS
    Threads::Threads
)

set(HUD_CAPTURE_INCLUDE_DIRS
    ${CMAKE_CURRENT_SOURCE_DIR}/src
)

set(HUD_CAPTURE_COMPILE_DEFS "")

if(WIN32)
    list(APPEND HUD_CAPTURE_SOURCES
        src/capture/windows_capture.cpp
    )
    list(APPEND HUD_CAPTURE_LIBS
        d3d11
        dxgi
        dwmapi
        user32
        gdi32
        shcore
        ole32
        runtimeobject
    )
    list(APPEND HUD_CAPTURE_COMPILE_DEFS
        UNICODE
        _UNICODE
        WIN32_LEAN_AND_MEAN
        NOMINMAX
    )
elseif(UNIX AND NOT APPLE)
    find_package(PkgConfig REQUIRED)
    pkg_check_modules(PIPEWIRE REQUIRED IMPORTED_TARGET libpipewire-0.3)
    pkg_check_modules(GIO REQUIRED IMPORTED_TARGET gio-2.0 gio-unix-2.0)
    pkg_check_modules(XCB REQUIRED IMPORTED_TARGET xcb xcb-shm xcb-randr)

    list(APPEND HUD_CAPTURE_SOURCES
        src/capture/linux_capture.cpp
    )
    list(APPEND HUD_CAPTURE_LIBS
        PkgConfig::PIPEWIRE
        PkgConfig::GIO
        PkgConfig::XCB
    )
else()
    message(FATAL_ERROR "Unsupported platform for fishao_hud_cpp")
endif()

add_library(fishao_hud_capture STATIC ${HUD_CAPTURE_SOURCES})
target_include_directories(fishao_hud_capture PUBLIC ${HUD_CAPTURE_INCLUDE_DIRS})
target_link_libraries(fishao_hud_capture PUBLIC ${HUD_CAPTURE_LIBS})
target_compile_definitions(fishao_hud_capture PUBLIC ${HUD_CAPTURE_COMPILE_DEFS})

if(MSVC)
    target_compile_options(fishao_hud_capture PRIVATE /W4 /permissive- /utf-8)
else()
    target_compile_options(fishao_hud_capture PRIVATE -Wall -Wextra -Wpedantic)
endif()

add_executable(fishao-hud-capture src/main.cpp)
target_link_libraries(fishao-hud-capture PRIVATE fishao_hud_capture)
if(MSVC)
    target_compile_options(fishao-hud-capture PRIVATE /W4 /permissive- /utf-8)
else()
    target_compile_options(fishao-hud-capture PRIVATE -Wall -Wextra -Wpedantic)
endif()

enable_testing()

add_executable(test_capture tests/test_capture.cpp)
target_link_libraries(test_capture PRIVATE fishao_hud_capture)
if(MSVC)
    target_compile_options(test_capture PRIVATE /W4 /permissive- /utf-8)
else()
    target_compile_options(test_capture PRIVATE -Wall -Wextra -Wpedantic)
endif()
add_test(NAME capture_core_tests COMMAND test_capture)

if(WIN32)
    add_executable(test_windows_capture tests/test_windows_capture.cpp)
    target_link_libraries(test_windows_capture PRIVATE fishao_hud_capture)
    if(MSVC)
        target_compile_options(test_windows_capture PRIVATE /W4 /permissive- /utf-8)
    else()
        target_compile_options(test_windows_capture PRIVATE -Wall -Wextra -Wpedantic)
    endif()
    add_test(NAME capture_windows_tests COMMAND test_windows_capture)
elseif(UNIX AND NOT APPLE)
    add_executable(test_linux_capture tests/test_linux_capture.cpp)
    target_link_libraries(test_linux_capture PRIVATE fishao_hud_capture)
    target_compile_options(test_linux_capture PRIVATE -Wall -Wextra -Wpedantic)
    add_test(NAME capture_linux_tests COMMAND test_linux_capture)
endif()
