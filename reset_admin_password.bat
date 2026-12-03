@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
title 重設管理者帳號

set PY=python
where python >nul 2>nul || set PY=py
if exist venv\Scripts\python.exe set PY=venv\Scripts\python.exe

echo ============================================
echo   重設管理者帳號（忘記管理者密碼時用）
echo ============================================
echo.
echo 會移除目前的「管理者」帳號，工作人員的帳號都會保留。
echo 移除後，請在這台電腦打開
echo   http://127.0.0.1:5000/admin
echo 重新建立管理者帳號（只有這台電腦能建立，公開連結不行）。
echo 學生資料、單字都不會受影響。
echo.
set "ANS="
set /p "ANS=確定要重設嗎？輸入 Y 後按 Enter："
if /i not "%ANS%"=="Y" ( echo 已取消。 & pause & exit /b 0 )
%PY% tools\reset_admin.py
echo.
echo 現在幫你打開建立頁...
start "" http://127.0.0.1:5000/admin/setup
pause
