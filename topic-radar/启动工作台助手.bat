@echo off
setlocal
if not "%RUNNER_ENVIRONMENT%"=="github-hosted" goto :entry
if not "%GITHUB_ACTIONS%"=="true" goto :entry
if not defined WXC_ACCEPTANCE_BAT_LOG goto :entry
set "WXC_BAT_LOG=%WXC_ACCEPTANCE_BAT_LOG%"
set "WXC_ACCEPTANCE_BAT_LOG="
echo Windows opened the downloaded batch file. >"%WXC_BAT_LOG%"
call "%~f0" >>"%WXC_BAT_LOG%" 2>&1
exit /b %ERRORLEVEL%

:entry
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "WXC_START=from pathlib import Path; import runpy, sys; script = Path('\u7ef4\u62a4\u7528', '\u6e90\u7801', 'helper', 'server.py'); sys.path.insert(0, str(script.resolve().parent)); sys.argv.append('--open'); runpy.run_path(str(script), run_name='__main__')"
set "WXC_UPDATE=from pathlib import Path; import runpy; script = Path('\u7ef4\u62a4\u7528', '\u6e90\u7801', 'helper', 'updater.py'); runpy.run_path(str(script), run_name='__main__')"
set "WXC_ENGINE="
if exist "runtime\python\python.exe" (
    "runtime\python\python.exe" -c "import sys, ssl, openpyxl; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
    if not errorlevel 1 set "WXC_ENGINE=bundled"
)
if defined WXC_ENGINE goto :startup
echo Bundled Python inside runtime\python failed to run. Trying system Python...
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 set "WXC_ENGINE=py"
if defined WXC_ENGINE goto :startup
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 set "WXC_ENGINE=python"
if not defined WXC_ENGINE (
    echo Please re-download the full package or install Python 3.9 or later, then double-click this file again.
    goto :failed
)

:startup
call :run_updater --startup
if errorlevel 2 goto :update_failed
if errorlevel 1 echo Update was not installed. The previous version is unchanged.

:run
call :run_server
set "WXC_EXIT=%ERRORLEVEL%"
if "%WXC_EXIT%"=="42" (
    call :run_updater --apply
    if errorlevel 2 goto :update_failed
    if errorlevel 1 echo Update was not installed. Restarting the previous version.
    goto :run
)
if not "%WXC_EXIT%"=="0" (
    echo Workbench could not start. Please send the message above to your maintainer.
    goto :failed
)
popd
exit /b 0

:run_server
if "%WXC_ENGINE%"=="bundled" goto :server_bundled
if "%WXC_ENGINE%"=="py" goto :server_py
if "%WXC_ENGINE%"=="python" goto :server_python
exit /b 1

:server_bundled
"runtime\python\python.exe" -c "%WXC_START%"
exit /b

:server_py
py -3 -c "%WXC_START%"
exit /b

:server_python
python -c "%WXC_START%"
exit /b

:run_updater
if "%WXC_ENGINE%"=="bundled" goto :updater_bundled
if "%WXC_ENGINE%"=="py" goto :updater_py
if "%WXC_ENGINE%"=="python" goto :updater_python
exit /b 1

:updater_bundled
"runtime\python\python.exe" -c "%WXC_UPDATE%" %1
exit /b

:updater_py
py -3 -c "%WXC_UPDATE%" %1
exit /b

:updater_python
python -c "%WXC_UPDATE%" %1
exit /b

:update_failed
echo The previous version could not be restored. Please download the full package or see the troubleshooting guide.
pause
popd
exit /b 1

:failed
pause
popd
exit /b 1
