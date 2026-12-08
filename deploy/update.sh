#!/bin/bash
# 雲端版的 run.bat：備份 → 拉最新程式 → 裝套件 → 匯入單字 → 重啟網站
set -e
cd /opt/quiz-system
mkdir -p /opt/quiz-backups
d=$(date +%Y%m%d_%H%M%S)
cp instance/quiz.db /opt/quiz-backups/quiz_$d.db
[ -f instance/hr.db ] && cp instance/hr.db /opt/quiz-backups/hr_$d.db   # 打卡區（員工個資，不進 git）
# quiz.db 有進 git，但主機上這份才是正本（學生紀錄）：先放回 git 的版本讓 pull 不衝突，拉完再換回正本
git checkout -- instance/quiz.db
pull_ok=1; git pull --ff-only || pull_ok=0
cp /opt/quiz-backups/quiz_$d.db instance/quiz.db
[ $pull_ok = 1 ] || { echo "git pull 失敗，資料庫已換回正本，網站沒動"; exit 1; }
venv/bin/pip install -q --disable-pip-version-check flask flask_sqlalchemy openpyxl anthropic google-genai edge-tts gunicorn cryptography
export PYTHONUTF8=1
venv/bin/python tools/vocab_renames.py
venv/bin/python import_sheet.py
venv/bin/python tools/dedupe_vocab.py
for f in toeic/toeic_vocab.csv toefl/toefl_vocab.csv basic/basic_vocab.csv general/general_vocab.csv topik/topik_vocab.csv jlpt/jlpt_vocab.csv; do
  venv/bin/python import_sheet.py "$f"
done
systemctl restart quiz-web
sleep 3
curl -s -o /dev/null -w "網站回應 %{http_code}\n" http://127.0.0.1:5000/
