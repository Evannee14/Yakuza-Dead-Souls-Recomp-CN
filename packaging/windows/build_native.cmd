@echo off
rem Builds the engine (KenzanRecomp.exe) natively on Windows with Visual Studio's environment (its Windows
rem SDK, CMake and Ninja) and LLVM's clang-cl -- an alternative to build_windows.ps1's "toolchain" + "engine"
rem steps, which use xwin instead of Visual Studio. Same compiler flags and the same glslang 16.2.0 +
rem SPIRV-Tools as build_windows.ps1, so the shipped shader seed hits. The game modules (KenzanGame*.dll) are
rem not built here: the Chinese edition reuses those of the upstream release with the same version.
rem
rem Needs: Visual Studio 2022+ with the C++ workload, LLVM (clang-cl, lld-link; PORT_LLVM or
rem C:\Program Files\LLVM). Dependencies live in work\win (gitignored), laid out as build_windows.ps1's
rem "toolchain" step lays them out:
rem   src\glslang-16.2.0\  with External\spirv-tools (SPIRV-Tools fbe4f3ad...) and
rem                        External\spirv-tools\external\spirv-headers (SPIRV-Headers 04f10f65...)
rem   src\Vulkan-Headers-1.4.321\
rem   sdl2\SDL2-2.32.10\  SDL2-devel-2.32.10-VC.zip;  sdl2-inc\SDL2\ = its include\ folder
rem
rem   packaging\windows\build_native.cmd [glslang] [engine]     (default: both; glslang only when missing)
setlocal enableextensions
set "D=%~dp0..\.."
for %%i in ("%D%") do set "D=%%~fi"
set "WIN=%D%\work\win"
if not defined PORT_LLVM set "PORT_LLVM=C:\Program Files\LLVM"
set "STEPS=%*"
if "%STEPS%"=="" set "STEPS=glslang engine"

rem (no "if ( ... )" block here: the ")" of "%ProgramFiles(x86)%" would close it)
if defined VSCMD_VER goto vs_ready
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
for /f "usebackq delims=" %%v in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VS=%%v"
if not defined VS (echo Visual Studio with the C++ workload not found & exit /b 1)
call "%VS%\VC\Auxiliary\Build\vcvars64.bat" >nul || (echo vcvars64.bat failed & exit /b 1)
:vs_ready
set "PATH=%PORT_LLVM%\bin;%PATH%"
set CLANGCL=-DCMAKE_C_COMPILER=clang-cl -DCMAKE_CXX_COMPILER=clang-cl -DCMAKE_LINKER=lld-link -DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded

echo %STEPS% | findstr /i "glslang" >nul || goto engine
if exist "%WIN%\glslang16-install\lib\cmake\glslang" goto engine
echo == glslang 16.2.0 + SPIRV-Tools (static runtime)
cmake -S "%WIN%\src\glslang-16.2.0" -B "%WIN%\build-glslang16" -G Ninja -DCMAKE_BUILD_TYPE=Release %CLANGCL% ^
  -DBUILD_SHARED_LIBS=OFF -DENABLE_OPT=ON -DSPIRV_SKIP_TESTS=ON -DSPIRV_SKIP_EXECUTABLES=ON -DSPIRV_WERROR=OFF ^
  -DGLSLANG_TESTS=OFF -DGLSLANG_ENABLE_INSTALL=ON -DENABLE_GLSLANG_BINARIES=OFF -DENABLE_HLSL=ON ^
  -DCMAKE_INSTALL_PREFIX="%WIN%\glslang16-install" > "%WIN%\glslang-cfg.log" 2>&1 || (type "%WIN%\glslang-cfg.log" & exit /b 1)
ninja -C "%WIN%\build-glslang16" install > "%WIN%\glslang-build.log" 2>&1 || (findstr /i "error FAILED" "%WIN%\glslang-build.log" & exit /b 1)

:engine
echo %STEPS% | findstr /i "engine" >nul || exit /b 0
echo == engine
cmake -S "%D%\port" -B "%WIN%\build-engine" -G Ninja -DCMAKE_BUILD_TYPE=Release %CLANGCL% ^
  -DPS3RECOMP_DIR="%D%\engine" -DPS3RECOMP_RSX_VULKAN=ON -DPS3RECOMP_BUILD_TESTS=OFF ^
  -DPS3RECOMP_RL_ACHIEVEMENTS=OFF -DPS3RECOMP_VULKAN_INCLUDE_DIR="%WIN%\src\Vulkan-Headers-1.4.321\include" ^
  -DPS3RECOMP_SDL2_INCLUDE_PARENT="%WIN%\sdl2-inc" -DSDL2_DIR="%WIN%\sdl2\SDL2-2.32.10\cmake" ^
  -Dglslang_DIR="%WIN%\glslang16-install\lib\cmake\glslang" -DPS3RECOMP_REQUIRE_GUEST_PROGRAMS=ON ^
  -DSPIRV-Tools-opt_DIR="%WIN%\glslang16-install\SPIRV-Tools-opt\cmake" -DSPIRV-Tools_DIR="%WIN%\glslang16-install\SPIRV-Tools\cmake" ^
  "-DCMAKE_C_FLAGS_RELEASE=/O2 /Ob2 /DNDEBUG /Z7" "-DCMAKE_CXX_FLAGS_RELEASE=/O2 /Ob2 /DNDEBUG" ^
  "-DCMAKE_EXE_LINKER_FLAGS_RELEASE=/INCREMENTAL:NO /DEBUG /OPT:REF /OPT:ICF" > "%WIN%\engine-cfg.log" 2>&1 || (type "%WIN%\engine-cfg.log" & exit /b 1)
ninja -C "%WIN%\build-engine" KenzanRecomp > "%WIN%\engine-build.log" 2>&1 || (findstr /i "error FAILED" "%WIN%\engine-build.log" & exit /b 1)
echo built "%WIN%\build-engine\KenzanRecomp.exe"
exit /b 0
