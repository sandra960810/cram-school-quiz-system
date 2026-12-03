# 搬到雲端主機的流程（給 Claude 的筆記）

1. 主機：Vultr 東京 Ubuntu 24.04，使用者在網頁上開（帶著點）。開之前在 Vultr「SSH Keys」加入從櫃台電腦產生的公鑰，開機器時勾選，之後全程免密碼。
2. 在主機上跑 `deploy/cloud_setup.sh`（第一次會印出 deploy key 公鑰 → 用 gh api 加到 repo 的 deploy keys → 重跑）。
3. 從櫃台電腦複製資料（Remote Control，用 scp／rsync）：
   - `instance/` 整個資料夾：quiz.db、leads.db、admin.json、secret_key.txt、mail.json、tts_cache/、speaking_audio/、bank_edits/
   - `ai_key.txt`、`ai_key_paid.txt`（只複製，不讀內容）
   - 音檔不用搬：在主機上跑 tools/make_*_audio.py 重新產生（listening L01–L10、jlpt、topik）
4. `systemctl start quiz-web caddy`，測 https://www.trinity413.com（Cloudflare 的 DNS 這時還指舊通道，先用主機 IP 測）。
5. 切 trinity413.com：使用者的 Cloudflare 帳號把 www 的 CNAME（通道）改成 A 紀錄指主機 IP（帶著點）。通道 site-tunnel 之後可停。
6. 切 tlc.tw：補上 IP 到「tlc.tw 網址切換說明」文件，交給台灣大哥大那邊的同事改兩筆 A 紀錄；同時打開 Caddyfile 的 tlc.tw 區塊、trinity413 改成轉址到 www.tlc.tw；school_site 的 site_url 改成 https://www.tlc.tw、sitemap/canonical 跟著變；Search Console 加 tlc.tw 資源＋網址異動。
7. 舊網站內頁轉址：tlc.tw 切換後，404 的公開頁一律轉首頁（只對 site 網域）。
8. 櫃台電腦：run.bat 照舊可本機用；網站對外改由雲端。守護程式、通道可停。
