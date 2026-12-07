@echo off
chcp 65001 > nul
cd /d "%~dp0"
title K-SEISMIC 로컬 실행

echo ======================================
echo          K-SEISMIC 실행 도우미
echo ======================================
echo.

where py >nul 2>nul
if %errorlevel%==0 (
  set PYTHON=py
) else (
  where python >nul 2>nul
  if %errorlevel%==0 (
    set PYTHON=python
  ) else (
    echo [오류] Python이 설치되어 있지 않습니다.
    echo https://www.python.org/downloads/ 에서 Python 3.11 이상을 설치하세요.
    echo 설치 중 Add Python to PATH 항목을 체크하세요.
    pause
    exit /b 1
  )
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/3] 가상환경을 처음 설정합니다...
  %PYTHON% -m venv .venv
  if errorlevel 1 goto error
)

echo [2/3] 필요한 패키지를 확인합니다...
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto error

echo [3/3] K-SEISMIC을 내 컴퓨터에서 실행합니다...
echo 브라우저 주소: http://localhost:8501
echo 이 주소는 이 컴퓨터에서만 접속할 수 있습니다.
echo 프로그램을 종료하려면 이 창에서 Ctrl+C를 누르세요.
start "" http://localhost:8501
.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501
if errorlevel 1 goto error
exit /b 0

:error
echo.
echo 실행 중 문제가 발생했습니다. 인터넷 연결과 Python 설치를 확인하세요.
pause
exit /b 1
