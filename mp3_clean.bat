@echo off
chcp 65001 >nul
rem 整理聽力音檔（雅思、日檢、韓檢的整回 mp3）：雙擊即可，幾分鐘完成。
rem 只清掉音檔裡不是聲音的雜資料（手機播到一半會停的原因），聲音內容不變；整理過的會跳過，可以重複執行。
rem 結果寫在 mp3_clean_log.txt。不會重啟網站。
cd /d "%~dp0"
set PY=python
where python >nul 2>nul || set PY=py
if exist venv\Scripts\python.exe set PY=venv\Scripts\python.exe
set PYTHONIOENCODING=utf-8
set LOG=mp3_clean_log.txt
echo === 整理聽力音檔 === > %LOG%
%PY% tools\mp3_clean.py >> %LOG% 2>&1
echo === 完成 === >> %LOG%
type %LOG%
echo.
echo 最後一行有寫「0 個失敗」就是全部整理好了，可以關掉這個視窗。有失敗的話過一分鐘再雙擊一次。
pause
