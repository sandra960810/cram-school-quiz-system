@echo off
chcp 65001 >nul
rem 檢查並修好所有模擬考的聽力錄音（托福、多益、雅思、日檢、韓檢、官網迷你模考）：雙擊即可。
rem 每一句重新產生並比對唸出來的字、有沒有截斷、語速；壞掉的換成新的，整回音檔重做。需要網路，約 1 小時。
rem 不會關掉網站，主管的分享連結不受影響。結果寫在 mock_audio_check_log.txt。
cd /d "%~dp0"
set PY=python
if exist venv\Scripts\python.exe set PY=venv\Scripts\python.exe
%PY% -m pip install --disable-pip-version-check -q edge-tts
%PY% tools\check_mock_audio.py --fix
echo.
echo 完成，結果在 mock_audio_check_log.txt
pause
