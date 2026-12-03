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
# 第一次由 GitHub 唯讀 deploy key 拉下來；金鑰在安裝時產生，公鑰加到 GitHub 的 Deploy keys
if [ ! -f /root/.ssh/id_ed25519 ]; then
  ssh-keygen -t ed25519 -N "" -f /root/.ssh/id_ed25519 -C "quiz-cloud-deploy"
  echo "===== 把下面這行加到 GitHub repo 的 Settings > Deploy keys（唯讀）====="
  cat /root/.ssh/id_ed25519.pub
  echo "====================================================================="
fi
ssh-keyscan github.com >> /root/.ssh/known_hosts 2>/dev/null || true
if [ ! -d /opt/quiz-system ]; then
  git clone git@github.com:sandra960810/cram-school-quiz-system.git /opt/quiz-system || {
    echo "還拉不下來（deploy key 還沒加到 GitHub），加好後重跑這個腳本"; exit 1; }
fi
cd /opt/quiz-system

echo "[4/7] Python 環境與套件..."
[ -d venv ] || python3 -m venv venv
venv/bin/pip install -q --disable-pip-version-check flask flask_sqlalchemy openpyxl anthropic google-genai edge-tts gunicorn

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
find /opt/quiz-backups -name '*.db' -mtime +30 -delete
CRON
chmod +x /etc/cron.daily/quiz-backup

echo "完成。接著把櫃台電腦的 instance/ 資料複製過來，再 systemctl start quiz-web caddy"
