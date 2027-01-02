#!/bin/bash
# 雲端版的 run.bat：備份 → 拉最新程式 → 裝套件 → 匯入單字 → 重啟網站
set -e
cd /opt/quiz-system
mkdir -p /opt/quiz-backups
d=$(date +%Y%m%d_%H%M%S)
# 換資料庫檔案的這幾秒先把網站停下來（2026-12-08 出過事）：
# git checkout 會刪掉 quiz.db 再建一個新的，網站手上開著的還是舊檔，
# SQLite 就回「attempt to write a readonly database」，學生重設密碼等存檔動作全部 500，直到重啟；
# 而且這段時間寫進去的資料會跟著舊檔消失。停下來再換，換完馬上開，只停幾秒。
systemctl stop quiz-web
trap 'systemctl start quiz-web' EXIT      # 中途出錯也一定把網站開回來
cp instance/quiz.db /opt/quiz-backups/quiz_$d.db
[ -f instance/hr.db ] && cp instance/hr.db /opt/quiz-backups/hr_$d.db   # 打卡區（員工個資，不進 git）
[ -f instance/classes.db ] && cp instance/classes.db /opt/quiz-backups/classes_$d.db   # 排課選課（學員堂數，不進 git）
# 每日備份也要備排課選課的資料庫（舊主機的備份排程是 cloud_setup.sh 寫的，沒有這一行就補上）
grep -q classes.db /etc/cron.daily/quiz-backup 2>/dev/null || sed -i '/hr.db/a cp /opt/quiz-system/instance/classes.db /opt/quiz-backups/classes_$d.db 2>/dev/null' /etc/cron.daily/quiz-backup 2>/dev/null || true
# 上傳的權益書（已加密）與解密用的金鑰也要備份，只增不刪；舊主機的每日備份沒有這一段就補上
[ -d instance/agreement_files ] && cp -ru instance/agreement_files /opt/quiz-backups/
[ -f instance/hr_key.txt ] && cp -p instance/hr_key.txt /opt/quiz-backups/hr_key.txt && chmod 600 /opt/quiz-backups/hr_key.txt
grep -q agreement_files /etc/cron.daily/quiz-backup 2>/dev/null || sed -i '/classes.db/a cp -ru /opt/quiz-system/instance/agreement_files /opt/quiz-backups/ 2>/dev/null' /etc/cron.daily/quiz-backup 2>/dev/null || true
# quiz.db 有進 git，但主機上這份才是正本（學生紀錄）：先放回 git 的版本讓 pull 不衝突，拉完再換回正本
git checkout -- instance/quiz.db
pull_ok=1; git pull --ff-only || pull_ok=0
cp /opt/quiz-backups/quiz_$d.db instance/quiz.db
systemctl start quiz-web
[ $pull_ok = 1 ] || { echo "git pull 失敗，資料庫已換回正本，網站沒動"; exit 1; }
venv/bin/pip install -q --disable-pip-version-check flask flask_sqlalchemy openpyxl anthropic google-genai edge-tts gunicorn cryptography
export PYTHONUTF8=1
venv/bin/python tools/vocab_renames.py
venv/bin/python import_sheet.py
venv/bin/python tools/dedupe_vocab.py
for f in toeic/toeic_vocab.csv toefl/toefl_vocab.csv basic/basic_vocab.csv general/general_vocab.csv topik/topik_vocab.csv topik/yonsei/extra_vocab.csv jlpt/jlpt_vocab.csv jlpt/textbook/extra_vocab.csv; do
  venv/bin/python import_sheet.py "$f"
done
trap - EXIT
systemctl restart quiz-web
sleep 3
curl -s -o /dev/null -w "網站回應 %{http_code}\n" http://127.0.0.1:5000/
