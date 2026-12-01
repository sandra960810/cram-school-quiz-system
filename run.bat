@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
title 補習班測驗系統

set PY=python
where python >nul 2>nul || set PY=py
if exist venv\Scripts\python.exe set PY=venv\Scripts\python.exe

echo 準備中，請稍候（紀錄寫在 run_log.txt）...
call :setup > run_log.txt 2>&1
set RC=%errorlevel%
type run_log.txt
if not "%RC%"=="0" ( echo. & echo 準備步驟失敗，請看上面的訊息 & pause & exit /b 1 )

echo.
rem 如果舊的網站還開著，先把它關掉（連同 debug 模式的子程式；不會動到分享連結的 cloudflared）
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\stop_site.ps1"
echo [5/5] 啟動網站：http://127.0.0.1:5000/dashboard/1  （學生登入頁 /login、工作人員後台 /admin）
echo     （要關閉網站，直接關掉這個視窗）
rem 用 Edge 開啟：Edge 內建微軟神經語音（Natural），單字與例句發音最接近真人。
rem 找不到 Edge 時才用系統預設瀏覽器。
start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep 3; $u='http://127.0.0.1:5000/dashboard/1'; $p = Start-Process msedge $u -PassThru -ErrorAction SilentlyContinue; if (-not $p) { Start-Process $u }"
%PY% app.py
pause
exit /b 0

:setup
echo 使用的 Python：%PY%
%PY% --version
echo [1/5] 備份資料庫...
if not exist backups mkdir backups
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set TS=%%i
copy /y instance\quiz.db backups\quiz_%TS%.db >nul && echo     已備份到 backups\quiz_%TS%.db

for /f %%b in ('git rev-parse --abbrev-ref HEAD') do set BR=%%b
echo [2/5] 從 GitHub 取得最新程式 (%BR%)...
git pull --ff-only origin %BR%

echo [3/5] 安裝套件 (flask, flask_sqlalchemy, openpyxl, anthropic, google-genai)...
%PY% -m pip install --disable-pip-version-check flask flask_sqlalchemy openpyxl anthropic google-genai edge-tts
if errorlevel 1 ( echo     套件安裝失敗 & exit /b 1 )

echo [4/5] 匯入單字總表 vocab_master.xlsx...
%PY% import_sheet.py
if errorlevel 1 ( echo     匯入失敗，資料庫備份在 backups 資料夾 & exit /b 1 )
echo     合併重複的雅思單字（學習紀錄轉到留下的那筆）...
%PY% tools\dedupe_vocab.py
if errorlevel 1 ( echo     合併重複字失敗，資料庫備份在 backups 資料夾 & exit /b 1 )
echo     匯入多益單字 toeic\toeic_vocab.csv...
%PY% import_sheet.py toeic\toeic_vocab.csv
if errorlevel 1 ( echo     多益單字匯入失敗，資料庫備份在 backups 資料夾 & exit /b 1 )
echo     匯入托福單字 toefl\toefl_vocab.csv...
%PY% import_sheet.py toefl\toefl_vocab.csv
if errorlevel 1 ( echo     托福單字匯入失敗，資料庫備份在 backups 資料夾 & exit /b 1 )
echo     匯入英文零基礎單字 basic\basic_vocab.csv...
%PY% import_sheet.py basic\basic_vocab.csv
if errorlevel 1 ( echo     零基礎單字匯入失敗，資料庫備份在 backups 資料夾 & exit /b 1 )
echo     匯入一般英文單字 general\general_vocab.csv...
%PY% import_sheet.py general\general_vocab.csv
if errorlevel 1 ( echo     一般英文單字匯入失敗，資料庫備份在 backups 資料夾 & exit /b 1 )
echo     匯入韓檢單字 topik\topik_vocab.csv...
%PY% import_sheet.py topik\topik_vocab.csv
if errorlevel 1 ( echo     韓檢單字匯入失敗，資料庫備份在 backups 資料夾 & exit /b 1 )
echo     匯入日檢單字 jlpt\jlpt_vocab.csv...
%PY% import_sheet.py jlpt\jlpt_vocab.csv
if errorlevel 1 ( echo     日檢單字匯入失敗，資料庫備份在 backups 資料夾 & exit /b 1 )
exit /b 0
