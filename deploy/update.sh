#!/bin/bash
# 雲端版的 run.bat：備份 → 拉最新程式 → 裝套件 → 匯入單字 → 重啟網站
set -e
cd /opt/quiz-system
d=$(date +%Y%m%d_%H%M%S)
cp instance/quiz.db /opt/quiz-backups/quiz_$d.db
git pull --ff-only
venv/bin/pip install -q --disable-pip-version-check flask flask_sqlalchemy openpyxl anthropic google-genai edge-tts gunicorn
venv/bin/python import_sheet.py
venv/bin/python tools/dedupe_vocab.py
venv/bin/python import_sheet.py toeic/toeic_vocab.csv
venv/bin/python import_sheet.py basic/basic_vocab.csv
venv/bin/python import_sheet.py general/general_vocab.csv
venv/bin/python import_sheet.py topik/topik_vocab.csv
venv/bin/python import_sheet.py jlpt/jlpt_vocab.csv
systemctl restart quiz-web
sleep 3
curl -s -o /dev/null -w "網站回應 %{http_code}\n" http://127.0.0.1:5000/
