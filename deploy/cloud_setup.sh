#!/bin/bash
# 雲端主機初始安裝（Ubuntu 24.04，用 root 跑一次）
# 用法：bash cloud_setup.sh
# 做的事：裝套件 → 建 /opt/quiz-system → Python 環境 → quiz-web 服務（gunicorn）→ Caddy（自動 https）→ 防火牆 → 每日備份
set -e
export DEBIAN_FRONTEND=noninteractive

echo "[1/7] 安裝系統套件..."
apt-get update -qq
apt-get install -y -qq python3-venv python3-pip git curl ufw debian-keyring debian-archive-keyring apt-transport-https

echo "[2/7] 安裝 Caddy（網站前端，自動申請 https 憑證）..."
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -qq && apt-get install -y -qq caddy
fi

echo "[3/7] 取得程式碼..."
# repo 是公開的，直接用 https 拉，不需要金鑰
if [ ! -d /opt/quiz-system ]; then
  git clone https://github.com/sandra960810/cram-school-quiz-system.git /opt/quiz-system
fi
cd /opt/quiz-system

echo "[4/7] Python 環境與套件..."
[ -d venv ] || python3 -m venv venv
venv/bin/pip install -q --disable-pip-version-check flask flask_sqlalchemy openpyxl anthropic google-genai edge-tts gunicorn cryptography

echo "[5/7] quiz-web 服務（gunicorn，開機自動啟動、掛了自動重啟）..."
cat > /etc/systemd/system/quiz-web.service <<'UNIT'
[Unit]
Description=補習班網站（官網＋AI 學習系統）
After=network.target

[Service]
WorkingDirectory=/opt/quiz-system
Environment=PYTHONUTF8=1
ExecStart=/opt/quiz-system/venv/bin/gunicorn -w 1 --threads 16 --timeout 180 -b 127.0.0.1:5000 app:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable quiz-web

echo "[6/7] Caddy 網站設定..."
[ -f deploy/Caddyfile ] && cp deploy/Caddyfile /etc/caddy/Caddyfile && systemctl enable caddy

echo "[7/7] 防火牆與每日備份..."
ufw allow 22/tcp >/dev/null; ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
ufw --force enable >/dev/null
mkdir -p /opt/quiz-backups
cat > /etc/cron.daily/quiz-backup <<'CRON'
#!/bin/bash
# 每天備份資料庫，保留 30 天
d=$(date +%Y%m%d)
cp /opt/quiz-system/instance/quiz.db /opt/quiz-backups/quiz_$d.db 2>/dev/null
cp /opt/quiz-system/instance/leads.db /opt/quiz-backups/leads_$d.db 2>/dev/null
cp /opt/quiz-system/instance/hr.db /opt/quiz-backups/hr_$d.db 2>/dev/null
cp /opt/quiz-system/instance/classes.db /opt/quiz-backups/classes_$d.db 2>/dev/null
cp -ru /opt/quiz-system/instance/agreement_files /opt/quiz-backups/ 2>/dev/null
find /opt/quiz-backups -name '*.db' -mtime +30 -delete
CRON
chmod +x /etc/cron.daily/quiz-backup

echo "完成。接著把櫃台電腦的 instance/ 資料複製過來，再 systemctl start quiz-web caddy"
