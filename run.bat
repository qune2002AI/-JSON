@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"

rem ===== 0. 이미 실행 중인 서버(app.py)와 이전 run.bat 창을 닫음 (지금 이 창은 제외) =====
echo 이전에 실행 중인 서버 창을 닫는 중...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$me=(Get-CimInstance Win32_Process -Filter ('ProcessId='+$PID)).ParentProcessId; Get-CimInstance Win32_Process | Where-Object { (($_.Name -match '^(python|pythonw|py)\.exe$') -and ($_.CommandLine -like '*app.py*')) -or (($_.Name -eq 'cmd.exe') -and ($_.CommandLine -like '*run.bat*') -and ($_.ProcessId -ne $me)) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 1 /nobreak >nul

rem ===== 1. Python 확인 =====
call :find_python
if defined PY goto check_flask

echo.
echo [안내] Python 3 을 찾을 수 없습니다.
choice /c YN /m "Python 을 자동으로 설치할까요"
if errorlevel 2 goto manual_python

where winget >nul 2>nul
if errorlevel 1 (
    echo [오류] winget 이 없어 자동 설치를 할 수 없습니다.
    goto manual_python
)
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
call :find_python
if not defined PY (
    echo.
    echo [안내] 설치는 끝났지만 이 창에서는 아직 Python 이 보이지 않습니다.
    echo        이 창을 닫고 run.bat 을 다시 실행하세요.
    goto fail
)
echo [완료] Python 설치됨: %PY%

rem ===== 2. Flask 확인 =====
:check_flask
"%PY%" -c "import flask" >nul 2>nul
if not errorlevel 1 goto run

echo.
echo [안내] Flask 가 설치되어 있지 않습니다.
choice /c YN /m "Flask 를 자동으로 설치할까요"
if errorlevel 2 goto manual_flask

"%PY%" -m pip --version >nul 2>nul || "%PY%" -m ensurepip --upgrade
"%PY%" -m pip install flask
"%PY%" -c "import flask" >nul 2>nul
if errorlevel 1 (
    echo [오류] Flask 설치에 실패했습니다. 위 메시지를 확인하세요.
    goto fail
)
echo [완료] Flask 설치됨

rem ===== 3. 실행 =====
:run
"%PY%" app.py
if errorlevel 1 pause
exit /b

rem ===== 안내 / 종료 =====
:manual_python
echo.
echo https://www.python.org/downloads/ 에서 Python 을 설치한 뒤 다시 실행하세요.
echo 설치할 때 "Add python.exe to PATH" 를 꼭 체크하세요.
goto fail

:manual_flask
echo.
echo 아래 명령으로 직접 설치한 뒤 다시 실행하세요:
echo     "%PY%" -m pip install flask
goto fail

:fail
pause
exit /b 1

rem ===== 서브루틴: 실제로 동작하는 python.exe 경로를 PY 에 저장 =====
:find_python
set "PY="
call :try_py py -3
if not defined PY call :try_py python
if not defined PY call :try_py python3
if not defined PY for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%D\python.exe" set "PY=%%D\python.exe"
exit /b

:try_py
for /f "delims=" %%i in ('%* -c "import sys; print(sys.executable)" 2^>nul') do set "PY=%%i"
exit /b
