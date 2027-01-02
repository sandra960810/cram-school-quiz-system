# 補習班雅思測驗系統

給 Claude 的專案說明。接手前請先讀完這份。

## 這是什麼

一套給補習班學生用的雅思練習網站，用 Flask + SQLite 寫成。官網和 AI學習系統是同一個程式。

**2026-12-03 起跑在雲端主機**（Vultr 東京，Ubuntu 24.04，IP `167.179.111.28`，程式在 `/opt/quiz-system`）：
gunicorn（systemd 服務 `quiz-web`，開機自動啟動、掛了自動重啟）＋Caddy（自動 https，設定 `deploy/Caddyfile`），
每天自動備份資料庫到 `/opt/quiz-backups`（留 30 天），Vultr 也開了整台自動備份。
官網正式網址 **https://www.tlc.tw**（2026-12-04 切換）：tlc.tw 註冊在 **PChome 買網址**（myname.pchome.com.tw，DNS 是 PChome 代管 ns1/ns2.cyberdns.tw，2027-06 到期），
`@`、`www`、`m` 三筆 A 紀錄指向主機，tlc.tw、m.tlc.tw 轉到 www；**MX、TXT、mail、google… 是 Google Workspace 信箱，一律不能動**（sys、edm、learning 是別的系統，也不要動）。
過渡期用的 **trinity413.com**（Cloudflare，A 紀錄、灰色雲朵 DNS only）照樣指著主機，Caddy 把整站轉到 www.tlc.tw（路徑照留，舊連結都能用）。Search Console 要加 https://www.tlc.tw/ 資源並做網址異動。
補習班以前的各科網址（tlctoeic.tw、tlcielts.tw、tlctoelf.tw、tlcjapan.tw、tlckorea.tw）2026-12 查過已過期沒人註冊；重新買回來後 DNS 指到主機、把 Caddyfile 那一行打開即可

- **雲端的資料庫是正本**（學生紀錄、諮詢名單）。`instance/quiz.db` 雖然有進 git，**絕對不要把別處的 quiz.db 複製到主機上**，也不要從主機以外的地方改資料
- **部署**：PR 合併進 main 後，在主機上跑 `bash /opt/quiz-system/deploy/update.sh`（備份 → 拉程式（會保護主機上的 quiz.db）→ 裝套件 → 匯入單字 → 重啟）。
  從櫃台電腦用 SSH 金鑰連：`ssh -i %USERPROFILE%\.ssh\id_ed25519 root@167.179.111.28`（使用者不用給密碼；金鑰只在櫃台電腦）
- 以前在櫃台電腦跑的 `run.bat`、`share.bat`、`site_tunnel.bat`、`site_guard.bat` 已刪除（使用者要求）。文件裡其他寫「在櫃台電腦雙擊 xxx.bat」的工作
  （產生音檔、設定金鑰、寄信帳號、錄音檢查），現在都要改在主機上跑對應的 python（`/opt/quiz-system/venv/bin/python tools/…`），由 Claude 代做，**不要再請使用者雙擊 .bat**；
  下文說「`run.bat` 會匯入」的，現在是 `deploy/update.sh` 會匯入
- 主機可以連微軟語音服務（edge-tts），所以 `--audio` 檢查、產生音檔都在主機上跑

兩大功能：

1. **單字學習與圖鑑** — 依主題滑卡學單字（右滑熟、左滑不熟），雅思 7,037 個不重複單字，分在 01–10、12–15 共 14 個主題（來源見 `ielts/README.md`）
2. **模擬測驗區** — 聽說讀寫四個技能，各自一套**自製**題庫

## 使用者

補習班經營者，不是工程師。她用滑鼠雙擊 `.bat` 檔操作，不打指令。
因此：

- 任何需要她執行的東西，做成可雙擊的 `.bat`，並把結果寫進 log 檔
- 介面文字、程式註解、commit 訊息一律用**繁體中文**
- 報告結果時講清楚「做了什麼、她要做什麼」，不要只貼指令

## 怎麼跑起來

網站在雲端主機上一直開著（見上面）。開發時本機跑 `python app.py`。

用 Edge 是刻意的：這台電腦沒有安裝任何英文系統語音，Chrome 只有 3 個 Google
語音，而 Edge 內建 46 個微軟神經語音（Sonia、Ryan、Libby…），單字發音自然得多。
`static/ui.js` 會自動挑最好的語音（Natural／Neural 神經語音優先、避開 Maisie 這類兒童聲），挑不到神經語音時會提示改用 Edge。
**英文單字與例句固定美式自然發音**（2026-12 使用者反映「太英國腔」，原本固定英國腔 Sonia）：瀏覽器挑美國神經語音（**Jenny 優先**，其次 Guy、Aria、Michelle…；多語版扣分），
伺服器音檔是 `word_audio.VOCAB_VOICE`（`/tts?accent=EN`＝`en-US-JennyNeural`，同一個人）；**單一個單字放慢到 0.9 倍**（`UI.speak` 自動，例句與指定 `rate` 的不變）。
同一天先換成 Ava，使用者覺得「太像真人、有點不清楚」，改成咬字清楚的 Jenny，不要換回 Ava／Andrew／Emma 這類口語化的新語音；瀏覽器只有別的口音的神經語音時改播伺服器音檔，口音才一致。
**模考錄音不受影響**：雅思口說考官（`speak_test.html`）呼叫 `UI.speak(…, {accent: 'GB'})` 維持英國腔，官網迷你模考照舊用 `/tts` 的 GB（雅思 Sonia）、US（Aria），多益、托福、雅思聽力有自己的聲音表。
換聲音後在櫃台電腦跑 `python tools/check_word_audio.py`（抽查單字與例句：實際產生、比對唸的字，並先放進快取；`--all` 全部做，可中斷續跑）。
**不讓學生自己選語音或口音**（2026-11 使用者要求拿掉）；**右下角的「聲音」按鈕與面板 2026-12 使用者要求整個刪掉**：按鈕音效固定開、語速固定正常（以前存的音效、語速、語音選擇一律忽略），需要慢速的地方由呼叫端指定 `rate`，不要再加回設定按鈕。

其他裝置（**特別是 Android 的 Chrome：連續播放時會一直唸同一個字**）改播伺服器產生的音檔：
`UI.speak` 在瀏覽器沒有神經語音或是 Android 時，改用 `/tts?text=…`（`word_audio.py` 用 edge-tts 產生並快取），
產生失敗才退回瀏覽器語音。所以櫃台電腦要能連上微軟語音服務，`run.bat` 會裝 `edge-tts`。

## 程式結構

```
app.py              Flask 主程式：資料模型、單字學習、測驗區路由
school_site.py      驅勢英日韓公開官網（首頁、課程、校區、諮詢表單、SEO、後台諮詢名單 /admin/leads）；資料在 public_site/site_info.json
listening_bank.py   聽力題庫的載入、渲染與批改
reading_bank.py     閱讀題庫的載入、渲染與批改（判分沿用 listening_bank）
listening/          聽力題庫資料（每回一個資料夾）
  tests.json        題庫清單
  L01/meta.json     該回的標題與說明
  L01/part1~4.json  逐字稿、題組、答案、解析
reading/            閱讀題庫資料：tests.json、R01/meta.json、R01/passage1~3.json
writing_bank.py     寫作題庫的載入、圖表繪製（SVG）與 AI 老師批改
writing/            寫作題庫資料：tests.json、W01/meta.json、W01/task1~2.json
speaking_bank.py    口說題庫的載入、考官台詞流程與 AI 老師評分（沿用寫作的金鑰設定）
speaking/           口說題庫資料：tests.json、S01/test.json…
jlpt_mock.py        日檢模擬考 /jlpt-mock/<學生id>：題庫解析、作答、交卷顯示正解、估計分數（Blueprint）
jlpt_mock/          日檢模擬考題庫 N5.txt～N1.txt、第 2 回起 N5-2.txt…（純文字格式，見 README.md）
jlpt_audio.bat      在櫃台電腦產生日檢模擬考聽解音檔（雙擊）
topik_mock.py       韓檢模擬考 /topik-mock/<學生id>：TOPIK I／II 各十回，作答、交卷顯示正解、算總分與級數、寫作 AI 批改（Blueprint）
topik_mock/         韓檢模擬考題庫 TOPIK1.txt、TOPIK2.txt，第 2 回起 TOPIK1-2.txt…（純文字格式，見 README.md）
topik_audio.bat     在櫃台電腦產生韓檢模擬考聽力音檔（雙擊）
toeic_mock.py       多益模擬考 /toeic-mock/<學生id>：Part 1～7 各多回，聽力逐句 edge-tts 錄音、交卷檢討、錯題本（Blueprint）
toeic_mock/         多益模擬考題庫 P1-1.txt～P7-5.txt（純文字格式，見 README.md）；Part 1 照片在 static/images/toeic_mock/
toefl_mock.py       托福模擬考 /toefl-mock/<學生id>：2026 新制閱讀、聽力各多回，補字母打字題、每組錄音只播一次、錯題本（Blueprint）
toefl_mock/         托福模擬考題庫 R-1.txt、L-1.txt…（純文字格式）、寫作 W-1.json、口說 S-1.json…（見 README.md）
toefl_ws.py         托福模擬考的寫作、口說：作答、錄音、AI 老師評分（Blueprint，掛在 /toefl-mock 底下）
set_ai_key.bat      在櫃台電腦設定 AI 老師的 API 金鑰（存進 ai_key.txt，不進 git）
set_mail.bat        設定官網諮詢通知信的寄件帳號（instance/mail.json，不進 git）
set_ai_paid_key.bat 設定備用付費金鑰（ai_key_paid.txt，不進 git）：免費 Gemini 額度用完時自動改用
ai_tutor.py         AI 學習教練（Blueprint）：錯題解釋、弱點練習 /ai/<id>/practice、學習報告 /ai/<id>/report、單字記憶法；前端 static/ai_tutor.js／ai_tutor.css
templates/          Jinja 樣板
static/ui.js        共用：音效、動畫、英文發音挑選
static/theme.css    全站色系（色彩變數），每一頁都要先載入；換色只改這一份
static/icons.svg    全站線條圖示（取代 emoji）；icons.py 提供樣板用的 icon()
static/exam.css     測驗頁共用樣式
tools/              產生音檔與檢查題庫的腳本
import_sheet.py     從 vocab_master.xlsx 匯入單字（run.bat 會跑）
tools/dedupe_vocab.py  合併同課程的重複單字並轉移學生紀錄（run.bat 匯入後會跑）
word_audio.py       單字／例句發音音檔 /tts（edge-tts 產生、快取在 instance/tts_cache/；英文單字美式 Jenny，檢查與預先產生：tools/check_word_audio.py）
vocab_quiz.py       單字測驗區：出題、批改、交卷（Blueprint，由 app.py 最後面 register 掛上）
word_roots.py       建構式字彙：英文單字的字根／字首／字尾家族、單字卡上的同家族字、推薦整組背（Blueprint）
morphology/roots.txt  字根字首資料（一行一組，字依字源人工挑選）；改完跑 tools/check_word_roots.py
phonics.py          英文零基礎的「學發音」頁 /phonics/<學生id>：只有單字＋KK 音標＋聽／慢慢聽（2026-11 簡化）
alphabet.py         日文五十音 /kana/<學生id>、韓文 40 音 /hangul/<學生id> 入門教學（前端 static/alphabet.js／alphabet.css，樣板 alphabet_kana.html、alphabet_hangul.html；檢查 tools/check_alphabet.py）
pronunciation/      單字 KK 音標 kk.json（tools/make_pronunciation.py 由 CMU 發音字典產生，見 README）
basic/、general/    英文零基礎、一般英文的單字 CSV 與來源授權說明（README.md）
accounts.py         學生註冊／登入（/register、/login）、每個請求前的權限檢查 guard()、工作人員審核開通頁 /admin/students
classes.py          排課選課扣課系統（Blueprint）：後台 /admin/classes、學生 /classes/<id>；資料 instance/classes.db、初始資料 classes_seed/
staff_hr.py         打卡區 /admin/hr：員工建檔、內部公告簽名、GPS 打卡與休息計時、工時日曆、排班審核（資料 instance/hr.db）
admin.py            工作人員後台 /admin：帳號密碼登入、工作人員帳號管理 /admin/staff（只有管理者）；單字編輯目前暫停（EDITOR_ENABLED=False，程式保留）
admin_bank.py       管理員後台 /admin/bank：聽說讀寫題庫的新增、編輯、刪除（編輯頁的前端在 static/admin_bank.js）
bank_store.py       題庫存取層：原始題庫＋後台改動（instance/bank_edits/，不進 git）
reset_admin_password.bat  忘記管理者密碼時移除管理者帳號（工作人員帳號保留），回到本機重新建立（tools/reset_admin.py）
deploy/             雲端主機（Vultr Ubuntu 24.04）部署工具：cloud_setup.sh 一鍵安裝（gunicorn＋Caddy＋systemd＋每日備份）、
                    Caddyfile（自動 https；正式網址 www.tlc.tw，trinity413 轉址過去）、update.sh（部署：拉最新程式並重啟）、MIGRATE.md（完整搬家步驟）
topik/              韓檢 1～6 級單字 CSV 與來源說明（README.md）
static/hangul_keyboard.js  韓文鍵盤（樣式 hangul_keyboard.css）：韓檢單字測驗的打字題、模擬考寫作用（沒有韓文輸入法的電腦、手機也能打）
jlpt/               日檢 N5～N1 單字 CSV（含「讀音」欄）與來源說明（README.md）
jp_verbs.py         日文動詞變化（日檢單字卡的「動詞變化」）
static/kana_keyboard.js    日文輸入：羅馬拼音自動轉假名＋五十音鍵盤（日檢打字題、單字搜尋用）
```

資料模型都在 `app.py` 上半部：`Student`、`Vocabulary`、`LearningProgress`、
`Favorite`、`TestAttempt`、`TestAnswer`、`TestMistake`、`WritingDraft`。
啟動時會自動補欄位（`PRAGMA table_info` 檢查後 `ALTER TABLE`），不用寫 migration。

## 考試類型（雅思、多益…）

網站會涵蓋多種考試（雅思、多益、英文零基礎、一般英文、韓檢、日檢），設定集中在 `exams.py` 的 `EXAMS`：

- `/dashboard/<學生id>` 是**選擇考試**頁（卡片說明是 `EXAMS` 的 `desc`，2026-12 使用者要求精簡：一行「單字庫・背單字神器・模考」這種短句、各科格式一致，不要再寫長）；`/dashboard/<學生id>/<考試>`（ielts、toeic）是該考試的功能選單
- 目前在哪個考試記在 cookie `exam`，單字學習、單字測驗都只看該考試的課程（`Vocabulary.category`，
  例如 `IELTS`、`TOEIC`），用 `exams.course_of(student)` 取得，**不要再用 `student.enrolled_course`**
- `features` 決定開哪些功能：雅思有 learn／vocab_quiz／exam，多益有 learn／vocab_quiz／mock（Part 1～7 模擬考），一般英文有 learn／vocab_quiz，
  零基礎多一個 phonics（ABC 與發音教學）；`/exam/` 一律算雅思、`/phonics/` 一律算零基礎
- 主題清單 `OFFICIAL_THEMES` 每筆有 `course`；多益主題編號是 T01–T12、零基礎 B01–B13、一般英文 G01–G15，避免和雅思 01–15 混在一起
- 色系：**全站同一套官網色系**（2026-11 使用者要求「測驗系統的設計直接跟官網風格一樣」，原本各考試各一色已拿掉）。每個樣板的 `<html data-exam="{{ exam.key }}">` 還在（韓文、日文的發音與字型要用），`theme.css` 不再依它換色
- 之後做登入與後台開通權限：改 `exams.exams_for(student)` 依學生權限回傳可用考試即可
- 托福單字在 `toefl/toefl_vocab.csv`（主題 F01–F16，`tools/make_toefl_vocab.py` 產生，見 `toefl/README.md`），`run.bat` 會匯入；字根字首也開放托福（`word_roots.ENGLISH_COURSES`）
- 多益單字在 `toeic/toeic_vocab.csv`（TSL＋BSL＋NGSL 三份開放字表 4,002 字＋2026-11 從雅思字庫補 1,003 字，共 5,005 字，CC BY-SA 4.0，來源與改動見 `toeic/README.md`），
  `run.bat` 會匯入
- 零基礎單字在 `basic/basic_vocab.csv`（2,006 字，國中小程度、例句刻意很短），一般英文在 `general/general_vocab.csv`
  （4,032 個日常生活字）。**兩區互不重複**，各自也沒有重複字；來源是 NGSL＋OpenSubtitles 字頻（CC BY-SA 4.0），
  中文意思與例句原創，見各資料夾的 `README.md`。`run.bat` 會匯入。加字時兩份都要檢查不重複
- **韓檢（topik，莓果紅）**：單字依等級分成 K1～K6 六個主題（1～6 級），共 6,630 字，來源與分級方式見 `topik/README.md`。
  - **逐級開通**：學生可用的等級由 `exams.open_levels(student, exam)` 決定，讀 `Student.unlocked_levels`
    （JSON，例如 `{"topik": [1, 2]}`；空的＝全部開放）。沒開通的等級（`app.locked_theme_ids`）在單字學習區顯示
    「尚未開通」、主題頁回 403，也不會出現在單字測驗與收藏。之後接購買紀錄或後台，只要寫這個欄位
  - 韓文頁面（`<html data-exam="topik">`）：`UI.speak` 唸韓文（伺服器音檔 `/tts?accent=KR` 用 `ko-KR-SunHiNeural`，
    瀏覽器語音挑 ko-KR），發音設定和英文分開存；圖鑑分頁依第一個字的子音（ㄱㄴㄷ…，`first_letter`）
  - 單字測驗：例句填空由 `vocab_quiz.find_cloze_ko` 辨認活用形（가다→가요、봤어요、했어요），
    不規則活用在例句裡用 `[ ]` 標出（顯示例句時 `clean_sentence` 會拿掉括號）；拼寫與填空提示只給子音（ㅈㅇㅇ），
    打字題有韓文鍵盤（實體鍵盤照 2 벌식鍵位打，或點螢幕按鍵）
  - 「英文解釋」欄放漢字（`漢字：學校`），單字卡顯示在中文意思下面
  - **延世韓語課本單字**（2027-01，`textbook.py`，說明見 `topik/yonsei/README.md`）：單字庫首頁 K1～K6 **上面**選冊數、再選課次，學生看得到的地方一律叫「韓語課本」「韓語 1」，**不要寫延世**（2027-01-02 使用者要求「延世兩個字拿掉 然後這區放上面」；資料庫的主題名稱仍是 `延世韓語課本`，不要改），主題代號 `Y冊-課`（`Y3-1`）。
    K1～K6 有的字用同一張卡（學習紀錄、收藏互通），沒有的在 `topik/yonsei/extra_vocab.csv`。
    **開通時逐冊勾選**（2027-01-02 使用者要求「課本單字部分在開通的時候也要可以勾選冊數 權益書也要更新」，取代「第 n 冊跟著韓檢第 n 級開通」）：登記表與判斷都在 `textbook_books.py`（代號韓語 Y1～Y4、日文 J1～J7，**公開後代號不能改**），
    存在 `Student.access` 該考試的 `books`；有這個欄位的學生只看得到有勾的冊數（沒勾的完全不顯示），和單字等級分開。沒有這個欄位的（上線前開通的）照舊跟著級數，不收回；工作人員在審核頁儲存後才改成照勾的。
    新開通、選班別時依級數先勾好。協議書的 AI學習系統開通科目表在等級下面多一行「課本單字：☐第1冊…」，簽署後照勾的開通；某一冊新公開時 `agreements._add_ai_books` 啟動時自動補到範本與尚未簽署的協議書，已簽署的不動。新竹版沒有這張表，冊數在協議書頁「AI學習系統開通」調整
    **`books.json` 的 `published` 是 false 的冊數學生看不到；沒和補習班的課本對照過，不要改成 true**。改完跑 `python tools/make_yonsei.py` 和 `python tools/check_textbook.py`
- **日檢（jlpt，抹茶綠）**：單字依等級分成 N5～N1 五個主題（`level` 5～1，逐級開通和韓檢共用 `Student.unlocked_levels`，
  例如 `{"jlpt": [5, 4]}`），來源與各級字數見 `jlpt/README.md`
  - `Vocabulary.reading` 存假名讀音（只有日檢用；兩種讀法用「／」隔開）。單字卡、圖鑑、搜尋結果顯示讀音；
    播放單字唸讀音（`say_text`，語音唸漢字可能唸錯）；伺服器音檔 `/tts?accent=JP` 用 `ja-JP-NanamiNeural`
  - 圖鑑依讀音五十音排序，分頁是「あ行、か行…」（`first_letter(word, reading)`，濁音併到清音那行）
  - 搜尋比對讀音：平假名、片假名、羅馬拼音（前端用 `KanaKeyboard.romajiToKana` 轉）都找得到；中文意思照常
  - **動詞變化**：單字卡（滑卡和點開的單字卡）上，動詞與する動詞有「動詞變化」可展開（ます形、ない形、た形、なかった形、て形、
    可能、意向、ば形、被動、使役、命令），寫法和讀音一起變、點一下會唸；由 `jp_verbs.conjugations()` 依「詞性」欄判斷種類
    （第一類＝五段、第二類＝一段、第三類＝する／来る；名詞・する動詞顯示「〇〇する」的變化），不靠字尾猜。展開與否記在 localStorage
  - 日文頁面元素加 `lang="ja"`，`theme.css` 的 `:lang(ja)` 換成日文字型（同一個漢字中日字形不同）
  - 單字測驗：例句裡用 `[寫法|讀音]` 標出填空處（`vocab_quiz.find_cloze_ja`），**漢字或假名都算對**（題目 JSON 的 `accept`），
    比對用 `normalize_ja`（片假名＝平假名、全半形統一；不能用 `normalize`，它會把濁音點去掉）；
    前端 `normJa()` 要一致。打字題有 `kana_keyboard.js`：鍵盤打羅馬拼音自動變假名、五十音鍵盤可以點，
    鍵盤上方可切換「ひらがな／カタカナ」（片假名模式下點的、羅馬拼音轉的都是片假名，選擇記在 localStorage）
  - **日文課本單字**（2027-01-02 使用者要求「日文同理 N4-N5是用大家的日本語 初階I 到進階II 剩下用TRY」，說明與來源見 `jlpt/textbook/README.md`）：和韓語課本同一套程式（`textbook.py` 的 `SERIES`），放在 N5～N1 **上面**，
    畫面只寫「日文課本」「日文 初階I」，**不寫教材書名**。代號 J1～J4＝初階I～進階II（第 1～50 課，接續編號）、J5～J7＝N3～N1，課次 `J1-3`。課次裡的字照課本順序、不排五十音。
    字庫沒有的字在 `jlpt/textbook/extra_vocab.csv`；初階、進階兩份來源沒有都出現的字在 `pending.csv`，**沒核對過課本不要公開**。
    N3～N1（同一天完成，11／14／10 章）照使用者上傳的出版社單字表，只取各章的日文單字，中文與例句自己寫；**出版社的翻譯與 PDF 不要放進 repo**。同漢字不同唸法的另立單字卡（都→みやこ），不要併回去。改完跑 `python tools/make_textbook_ja.py` 和 `python tools/check_textbook_ja.py`
- 學發音（`phonics.py`）：**2026-11 使用者要求「不要這麼複雜」，只留 KK 音標和單字怎麼唸**。選零基礎／一般英文主題，
  上方大卡片顯示單字、KK 音標（`pronunciation/kk.json`，含重音符號 ˈ）、中文，按「聽」（正常速度）或「慢慢聽」（rate 0.55）；
  下方列出整個主題的字（單字＋KK＋中文），點一下就唸。上次練到的主題和位置記在 localStorage。
  原本的 ABC 字母、發音規則課、聽音選字、音節拆解、跟讀評分都已拿掉，不要再加回去，除非使用者要求。
  同一個選單最下面有「常見字尾」（`phonics.SUFFIXES`：-tion、-sion、-ing、-ed 的三種念法、-es、-er、-or、-ture、-ly、-y、-ful、-less、-ness、-ment、-ous），
  `/phonics/<id>/words?suffix=tion` 回 `{suffix, words}`；畫面把單字結尾的字尾和 KK 結尾的念法標顏色，所以**例字的 KK 一定要以該念法結尾**
  （kk.json 沒有的變化形如 jumped、boxes，KK 直接寫在 SUFFIXES 裡）
  加新單字後要重跑 `python tools/make_pronunciation.py cmudict.dict`

- **日文五十音、韓文 40 音**（`alphabet.py`，2026-12 使用者要求「AI學習系統的日文要加入 50 音（平假片假），韓文要加入 40 音教學」）：
  日檢、韓檢功能選單第一張卡片「50 音」「40 音」（2026-12-30 使用者要求「刪掉學」「50音一樣」），**跟著單字庫（learn）開通**（`FEATURE_PATHS` 的 `/kana/`、`/hangul/`，不另外加功能代號，已開通單字庫的學生直接看得到）。
  版面照英文「學發音」：大卡片（字、羅馬拼音、例字、提示、聽／慢慢聽）＋點一下就唸的字表。
  日文：清音 46、濁音・半濁音 25、拗音 33 三張表，可切換平假名／片假名／對照，片假名模式給外來語例字；發音一律送平假名（快取共用）。
  韓文：子音 19（基本 14＋雙子音 5）、母音 21（基本 10＋複合 11），子音可聽名稱（기역）與配 ㅏ 的字（가），**子音不單獨送給語音唸**；「拼拼看」子音＋母音組字、14×10 反切表。
  兩頁都有「小測驗」（聽音選字、看字選讀音，10 題，答錯的可以重練，最佳成績存 localStorage）；同音的字（じ／ぢ、ㅐ／ㅔ、ㅙ／ㅚ／ㅞ）不會同時當選項。
  **假名的發音用事先做好的檔案 `static/audio/kana/`（104 個，進 git）**（2027-01-02 使用者反映五十音「聲調很詭異」）：單一個假名送語音，長度只有 0.1～0.2 秒、句尾忽高忽低像問句，
  所以用 `tools/make_kana_audio.py` 改成音高平穩、句尾微降、長度一致；五十音頁與 IG、脆日文頁共用（`UI.speak` 的 `src`、`alphabet.kana_audio`），例字與單字庫照舊走語音，不要改回 `/tts`。網址會自動帶版本，重做後不會播到舊檔。
  韓文 40 音、英文字母量過都是正常的下降語調，照舊
  改資料後跑 `python tools/check_alphabet.py`，主機上加 `--audio` 先把每個會唸的字產生好

## 驅勢英日韓公開官網（school_site.py）

- 補習班品牌是「**驅勢英日韓**」（驅勢語言教育中心），使用者有時打成「趨勢」，網頁上一律用「驅勢」
- Logo 在 `static/images/site/`（logo.png 原圖、emblem.png 頁首圖騰（透明底，2026-11 使用者要求去背並放大）、favicon.png）；英文名 Trinity Language。標語與簡介是使用者提供的文字整理改寫
- 課程的上課時間、師資、費用使用者說「請學生諮詢」：空白時課程頁顯示諮詢區塊（不再顯示待填）；營業時間、Email 先不放，空白就不顯示
- 五個校區（台北站前、桃園站前、桃園南崁、中壢站前、新竹站前；大直內湖校已沒開）的地址電話在 `site_info.json`，台北是館前路 36 號 3 樓（使用者確認）；`map_url` 空白會自動用地址產生 Google 地圖連結

2026-11 使用者要求：原本官網 www.tlc.tw 掛掉（DNS 指向補習班自己一台 Windows Server 2012 R2，網站已不在、https 憑證無效；
tlc.tw 的 DNS 在 cyberdns.tw，**MX 是 Google Workspace，動 DNS 時信箱紀錄一定要保留**），新官網直接做在這個網站裡：

- **官網介紹學員線上學習系統**（2026-11 使用者決定單字學習與模考系統上線，原本「先不提」取消）：`_m.html` 的 `system_block`（`#system`，`.h-sys`），**每個功能寫清楚、改編原版排版、強調 AI 並有 AI 視覺化**（使用者要求）：上面淺色科技感 AI 區（使用者不要深色底；狀態列「AI TUTOR · N MODULES ONLINE」、格線與掃描光，每個 AI 功能一張卡：`ai_viz()` 小圖（對話框、長條圖、批改、聲波、折線、節點）、名稱、說明、適用科目），中間淺色學習功能卡，下面是原版的各科一列短標籤（`COURSES` 的 `sys`，只在主頁面）。**最上面是系統實際畫面**（`school_site.SYSTEM_SHOTS`，圖在 `static/images/site/system/`，用示範帳號從系統截圖：手機框＋瀏覽器框橫排，2026-11 使用者要求放系統預覽圖；**每一科放自己那一科的畫面**（使用者要求「每一科的預覽圖都要不一樣、要符合系統」，檔名 `<考試>-<畫面>.webp`），各科頁面只顯示 `exams` 有該科的圖，主頁面顯示 `exams` 有 `main` 的（每科挑一張））。**這區直接接在諮詢表單下面**（主頁面與各科頁面都是，2026-11 使用者要求）。資料在 `school_site.SYSTEM_FEATURES`（`exams` 哪些科目有、`detail` 各科專屬頁面改用的說明），**只寫系統真的有的功能**；主頁面列全部，各科專屬頁面（`?exam=`）與課程頁只列該科有的，托福 2026-12 加入（單字庫、背單字神器、字根字首、閱讀聽力模考與 AI 功能；系統畫面 `toefl-*.webp` 用示範帳號在托福區截圖，使用者要求「官網托福的部分也要加入 AI 學習系統的說明」）；多益 2026-12 加入模擬考（`toeic-mock.webp`：示範帳號的多益模擬考首頁 Part 1～7 大卡片，「線上模擬考」功能卡也列多益；使用者要求多益區比照雅思、托福介紹模擬考）；區塊底下有「學員登入」（`/login`）。已登入的學生開 `/` 也是看官網；
  **版面與配色（2026-11 使用者給兩張參考圖改版）**：米白底 `--brand-bg`、近黑字與按鈕 `--brand-ink`、細灰分隔線 `--brand-line`、黑色頁尾，重點色是低彩度的芥末黃 `--brand-gold`（眉標短線、編號、招生區淺底）與霧藍 `--brand-ai`（AI 元素），使用者要求兩色「不能太搶眼」（變數都在 `theme.css` 開頭）；
  大字粗體標題、細線分隔、不用圓角大卡片與陰影。首頁 `home.html`（`h-*` 樣式）照參考圖：主視覺（左側直排細欄＋大字標題「你的多益實力有幾分？」（科技感動態：進場每個字解碼定格、滑鼠附近亮起細格線，site.js 的 `heroTitle`；**固定是多益、不輪播**（2026-11 使用者要求「先多益就好，不要輪播」）；**廣告連結決定最上面是哪個考試**（使用者要求：之後下廣告，從多益廣告進來最上面就是多益並加上簡單課程介紹，以此類推）：`/?exam=toeic|ielts|toefl|jlpt|topik`（也認 `utm_content`／`utm_campaign` 等於考試代號，`school_site.hero_course`），標題與按鈕換成該考試；**廣告進來的版本在諮詢表單下面先接「學校＋該課程介紹」`#intro`（`.h-adi`：關於驅勢、三個為什麼選驅勢、課程卡片：課程說明、開課校區、時間費用請諮詢，照片 class.jpg）；**有使用者提供課程文案的科目（`school_site.PROGRAMS`，目前有多益、雅思、韓文、日文；`parts` 的項目可以只是一句字串（沒有小標）；`intro` 可以是多段（list）、`close_parts` 是結語區的條列；特色卡是 dict：`d` 段落、`parts` 小項目、`list` 條列、`after`、`wide` 佔兩列、`full` 拉滿整排）不放照片課程卡**，右邊改成文案標題區（標題、實體課＋線上直播＋AI 標籤、副標、介紹），下面整排「八大課程特色」三欄卡片（Part 1～7 那張佔兩列）與結語，**文字照使用者原文，不要改寫**，再接「學員心得」`#reviews`（`.h-rev`），然後才是 AI 線上模考等**（2026-11 使用者要求）；這時頁面下方的「為什麼選驅勢」「關於」不顯示（不重複）；**各科專屬頁面只放那一科的模考入口**（`.h-acc.is-one`，不是展開式），**也不放其他課程的入口**（01～05 課程列表 `#courses` 不顯示），主頁面（沒帶參數）維持五科模考與課程列表都放（2026-11 使用者要求）。學員心得讀 `site_info.json` 的 `testimonials`（course、name、result、text，`school_site.reviews_for` 同課程排前、**每科最多 9 則，全部直接排出來、不輪播**（電腦三欄、平板兩欄、手機一欄；2026-11 使用者要求「全部擺出來不用這樣了」）；照片區縮小），**只放補習班提供的真實心得，不要自己編**（目前 44 則（多益、雅思、日檢、韓檢各 9 則，托福 8 則：可公開的只有 8 位）取自使用者硬碟「Trinity 學員心得」裡已公開的文章與心得海報（海報上的標題句），名字中間用 O 遮，資料夾標示不能公開的不用；**每則有去背照片** `photo`（`static/images/site/reviews/<考試>-<n>.webp`，硬碟裡補習班已去背的生活照，沒有的用 rembg 從已發佈的海報摳圖），卡片上方人像站在淺金半圓上），沒資料顯示待填；沒帶參數就是多益、沒有這兩塊；canonical 一律是首頁）＋黑按鈕與圓圈箭頭連結，**右側是科技感面板**（2026-11 使用者要求把 AI 模考卡片的 `tech_panel` 樣式結合到最上方，取代原本的大照片：藍黑底、電路線、聲波、分數環，大字是該科英文代號，跟著 `?exam=` 換，上面小字固定是「實體課 · 線上課 · 專屬 AI 學習系統」（使用者要求），**文字排版要有科技感**（使用者要求）：白字靠左、整體比原本往下移一點（2026-11 使用者要求，曾試過置中後還原）；三個小字排成一行白字、中間用 × 隔開：實體課 × 線上課 × 專屬 AI 學習系統（使用者要求不要編號、不要框框、整行白色），大字考試代號用等寬字＋外框殘影（偶爾輕微閃動），下面一行等寬字系統狀態「AI MOCK TEST · INSTANT SCORE_」；`tech_panel(…, h=270, cls='h-hero-tech', tx=44, chips=[…])`，樣式在 site.css 的 `.h-hero-tech .t-chip-*`、`.t-label-mono`、`.t-status`），交界壓旋轉的圓形 AI 徽章）；主按鈕 `.h-go` 靠右、**橘底黑字膠囊形**（使用者指定 Claude 的橘 `--brand-orange`、圓角，右邊黑色圓形箭頭），「其他模考」在左
  **主視覺右邊的活動輪播**（2026-12 使用者要求「這個區塊要和週年慶訊息輪播」）：活動期間（`school_site.PROMO` 的 start～end，台灣日期）科技感面板和活動訊息每 1.8 秒自動往同一個方向滑到下一張（**不要來回**：最後一張也是往前滑回第一張，site.js 在頭尾各放一張複製的；使用者要求「自動絲滑」「一到兩秒一換」，試過 2 秒嫌慢、1.2 秒嫌太快「使用者可以自己滑」：滑鼠或手指按住左右拖就切換、拖時畫面跟著走；`.h-track` 整列 translateX、下方短線是進度條；`.h-slides`、site.js 的 `heroSlides`，點短線或手機左右滑切換），週年慶那張要有廣告感（使用者要求）：咖啡色格線底 `--promo-brown`（字要清楚：白字、亮金 `--promo-gold`、不用等寬細字、加碼卡片實色深底，2026-12 使用者要求「字體更清晰」）（使用者要求咖啡色、但不要照 FB 例圖）、限時優惠＋倒數天數標籤、超大粗體「週年慶」、奶油色圓形大「85 折」（正的、不傾斜，「85」和「折」並排置中；原本斜放、折字壓在數字上使用者說怪）、四項加碼編號卡片、斜向流光、橘色「立即諮詢」捲到表單、LINE ID；過了 end 自動只剩科技感面板。下次活動改 `PROMO`
  → **諮詢表單 `#consult`**（使用者要求主視覺結束後直接接個資表單、展開著可以直接填：姓名、電話、校區、課程、同意個資；送到 `/contact` 共用同一套檢查與 csrf，填錯在諮詢頁顯示並保留內容；課程勾選框日檢、韓檢顯示成「日文」「韓文」（`COURSES` 的 `form` 欄位，名單也記這個名字，2026-11 使用者要求）；廣告進來時該課程先勾好，`source` 記「首頁表單（某某廣告）」；**表單框框都圓角**（使用者要求：外框、輸入框、下拉選單、按鈕，`.s-form` 共用，諮詢頁也一樣））
  → AI 線上模考（**展開卡片**：使用者給影片要的互動，**預設全部閉合、四張平均分寬佔滿整排**（橫排大字考試代號＋說明），滑鼠移到哪張（停 0.12 秒）它才展開、其他縮成 104px 直條，滑鼠離開整排就回到平均；也可以點或用鍵盤 Tab；不自動輪播；展開 0.75 秒（使用者要「用原本的速度」）；舞台高 500px、超出內文寬到 1360px；淺色細格線舞台（使用者不要深色底）；`.h-acc`，site.js 加 `.is-ready` 才變展開式；手機（760px 以下）四條上下排列，預設平均高度（依畫面高度算 `--bar`），點哪條就展開哪條、其他縮成細條，展開高度由 site.js 量內容寫進 `--open-h`，展開後自動捲到看得到（使用者要求「手機也是直條，點哪個展開哪個，大小配合介面」，取代原本的左右滑動卡片）；卡片右邊是 `_m.html` 的 `tech_panel` 科技感面板：藍黑底 `--brand-tech`、電路線、聲波、分數環，使用者要求「強調 AI 不是放 AI 字樣，要有科技感」）→ 課程（左照片＋學習地圖 STEP 1 英文零基礎／STEP 2 檢定衝刺・高分，右邊 01～05 大字編號列表，**點了連到各科專屬頁面 `/?exam=`**（使用者要求））
  → 為什麼選驅勢（**取自補習班手冊「Trinity is the best choice」的前六點**（使用者要求只放前六個），**第七點「實體課＋線上直播課」**（原本的「課程招生中」區塊使用者要求拿掉，線上課改寫在這裡，佔滿一整列），2026-11 使用者說「這裡面的內容都可以用」：`school_site.WHY`（標題、說明、短說明），主頁面三欄，各科專屬頁面的學校介紹用短說明，排成橫向小卡、每點前面配線條小圖（`WHY` 第 4 欄是圖示名稱，2026-11 使用者要求不要直列清單））→ **程度分級制度 `#levels`（`.h-cefr`，只在主頁面）**：手冊「TRINITY 專業程度分級制度」，**照手冊做成長條圖**（使用者要求「還是放圖表」）：LEVEL 1～6 六色長條（`theme.css` 的 `--lv1`～`--lv6`，照手冊原色：藍灰→橄欖綠→橘→深紅→咖啡→深藍黑；2026-11 試過網站色調、低飽和、灰藍橘後，使用者要求「改回這個」，不要再改；多益頁照證書色、彩度調低）由低到高、條內是課程內容，下面是程度名稱與 CEFR A1～C2，再下面各檢定（GEPT、TOEIC、IELTS、TOEFL-iBT）分數對齊 B1～C2 那四欄，最底是雙語教學／全英教學→國外語言學校；手機整張圖左右滑。資料在 `school_site.CEFR_LEVELS`、`CEFR_EXAMS`，只寫手冊上有的。**各科專屬頁面與課程頁放該科的 CEFR 對照**（`_m.html` 的 `cefr_block`，`#cefr`，A1～C2 六格，資料 `CEFR_BY_EXAM`）：多益、雅思照手冊、托福照 ETS 官方 2026 新計分的 CEFR 門檻（2026-11 使用者同意，主頁面長條圖的托福列也改成 44／72／95／114）（**多益另有「多益分數介紹」**：總分／聽力／閱讀的分數範圍與題數、ETS 五色證書（橘 10–215、棕 220–465、綠 470–725、藍 730–855、金 860–990，色碼 `theme.css` 的 `--toeic-*`），CEFR 卡片照該分數的證書顏色上色，各色證書有能力說明（照多益台灣代理忠欣公司的說明，不自己編）；2026-11 使用者要求），日檢照官方 2025 年 12 月起成績單附的 CEFR 參考等級（依總分），韓檢官方沒有對照不放。**每一科都有等級說明**（2026-11 使用者要求「每個科目都跟多益一樣要加上等級說明」）：`CEFR_BY_EXAM` 的 `parts`（考試架構與分數）、`grades`（各級能力說明，（級數、分數、色階 1～6、說明））；雅思 Band 1～9 照 IELTS 官方說明、托福照 ETS 2026 年 1 月起的 1～6 級新計分（附舊制 0～120 對照）、日檢照官方「認定の目安」與合格分數、韓檢照 TOPIK 官方等級評價標準（韓檢只有說明、沒有 CEFR 六格）、零基礎列手冊的 LEVEL 1～6，都是翻譯整理、不自己編 → 關於（左文右照片）。照片不重複使用；舊的底部測驗區塊已拿掉（AI 線上模考已有入口，不重複）。
  **新版官網要使用者在預覽確認後才上線**（2026-11 使用者說「先檢查確定可以後再上線」）：預覽在櫃台電腦 `C:\Users\TLC-5\Desktop\quiz-preview`（git worktree，5001 埠，只有本機看得到，桌面捷徑「預覽新版官網」）。
  **科技感互動**（2026-11 使用者要求「整個網站的交互設計改得更有科技感」）：`static/site.js`＋`site.css` 最後的「科技感互動」段：捲到才浮現、眉標打字游標、編號解碼、卡片跟滑鼠的霧藍光暈與四角 HUD 框、照片格線與掃描線、頁首閱讀進度線、頁尾流光；
  首頁「關於」照片上疊 AI 圓環（`.t-hud-ring`）。電腦設定減少動態時不跑動畫，沒有 JS 內容照常顯示。
  **AI 元素只放在真的有 AI 的地方**（迷你模考、AI 弱點診斷）：`_m.html` 的 `ai_chip()` 晶片圖示、`.s-ai-pill` 藍色 AI 標籤。
  2026-11 使用者兩次要求拿掉重複：本頁目錄、重點數字、地球圖、底部聯絡區塊、每列「看課程」、學習地圖按鈕、選單的「免費諮詢」都拿掉了（頁首已有「預約諮詢」）。
  **同樣的內容不要重複**（使用者要求；例如「實體＋線上」「零基礎～高階」只出現在一個地方）。**首頁不另放校區區塊**（使用者要求），
  **頁首選單最前面是「首頁」，細線隔開後是各科主頁入口**（2026-11 使用者要求：多益、雅思、托福、日文、韓文（日檢、韓檢的課程名稱 `COURSES` 的 `name` 是「日文」「韓文」，選單、頁尾、課程列表都這樣顯示；講考試本身（迷你模考、CEFR 對照）用 `exam` 欄位的「日檢」「韓檢」；2026-11 使用者要求「都改」），連到 `/?exam=…`，和廣告進來的版本一樣，目前那科畫底線），細線隔開後是「課程介紹」「校區」；**頁首右邊有「AI 學習系統」入口**（橘黃圓角按鈕，和「進入測驗」同色，連到 `/login`；手機版放在第一行 Logo 右邊，第二行是可左右滑的各科選單、目前那科自動捲到看得到，2026-11 使用者要求「手機板最上面也要用好」）；頂端「課程介紹」捲到首頁的課程區 `#courses`（使用者要求不跳到 /courses），「校區」連到頁尾的校區欄。重點文字取自補習班自己的 IG 海報。照片只能用可免費商用的圖庫（來源見 `static/images/site/README.md`）
- **零基礎英文算一個科目**（2026-11 使用者要求）：`COURSES` 的 `basic`（選單、`/?exam=basic`、`/courses/basic`、課程列表 06、諮詢表單都有），內容是系統的英文零基礎＋一般英文；沒有迷你模考，主視覺標題用 `hero` 欄位（「零基礎英文／從發音開始學」）、按鈕是諮詢；CEFR 對照放手冊的 LEVEL 1、2
- 公開頁：`/` 首頁、`/courses`、`/courses/<toeic|ielts|toefl|jlpt|topik|basic>`、`/campus/<校區>`、
  `/mock-test`（迷你模考總覽；**入口放在各課程頁**（使用者要求，hero 按鈕＋課程資訊上方的卡片）與首頁，頂端選單不放；多益、雅思、托福、日檢、韓檢都有，`school_site.MOCKS_READY`、說明文字 `MOCK_BLURB`）、`/contact` 免費諮詢表單、`/privacy` 個資蒐集說明
- 樣板在 `templates/site/`、樣式 `static/site.css`；顏色照樣用 `theme.css` 變數（托福 `.exam-tone-toefl`、LINE 綠 `--line-green`）
- **補習班資料在 `public_site/site_info.json`**（電話、地址、LINE 連結、各課程上課時間／師資／費用…）。空白欄位網頁顯示黃色「待填」，
  結構化資料會略過。**不要自己編課程內容、價格、學員見證**，只寫網站真的有的東西（字數、模考回數）
- SEO：每頁 title／description／keywords／canonical（用 `site_url`）／Open Graph、JSON-LD（EducationalOrganization、各校區、Course、
  BreadcrumbList）、`/sitemap.xml`、`/robots.txt`。**Google Search Console 驗證**：`site_info.json` 的 `google_site_verification` 填 Google 給的 HTML 標記 content 值（逗號隔開可多個），每一頁的 `<head>` 都會帶 `google-site-verification`。**非公開頁（學生系統、後台、登入）一律回 `X-Robots-Tag: noindex`**（`noindex_private`），
  新增公開頁要把網址開頭加進 `PUBLIC_PREFIXES` 和 sitemap
- **追蹤碼**（2026-12-21 使用者要求「官網設定 SEO 跟追蹤碼」）：`site_info.json` 的 `tracking`（`ga4` G-…、`gtm` GTM-…、`google_ads` AW-…＋`google_ads_lead_label`、`meta_pixel` 數字），填了才輸出，格式不對的忽略（`school_site.tracking`）。
  只放官網公開頁（`templates/site/_tracking.html`，由 `site/base.html` 載入），學生系統與後台不放。轉換：送出諮詢表單、迷你模考留資料成功時 `queue_lead_event` 記在 session，
  下一個官網頁面送一次 GA4 `generate_lead`／Google Ads 轉換／Meta `Lead`／GTM dataLayer `generate_lead`（重新整理不重算）；點 LINE、電話送 `contact`。有啟用時個資蒐集說明多一列「網站瀏覽統計」
- **校區 × 課程在地頁**（2026-12-21 使用者要求「SEO 多放一點」）：`/campus/<校區>/<課程>`（`campus_course`，共用 `course.html`，傳 `campus`）：標題「桃園多益補習班｜驅勢英日韓 桃園站前校多益課程」，
  內容＝課程頁（模考入口、系統功能、分數說明、學員心得）＋該校區地址電話與 Google 地圖嵌入（`map_embed`，不用金鑰），JSON-LD 是 Course＋CourseInstance（實體＋線上）＋校區座標；
  校區頁的課程卡片、課程頁的「各校區某某課程」、在地頁的「其他校區的某某課程」、`/courses` 最下面的「各校區課程」（5 校區 × 6 課程全部 30 個連結）都連到這裡，sitemap 有列。
  **每個組合的地名與科目說法都要埋進去**（2026-12-21 使用者要求「桃園多益補習班，各個科目加上各個校區的組合」）：`school_site.CAMPUS_AREAS`（校區附近的人會搜的地名：城市、車站、行政區，南崁、中壢也算桃園）× `course_kinds`（日文／日檢補習班這類各種說法），寫進關鍵字、說明與上課地點下面一句內文（`.s-near`）；新校區要加進 `CAMPUS_AREAS`。校區結構化資料的 `geo` 取 `staff_hr.CAMPUS_COORDS`（`campus_geo`）
- **考試小知識**（2026-12-21 使用者要求「科普小知識，各個科目的題型或是分數算法的說明可以當 SEO」）：`/guide`、`/guide/<toeic|ielts|toefl|jlpt|topik>`，內容在 `exam_guides.py`
  （題型表、分數怎麼算、試算例子、常見問題、資料來源；下面接 `cefr_block` 各級說明），JSON-LD 是 Article＋FAQPage。**只寫官方公布的制度、翻譯整理**，官方改制時改 `exam_guides.py` 並更新 `UPDATED`。
  入口在頁尾「考試小知識」欄與各課程頁 CEFR 區下面
- **IG、脆專用頁**（2027-01-02 使用者要求加強英文、日文、韓文招生與脆的宣傳）：`/ig`、`/threads` 選語言，`/ig/<japanese|english|korean>`、`/threads/<同>` 是同一頁（`school_site.IG_PAGES`、`ig.html`）：
  五十音／字母／40 音點一下就會唸 → 免費測驗、LINE → 諮詢表單 → 真實學員心得。看過這些頁的人，之後從任何表單、迷你模考留資料，`source` 前面都標「IG 日文」「脆 英文」（`lead_source`，session `lead_from`），用來看哪個平台、哪個語言有效。
  IG 簡介與貼文用 `/ig…`、脆用 `/threads…`，不要混用；noindex、不進 sitemap。改完跑 `python tools/check_ig_pages.py`
- **諮詢名單一定要填校區才能送出**（2026-12-15 使用者要求）：首頁表單、`/contact`、迷你模考解鎖的校區欄都是必填（拿掉「還不確定」，`school_site.validate`、`school_mock.validate_unlock` 伺服器也擋）
- 諮詢名單是個資：存在 **`instance/leads.db`（獨立檔、不進 git；quiz.db 有進 git 所以不能放那裡）**。表單有 csrf、隱藏欄位擋機器人、
  同 IP 一小時 5 次、必須勾同意個資說明。工作人員後台 `/admin/leads` 看名單、標已聯絡、寫備註、下載 CSV（擋 Excel 公式注入）
- **新名單自動寄信通知**（2026-11 使用者要求寄到 service@wkedu.com.tw）：`lead_mail.py`，收件人是 `site_info.json` 的 `notify_email`（逗號分隔可多個）；
  寄件帳號存在 `instance/mail.json`（不進 git），由櫃台電腦雙擊 `set_mail.bat` 設定（Gmail／Workspace 的應用程式密碼，會先寄測試信成功才存檔）。
  免費諮詢、模考解鎖都會寄；在背景寄，失敗不影響存檔，結果記在 `instance/mail_log.txt`。
  **沒寄成功的會補寄**（使用者要求「存在裡面的也都寄過去」）：`leads.mailed` 記寄過沒有，`set_mail.bat` 設定成功時、以及每次新名單寄出時，
  `lead_mail.send_unsent` 會把還沒寄的一起寄。`set_mail` 的密碼輸入看得到（Windows 視窗裡 getpass 貼不進去），465 連不上會改試 587

### 官網迷你模考（school_mock.py）

- 五份，題目原創、在 `public_site/mock/<考試>.json`：托福見下面、多益 22 題 12 分鐘（聽力應答、簡短獨白＋閱讀三種）、雅思 20 題 15 分鐘（聽力對話、獨白＋閱讀 TFNG、選擇與填空）、
  **日檢 25 題、韓檢 24 題不分級**（2026-11 使用者要求）：題目由簡單排到難，每題標 `lv`（N5～N1 各 5 題、1～6 級各 4 題）
- **日檢、韓檢另有分級版**（2026-12 使用者要求「測 N5 還是 N4、N3 還是 N2、N2 還是 N1」，韓檢照樣分 1／2、3／4、5／6 級）：
  `public_site/mock/jlpt54.json`、`jlpt32`、`jlpt21`、`topik12`、`topik34`、`topik56`，兩級各 10 題（不分級版那兩級的題目＋學生系統模擬考題庫挑的題），
  **由 `tools/make_placement_mocks.py` 產生，不要手改 json**（改挑題改那支程式再重跑）。json 的 `exam` 是原本的考試代號（`school_mock.load` 補上，不分級版＝key），
  科目判斷（色系、CEFR、諮詢名單的課程）一律用 `data.exam`、網址用 `data.key`；`level_scale.verdicts` 依結果給一句建議報考的級數（成績頁 `.mk-verdict`）。
  入口：`school_site.MOCK_VARIANTS`，迷你模考總覽、日文／韓文課程頁、首頁 AI 模考卡片、作答頁說明都有分級版按鈕（`.mk-levels`），sitemap 也列
  - **韓檢「5 級還是 6 級？」整份另外寫**（2026-12 使用者反映挑出來的題目偏 5 級、太簡單）：題目在 `public_site/mock_src/topik56.json`（`VARIANTS` 的 `custom`），
    真正 TOPIK II 高級難度：聽力是訪談、討論、講座（中心想法、態度、主張），字彙文法考 -는 바람에、-(으)ㄹ지언정、形近漢字詞，閱讀有新聞標題、插入句子、論說文的主旨與筆者態度。改那份再重跑產生程式，不要改回從題庫挑題
  - **圖片題**（2026-12 使用者要求韓檢 1／2 級加 1～2 題）：題組的 `image`（`static/` 底下的路徑，圖在 `static/images/site/mock/`，自己畫的 SVG 菜單、海報）＋`image_text`（圖上的字），
    作答頁與成績頁顯示在題目上面（`.mk-figure`）；`make_placement_mocks.PICTURES` 指定換掉第幾題
  - **整份題目換過時**：json 的 `previous`（`[{before: 換題時間, file: archive 裡的檔名}]`），舊題目留在 `public_site/mock/archive/`，換題前交的卷成績頁照舊題目批改顯示（`school_mock.load_for`）
- 聽力音檔：`/mock-test/<考試>/audio/<組>/<句>` 由伺服器用 edge-tts 產生（共用 `word_audio` 快取），**錄音文字不送到前端**；每段最多播 2 次。有人打開模考頁就在背景把整份音檔先產生好（`school_mock.warm_audio`）；產生音檔的等待時間依字數放寬（`word_audio.synth_timeout`，原本固定 15 秒，雅思獨白長句會逾時，播到一半就停）；前端某句載不到會自動重試，仍失敗就停在那句、再按一次接著播不算次數。
  句子開頭寫「男：」「女：」會換成 json `voices` 的聲音（`school_mock.speaker`），沒寫用 `accent` 的預設聲音
- 交卷由伺服器批改，作答存在 `leads.db` 的 `mock_attempts`（代碼 token 當網址）。結果頁 `/mock-test/result/<代碼>`（noindex）
  **一開始只顯示正確率和第 `free_explains`（1）題解析**，其餘模糊；**預估成績也要留資料後才顯示**（2026-11 使用者要求，沒解鎖時是虛線框「留下資料就能看」，首頁與模考頁文案寫「交卷後留下資料，馬上看預估分數」）；**CEFR 參考等級也一樣留資料才顯示**（`school_mock.cefr_of`：多益、雅思照手冊門檻，日檢照官方對照，韓檢沒有官方對照不給）；填姓名、電話、Email（＋同意個資）才解鎖預估成績、CEFR、全部解析、各題型正確率、AI 弱點診斷
- 預估成績 `school_mock.estimate()` 依 json 設定三種算法：`score_scale`（多益，各部分 5～495 取 5 的倍數）、`band_scale`（雅思，[答對率下限, Band] 查表，聽讀平均進位到 0.5）、
  `level_scale`（日檢、韓檢：由最簡單的級數往上看，該級答對 `pass`（六成）以上才算有那級程度，遇到沒過就停；另給 100 分制得分，解鎖後顯示各級數正確率）。頁面都註明只是參考
- **AI 弱點診斷**（使用者要求官網強調 AI）：解鎖後成績頁用 JS 呼叫 `POST /mock-test/result/<代碼>/ai`，程式算好數字、把錯題與解析交給 `writing_bank.ask_json(light=True)`，
  AI 只寫總評、做得好的地方、弱點與練習方法、兩週建議；結果存在 `mock_attempts.ai_report`（同一份成績只呼叫一次）。全站一天最多 `AI_DAILY_CAP`（300）次、同 IP 一小時 10 次。
  AI 沒設定或失敗時頁面照舊顯示 json 的 `advice`（正確率低於 70% 的題型）；AI 寫好就藏起 `advice`，不重複。頁面保留「AI 產生的內容可能有錯」
- 解鎖時寫一筆諮詢名單（`source`＝某某迷你模考，`mock` 欄位是成績摘要），工作人員在 `/admin/leads` 看得到、CSV 也有「模考成績」欄
- **托福迷你模考**（2026-12 使用者要求，「音檔一定要嚴謹」）：`public_site/mock/toefl.json`，21 題 15 分鐘，題型比照托福 2026 年 1 月起的新制：
  聽力「選出回應」4 題（只聽一句、四個回應印出來）、校園對話 2、校園廣播 2、學術講課 3，閱讀「日常生活文章」5、學術文章 5（新制的 Complete the Words 要打字，迷你模考只有選擇題所以沒放）。
  美國口音（`voices` 男 Guy、女 Jenny）。預估成績沿用 `band_scale`，換成 1–6 級（json 的 `band_max`、`band_label`、`band_brief`、`band_chip`、`band_note`），CEFR 照 ETS 新計分（`school_mock.CEFR_TOEFL`）。
  `strict_audio`：錄音不能有阿拉伯數字、縮寫、符號（一律寫成英文字），聽力每題要有 `quote` 且逐字出現在錄音裡
- **改迷你模考題目後必跑 `python tools/check_school_mock.py`**（內容檢查：答案、選項、quote、說話者聲音、strict_audio）；
  有網路時加 `--audio`（例如 `python tools/check_school_mock.py toefl --audio`）：每一句實際用 edge-tts 產生，比對語音回報的逐字邊界和文字一字不差、語速正常，順便放進網站快取
- 新增其他考試：加 `public_site/mock/<考試>.json`（格式照現有的），把 key 加進 `MOCKS`、`MOCKS_READY` 與 `MOCK_BLURB`

## 日檢模擬考（jlpt_mock.py）

- 每級各 10 回（2026-11 完成，共 50 回；**各回題目不能重複**，`check_jlpt_mock.py` 會比對題幹、考的字、選項組、文章句子、台詞），題目原創；一回一個檔：第 1 回 `jlpt_mock/N5.txt`，第 2 回起 `N5-2.txt`、`N5-3.txt`（`jlpt_mock.rounds()` 看有哪些檔；格式、題數、計分見 `jlpt_mock/README.md`）。
  網址第 1 回是 `/jlpt-mock/<id>/N5/<節>`，第 2 回起 `/N5-2/<節>`；作答紀錄 `JlptMockAttempt.rnd` 記第幾回。新增一回只要加題庫檔、跑檢查、產生音檔
- 入口在日檢功能選單的「模擬考」；要後台開通「模擬考」（功能代號 `mock`），開哪幾回在審核頁「模考開放的回數」調整
  （存在 access 的 `mock_open`，例如 `["N5", "N5-2"]`，判斷用 `exams.open_mock_tests`），和單字等級分開；
  沒有逐回設定過的學生照舊看單字等級（`exams.open_levels`），該級每回都開。沒開的回數回 403、首頁顯示「另有 N 回尚未開通」
- 一個科目交一次卷（`JlptMockAttempt` 一筆），交卷後同一頁變成檢討：正解、學生選的、中文解析、聽解台詞；
  全部科目都交過才顯示 180 分的估計分數與是否達合格標準（標明是估計）
- 聽解音檔由題庫台詞用 edge-tts 產生（`tools/make_jlpt_audio.py`，一回一個 mp3：`N5.mp3`、`N5-2.mp3`，不進 git）；沒有音檔時頁面會提示雙擊 `jlpt_audio.bat`
- 改題目後一定要跑 `python tools/check_jlpt_mock.py`

## 韓檢模擬考（topik_mock.py）

- TOPIK I（聽力 30＋閱讀 40 題，200 分）、TOPIK II（聽力 50＋寫作 4＋閱讀 50 題，300 分）各十回，題目原創；
  題型、題號、配分、時間比照正式考試，見 `topik_mock/README.md`
- 一回一個檔：第 1 回 `topik_mock/TOPIK1.txt`，第 2 回起 `TOPIK1-2.txt`～`TOPIK1-10.txt`（`topik_mock.rounds()` 看有哪些檔）。
  網址第 1 回是 `/topik-mock/<id>/t1/<節>`，第 2 回起 `/t1-2/<節>`；作答紀錄 `TopikMockAttempt.rnd` 記第幾回。
  **各回題目不能重複**：`check_topik_mock.py` 會比對所有回的文章句子、題幹、選項組、台詞與寫作題（短題幹與主題它比不到，出新回前要自己搜尋前幾回避開）
- 入口在韓檢功能選單的「模擬考」；後台審核頁韓檢的「TOPIK I 模考」（功能 `mock1`）、「TOPIK II 模考」（`mock2`）分開開通，
  和單字的 1～6 級無關。`FEATURE_PATHS` 的 `/topik-mock/` 對應一組功能（開了其中一個就能進首頁），每一回再個別檢查，沒開回 403。
  開哪幾回在審核頁「模考開放的回數」調整（存在 access 的 `mock_open`，例如 `["TOPIK1", "TOPIK1-2"]`，判斷用 `exams.open_mock_tests`）；
  沒有逐回設定過的學生，開了該級模考就每回都開
- 一節交一次卷（`TopikMockAttempt`），交卷後同一頁變成檢討：正解、學生選的、中文解析、聽力原文；
  全部科目都交過才顯示總分與級數（TOPIK I 80／140 分 1／2 級；TOPIK II 120／150／190／230 分 3～6 級）
- **寫作的交卷按鈕就是批改按鈕**（2026-12 使用者要求「結束按鈕等於批改按鈕、要很明顯」）：作答頁最下面是橘色大按鈕「交卷並請 AI 老師批改」，
  交卷後導到成績頁 `?grade=1`，頁面自動呼叫 `/grade/<id>`、顯示「AI 老師批改中…」轉圈與秒數，好了自動換成分數與評語；失敗或之後再開，成績頁有同一顆大按鈕可以再按。
  本月次數用完（`ai_tutor.monthly_left` 是 0）或 AI 沒設定時，按鈕只寫「交卷」、旁邊說明原因，成績頁也寫清楚沒批改、不會送出。
  批改用 `writing_bank.ask_json`（和雅思寫作共用金鑰與 Gemini／Claude 呼叫），四題一次批改，分數在 Python 端加總；頁面保留「AI 老師的評分不等於真實考試」
- **韓文鍵盤**（`static/hangul_keyboard.js`＋`hangul_keyboard.css`，2026-12 有學生反映難用後重做；寫作 `HangulKeyboard.attachAll`、背單字神器 `attach`）：標準兩排式鍵位、
  按鍵加大（手機佔滿寬度 50px 高）、鍵上標雙子音與英文字母對照、「123」數字標點、空白、換行、按住刪除連刪（按越久越快，使用者要求「按刪除鍵要可以連續消除字」）；組字照一般韓文輸入法（只有正在打的字會合併，刪除先逐字母退）；
  電腦用英文輸入法照鍵位打會自動變韓文（看 `e.key` 字母＋Shift，大寫鎖定不影響），輸入法自己送的字（`isComposing`／229）不攔；游標被鍵盤蓋住會自動捲。
  改完必跑 `node tools/check_hangul_keyboard.js`（櫃台電腦沒有 node，在開發環境跑）
- 聽力音檔由題庫台詞用 edge-tts 產生（`tools/make_topik_audio.py`，一回一個 mp3，不進 git）；沒有音檔時頁面提示雙擊 `topik_audio.bat`
- **TOPIK II 閱讀 44～45 每回是艱深的韓國歷史長文**（2026-12 老師反映少了歷史題；題數維持 50 題，換掉原本的社會議題文章），主題清單見 `topik_mock/README.md`
- **換掉已上線的題目**：舊版留在 `topik_mock/archive/`、登記在 `archive/versions.json`，舊成績照當時的題目檢討（`load_for`、`bank_ver`），步驟見 `topik_mock/README.md`
- 改題目後一定要跑 `python tools/check_topik_mock.py`

## 多益模擬考（toeic_mock.py）

- 2026-12 使用者要求：多益模擬考**分成 7 個 Part 做，先各 5 回**，每一回內容絕對不能重複、符合多益規範、聽力題和音檔要對上、題目嚴謹、要有錯題與解析
- 一個 Part 的一回一個檔：`toeic_mock/P3-2.txt`＝Part 3 第 2 回；題數、題號、題型比照正式多益（Part 1 6 題…Part 7 54 題，見 `toeic_mock/README.md`）。
  同一回的 Part 1～7 合起來是一份完整的 200 題
- **預估分數邊考邊累加**（2026-12 使用者要求「依照每一回的完成度慢慢出現分數或慢慢加上去」）：`round_estimate()` 把同一回考過的 Part 答對題數加進聽力／閱讀原始分數再換算（`scaled()`，`SCALE_POINTS` 取坊間換算表各區間中間值內插，聽力 5～495、閱讀 5～495），
  所以每考完一個 Part 分數就往上加，7 個都考完是完整的預估總分。卡片 `templates/_toeic_score.html`（樣式 `toeic_mock.css` 的 `.ts-*`）：
  首頁最上面「預估分數」每回一張（有考過的回才出現；P1～P7 小格標已考／未考，點了看檢討或去作答），檢討頁答對題數下面一張，數字從「這個 Part 加進來前」跳到現在、標「Part N 加進來 +X 分」。一律標「預估」
- **正式模考：聽力、閱讀分開限時**（2026-12 使用者要求「分 7 個 Part 沒辦法限制答題時間，聽力跟閱讀分開、依照正式考試規範限制時間」）：`SECTIONS`，網址 `/L-2`（第 2 回聽力 Part 1～4）、`/R-2`（閱讀 Part 5～7），
  樣板 `toeic_mock_section.html`（先是規則說明頁，按「開始」帶 `?start=1` 才計時）、前端 `static/toeic_section.js`。
  聽力：`load_section` 把 Part 1～4 的錄音接成一整段（錄音網址 `/audio/L-2/<i>`），只播一次、播完自動交卷（toeic_mock.js 播完發 `toeic:ended`）；
  閱讀：75 分鐘倒數、時間到自動交卷。開始時間記在 Flask session（`section_clock`，重新整理不重設；重新整理聽力不會重播錄音，改顯示剩餘時間＝估計錄音長度＋5 分鐘），作答暫存在 localStorage。
  交卷照 Part 拆成一般的 `ToeicMockAttempt`（`batch` 同一次交卷相同、`used_sec` 作答秒數；分 Part 練習這兩欄是空的），所以預估分數、錯題本、AI 解釋都照舊；
  檢討頁 `/section/<作答id>`（`toeic_mock_section_result.html`）。首頁順序：預估分數 → 正式模考（每回聽力、閱讀兩顆）→ 分 Part 練習（不限時，原本的 `/P3-2` 照舊）
  **首頁只留重點、不重複**（2026-12-28 使用者要求「簡化這個介面」「只留重點」「不要重複資訊」）：正式模考一回一列、聽力與閱讀各一顆按鈕（考過的顯示分數），題數、時間與規則只在標題下寫一次；
  Part 卡片只有名稱、每回題數、考過幾回；還沒有成績時不顯示「預估分數」。不要把規則放回每一回
- 網址 `/toeic-mock/<id>`（首頁：比照雅思模擬考首頁，Part 1～7 一個 Part 一張大卡片（圖示、名稱、說明、「N 回可以考」），錯題本＋最近成績在最下面；2026-12 使用者要求）、`/part/<n>`（那個 Part 的各回卡片）、`/P3-2`（作答，POST 交卷）、`/result/<作答id>`（檢討）、`/mistakes?part=3`（錯題本：每回最近一次答錯的題目）、
  `/audio/P3-2/<第幾段>`（錄音）。作答紀錄 `ToeicMockAttempt`（part、rnd、answers、correct、total）
- **聽力錄音不用另外產生**：伺服器依題庫文字一句一句用 edge-tts 產生（`word_audio.ensure_audio`，共用快取），網址只有編號、不送文字；
  美英澳加四種口音（說話者代號 W-Am、M-Br、W-Au、M-Cn…，`VOICES`），旁白唸題號與 Part 3／4 的題目。播放順序與停頓在 `timeline()`，
  比照正式考試只播一次；開聽力頁就在背景先產生（`warm_audio`），前端載不到會重試、失敗停在那句可以接著播（沿用 PR #199 的做法）。
  檢討頁和錯題本每題都能「重聽這題」並看原文。`python tools/make_toeic_audio.py` 可以一次全部先產生
- Part 1 照片只用 CC0／公眾領域（Openverse 搜尋），來源列在 `static/images/toeic_mock/README.md`
- 權限：多益功能 `mock`（後台審核頁多益「模擬考」），開哪幾回在「模考開放的回數」逐回勾（`mock_open`，例如 `["P1-1", "P5-2"]`）；沒逐回設定過的學生開了 mock 就全部回數都開
- 答錯的題目有「問 AI 老師」（`ai_slot('toeic', attempt_id=…, n=…)`，`ai_tutor._toeic_payload`）；AI 弱點練習會看各 Part 的答對率（`_toeic_profile`）
- 寫題目時：解析一律寫「正解 (B)。…」並說明其他選項錯在哪（陷阱）；正解位置要平均；數字、時間、房號這類選項依順序排
- 改題目後一定要跑 `python tools/check_toeic_mock.py`

## 托福模擬考（toefl_mock.py）

- 2026-12 使用者要求：AI學習系統的托福區做模擬考，**每一回內容絕對不能重複、符合托福規範、聽力題和音檔要對上、題目嚴謹、要有錯題與解析**
- 題型照 ETS 2026 年 1 月起的新制（不是舊制的長篇閱讀與長講課）：閱讀 50 題（Complete the Words 打字補字母 2 篇×10 格、Read in Daily Life 15 題、
  Read an Academic Passage 3 篇×5 題）、聽力 47 題（Choose a Response 13、Conversation 5×2、Announcement 4×2、Academic Talk 4×4），各 5 回；
  題庫 `toefl_mock/R-1.txt`、`L-1.txt`…，格式、各回主題見 `toefl_mock/README.md`。
  **寫作、口說**（2026-12 使用者要求，比照雅思用 AI 老師評分）在 `toefl_ws.py`：寫作 Build a Sentence 10 題（點詞組排句子，程式批改）＋Write an Email（7 分鐘）＋Academic Discussion（10 分鐘），一個題型一個計時、不能回頭；
  口說 Listen and Repeat 7 句（跟讀，句子文字不送到前端）＋Take an Interview 4 題（各 45 秒），題目錄音伺服器 edge-tts 產生、只播一次，每題錄一段、交卷一次上傳（存在 `instance/toefl_speaking_audio/`，不進 git）。
  網址 `/toefl-mock/<id>/W-2`、`/S-2`（作答）、`/ws/<交卷id>`（成績與檢討）、`/ws/<id>/grade`（POST，AI 評分）、`/clip/S-2/<i>`（題目錄音）；紀錄 `ToeflWsSubmission`。
  AI 依 ETS 0～5 分標準評分（Gemini 聽錄音、Claude 讀瀏覽器辨識的逐字稿），級數由程式換算；每月各 1 次（`toefl_writing`、`toefl_speaking`）。首頁四張大卡片，四科都考過顯示總成績（四科平均）。
  後台「模考開放的回數」多了 W-1…、S-1…。改題目後必跑 `python tools/check_toefl_ws.py`（櫃台電腦加 `--audio`）
- 網址 `/toefl-mock/<id>`（首頁，版面照多益模擬考：閱讀、聽力兩張大卡片，錯題本＋AI 弱點練習、最近的成績在最下面）、`/sec/<R|L>`（那一科的各回卡片）、`/R-2`、`/L-2`（作答，POST 交卷）、`/result/<作答id>`、`/mistakes?sec=L`、`/audio/L-2/<第幾段>`。
  作答紀錄 `ToeflMockAttempt`（section、rnd、answers、correct、total）；成績依答對率換算新制 1～6 級（`BAND_SCALE` 和官網迷你模考同一張表），標明只是參考
- Complete the Words 的空格由 `toefl_mock.c_test` 照 ETS 規則自動挖（第一句完整、之後每隔一個字挖掉後半），題庫只寫段落與每格解析；批改不分大小寫，打整個字也算對
- 聽力：美國口音男女聲（W1～W3、M1～M3），伺服器逐句 edge-tts 產生（同多益），**每組自己按播放、只播一次、播完才出現題目**（選出回應題播放時出現選項）；
  錄音文字不能有數字、縮寫、符號，每題要有 `"` 根據且逐字在錄音裡
- 權限：托福功能 `mock`（後台審核頁托福「模擬考」），「模考開放的回數」逐回勾（`mock_open`，例如 `["R-1", "L-2"]`）
- 答錯的題目有「問 AI 老師」（`ai_slot('toefl', attempt_id=…, n=…)`，`ai_tutor._toefl_payload`）；AI 弱點練習看各題型答對率（`_toefl_profile`）
- 改題目後必跑 `python tools/check_toefl_mock.py`；櫃台電腦再跑 `--audio`（逐句產生錄音並比對唸出來的字）

## 全科模擬考錄音檢查（tools/check_mock_audio.py）

- 2026-12 使用者要求「不正常的地方都調整好，其他科目的模擬考也是」：托福、多益、雅思聽力、日檢、韓檢、官網迷你模考的每一句錄音，
  用和網站／產生腳本**同一個聲音、語速、音高**重新產生，比對：唸出來的字和文字一致（英文比單字、日韓比去標點的字）、
  沒被截斷（音檔長度涵蓋最後一個字）、沒卡住（字間停超過 1.5 秒或開頭空白超過 1.2 秒）、語速（扣掉頭尾空白；英文 7 字以上每秒 1.3～6.5 字，日韓文、有數字的句子見程式說明）
- **短句不判語速**：「Cheaper? Really?」「How long will you be gone?」這種短句問句語調、句尾拉長占比大，會被誤判太慢（2026-12 實測 58 句都是正常聲音）；韓語在數字、오전／오후附近逐字位置常多報一個「오」，不算唸錯，`check_school_mock.rate_ok` 也改成同一套
- `--fix`：網站快取（instance/tts_cache）或產生腳本快取（tools/.tts_cache）裡比完整錄音短的舊音檔換掉，受影響的雅思／日檢／韓檢整回 mp3 用 `--force` 重做。不會重啟網站
- 雲端容器連不到微軟語音服務，這支只能在櫃台電腦跑；`--root` 可以指定要檢查哪個資料夾；結果寫在 `mock_audio_check_log.txt`
- 迷你模考調整選項順序時，在題目加 `moved`（`at` 調整時間、`map` 舊字母→新字母），調整前交的卷由 `school_mock.answers_of` 換成新順序再批改

## 聽力在手機上的播放（static/clip_player.js、tools/mp3_clean.py）

2026-12 使用者反映「多益模擬考電腦可以、手機聽一半就消失」「日文跟韓文手機板聽力都有問題」，兩個原因：

- **一句一個音檔的播放器**（多益、托福模擬考、官網迷你模考）一律用共用的 `ClipPlayer.run(steps, 從第幾步, hooks)`：
  全程同一個 `<audio>`（按鈕點擊當下解鎖，iPhone 才准後面的句子出聲）、**停頓播無聲 WAV 而不是 setTimeout**
  （手機螢幕變暗或進背景後計時器會被延後，新的聲音也不准開始）、播放時要求螢幕恆亮（Wake Lock）、離開頁面（pagehide）就停。
  中斷時回傳 `{ok: false, at}`，頁面顯示「接著播放」從那一步接著播。**不要再用 `new Audio()` 一句一個、也不要用 setTimeout 等停頓**；
  `ClipPlayer.run` 要在按鈕的 click 裡直接呼叫（前面不能有 await）
- **整回一個 mp3 的音檔**（雅思聽力、日檢、韓檢模擬考）是把每句的 mp3 和無聲檔直接相接，裡面夾了 ID3 標籤和切一半的音框
  （一個檔六百多處，ffmpeg 報 Header missing），電腦會跳過、手機解碼器可能直接停。`tools/mp3_clean.py` 只留完整音框並加 Xing 標頭
  （聲音不變、不重新壓縮）；三支產生程式寫檔前都會呼叫 `mp3_clean.clean()`。已經產生的舊檔在櫃台電腦雙擊 `mp3_clean.bat`（已整理的會跳過，log 在 mp3_clean_log.txt；遠端的 Claude 會被櫃台電腦權限擋下不能代跑）
- 測試聽力要用手機模擬（Playwright 的 iPhone／Pixel 裝置）跑完整段；**在使用者電腦的內建瀏覽器測試時一定要靜音**（曾經測試的聲音在櫃台電腦放出來）

## AI 學習教練（ai_tutor.py）

2026-11 加入，四個功能都沿用寫作 AI 老師的金鑰與 `writing_bank.ask_json`（Claude 用 `effort='low'`，回得快也省）：

- **AI 解釋錯題**：雅思聽力／閱讀成績頁、錯題本、日檢／韓檢模擬考檢討頁、背單字神器成績頁，答錯的題目下面有「問 AI 老師：我為什麼錯？」。
  樣板寫 `{{ ai_slot('ielts', section=..., test_key=..., qno=..., attempt_id=...) }}`（`jlpt`／`topik` 帶 `attempt_id, n`；
  背單字神器在 JS 用 `AITutor.slot()`）。**題目內容由伺服器從題庫與作答紀錄自己找**（`explain_payload`），不收前端送的題目，
  答對的題目、別人的紀錄一律 404。AI 只回兩句：為什麼錯、下次這樣判斷（2026-12-23 使用者要求簡單一點），小選擇題按「再練一題」才出現
- **AI 弱點練習** `/ai/<id>/practice`：`weak_profile()` 在 Python 端統計弱點（雅思各題型錯誤率、錯題本、寫作／口說上次 AI 建議、
  不熟的字、背單字神器各題型答對率、日檢／韓檢模擬考各科答對率），AI 只負責依弱點出 8 題；`clean_questions()` 擋掉格式不對的題、
  打散選項（是非題 TRUE／FALSE／NOT GIVEN 不打散），作答頁不帶答案，交卷由伺服器批改（`AiPractice`）
- **AI 學習報告** `/ai/<id>/report`：給家長與工作人員，可列印成 PDF（一頁 A4）。每人每考試每天一份
  - **一頁看完**（2026-12-23 使用者反映「報告的內容太不簡潔」，看過三個方案後選「B 保留走勢圖」）：只有四塊——一句診斷（AI）、歷次答對率走勢圖、要加強（最弱三個題型，程式算 `top_weak`：低於 80%、滿 5 題）、接下來兩週（AI 寫的三個行動，每項 15 字內）。
    原本的學習數據、總評、做得好的地方、單字甜甜圈、題型長條、每週學習量、給家長的話都拿掉了，**不要加回去**；以前產生的長版報告也只顯示診斷與計畫
  - 走勢圖資料 `ai_tutor.trend_data`（各科最近 12 次，由作答紀錄算），畫圖 `report_charts.trend_lines`（伺服器端 SVG；手機另畫窄版 `small=True`，不用左右滑）；系列色 `theme.css` 的 `--chart-1～4`（色盲檢查過），顏色固定跟著科目
  - 送給 AI 的名字用 `display_name`（示範帳號是「測試帳號」）；以前用舊名字產生的報告，顯示時 `_fix_name` 換成現在的名稱
- **AI 記憶法**：單字卡（`ielts.html`）上的按鈕，只有一句口訣和一個例句（2026-12-23 使用者說「AI老師記憶法或是 AI糾錯的內容太複雜，要簡單一點」；字根、搭配詞、易混字拿掉，不要加回去）；按了面板裡只顯示記憶法（`only-ai`）。口訣只用 `word_roots.roots_of` 查證過的字根說明，沒有字根的用情境或常見搭配詞，不准 AI 自己拆字、湊諧音（實測會編出假字源）；例句一定用該考試的語言（日檢日文、韓檢韓文，曾整句變英文，`_example_ok` 檢查、不對就重問一次，再不對就不顯示例句）且要短；英文單字的「英文解釋」欄不給 AI（有些只講少見的意思，table 曾教成「擱置議案」）
- **等 Gemini 有時間上限**（`writing_bank.GEMINI_WAIT`，2026-12-23 實測偶爾等不到回覆）：每個模型記憶法、錯題解釋 20 秒，弱點練習、學習報告 75 秒，作文批改 150 秒，逾時換下一個模型，都逾時就請學生再按一次。AI 學習教練的短回答先試 `gemini-2.5-flash`（`gemini_models(fast=True)`），批改作文維持原順序
- 快取 `AiCache`：錯題解釋依「題目＋學生的錯誤答案」、記憶法依「課程＋拼字」大家共用，第二個人按不用再呼叫 AI
- 每個學生每天最多 `DAILY_LIMIT`（60）次真的呼叫 AI（快取不算，工作人員登入不限），示範帳號的分享連結也受限，避免被刷爆費用
- **每月次數**（2026-11 使用者要求）：雅思寫作批改、雅思口說評分、韓檢寫作批改、托福寫作批改、托福口說評分、AI 學習報告**每項每月 1 次**（原本 6 次，同一天改成 1 次）
  （`ai_tutor.MONTHLY_LIMIT`、`MONTHLY_FEATURES`，記在 `AiUsage`，台灣時間每月 1 號恢復；空白卷沒呼叫 AI 不算；工作人員不限；
  示範帳號也算）。成績頁用 `{{ ai_quota_note(student.id, 'writing') }}` 顯示本月剩幾次；用完回 429
- **不另開 AI 區域**（2026-11 使用者要求，融進現有功能）：學習報告在**選擇考試頁（主頁 `/dashboard/<id>`）歡迎看板下面的「AI學習報告」**，每個開通的考試一顆按鈕（`?exam=`）（2026-12 使用者要求「放在主頁、不要放在裡面，不然不好找」，各考試主選單不再放）；弱點練習的入口（`.ai-cta`，樣式在 `ui.css`）放在背單字神器首頁、雅思模擬考首頁的錯題本下面、日檢／韓檢模擬考首頁。頁面都要保留「AI 產生的內容可能有錯，以老師講解為準」
- 改完跑 `python tools/check_ai_tutor.py`（在資料庫複本上、用假的 AI 檢查；加 `--real` 用真金鑰實測）

## 學生帳號與開通權限（accounts.py、exams.py）

- 學生在 `/register` 填學號、名字、電子郵件（和原本報名選課系統同一個，表單有提示）、電話、校區（台北・桃園・中壢・南崁・新竹）、
  報名課程（多益全方位、雅思全方位、托福全方位、韓文、日文，可複選）、密碼。送出後 `Student.status='pending'`，什麼都不能用
- 工作人員用自己的帳號密碼登入後台，`/admin`（＝`/admin/students`）是審核開通頁：依學生買的課，每個考試勾「開通」、功能、等級
  （韓檢 1～6 級、日檢 N5～N1）、開通日期、課程開始日、課程結束日。日檢的項目和其他科一樣是「單字庫」「背單字神器」「模擬考」（原本前兩項合成一格，2026-12-26 使用者要求分開）。
  托福可開單字庫、背單字神器、模擬考；可以加開一般英文、零基礎給學生。也能改學生資料、重設密碼、退回、停用
- **校區開通、管理者事後檢查**（2026-12-23 使用者要求「待管理者核准改成待檢查，各區專員開通後就開通、學員可以直接使用，但我們還要檢查一下有沒有開對而已」，**取代 12-15 的「兩階段核准」與 12-17 的「AI學習系統要管理者核准才能用」**）：
  ①`pending`（待校區設定）：校區工作人員勾好開通內容，按「開通」（`action=submit`）→ 直接 `active`，學生馬上可以用選課系統與 AI學習系統，記 `Student.staff_ok_at`／`staff_ok_by`；
  ②有開 AI 課程的同時列入「待檢查」（`Student.check_state='todo'`；沒開 AI 課程的不用檢查）。審核頁最上面「核對報名方案」（`accounts.plan_check`：學生報名課程 vs 開通內容，報名了沒開、開了沒報名都標提醒）。
  **只有管理者**能按「檢查無誤」（`action=checked` → `ok`，記 `checked_at`／`checked_by`，伺服器也擋），開錯可直接改，或「請校區修正」（`ask_fix` → `fix`，原因寫進備註，**學生仍可使用**），校區存檔後回到 `todo`。
  後台列表分頁「待校區設定／待檢查／已開通／退回停用示範」（待檢查的學生在「已開通」也看得到；網址仍是 `tab=review`，條件一律用 `accounts.check_filter()`／`needs_check()`）；首頁待辦：管理者看「學生開通待檢查」，工作人員看「學生開通待校區修正」。
  **「待檢查」只有管理者看得到**（2026-12-28 使用者要求「只有管理者看的到待檢查的部分」）：分頁、名單、件數、檢查步驟與檢查紀錄都不給工作人員、唯讀人員看，直接輸入網址也看不到（`accounts.check_states`、`check_visible`，狀態名稱只顯示「已開通」）；
  管理者退給校區修正的，工作人員在「待校區修正」分頁處理，有件數才出現。
  `status='review'` 已不使用（啟動時舊的自動改成已開通＋待檢查）。**不要改回要核准才能用**。下文提到「兩階段核准／待管理者核准」的都以這段為準。檢查 `python tools/check_two_step_approval.py`
- **舊系統搬過來的學生重新綁定後直接開通，不用審核**（2026-12-30 使用者要求「只需要重新綁定的話就跳過審核步驟，可以直接使用新系統，只是要顯示待檢查，給工作人員復查一下就好」）：
  `accounts.open_moved`（註冊、收信設定密碼、登入、帳號狀態頁都會檢查）→ `active`＋`check_state='moved'`「舊生待檢查」。是不是本人由 `classes.rebind_ok` 判斷：從學員資料登記的信箱收信設定密碼；
  或自己註冊時信箱、姓名、手機都和**學員資料**相同。對不起來的、已結業的、不是舊系統搬來的照舊「待校區設定」。AI學習系統照舊預設不開。
  「舊生待檢查」是學員審核開通另一個分頁，**工作人員與管理者都看得到、都能按「檢查無誤」**（清單上直接按，`action=moved_ok`），和只給管理者看的「待檢查」（todo）分開；工作人員複查時加開了 AI 科目的，按完再列入管理者的待檢查
- **核對時看得到買了什麼、課程期限、金額**（2026-12-30 使用者要求「開通之後課程期限跟金額要顯示出來這樣比較好核對」「買了什麼花多少錢」）：學員審核開通各分頁、已開通的學生、審核頁、學員頁每張方案都列期間與金額（`classes.payments`、`purchases`，名單共用 `templates/_buy.html`）。
  新系統的方案取錄入它的協議書「完成註冊金額」（雙修標幾項合計；金額都顯示）；舊系統 BrainBox 只有整位學員一筆「報名費」，另列「舊系統報名費」，最舊系統沒有金額。沒有資料寫「無金額資料」，不顯示 0
- **各校區工作人員只看得到該校區的學生**（2026-12-15 使用者要求「包含AI學習系統的開通，各校區的工作人員只能看到該校區學生的申請」）：`admin.student_campuses()` 回傳帳號可看的校區（None＝全部），`admin.campus_ok(校區)` 判斷單一學生。
  預設照帳號的任職校區（工作人員、唯讀人員；申請時填的 `campus`），沒填或填「線上」的改看打卡區建檔的任職校區（`staff_hr.work_campuses`，含管理者另外勾的；2026-12-31 使用者要求「各分校只看得到各分校資訊」，當時 20 個工作人員／唯讀帳號都沒填而看到全部），兩邊都沒有的、管理者、擁有者看全部；擁有者在 `/admin/staff` 每個帳號的「學生校區」改成全部或某一校區（帳號的 `student_campuses`，`[]`＝明確設定全部）。
  套用在學生審核列表、分頁件數、審核頁（別校區 404）、預覽學生畫面、刪除垃圾註冊、後台首頁待辦件數，以及排課選課的學員列表、學員頁、舊系統學員（`classes.branch_ok`，班別名稱「台北站前校」等由 `campus_of` 換成簡稱）。
  學員管理、出缺管理的清單、件數、出席查詢、校區下拉（`classes.my_branches`）、新增與匯入學員都照這個範圍，檢查在 `tools/check_branch_scope.py`。
  **點名頁的學員搜尋（臨時報到）不限校區**，學生跨校區上課照樣能報到。沒有填校區的學生只有看全部的人看得到。檢查在 `tools/check_two_step_approval.py`
- 開通內容存在 `Student.access`（JSON，格式見 `exams.py`），判斷都在 `exams.py`：`access_of`、`entry_state`（台灣日期）、
  `features_for`、`exams_for`、`open_levels`。**頁面要判斷權限一律走這幾個函式**
- `accounts.guard()` 在每個請求前檢查：網址（或 API 的 JSON）帶的學生編號要是登入的那個學生；`FEATURE_PATHS` 列出網址開頭對應的功能，
  沒開通就導回選擇考試頁（`?locked=考試名`）。新增帶學生編號的功能頁時，記得把網址開頭加進 `FEATURE_PATHS`。
  樣板用 `has_feature('vocab_quiz')` 藏起沒開通的按鈕
- **示範帳號**（`status='demo'`）：不用登入、全部開放。加上註冊功能前就有的學生（王小明，編號 1）自動變成示範帳號，
  給主管的分享連結 `/dashboard/1` 才不會中斷；後台「退回／停用／示範」分頁可以停用
  - **正式網站的示範帳號已停用**（2027-01-02 使用者要求「直接不用測試帳號」：拿到連結的人不用登入就能看全部錄影課）：`/dashboard/1` 未登入時一律導到登入頁，原本給主管的分享連結不再使用，**不要自行恢復**；
    要給人看畫面時由工作人員登入後預覽。示範帳號的程式保留，要恢復時在後台按「恢復」。下文提到「測試帳號」「主管分享連結照常」的，只適用示範帳號開著的時候
  - 示範帳號在學生頁面上一律顯示「測試帳號」（`Student.display_name`，2026-12 使用者要求「測試帳號的連結要顯示測試帳號」），資料庫的名字（王小明）不動；學生頁面顯示名字請用 `display_name`
- **登入頁標題是「驅勢英日韓 AI學習系統學生登入」**（頁面大標、瀏覽器分頁標題與 LINE 連結預覽，2026-12 使用者要求）；登入頁 `/login` 要一直能開，不要拿掉或導走
- **LINE 貼連結的預覽**：`templates/_og.html`（og:title／description／image，網址用 `site_base_url()`＝官網正式網址）。登入頁與示範帳號的 `/dashboard/1`（預覽標題「測試帳號｜驅勢英日韓 AI學習系統」）有放；LINE 會快取舊預覽，改了之後舊訊息不會變
- **學生一律用電子郵件＋密碼登入**（2026-12 使用者要求「統一改為電子郵件登入」，原本學號也可以）：登入頁只有電子郵件欄，打學號會提示改用電子郵件、不算輸錯；
  `accounts.login_match` 比對（不分大小寫；同信箱有多筆舊資料時逐筆比對密碼，已開通的優先）。註冊與後台修改時電子郵件必填、不能和別人重複（退回的申請不算）。
  學號照樣要填、照樣顯示，只是不能拿來登入。後台學生列表上方會提醒「N 位學生還沒有電子郵件／電子郵件重複」，`/admin/students?tab=fix` 列出名單（`accounts.email_problems`），工作人員點「調整」補上。工作人員後台登入（帳號密碼）不受影響
- **忘記密碼學生自己收信重設**（2026-12 使用者要求「忘記的話學生自己去 MAIL 收信改」，登入頁原本的「請洽櫃台」拿掉）：登入頁「忘記密碼？」→ `/forgot` 填電子郵件 →
  寄重設信（寄件帳號沿用官網諮詢通知的 `instance/mail.json`，`set_mail.bat` 設定；寄信結果記在 `instance/mail_log.txt`）→ `/reset/<代碼>` 設新密碼並自動登入。
  代碼用 itsdangerous 簽章、1 小時有效、帶密碼雜湊尾巴所以用過或被重設就失效；不管信箱有沒有註冊都顯示一樣的訊息；同來源一小時 5 次、同信箱 3 次；
  還沒設定寄件帳號時請學生洽櫃台。工作人員在後台審核頁照樣可以重設學生密碼
- **擋機器人註冊**（2026-12-09 使用者反映「常常有怪怪的人註冊」：名字、學號是大小寫亂跳的亂碼、Gmail 中間插很多點、五個課全勾）：`/register` 有隱藏欄位 `website`、
  打開頁面不到 `MIN_FILL_SECONDS`（4 秒）就送出 → 假裝成功（`account_register_done.html`）、不存資料；`accounts.spam_reasons()`（名字／學號亂碼、Gmail 帳號有 3 個以上的點）擋下並請學生填真實資料或洽櫃台；
  同 IP 一小時最多 `REG_PER_IP`（10）筆（補習班電腦對外同一個 IP，不要設太低）；Gmail 比對重複時去點、去 +xxx（`canonical_email`）。
  後台「等待審核」用同一套規則標紅色「疑似垃圾註冊」，上方「一次刪除這 N 筆」、每列可勾選再「刪除勾選的申請」（`/admin/students/purge`，只刪 pending 且從沒開通過的，真的刪除、記操作紀錄；唯讀人員不能刪）。
  規則改了跑 `python tools/check_register_spam.py`（含真實學生不能被誤判的例子）。後台 `admin/base.html` 的選單變數叫 `nav_tab`（以前叫 `tab` 會蓋掉子頁面自己的 `tab`）
- **學生看得到自己的使用期限**（2026-12 使用者要求「AI學習系統學生要看到自己的使用期限」）：使用期限＝審核頁該考試的「課程結束日」（`course_end`，沒填＝無使用期限）。
  **要低調**（2026-12-12 使用者看了原本的大區塊說「好醜、放低調一點」）：選擇考試頁每張考試卡片最下面一行灰色小字「使用期限至 日期」，各考試選單的歡迎看板也是一行灰色小字；沒填結束日的不顯示；
  剩 `accounts.EXPIRY_SOON_DAYS`（14）天內才變提醒色並加「尚餘 N 天」（考試選單那行再加「如需延長請洽櫃台」）。不要再做成整塊卡片。
  資料由 `accounts.usage_terms()` 算（台灣日期）；示範帳號不顯示、已結束的照舊用一行字說明（`course_notes`）。檢查 `python tools/check_usage_term.py`
- **補習班建立、尚未設定密碼的帳號由學生自己收信設定密碼**（2026-12-17 使用者要求「學生的登入帳號都是 MAIL，請學生登入進來重設密碼」，為舊系統移植準備）：排課選課購課或移植時建立的佔位帳號（沒有 `password_hash`）也能用「忘記密碼」收信設定密碼（`forgot` 不再只找有密碼的帳號，有密碼的優先；`read_reset_token` 接受沒有密碼的帳號）；登入頁打這種信箱時提示「帳號已由補習班建立、尚未設定密碼，請點選忘記密碼」（`first_login_pending`，不算輸錯）。設好密碼後帳號狀態不變（未開通照舊看到審核狀態）。檢查在 `tools/check_student_login.py`
- **登入類頁面置中、送出前要勾「我不是機器人」**（2026-12-30 使用者看工作人員登入頁要求「這種都要置中 進去要有防機器人驗證」）：學生登入、註冊、忘記密碼、工作人員登入、申請帳號都有（`bot_check.py`、`templates/_bot_check.html`）。
  本站自己出題，由瀏覽器計算、伺服器檢查（簽章、30 分鐘內有效、一題只能用一次），不用外部服務與金鑰，不要改成連不上就無法登入的外部服務；沒通過不算輸錯密碼。LINE 登入、收信重設密碼的連結、協議書簽署頁不用勾。
  新增這類表單時放 `{% include '_bot_check.html' %}`、伺服器呼叫 `bot_check.problem()`。只有一張卡片的頁面一律置中：後台樣板設 `wrapclass` 為 `auth`，學生端用 `account_base.html`。檢查 `python tools/check_bot_check.py`（其他檢查程式 `TESTING` 時不驗證）
- 工作人員登入時可以預覽任何學生的畫面；工作人員登入 8 小時失效，學生登入維持 30 天，重設密碼後學生其他裝置的登入失效
- 舊的 `/login?token=…` 照樣可以用（會順便記住登入）
- **輸錯鎖定看「IP＋帳號」，不只看 IP**（2026-12 員工反映登不進去：搬到雲端後補習班裡所有電腦對外是同一個 IP，以前一個人輸錯 5 次（學生 8 次）整間一起鎖 10 分鐘）：
  `admin.login` 鎖 `ipuser:IP|帳號`（5 次）、`user:帳號`（10 次）、同 IP 不分帳號 `MAX_IP_FAILS`（30 次）；`accounts.login` 鎖（IP, 信箱）8 次、同 IP `MAX_IP_FAILS`（40 次）。
  **走錯入口要給提示**：學生登入頁打工作人員帳號 → 提示並連到工作人員登入（所以登入欄是 `type="text"`＋`inputmode="email"`，用 `type="email"` 瀏覽器會直接擋下沒有 @ 的字、員工看不到任何說明）；
  工作人員登入頁打電子郵件 → 提示學生改去 /login。兩者都不算輸錯。檢查程式 `tools/check_login_lock.py`

## 排課選課扣課系統（classes.py）

2026-12-15 使用者要求：取代舊的 BrainBox 排課選課系統，「功能齊全但操作簡單」，電腦版、手機版各自設計，整體風格照官網與 AI學習系統；並且**和 AI學習系統合成一套**。

- Blueprint `cls`，資料在 **`instance/classes.db`（不進 git，每日備份與 `deploy/update.sh` 都會備份）**；第一次啟動從 `classes_seed/` 匯入科目、方案、老師、課表（見那裡的 README）。資料表：校區、科目、老師、方案（每科堂數上限，null＝不限）、課程、學員、購課（cards＋card_subjects 每科剩餘堂數）、選課、出席、停課、延期、請假、紀錄
- **後台**（`/admin/classes`，工作人員以上，唯讀人員只能看與登記出席）：今日點名（點課程 → 勾學員 → 報到並扣該科一堂，可取消退回）、課表（週課表，手機一天一頁）、課程新增編輯、學員（列表、新增、學員頁：加方案、調整每科堂數、選課退選、請假、停用、同步 AI學習系統）、CSV 匯入學員與堂數（`/learners/import`，有範本）、方案（每科堂數上限）、停課管理（國定假日等全校停課，只記錄不延期）、請假審核、科目・老師・校區設定。後台頂端是「打卡區／排課選課／AI學習系統」三個區塊
- **學生端**：`/classes/<學生id>`（本週課表、雲端補課、我的方案與每科剩餘堂數、上課紀錄、請假）、`/classes/<學生id>/pick`（選課：只列方案內的科目，每門課選「不選／線上／某校區」，一次儲存）
- **學生主頁的「雲端補課」按鈕已刪掉**（2027-01-02 使用者要求「這個刪掉」，不要加回去）：圓形按鈕、小視窗、課堂資訊的連結、「可雲端補課」的提示都拿掉，學生不能自己改成雲端補課；下文提到學生從「雲端補課」進入的都不適用。
  紀錄與扣堂規則保留（`makeup_options`、`POST /classes/<id>/makeup`），以前補看過的錄影在「個人資料 → 扣課紀錄」按「觀看錄影」。
- **雲端補課**（使用者要求「學生缺課要去雲端補課要通知校方、工作人員要去移課很麻煩」）：學生自己在「雲端補課」選沒上到的那堂（過去 `MAKEUP_BACK`＝14 天內、選課後才開的，**當天的課下課後才列**），課程有 `replay_url` 才看得到連結，扣同一科一堂、記成上課方式「雲端補課」。不用通知櫃台、不用移課。
  **不能預先把還沒上的課改成雲端補課**（2026-12-30 使用者要求「這個不用，如果沒上到再讓他們去補課區看」，原本可先改未來 7 天的課，不要加回去；伺服器也擋，以前改好的上課前仍可取消）。扣堂數照課程設定（多數課程一次扣 2 堂），從含該科的扣堂制方案扣
- **和 AI學習系統合成一套**：學員加方案（或匯入、修改）時 `sync_ai_application()` 自動替他在 AI學習系統建一筆待校區設定的申請（沒有密碼的佔位帳號，報名課程照購課：IELTS→雅思、TOEFL→托福、日文、韓文，其他英文→多益；`course_key_of_subject`），已有帳號就補上課程。學生之後用同一個電子郵件註冊時接手那筆（櫃台登記了電話就要一致），審核頁「排課選課系統的購課」列出購買的方案與期限，開通內容與課程結束日照購課預先勾好，再走原本的兩階段核准。`accounts.purchase_hook` 是兩個系統的接點
- 學生登入後是同一個帳號：主頁由分頁列進「課程」（主頁原本的「我的課程」卡片 2026-12-23 使用者要求拿掉，不要加回來），手機下方是 APP 分頁列「學習／我的課程／選課」（`templates/_app_nav.html`）；`_app_head.html` 放 manifest（學生 `static/app.webmanifest`、後台 `staff.webmanifest`）與主畫面圖示，可以加到手機主畫面像 APP 一樣開
- **開放開關**（2026-12-15 使用者要求「加一個開關把它關起來，等確認後再打開」）：classes.db 的 `settings` 表 `open`，預設關。關著時只有擁有者（`admin.is_owner`）看得到後台排課選課（可以先試用），其他工作人員看不到入口、進網址導回後台首頁；學生端（我的課程、選課、雲端補課、手機分頁列）全部不顯示、`/classes/…` 回 404；不自動送 AI學習系統開通申請、審核頁不列購課（`can_see`、`is_open`、bp 的 `_gate`）。擁有者在「科目・老師・校區」頁最上面按「開放」打開（`set_open`，同時替已購課的學員補送開通申請），也可以再關閉。**中間還有一段「只開放後台給工作人員」**（2026-12-16 使用者要求「現在這些後台的部分要讓工作人員看了」）：settings 的 `staff_open`（`staff_open()`、`set_staff_open`），開著時所有登入的工作人員（含教師）都能用排課選課後台，學生端照樣關閉、不送 AI學習系統開通申請；設定頁三種狀態（尚未開放／僅後台開放／全部開放），主機上也可用 `tools/classes_open.py status|staff|staff_off`
- **學生端搶先試用**（2026-12-21 使用者反映同事登入她的學生帳號只看得到 AI學習系統：系統只開放後台時學生端是關的，擁有者預覽才看得到）：settings 的 `beta_students`（電子郵件清單，`beta_emails`、`set_beta_emails`、`is_beta_student`），名單裡的學生登入後 `can_see()` 為真，看得到我的課程、選課、雲端課程；其他學生照舊看不到，也不會送 AI學習系統開通申請。擁有者在「系統開放狀態」下面加入／移除，主機上 `tools/classes_open.py beta_add EMAIL`
- **報名班別用選的**（2026-12-15 使用者要求「週數有不一樣的狀況可以彈性調整」）：新增學員、學員頁加方案都用 `_m.html` 的 `plan_picker`：選班別後期間自動帶入方案設定，可改成幾週／幾個月／幾天或直接填結束日（`plan_dates_from_form`：結束日優先，其次期間，都空＝照方案）；**先選科目再選班別**（2026-12-15 使用者要求照 AI學習系統的方式）：科目是下拉清單（英文、日文、韓文、雙修／多科、贈課…，依方案的分類；2026-12-29 使用者要求「科目用下拉式清單，不用顯示數字」，不要改回標籤或加上方案數），選了科目，班別的下拉選單才列該分類的方案
- **雲端課程**（2026-12-15 使用者要求「雲端課在系統有一個區域可以看」「影片之後上傳、多個科目多回」，選「每回第一次觀看扣 1 堂」）：後台 `/admin/classes/cloud` 依科目＋第幾回上架影片：貼連結（YouTube 不公開影片、Google 雲端硬碟會自動內嵌，建議用連結以免主機負擔）或上傳影片檔（mp4／m4v／webm／mov，上限 `CLOUD_MAX_MB`，存在 `instance/cloud_videos/`，不進 git、**不在每日備份內**）；下架、修改、看過人數。學生端 `/classes/<id>/cloud`（手機分頁列「雲端課程」）：方案有勾「可看雲端課程」（`plans.can_cloud`）才看得到，看方案含的科目（方案有「雲端」分類科目時全部科目都能看、扣那一科）；按「開始觀看」第一次扣 1 堂（`cloud_views` 一人一回一筆，重看不扣；不限堂數不扣；堂數用完擋下），扣之前拿不到影片檔（403）。示範帳號不扣堂可以看
- **選單與版面照舊系統**（2026-12-15 使用者要求「整體介面都跟舊系統一樣，但功能細節改得更方便」，選「選單與版面照舊系統，配色用官網」）：後台排課選課分四大塊（`admin/base.html` 的 `cls_groups`）：教務設定（課表管理、科目建立 `/subjects`、方案建立、雲端課程）、學員管理（學員列表、新增學員；「批次匯入」「舊系統學員」2026-12-23 使用者要求從選單拿掉，不要加回去，匯入功能保留，由學員列表上方「匯入學員與堂數」進入）、出缺管理（課程報到、停課管理 `/suspensions`；「出席查詢」`/attendance` 2026-12-23 使用者要求從選單拿掉，不要加回去，頁面保留；「請假專區」`/leaves` 2026-12-28 加回選單並標待審核件數）、系統設定（老師・校區・系統開放、人員管理）。名稱照舊系統，不要改回自己取的名字。課程詳情分「課程單元」「班級學生」兩個分頁。學生端分頁照舊系統：學習、個人資料（`/classes/<id>/profile`：基本資料、方案與剩餘堂數、扣課紀錄、請假）、課程（`/classes/<id>`：課表資訊、課程單元・講義、雲端補課）、選課系統（分線上課／實體課，實體課再選校區）、雲端課程
- **課程單元・講義**（工作人員在「課程報到」當天的「今日講義列印」或點名單上方「本堂講義」按列印：`/admin/classes/unit/<id>/print` 開新分頁顯示 PDF／圖片並跳出列印，Word、PowerPoint 要下載後列印）：課程詳情「課程單元」可上傳講義（`UNIT_EXT`，上限 `UNIT_MAX_MB`，存在 `instance/class_files/`，不進 git）或貼影片連結；有選這門課的學生在「課程」頁下載（`/classes/<id>/unit/<uid>/file`，記在學員紀錄「講義下載」），下架後學生下載不到
- **講義只有老師新增，工作人員負責列印＋建議份數**（2026-12-15 使用者要求「課表裡面這邊不用新增講義，只有老師可以新增，工作人員負責列印就好；每次都要統計上次上課人數，告訴工作人員建議印幾份，份數是上次上課的人數－1」）：課程頁的新增／修改／下架講義只有教師帳號（含擁有者切到教師視角）看得到，伺服器也擋（工作人員送 `unit_*` 回 403）；工作人員看到的是「列印」按鈕。`classes.last_class(課程, 日期)`：該日期之前最近一次有人報到的那天，新系統報到＋舊系統學員扣課各算一人（不含取消），`copies`＝人數－1；顯示在課程報到的「今日講義列印」、點名頁「本堂講義」、課程頁課程單元、講義列印頁上方（列印連結帶 `?day=`）。沒有上次紀錄時請依選課人數斟酌
- **講義依上課日期上傳**（2026-12-16 使用者要求「老師上傳講義要自己依照日期上傳」）：新增單元必選「上課日期」（`course_units.day`，下拉選單只列這門課前 4 週到後 16 週有上課、沒停課的日子，`unit_days`；預設下一堂），星期不對擋下；以前的單元沒有日期＝每堂都適用。課程報到的今日講義列印、點名頁「本堂講義」只列那一天的（`course_units(…, day=)`）；課程頁、學生端講義前面標日期
- **科目建立頁**（`/admin/classes/subjects`，樣板 `classes/subjects.html`；2026-12-15 使用者說原本「有點醜」）：全寬清單，一列一科（名稱、分類、開課中幾門課、幾個方案、狀態），標題右邊「新增科目」按了開視窗填名稱與分類（2026-12-29 使用者要求「左邊兩欄要並進新增的按鈕裡面」，不要改回整排輸入欄），下面是搜尋＋「分類」「狀態」下拉選單篩選（2026-12-23 使用者要求改成清單式篩選，取代分類膠囊，樣式和課程報到的篩選列相同），按「修改」在該列展開改名、分類、停用
- **方案建立：一個語言一張卡片，點進去是清單**（2026-12-23 使用者要求「課程方案的部分，每個語言都一個卡片，點進去是清單式」）：`/admin/classes/plans` 只列分類卡片（英文、日文、韓文、雙修／多科、贈課…，順序 `SUBJECT_GROUP_ORDER`，沒填分類的歸「其他」），`?grp=` 是該分類的清單（一列一個方案：科目、期限、總堂數、使用中學員），`?q=` 搜尋跨分類；從清單按新增會帶好分類，儲存後回到該分類。不要再把所有方案攤在同一頁
- **雅思口說線上一對一**（2026-12-26 使用者要求「方案這邊單獨加一個口說線上一對一20分鐘」「要加上雅思兩個字」）：方案頁獨立一張分類卡片，科目與分類都叫「雅思口說線上一對一」（`SPEAKING_GRP`），方案「雅思口說線上一對一 20 分鐘」1 堂、不設期限，由 `add_speaking_plan` 啟動時補建一次，之後一律在後台改。
  **不要把這個科目歸到英文**：英文多益方案會互選到一對一，買一對一的學員也會能上全部英文課
- **拿講義視同扣課・月底講義盤點**（2027-01-02 使用者要求「有拿講義視同扣課 在月底盤點拿講義的學生那些有報到那些沒有」）：學生按講義時先出現提示頁（`student_handout.html`，寫明扣幾堂；不限堂數的寫不扣堂），按「確認下載」才記錄並下載，同一堂只問一次；
  已報到、停課、已核准請假、不扣堂的課不問。記在 `handout_takes`（學員＋課程＋上課日一筆，不管幾份、幾次）；只記學生自己從系統下載的，紙本、工作人員預覽、沒有上課日期的舊講義、雲端課程講義不算。上線前的下載沒有補記，也不補扣。
  後台「出缺管理 → 講義盤點」`/admin/classes/handouts`（`handout_audit`、`handout_rows`）按月份分：沒報到・待核對／有報到／沒報到・已處理／不用扣課（停課、請假、尚未上課、不扣堂）。**不自動扣**：勾選「視同扣課」才用 `mark_absent(handout=True)` 扣（記成缺課、`attendance.handout=1`，已扣過的不會重複扣），或「不扣課」；都可以「改回待核對」。
  上個月還有沒核對的、或到了月底最後一天，首頁待辦會提醒（`handout_due`）。唯讀人員只能看，教師進不來，只列帳號可看的校區。改完跑 `python tools/check_handouts.py`
- **教師只有「上傳講義」一頁**（2026-12-30 使用者要求「每個老師只能看到自己的課程，教師介面只有上傳講義功能，最簡潔的介面讓他們選哪天，依照我們key的單元上傳」「介面要簡單」，**取代下一則的課表與課程頁**）：`/admin/classes/teach`（`teach_page`，樣板 `teach.html`）：
  選哪天（一週七格，有課的才能點）→ 那天自己的課與單元 → 按「上傳講義」選檔就傳（可多份、可移除）。首頁、課表、課程頁對教師一律導到這裡，選單只有這一項；單元名稱、說明、影片連結的欄位都拿掉，不要加回去。
  單元＝工作人員在月課表填的進度（`session_notes`）；還沒填時照樣可以上傳，名稱先用「課堂講義」，之後填了或改了單元，講義名稱自動跟著改（`course_units.from_note=1`）。停課的日子不能上傳，可選前 4 週到後 16 週。
  **只看得到自己的課**由伺服器擋（`admin.own_teacher_ids`、`teacher_may`）：帳號的 `cls_teacher`，沒設定時比對名稱（「老師」兩字、大小寫不影響）；合授的「Hoho/Hiroshi」兩位都看得到。擁有者切到教師視角時上方多一個「預覽老師」，看到的和那位老師相同
- **教師帳號**（`admin.ROLES` 的 `teacher`，比照舊系統教師角色）：人員管理「開通為教師」「變更為教師」；**只能上傳講義**（2026-12-15 使用者要求「老師的功能只能上傳講義」）：排課選課只開課表管理（找課程）與課程頁的「課程單元」（上傳、修改、下架講義）；**教師不用打卡**（2026-12-15 使用者要求：首頁「我的今日」、側邊選單打卡區都不顯示，打卡區網址導回首頁（`staff_hr.hr_login`），不列入員工打卡名單 `staff_accounts`；擁有者切到教師視角也一樣）；不能課程報到點名、出席查詢、列印、看班級學生（課程頁沒有「班級學生」分頁與「今日點名」按鈕）、改課程設定、預覽學生畫面（`admin.TEACHER_ENDPOINTS`，`login_required` 擋其他頁；`accounts.guard`）。**個別老師只能管理自己任課課程的講義**（2026-12-15 使用者要求）：教師帳號對應課表上的老師（帳號的 `cls_teacher`，管理者在人員管理「課表老師」或開通審核時選；沒設定時用名稱與課表老師名稱完全相同的那位，`admin.own_teacher_id`），課表只列自己的課，別的老師的課程頁、上傳、下載講義都擋（`classes.teacher_may`）；尚未對應時看不到任何課程並提示請管理者設定。擁有者切到教師視角不受限
- **線上與實體同時上課的報到**（2026-12-15 使用者要求「有些課程會有同時線上跟現下的狀況，這部分的報到再幫我完善」）：課程開了兩種以上上課方式時，點名單依學員選課的方式分組（上方各組已報到／人數，每組「全選本組」），尚未報到的學員右側有「本堂上課方式」下拉選單（原選台北、今天改線上等），報到照當天方式記在 `attendance.mode`，點名單標「本堂改某某」、學員紀錄寫「原選…、本堂改…」；課程沒開的方式不收。課程報到總覽每堂課列出各方式的報到人數（`classes.mode_counts`）
- **點名單可搜尋**（2026-12-28 使用者看「全選本組」要求「旁邊加一個搜尋格」）：每組「全選本組」旁邊（只有一種上課方式時在「全選尚未報到的學員」旁邊）輸入姓名或學號即時篩這一組，2 人以上才出現。
  全選只勾畫面上看得到的學員；搜尋不會取消已勾選的，下方寫「含搜尋結果以外 N 位」；在搜尋格按 Enter 不會送出報到。這幾點關係到扣堂，不要拿掉
- **課程報到可搜尋篩選**（2026-12-15 使用者要求「做成像原系統一樣可以搜尋篩選」）：`/admin/classes` 標題下面只有一列篩選：關鍵字（課名、老師、科目，邊打邊篩、Enter 送出）、校區（2026-12-28 使用者要求「這個要併到下面」，原本另一排的校區膠囊拿掉，不要加回去）、老師、科目（只列當天有課的）、時段（上午／下午／晚上）、報到狀態（尚未全部報到／尚無人報到／已全部報到／停課），選了立即篩選；換日期、換校區保留條件（`classes.filter_sessions`）；**電腦版是清單式**（一列一堂：時間、課程、老師、科目、上課方式、報到人數、狀態；使用者要求「電腦不要用方格子」），手機一堂一張小卡
- **選課頁精簡**（版面已由「選課頁是和主頁一樣的週日曆」取代）（2026-12-15 使用者要求「簡單明瞭一點，清單篩選式或日曆式」）：上方一列篩選（搜尋、科目下拉、上課方式下拉（線上課／實體課各校區）、只看已選）＋「清單／週曆」切換（記在 localStorage `cls_pick_view`）；清單有星期列（全部、週一～週日與課數），週曆是七欄（手機左右滑）。每門課只有一個「上課方式」下拉選單（＋選課／線上／校區），點整列也能選或取消；櫃台安排的課顯示鎖頭。表單欄位照舊 `c_<課程id>`
- **雲端課程只列學生方案買的科目與級數**（2026-12-26 使用者要求「只買韓文1跟2級的學生，只能看到韓文12級的影片」，**取代 2026-12-16「方案沒有也會出現」**，不要再改回全部都列）：
  `cloud_subjects_for` 用和選課、報到同一套的 `subject_ids_of_learner`（日韓文含較低級數、英文多益方案含可互選的英文科目），首頁、課程頁、單元、影片檔、講義都照它擋（直接輸入網址回 404）。
  判斷看影片的**科目**，不看課程的「程度」文字（寫法不統一），所以上架時科目要選對。方案含「雲端」分類科目的、只有贈送雲端課而方案沒有任何科目的，照舊全部看得到；贈送雲端課不會多開放方案以外的科目。示範帳號照舊全部看得到
- **雲端課程依檔名上架與搜尋**（原本「全部學員都看得到」已由上一條取代；2026-12-16 使用者要求「方案沒有也會出現，看得到課程清單，看了就扣課」「要依照檔名篩選」）：按「開始觀看」時先照舊找勾了「可看雲端課程」的方案，沒有就和實體報到同一套 `usable_card` 從含該科（或日韓文更高級數）的方案扣 1 堂，方案沒有這一科就擋下。上傳影片檔時 `guess_from_filename` 依檔名判斷科目（檔名含科目名稱，忽略空白底線大小寫）、第幾回（第3回、EP05、Lesson 3，或科目名稱後的數字）與標題，後台選檔時 `/admin/classes/cloud/guess` 先帶進表單，原始檔名存 `cloud_videos.fname`；後台與學生端都有搜尋框（檔名、標題、第幾回）
- **雲端課程改成「課程卡片 → 課程頁」**（2026-12-17 使用者給舊系統畫面）：表 `cloud_series`（一門課：名稱、扣堂科目、老師、程度標籤、分類、封面圖 `instance/cloud_covers/`（不進 git）、排序、上下架），`cloud_videos.series_id` 是這門課的第幾單元（`ep`）、`teacher` 是單元的老師（空白＝課程的老師）。以前沒分課程的影片啟動時依科目自動建一門同名課程（`default_series`）。學生端 `/classes/<id>/cloud` 依分類分段列封面卡片（沒封面時顯示課程名稱），`/cloud/c/<課程id>` 與原本的 `/cloud/<單元id>` 都是課程頁：左邊播放（還沒看的單元顯示播放鍵＝開始觀看扣 1 堂）、右邊「課程內容」單元清單。扣堂照舊依科目
- **雲端課程後台拖曳上傳與講義庫**（2026-12-17 工作人員反映講義要能快速新增）：點選課程後把影片檔拖進方框＝依序新增為下一個單元，講義拖到某個單元＝加入那個單元的講義（`action=handout`；前端 fetch 帶 `X-Drop: 1`，`cloud_admin` 回 JSON）。新增單元可從「講義庫」（`handout_library`：老師上傳的課程單元講義＋雲端課程講義，預設只列同科目或同老師的）選一份，伺服器複製一份給該單元（`_copy_library_handout`）；講義庫也可直接下載。**拖曳區縮成一行**（2026-12-21 使用者說「通常不會用到上傳影片」「拖曳都拿來拖講義」）：`.ca-drop` 一行寫「講義：把檔案直接拖到下方的單元上」，右邊小字「上傳影片檔（少用）：選擇檔案」；拖著檔案時可放講義的單元框變虛線（`body.ca-dragging`）
- **雲端課程貼 YouTube 播放清單一次上架**（2026-12-21 使用者要求「之後雲端課程貼 YouTube 連結，我會貼一整個合輯的連結」）：新增單元的影片連結貼播放清單（`list=`，`youtube_list_id`；自動合輯 RD、WL、LL 不算；`watch?v=…&list=…` 也算整個清單），`_cloud_add_playlist` 由主機讀 YouTube 播放清單頁的 ytInitialData（`youtube_playlist`、`_yt_items`：新版 `lockupViewModel` 的 `contentId`、舊版 `playlistVideoRenderer` 都認，超過 100 支用 continuation 接著讀，最多 `YT_LIST_MAX` 300 支；不用 API 金鑰，網路只在 `_yt_get`，檢查程式換掉它），每支影片依序新增為單元（標題用 YouTube 影片標題，連結存成單支影片 `watch?v=…&list=…`，各自扣堂），這門課已經有的影片跳過，所以清單之後加了新影片再貼一次只補上新的；講義只給第一個新單元。**清單裡設成「私人」的影片 YouTube 不會列出來**（使用者的清單曾經 4 支都是私人、讀到 0 支），讀到 0 支時提示改成「不公開」。修改單元時貼清單連結則整個清單內嵌在同一個單元（`embed/videoseries`）。**清單之後加的影片自動補上**（2026-12-29 使用者反映「建立好後我又在清單裡加入影片，但系統裡沒有出現」：原本只在貼上時讀一次）：課程記住匯入的清單（`cloud_series.playlist`，上線時依單元連結的 `list=` 補上），後台或學生打開課程時距離上次檢查超過 `PL_SYNC_MIN`（60）分鐘就在背景讀一次（`maybe_sync_playlists`→`sync_playlist`），新影片接在最後、再依標題排序（工作人員用 ↑ ↓ 調過順序的課程不重排，新影片只接在最後）；課程頁有「重新整理清單」（`action=pl_refresh`）馬上更新，並顯示上次檢查時間與讀不到的原因（`pl_error`）。**只新增、不刪除**：YouTube 上移除或改成私人的影片，網站單元與學生紀錄照留，只提示（`pl_note`）；**剪輯過的單元不能消失**（2026-12-29 使用者要求）：同步只新增，不改已有單元的剪輯、起訖、名稱與分段，檢查程式有測。**「＋新增課程」（與修改課程）表單也能直接貼播放清單**（同一天使用者要求「在這邊就可以貼連結」，欄位 `playlist`）：先讀清單、讀不到不建立空課程，課程名稱留空＝用清單名稱，建好後照上面的規則上架全部單元（`_cloud_add_playlist(…, pre=)`）。「不公開」影片拿到連結的人都能看（學生扣堂後可從播放器跳到 YouTube 複製網址），2026-12-21 已向使用者說明，要更安全可改上傳影片檔或 Vimeo 網域限制
- **雲端課程播放器加遮罩與浮水印**（2026-12-21 使用者問「如何讓學生沒辦法複製連結」，選「播放器加遮罩＋浮水印」，沒選 Vimeo 網域限制或影片檔上傳）：學生端 YouTube 單元不再放 YouTube 自己的播放器，改用 IFrame API（`static/cloud_player.js`，`controls=0`、`fs=0`、`rel=0`），整個畫面蓋透明遮罩 `.cp-shield`（點不到 YouTube 標誌、標題、片尾推薦，右鍵關掉），系統自己的控制列 `.cp-bar`（播放、進度、時間、0.75～2 倍速、音量、全螢幕＝放大整個播放器，iPhone 改成撐滿畫面）；暫停時半透明、播完整片蓋住。iPhone 不准網頁替影片按播放時，1.5 秒後只開放畫面中間讓學生點一次（`.cp-tap`）。浮水印 `.cp-wm`（`watermark_of`：學生姓名＋學號，沒學號用手機末 4 碼；示範帳號是測試帳號）每 12 秒換位置，影片檔與 Google 雲端硬碟也有。頁面只給影片代碼（`yt_of`；清單匯入的單元不給清單代碼）、不放 YouTube 網址。**頁面原始碼不放影片代碼**（2027-01-02 使用者要求），按下播放時播放器才向 `cloud_play`（`/cloud/<單元id>/play`，要帶頁面代碼 `X-Play`，已開始觀看或開過試看頁才給）索取；新增頁面不要把影片代碼、`v.url` 寫進網頁。懂電腦的人播放時仍查得到，這只擋一般學生（已向使用者說明；使用者決定影片續放 YouTube、保留 4 分鐘試看）。內建瀏覽器測試時要先 `player.mute()`
- **錄影課倒退、快進 10 秒**（2026-12-31 使用者要求「要可以快進10秒」）：控制列播放鍵兩側的 −10／+10（`.cp-skip`），影片檔放在播放器下面，鍵盤 ← → 相同；剪掉的段落不算進 10 秒，快進超過 4 分鐘試看照樣先詢問扣堂。
  系統本來就能拖進度、沒有記錄看了多久，所以不影響觀看與扣堂紀錄。尚未存入系統的 Google 雲端硬碟影片用的是硬碟自己的播放器，沒有這兩顆
- **雲端課程前 4 分鐘免費試看**（2026-12-21 使用者要求「看雲端影片前四分鐘不扣課，超過四分鐘跳出提示，確認之後扣」）：`classes.FREE_PREVIEW_SEC`（240）。還沒看過的 YouTube 與影片檔單元直接顯示播放器（`data-preview`），播到 4 分鐘或往後拖超過時暫停並蓋上詢問 `.cp-gate`（「確定，扣 1 堂繼續觀看」／「先不要」），確定才送出原本的扣堂表單（`.cp-charge`，帶 `t`），扣完回同一頁從 4 分鐘接著播（`?t=`→`data-start`）。影片檔試看時把單元記在 session 的 `cloud_preview` 才給檔案。試看由前端擋，懂電腦的人可以繞過；Google 雲端硬碟等其他連結照舊先按「開始觀看」。講義照舊扣堂後才能下載
- **雲端課程扣堂後只能看 48 小時**（2026-12-23 使用者要求「學生觀看並且已經扣課，只能在 48 小時內可以看，如果要重看就再扣課」，**取代「一人一回只扣一次、重看不扣」**）：`classes.CLOUD_HOURS`、`cloud_views.until`（空白＝沒扣堂的不限堂數科目，沒有期限），判斷一律用 `view_active()`；到期後和沒看過一樣（前 4 分鐘試看、確定才再扣），同一筆 `cloud_views` 更新成最近一次、每次扣堂都記學員紀錄（重看寫「重看」）。上線前已扣過堂的從上線時起再給 48 小時。講義扣過一次堂後一直能下載；影片檔多給 `CLOUD_FILE_GRACE` 6 小時，才不會播到一半斷掉
- **雲端課程只播影片的一段**（2026-12-23 使用者反映 YouTube 剪輯剪不到 5 分 23 秒、一天只能上傳 10 部；看過 Bunny、Vimeo、Cloudflare 的比較後決定**續用 YouTube**）：單元的「從幾分幾秒開始播／播到幾分幾秒結束」（`cloud_videos.t0`／`t1` 秒，`parse_tc`），YouTube 單支影片與上傳的影片檔可用；播放器的時間、進度、4 分鐘試看都從 t0 當 0:00 算。一支長影片可以新增成好幾個單元、各填不同起訖（每日上傳上限的變通）。只是播放時跳過，影片本身沒有剪掉，版權封鎖仍要在 YouTube 處理
- **雲端課程影片剪輯頁**（2026-12-23 使用者要求「做一個類剪輯系統在後台」）：雲端課程後台每個單元的「剪輯」→ `/admin/classes/cloud/<單元id>/cut`（`cloud_cut`，樣板 `cloud_cut.html`、前端 `static/cloud_cut.js`）：看著影片在時間軸切開、拖曳段落邊緣、刪除段落、可復原與放大時間軸。
  存成一個單元（刪除的中間段落存 `cloud_videos.cuts`，JSON `[[起, 訖]]` 影片秒數，`cloud_player.js` 播放時跳過，時間、長度、4 分鐘試看都不算進去）或每段各存成一個單元（同一支影片多筆、各有 `t0`／`t1`，後面單元往後移；分段前已扣堂且還在 48 小時內的學員不再扣）。
  **時間軸和剪輯軟體一樣**（同一天使用者要求「跟剪輯軟體一樣，邊剪，下面的條跟影片要同時更新」）：只畫保留的段落、前後相接，刪除後整條立刻變短接合、影片跳到接合處，拖曳段落邊緣時影片同步顯示那一格，往外拉可把刪掉的拉回來；畫面上的時間是剪輯後的時間，下方清單才寫原片時間，刪除的段落收在「已刪除 N 段（可還原）」。播放一律是剪輯後的結果，所以沒有另外的「預覽剪輯結果」按鈕；不要改回把刪除的段落畫在時間軸上。
  **剪輯後在後台也要看得出來**（同一天使用者反映「剪輯的時候影片不會顯示剪過的，看起來跟原本一樣，但學生端是對的」；查主機紀錄，當時打開的是還沒剪的另一個單元，後台又看不出哪個剪過）：時間軸上方寫單元名稱與「已剪輯／尚未剪輯」和學生看到的範圍；按「播放」播到刪除的段落自動跳過；單元清單標「已剪輯」，剪輯過的單元按「預覽」是播剪輯結果（`?view=1`），不是打開 YouTube 原片。
  只記時間、不更動影片；YouTube 單支影片與上傳的影片檔可用（`can_cut`）；換影片時剪輯清掉。同一個影片檔可能多個單元共用，刪檔前要先查
- **雲端課程可以先剪輯再上架**（2026-12-23 使用者要求「可以剪輯完再上架嗎」）：新增單元有「直接上架」與「先剪輯，再上架」兩顆按鈕，後者存成 `cloud_videos.draft=1`、`active=0`（學生看不到），直接進剪輯頁，剪完按「儲存並上架」（分成多個單元時一起上架）或「僅儲存，暫不上架」；
  播放清單、拖曳上傳影片檔可勾「先不上架」；課程上方「全部上架」只上架 `draft=1` 的，自己按「下架」的不動。已上架的影片要重剪時先按「下架」
- **智慧剪輯**（2026-12-23 使用者要求「偵測錄影開始跟結尾還有中間休息的空白，然後自動剪輯」）：剪輯頁上方「智慧剪輯」，`static/smart_cut.js` 依音量找開頭、結尾、中間超過 30 秒或 N 分鐘（1／2／3／5／10，預設 3；30 秒是 2026-12-28 使用者要求加的）沒有人聲的段落，直接剪好；可復原、可再手動調整，儲存前不影響學生。
  **YouTube 單元直接按「開始偵測」**（2026-12-24 使用者要求「智慧剪輯要用YT的影片啦」，不要改回先選原始檔）：網頁讀不到 YouTube 的聲音、主機也不去下載 YouTube 影片（違反 YouTube 條款），所以請瀏覽器分享「這個分頁」的音訊（`SmartCut.share`，每次都要按允許，要電腦版 Edge／Chrome），
  2 倍速跳著播：每 10～30 秒聽 4 秒，再把疑似空白的交界與開頭結尾一分鐘完整聽一次（`SmartCut.listen`），一小時影片約 8～10 分鐘；只用 `smart_cut_meter.js` 量音量大小，不錄音、不保留。這種方式較短的空白不準、不列；改找更短的空白要重新偵測。
  有原始檔時仍可點說明下面的「選擇檔案」（較快），在瀏覽器本機讀聲音、**不上傳**，長度和 YouTube 差 3 秒以上就擋下；上傳到系統的影片檔直接按「開始偵測」。解析用 Mediabunny（MPL-2.0，`static/vendor/mediabunny/`，按了才載入），要新版 Edge／Chrome。
  **偵測結果清單**（同一天使用者要求「這裡要幫忙找出來，讓剪輯人員能找到哪裡需要剪」，`#ec-found`）：每個空白一列（開頭、中間休息、較短的空白、結尾）標起訖與長度，按「看起點」「看終點」播放交界前後幾秒，再選「剪掉／保留這段」；30 秒以上但不到設定長度的只列出、不自動剪；時間軸下緣標同樣編號。
  這是音量分析、**不是 AI**（已向使用者說明），介面不要標 AI；休息時有人聊天或放音樂偵測不到。
  選 30 秒時，兩段空白之間老師短短講一句話會保留（`detect` 的 `lone`）；存成一個單元最多 300 段（`CUT_MAX_KEEP`），每段各存成單元仍是 60 段。改完必跑 `node tools/check_smart_cut.js`
- **Google 雲端硬碟的影片會存入系統一份**（2026-12-24 使用者反映 YouTube 影片因版權被封鎖，改放雲端硬碟，要求「那可以加上這些嗎」：剪輯、試看、防複製、不受播放次數限制）：貼硬碟單支影片連結後，主機在背景下載到 `instance/cloud_videos/`（`drive_pull_start`、`_drive_save`，網路只在 `_drive_open`，檢查程式換掉它），完成後單元變成 `kind='file'`，之後全部照影片檔的做法（剪輯、4 分鐘試看、浮水印、48 小時），原連結留在 `cloud_videos.src`；畫質是原始檔、不壓縮。
  `cloud_videos.pull`：`ing:<暫存檔名>` 存入中（學生看到「影片準備中」、不扣堂）、`err:<原因>` 失敗（後台顯示原因與「重試」，學生照舊看硬碟內嵌播放）。中斷會接續下載，網站重啟後 `_resume_pulls` 接著存；一次存一支，上限 `DRIVE_MAX_GB`，主機至少留 `DISK_KEEP_GB`。以前貼的硬碟單元不自動轉，單元列按「存入系統」。
  硬碟的共用要設「知道連結的任何人」且**允許檢視者下載**，存入後可關閉共用。單元換連結時沒人用的影片檔自動刪除（`drop_video_file`）。影片**不在每日備份內**，請使用者保留硬碟原檔。`_send_video` 一次最多給 4 MB，避免看影片的人占滿 gunicorn 的 16 條連線，不要拿掉。上面說 Google 雲端硬碟「照舊先按開始觀看」「不能剪輯」的只適用尚未存入的單元
- **雲端課程一個單元可放多份講義**（2026-12-23 使用者要求「講義一次要可以上傳很多個不能單一」）：表 `cloud_handouts`（舊欄位 `cloud_videos.hfile／hname／hsize` 已搬過去、不再使用）；拖曳、單元右邊「＋ 講義」、表單都能一次多個檔案，講義庫可勾多份；新講義是「加入」不是取代，同檔名才換成新版
- **雲端課程只有一個新增的地方，先選類型**（2026-12-23 使用者反映「播放清單跟影片貼上的地方分成兩個很容易迷惑，合在一起，最開始選擇要貼上的類型」）：後台「＋ 新增影片或課程」（`#add`）＝①選類型（`ptype`：`list` 播放清單、`video` 單支影片、`none` 只建立課程）②貼連結③放到哪一門課（可選「＋ 建立新課程」，`series_id=new`，課程欄位 `s_` 開頭），選填的收起來。
  貼的連結和類型不同時前端自動換類型並說明；選單支影片時連結含 `list=` 也只新增那一支。取代下面說的「＋新增課程」與「貼上影片連結新增單元」兩張表單，修改課程也不再有播放清單欄，不要再分成兩處。
  **後台不再提供上傳影片檔**（同一天使用者要求「取消上傳影片檔」，影片一律貼連結；拖曳只收講義）：以前上傳過的影片檔照常播放，修改時仍可換檔，伺服器程式保留
- **「新增影片或課程」是橘色按鈕、按了開視窗**（2026-12-23 使用者說原本一整排的收合列「這個按鈕的部分也改一下」）：首頁在「課程／講義庫」分頁右邊，課程頁在「← 全部課程」右邊（寫「新增影片」），按了開 `<dialog id="add">`（手機整頁），表單內容不變；不要改回整排收合列
- **雲端課程後台首頁只列課程卡片，點進去才看單元**（2026-12-23 使用者要求「拿掉這個部分，從上方卡片點進去後可以查看該課程清單」，取代同一天的依課程收合清單）：`/admin/classes/cloud` 只有課程卡片與新增；`?series=` 是課程頁：「← 全部課程」、課程資料、新增、單元清單（含搜尋）。首頁不要再放單元清單。課程頁的編輯區（課程資料、封面、重新排序、整門課下架）平常收起來，按課程名稱右邊**筆的圖示**才展開（`#cur-pen`、`#cur-edit`，同一天使用者要求）
- **講義庫是雲端課程上方的分頁**（2026-12-23 使用者說「講義庫可以放在別的地方、以別的方式展示」，看過三個方案後選 B）：`/admin/classes/cloud` 上方「課程／講義庫」，`?tab=lib` 以檔案卡片列出（檔案種類、檔名、來源、老師、日期、下載；排序與篩選見「課程卡片、講義庫自動排序與篩選」；`.lb-*`）；課程頁不再放講義庫，新增單元時照舊可從講義庫勾選
- **課程卡片、講義庫自動排序與篩選**（2026-12-24 使用者要求「都要自動排序，同一種課程擺在一起，講義也是，然後要可以篩查」）：後台依分類分段（英文、日文、韓文…），排序一律用 `classes.course_key`：日韓文依級數（`course_level`：先看課程名稱、再看程度標籤、科目；發音最前）、英文依科目再依程度，再依名稱裡的數字（1級、1-1、1-2、2-1，「初級韓語」「韓語初級」寫法不同也排得對）、老師。`cloud_series()` 已排好，學生端課程卡片、新增影片的課程選單同一順序；課程的「顯示順序」平常是 0，填了才在同分類內優先。
  講義庫（`handout_library` → `library_groups`）分類 → 課程 → 單元／上課日期 → 檔名，不再是新的在前。上方篩選列（樣板 `filters`、`.ca-rf`）：搜尋、分類、程度、老師，講義庫多課程、檔案種類；選分類後程度與課程只列該分類的，「Hiroshi」「Hiroshi老師」算同一位（`teacher_key`），進課程頁再回來保留條件（sessionStorage）
- **雲端課程單元排序**（2026-12-21 使用者反映播放清單匯入後順序是 4-3、4-1、4-4、4-2）：後台點選課程後有「依標題自動排序」（`action=sort_title`，`natural_key` 依標題裡的數字大小排）與每個單元的 ↑ ↓（`action=move`），排完整門課重新編號 1、2、3…。**同一天使用者要求「改成默認自動排序」**：新增、修改單元、匯入播放清單後自動依標題排（`sort_series`；只在每個單元標題都有數字時才排、沿用原本那組編號，「第 8 回」這種跳號照留；上線時已上架的課程一次排好，settings `cloud_autosort_v1`），↑ ↓ 微調後下次新增單元會再依標題排一次；按鈕改名「重新依標題排序」
- **雲端課程的順序直接拖**（2026-12-30 使用者要求「編輯雲端課順序可以直接用手動拖」）：後台課程卡片（同一分類內）與課程裡的單元都能拖，放開就儲存（`static/drag_sort.js`、`action=series_order`／`order`），學生端同一個順序；
  滑鼠按住卡片或把手（⠿）拖，手機、平板按把手拖，其他地方照常捲動；把手也能用方向鍵。只改順序，影片、剪輯、觀看與扣堂紀錄不動。
  **拖過（或用 ↑ ↓ 調過）的課程不再自動重排**（`cloud_series.manual`，取代上面「下次新增單元會再依標題排一次」），新單元、播放清單補上的影片接在最後，按「重新依標題排序」才恢復自動；
  課程卡片拖過的分類，新課程接在最後，分類標題旁出現「恢復自動排序」
- **下架的從後台清單消失，收在最下面「已下架」**（2026-12-30 使用者要求「後台下架的影片直接消失」）：下架的課程不列在課程卡片、下架的單元不列在單元清單，
  收在同一頁最下面收合的「已下架的課程／已下架的單元」（`details.ca-off`），按「重新上架」就回來。**不是刪除**：影片、剪輯、講義、觀看與扣堂紀錄都保留。
  「尚未上架」（`draft=1`）是還沒處理完的，照舊列在主要清單。拖曳、往前往後移時已下架的排在最後、不佔編號；單元數不含已下架的
- **看雲端課程一律先扣雲端額度，用完才扣扣堂制方案**（2026-12-29 使用者要求「學生同時有扣堂制的課程跟雲端課是可以併行使用的，扣堂制的課可以拿去上雲端課；如果學生上雲端課就優先扣雲端的額度」）：
  `cloud_charge` 的順序是 ①贈送雲端課（`cards.gift_cloud`）②方案的「雲端」分類科目，不管哪張方案先到期、方案有沒有勾「可看雲端課程」③雲端額度不夠的部分，才扣含影片那一科的扣堂制方案。
  **一個單元 2 堂、雲端只剩 1 堂時，雲端扣 1 堂、扣堂制扣 1 堂**（同一天使用者要求「雲端一堂實體一堂」，不要改回整筆改扣方案）；湊不滿時一堂都不扣。各方案扣幾堂記在 `cloud_views.how` 與學員紀錄。雲端課程沒有取消退堂的功能，要補回由工作人員依紀錄到各方案調整。
  實體、線上報到只扣扣堂制方案，不會用到雲端額度。學生開始觀看前的提示（`cloud_source`，和實際扣堂同一套，只看不扣）、扣完的訊息與學員紀錄都寫出扣的是哪一個方案；「雲端剩餘堂數」只算雲端的堂數，不含同方案其他語言
- **日文、韓文雲端課程一個單元扣 2 堂**（2026-12-21 使用者要求）：`CLOUD_COST_BY_GROUP`（依影片科目的分類，其他 1 堂），`cloud_cost()`；贈送雲端課也是扣 2 堂、剩不到 2 堂時不足的從方案扣；扣了幾堂記在 `cloud_views.n`（以前的紀錄是 1），試看詢問、學生頁說明都顯示實際堂數
- **雲端課程講義**（2026-12-15 使用者要求「講義是有選課才可以看，雲端課程會有該雲端課程的講義」）：雲端課程每一回可附講義（可多份，見下面 2026-12-23，存在 `instance/class_files/`，檔案種類與上限同課程單元講義），後台上架或修改時上傳、可移除；學生按過「開始觀看」（已扣堂）才能下載（`/classes/<id>/cloud/<vid>/handout`，記學員紀錄「講義下載」），列表標「附講義」。課程單元講義照舊只有選了那門課的學生能下載
- **停課管理合併兩種情況**（2026-12-15 使用者要求「在系統裡做好說明，或者這兩個地方合併」）：原本的「補課建立」（停課延期 `/breaks`）併進停課管理，選單只剩「停課管理」；頁面最上面兩張說明卡（`_stop_tabs.html`）切換「單一課程停課」（老師請假等，`/suspensions`，登記後列學生電話）與「全校停課」（春節、颱風，`/breaks`，試算受影響學員、只記錄不延長期限、可撤銷）
- **兩個舊系統並存的整合**（2026-12-15 使用者反映：現有系統之前還有一個更舊的系統，名單上有學生但報到時在現有系統找不到人，要去最舊的系統扣課；印名單時兩個系統會一起印）：①批次匯入多一欄「來源系統」（`learners.origin`），兩個舊系統各匯一次，同電子郵件或學號的學員自動合併成一人、來源記成「A＋B」，學員列表與學員頁顯示來源；匯入時另可填「舊系統編號」「原購買堂數」，連同匯入時剩餘堂數與整列原文存在 `import_records`（每次匯入一筆），學員頁「舊系統匯入紀錄」可核對（2026-12-21 使用者決定只多記原始資料、不做整批撤回；同信箱或學號自動合併維持現狀）；②點名頁「名單上找不到學員？」（`#walkin`，`action=walkin`）：搜尋任何學員直接報到、從他自己的方案扣堂，可勾選同時加入這門課；沒選這門課的報到列在同一區（`walkins()`）、可取消；③「列印點名單」（`/admin/classes/roll/<id>/print?day=`，`roll_print.html`）：選課學員＋臨時報到一份名單，含剩餘堂數與簽到欄，教師帳號不能用
- **舊系統學員與實體簽到表**（2026-12-15 使用者要求：最舊系統的學員很多、只有一部分還有堂數，不強制轉到新系統，「只轉移資料，扣課時加入專門扣舊系統學生的部分」；並且「在課表那邊印當天實體的簽名表，依選課或前幾次有出席的學生抓名單，可以即時刪改」）：
  ①「舊系統學員」（`/admin/classes/legacy`，2026-12-23 使用者要求從側邊選單拿掉，不要加回去；資料與扣課照舊，由點名頁「舊系統學員扣課」的「舊系統學員名單」進入；表 `legacy_learners`、`legacy_charges`）：CSV 匯入（學號、姓名、手機、電子郵件、校區、方案、剩餘堂數、到期日、備註、來源系統；先檢查再匯入，同「來源系統＋學號」或「姓名＋手機」更新不重複），只是一份剩餘堂數名單，**不變成新系統學員、不用選課、不送 AI學習系統開通**；個人頁可調整堂數／到期日（要寫原因）、看扣課紀錄、取消扣課、停用。
  ②點名頁「舊系統學員扣課」（`#legacy`，`action=legacy`／`legacy_cancel`）：搜尋舊系統學員直接扣剩餘堂數（預設扣該課每次堂數），同一堂不重複扣、到期或堂數不足擋下，不寫進新系統出席。
  ③實體簽到表（出缺管理「實體簽到表」`/admin/classes/signsheets`、課表與點名頁也有入口；`/admin/classes/sign/<課程id>?day=` 編輯、`/print` 列印）：名單自動抓「選了實體上課的學員＋前 `SIGN_LOOKBACK`（4）次有來上實體課的新系統學員與舊系統學員＋今天臨時報到／舊系統已扣」，工作人員按 ✕ 刪、搜尋新系統或舊系統學員加入、或直接打名字（試聽），存在 `sign_sheets`（當天那堂一份），「重新抓名單」回到自動名單；列印照修改後的名單，含簽名欄與空白列
- **列印課表（依校區，標教室與線上會議室）**（2026-12-15 使用者要求「課表要可以列印，包含哪間上課、在哪個線上會議室上課都要標，每個校區要針對該校區印」）：課程設定「上課方式」每一種旁邊填教室／線上會議室（`courses.rooms`，JSON `{"台北站前校": "A 教室", "線上": "Zoom 1 號會議室"}`，只存有勾的方式；課程頁「課程資訊」與學生課堂資訊頁也顯示）。課表頁上方選校區按「列印課表」→ `/admin/classes/timetable/print?branch=`（`timetable_print.html`，`print_sheets()`）：A4 橫向、週一～週日七欄，只列進行中與未開課的課；校區課表標教室、同時開線上的課加「同步線上：會議室」；「線上」課表標會議室；**會議 ID 與密碼不印**（2026-12-23 使用者要求，和列印月課表一致，不要再加回）；空白＝全部校區每校區一頁。未設定的標「教室未設定」。帳號限定校區時預設選那個校區（`_my_branch`）。教師不能用
- **固定線上教室（Zoom 會議室）**（2026-12-16 使用者給「zoom/星期」對照表，「線上課教室固定這幾個，把資料帶進去」）：「線上教室」頁 `/admin/classes/rooms`（**側邊選單不列**，2026-12-23 使用者要求「線上教室可以拉掉」，不要加回去；要改會議連結由課程頁、課程修改頁的「線上教室」連結進入，資料與學生端照舊）（表 `online_rooms`：名稱、上課連結、會議號碼／密碼、備註），每間一張卡片列出週一～週日使用的課、同時段重疊標紅、上方列出尚未指定教室的線上課。課程設定的「線上」會議室欄位從清單選（datalist）；`course_row` 遇到固定教室時 `live_url`／`meeting` 改讀教室設定（課程自己填的留在 `own_live_url`／`own_meeting` 當備用），所以改一次教室、所有課與學生端同步；教室改名時課程的 rooms 一起改。**Zoom 帳號的登入信箱與密碼不放進系統**，會議連結與號碼也不進 git（repo 公開）：資料由 `tools/import_zoom_rooms.py`（標準輸入讀 JSON、先檢查、`--apply` 才寫入）在主機上匯入，對不到的課與格子會列出來請使用者核對
- **月課表**（2026-12-16 使用者給館前每月印的紙本課表，說「好難閱讀，讀清邏輯重新整理呈現方式」）：**併在「課表管理」裡**（使用者要求「月課表跟課表那邊要結合」：課表頁上方「週課表／月課表（每堂進度）」切換，`_month_m.html` 的 `view_tabs`，側邊選單不另列）`/admin/classes/month?branch=&month=YYYY-MM`（`month_page`，樣板 `month.html`、列印 `?print=1` → `month_print.html`，共用 `_month_m.html`、樣式 `static/month_sheet.css`）。
  紙本的邏輯：一個校區一個月一張，依星期分段、每門課一列（時間、課名＋程度、老師・教材、教室），每個上課日一格寫「教材進度／本期第幾堂」，黃格＝實體與線上同步、綠格＝新一期第 1 堂，另手寫老師請假、連假停課、新班登記中、結業。
  新版改成：**第幾堂由系統算**（`session_cells`：從開課日數起，扣掉該課停課 `suspensions` 與全校停課 `extensions`；課程設定「每期堂數」`courses.term_len` 有填就顯示「第 n/總數 堂」並標本期最後一堂、新一期開始），開課日以前標「新班登記中」、結束日以後「已結業」；線上同步直接寫「＋線上 Zoom n」；程度代號 F／B1／B2／I1／I2／A 照手冊 LEVEL 顏色（`LEVEL_CODES`、`level_tone`）；教材是課程設定的 `courses.book`。
  工作人員只填每格的進度（`session_notes`，輸入後自動儲存）與「本月公告」（settings `month_note:校區:年-月`，例如英語模考時間），列印頁下方印公告與校區電話地址。每種狀態都有文字，黑白列印也看得懂。教師不能用
- **進度像 Excel 自動往後填**（2026-12-24 使用者要求「進度的地方像 Excel，假設第一格填 1」）：填好一格離開欄位（Enter、Tab、點別處）後，同一門課本月後面的上課日自動接著填（1→2、3、4；5-1→5-2；Unit 3→Unit 4；單元3→單元4、第三課→第四課這類中文寫法與中文數字也算（使用者要求）；6-3,6-4→6-5），下方提示可「復原」。
  只填空白格與原本就接著舊進度的格子；停課日跳過（老師請假等單一課程停課那天 2026-12-28 使用者要求也能手動填進度，只改那一格、不往後接；全校停課日不能填），寫「請假」這類文字的格子保留，遇到自己另外填的進度就停；把一格改成「請假」時後面往後順延一堂；頁數、日期、範圍不接。只在同一個月內。
  **貼上一整串自動分格**（同一天使用者要求）：「1 2 3 4」「5-1、5-2、5-3」「Unit 1 Unit 2」或 Excel 複製的幾格，從貼上的那一格起依序分到後面的上課日（Excel 下一列＝同一天的下一門課），會覆蓋原內容、可復原，超出本月的不貼並註明；只有兩段的「6-3,6-4」與一般句子不分格
  規則在 `static/progress_fill.js`（改完必跑 `node tools/check_progress_fill.js`）；自動填的存檔帶 `was`，別人已先改過的格子伺服器不蓋掉、回 `kept`
- **結業前的最後一堂課是淡灰底**（2026-12-28 使用者要求「是結業前的最後一節課是灰色」，**不是後面的「已結業」格子**，曾做錯過）：`session_cells` 的 `fin`（到課程結束日為止後面沒有其他要上的課，停課的不算；沒填結束日的沒有），顏色 `theme.css` 的 `--ended`，表格檢視、卡片、列印、PDF、Excel、學生端月課表一致
- **課表匯出成檔案**（2026-12-24 使用者要求「課表要可以匯出成檔案供儲存」）：月課表上方「匯出」選單：月課表、週課表各有 Excel（`month_export`、`timetable_export`，openpyxl，月課表欄位照列印版、週課表每校區一張工作表）與 PDF（列印頁帶 `pdf=1`，`static/sheet_pdf.js` 在瀏覽器把 A4 版面畫成圖直接下載，不跳列印；組 PDF 沿用 `writing_export.js`）。
  內容和列印一致：依畫面上的校區與月份，會議 ID、密碼、上課連結不匯出；文字一律存成文字，不會變成公式。教師與學生端沒有匯出。改列印頁版面時 PDF 會跟著變
- **老師簽到表**（2026-12-28 使用者要求；第一版把進度換成空白簽名格，同一天改成「在原有的月課表之上（進度不動）加入給老師簽名的格子」，不要改回）：月課表上方「列印 → 老師簽到表」（`month_page?print=1&sign=1`，共用 `month_print.html`）與「匯出 → 老師簽到表 Excel／PDF」（`month_export?sign=1`、`pdf=1`）。
  月課表的內容（進度、標籤、底色）全部照印，每門課下面多一列簽名格（`tr.sr`）；停課、新班登記中、已結業的簽名格灰底、不用簽。**最多兩張 A4**（見下一則的「兩種簽名表最多兩張」）；
  一般的月課表列印不變、沒有簽名格。本月上過課、現在已結業的課照樣列出（`month_sheet(ended=True)`），月底補印才有格子可簽。教師不能用。和「實體簽到表」（學生簽名）是兩回事
- **錄影簽名表**（2026-12-28 使用者要求「錄影簽名長一樣，工作人員要簽名確認線上課有沒有錄，不是所有的都要錄，只有指定的課程，但大部分都要」）：版面和老師簽到表相同（`sign=rec`，兩種表的名稱與文字在 `classes.SIGN_SHEETS`），月課表「列印」「匯出」選單進入。
  只列有開線上、需要錄影的課（`courses.rec`，預設 1＝要錄）；校區選「線上」列全部線上課，選校區只列該校區同步線上的課。不用錄的在「更多 → 編輯程度・教材・錄影」取消勾選（勾了就存），課程編輯頁也能改
- **兩種簽名表格式一樣、最多兩張 A4**（2026-12-30 使用者要求「格式要依樣 要押到2張」，取代「簽名格至少 8mm，放不下就分成幾張」；線上課多，錄影簽名表原本會印到 5、6 張）：
  `month_print.html` 的 `tries`：原本大小放得下兩張就照原本大小；放不下先等比例縮小，縮到六成多還不夠時改用 `.tight`（欄位字放大、兩行的進度縮小）。每一列照樣同高，剩下的空間加高簽名格。簽名格很矮時不印「簽名」小字（`.low`）。
  線上 64 門課、五週的月份簽名格約 3.5mm 高，再加課會更矮。改這裡要用線上全部課程、有五個上課日的月份實際產生 PDF，看張數與最底部。Excel 也設成最多兩張
- **課表管理只留月課表**（2026-12-17 使用者要求「留月課表就好，從月課表裡面也要可以點進課程資訊」）：工作人員開 `/admin/classes/timetable` 直接導到月課表（`month_page`，帶校區），週課表切換拿掉；月課表上方有列印月課表、列印週課表（`timetable_print`）、實體簽到表、新增課程，課名（`.ms-link`）點進課程頁，列印版不是連結。教師不能用月課表，照舊在 timetable 看自己任課的課（下面週課表的說明只適用教師）
- **贈課**（2026-12-17 使用者要求「有些學生有贈課，依每個學生狀況不同，設定學生時要有一欄贈課堂數；有時候送雲端課程，那些只能上雲端課」）：每張方案卡兩個欄位：`cards.gift` 一般贈課（加進該語言的堂數池，實體、線上、雲端都能用；合併方案用 `gift_grp` 指定語言，`gift_group`）、`cards.gift_cloud` 贈送雲端課（只有看雲端課程能用，`gift_cloud_used` 已用）。新增學員與加方案的 `plan_picker` 有兩個欄位（`gift_from_form`、`give_plan(…, gift, gift_cloud)`），方案編輯頁可改（要填原因，贈送雲端課不能少於已用）。`group_pools` 的總堂數含贈課（`g.gift`），`set_group_total` 存的是不含贈課的堂數。看雲端課程時 `cloud_charge` 先用贈送雲端課（`cloud_views.counted=2`），用完才扣方案堂數；報到 `usable_card` 不看贈送雲端課。學員頁、學生錢包卡、雲端課程頁都標出贈課。**先扣付費堂、贈課最後用**（2026-12-21 使用者決定，退費時才分得出用掉的是付費堂還是贈課）：`group_pools` 依「已上堂數先算付費堂」推出 `paid_left`、`gift_used`、`gift_left`；`charge()` 回傳這次扣到的贈課堂數，報到與缺課記在 `attendance.gift_n`、學員紀錄標「（贈課）」或「（付費 N 堂、贈課 N 堂）」（`gift_note`）；學員頁方案寫「贈課已用／剩、付費堂剩」，學生錢包卡寫「付費堂剩 N 堂・贈課剩 N 堂」
- **月課表預設是週欄檢視**（2026-12-17 使用者要求「月課表要長成週課表那樣，但排版跟月課表一樣」）：月課表畫面改成週一～週日七欄（手機上方選星期、一次看一天），一門課一張卡片（時間、課名＋程度、老師・教材、教室／會議室與同步校區），卡片預設只顯示下一堂（含進度輸入格），「本月 N 堂・展開全部」展開看本月每一堂、上方「全部展開」一次展開（2026-12-17 使用者要求「用成可以展開的形式」）（`_month_m.html` 的 `cols`、`session`，樣式 `month_sheet.css` 的 `.mw-*`）；原本的表格留在 `?view=table`（和列印版面相同），列印照舊用表格
- **月課表版面精簡**（2026-12-17 使用者要求「整個版面簡潔一點」）：上方說明文字拿掉，列印月課表／週課表／實體簽到表收進「列印」選單，校區、月份、全部展開、表格檢視、圖例（點了才彈出）排同一列，本月公告收合（有內容時展開），進度存檔訊息只在存檔時出現；手機版卡片不固定高度
- **列印月課表照館前紙本版面、剛好一張 A4 直式**（2026-12-21 使用者要求「整張課表要在一張 A4 紙上」「要跟 A4 剛好吻合」，橫向兩欄版印成兩張、字不清楚後給紙本照片「參考這個」）：`month_print.html` 自己畫表格（不用 `_month_m.html` 的 `table`）：週一～週日由上往下，每門課一行：時間、教室（＋線上 Zoom n）、程度、課程、老師、教材，右邊是本月每個上課日（金色日期格）與進度，不印圖例說明（使用者說「這種說明不需要」）；**會議 ID 與密碼不印**（2026-12-23 使用者要求「會議室帳密要拿掉」，原本列在表格下方；月課表畫面版與線上教室設定照舊看得到，不要再加回列印版）。外框 `#page` 固定 A4 直式可印範圍（733×1036px）、`overflow:hidden`，版面放寬後用 `transform: scale` 縮小（量尺寸只用不受縮放影響的 `offsetHeight`；用 CSS `zoom` 時使用者的瀏覽器印成兩張），高度不足時先把矮的列補到一樣高再一起加高，星期列不動；欄寬用百分比，縮放時比例不變。**下緣邊界 14mm、內容只排到 1010px**（2026-12-28 使用者反映「印出來最下面會被切到」）：印表機最下面十幾 mm 印不到，不要再改回排滿整張
  **加大邊界後同事印還是被切**（2026-12-29），真正的原因是列印時字寬和螢幕差一點點、多斷幾行就超出外框，以及列印視窗的縮放大於 100%。
  `month_print.html` 的 `MonthPrint`：量好版面後 `lock` 把斷行固定（插 `<br>`＋`nowrap`），再用 `SheetPdf.picture` 把每一頁做成 SVG 圖，列印時印圖、照紙張可印大小縮放（做不出來時照舊印網頁）。
  老師簽到表、錄影簽名表、學生 A4 版、業務專區的課表匯出列印共用。改這頁後要用 `page.printToPDF` 試 `scale` 1.25、1.5 與 Letter 紙，不能只看 100%
  **不印網址、頁碼，最底部要有框線**（2026-12-29 使用者要求「最底部少一條線 最下面那串網址不需要」）：`@page` 邊界是 0，瀏覽器開著「頁首及頁尾」也沒有地方印；留白（上、左、右 8mm，下面約 24mm）做在圖裡，不要改回用紙張邊界留白。
  表格外框 2px，縮小後才不會消失。列印視窗的「邊界」要是「預設」，自己改成「最小／自訂」時瀏覽器仍會印網址。測試時 `printToPDF` 加 `displayHeaderFooter`
- **月課表配色同學生端**（2026-12-31 使用者看列印版要求「課表配色參考學生端」，取代下一則的黑色欄名列與米色星期列，不要改回）：欄名列紫色 `--tile-hero`、每個星期依序一種色塊 `--tile-1`～`5`、時間與課名用同色淡底，字一律黑色；
  停課、結業前最後一堂仍是灰底，老師請假淡橘，每種狀態都有文字，黑白列印也分得出來。規則在 `month_sheet.css` 的 `.wdc`，列印、PDF、學生端、後台表格檢視共用；Excel 是 `classes.SHEET_TILES`。後台卡片檢視照舊是白紙，不加色塊
- **月課表列印版配色只留黑、米色、灰**（2026-12-30 使用者要求「這個排版有問題 然後顏色簡潔一點」）：欄名列黑底、星期列（含日期）米色、停課與結業前最後一堂灰底，老師請假淡橘；時間、程度、新一期、新班登記中都是白底文字。
  校區改寫文字，**不再印彩色校區標籤、金色日期、藍線**（取代 2026-12-16「印出來每個校區顏色要不一樣」在月課表列印版的部分；畫面版與週課表列印照舊）。教室欄會議室一行、校區與教室另起一行，可以在格子裡換行，不要改回 `nowrap`（會壓到程度欄）。老師簽到表、錄影簽名表、學生 A4 版、業務專區共用，Excel 同色
- **月課表列印每一門課的行高都一樣**（2026-12-30 使用者要求「行高統一」，取代「高度不足時先把矮的列補到一樣高」）：以內容最多的那一列為準（`even()`），過長的教材、課名先縮小字；老師簽到表、錄影簽名表各張的行高也相同。
  **篩選後課程很少時欄寬照樣放寬**（同一天使用者反映業務專區「選完科目之後內容會被壓縮」）：縮放比例最大 0.62（`MAX`），不要放回 1，欄位會變窄、文字擠成好幾行
- **月課表列印的格線與字都要清楚，而且粗細要分開**（2026-12-30 使用者要求「格線都不清楚 字也不清楚 全部改成清楚」，看了黑色格線後再要求「文字跟邊框粗細不能一樣 要以好閱讀為主」）：格線是連續的中灰細線（`--ln`，縮小後仍有 1px，不要改回黑色），底色不能蓋住格線；字一律黑色、粗體，課名最大，「新班登記中」「已結業」也不用灰字；
  字越大越好，由 `fill()` 從 90% 往下找第一個不會多斷行的比例（取代上一則的 0.62）。Excel 格線同色
- **進度有「/」就換行**（2026-12-29 使用者要求「整個課表進度只要有/就要自動換排」）：「Unit 7-2/15-4」顯示成兩行、「/」不顯示，一段裡面的「7-2」不從「-」斷開。
  只改顯示，存的文字與往後填的規則不變。樣板用 `|progress`（`classes.progress_html`），Excel 用 `progress_lines`，後台輸入格沒在編輯時由 `month.html` 的 `show()` 顯示分行文字、點了換回輸入框；日期與課名的「/」不換行。新增會顯示進度的地方要套用 `|progress`
- **學生也能看月課表，但看不到會議密碼**（2026-12-21 使用者要求）：學生課程頁「校區課表」標題旁「本月月課表」→ `/classes/<學生id>/month/print`（`my_month_a4`，endpoint `my_month_print`，可帶 `month=YYYY-MM`），和工作人員列印的 A4 月課表同一個樣板（`month_print.html`，`student_view=True`），（只看得到自己的校區，見下一則）；**會議 ID、密碼、上課連結在伺服器端就把 `meeting`、`live_url` 清空**（不只是藏起來），下方「線上會議室」那行也不顯示；不自動跳出列印，可以自己按列印、切上／下個月。選線上上課的學生在「我的線上教室」照舊看得到自己那門課的會議資訊
- **學生端「月課表」分頁，可篩選課程**（2026-12-26 使用者要求「學生這邊要可以看到課表，讓學員可以篩選校區跟課程，就是看到我們印出來的月課表的感覺」，**取代 12-16「哪個校區就只能看哪個校區的」**）：學生分頁列「月課表」→ `/classes/<學生id>/month`（`my_month`，樣板 `student_month.html`，樣式 `month_sheet.css` 的 `.sm-*`），欄位與順序照 A4 列印版；**只能看自己的校區**（2026-12-31 使用者要求「只能看該學生的校區」，取代 12-26 的「可選每個校區」，不要改回）：和選課同一套 `pick_branches`（所屬校區＋轉區另外開放的校區），只有一個時直接寫校區名稱、不放選單，改網址與 A4 版都由伺服器擋；沒有校區的學員只看得到線上課；課程選單依語言分組（`s=科目id` 或 `s=g:韓文`），自己選的課標「已選」；「A4 版・列印」帶著同樣的校區與課程。**手機和電腦是同一張表格**（2026-12-31 使用者要求「手機端跟電腦端的排版要一樣」，取代手機一門課一張卡片，不要改回）：寬度不夠時**整張等比例縮小**、欄寬不壓縮（同一天使用者要求「整體縮小不要壓縮」），一開始就看得到整張寬度；點表格或按「放大」看原本大小，再左右滑、課程欄固定。只是看課表：能選哪些課照舊由 `pickable_modes` 決定；會議 ID、密碼、上課連結一律在伺服器端清空（`_student_month`）。課表最下面只寫校名與地址、**不放電話**（2027-01-02 使用者要求「學生課表底下不要放電話」，含 A4 版；後台的課表照舊有電話）
  **選校區時線上課一起列**（2026-12-31 使用者要求「學生端月課表也要看到線上課」，不要改回只列實體課）：教室欄標「線上」，實體與線上同步的只列一次；「上課方式」可只看實體課或線上課（`way`）。
  以前線上課頁的網址（`branch=線上`）照舊只列線上課。A4 版內容相同，超過 30 門課分成幾張（`_merge_pages`、`_split_page`）。雲端錄影課沒有固定時間，不列
- **編輯程度・教材**（2026-12-23 使用者反映編輯課表找不到程度，並要求「每個課程的教材都要可以編輯」）：課程編輯頁的程度、教材放在上半部直接看得到（原本收在「更多設定」），課程頁的課程資訊一律列出兩項；月課表上方「編輯程度・教材」（`?view=info`，`_month_m.html` 的 `info`）一門課一列直接改、離開欄位自動儲存（`action=course_info`，只收 `COURSE_INFO` 的欄位），改前改後都記操作紀錄，誤刪時查得到原本內容。程度選單是 `LEVEL_CHOICES`＋目前課程用過的寫法，也可以自己打。`tools/fill_course_info.py`（加 `--apply` 才寫入、只補空白）依館前 12 月紙本課表補程度與教材
- **月課表記住上次看的校區**（2026-12-17 員工反映從月課表進課程頁修改後回課表會跳到別校）：`month_page` 沒帶 `branch` 時用 session 的 `cls_month_branch`，其次帳號限定校區、第一個校區；月份也一樣記住（`cls_month_ym`，2026-12-24 使用者反映從 1 月課表編輯課程後跳回 12 月），只記當天，隔天照舊從本月開始
- **課表同一位老師的課排在一起**（2026-12-28 使用者看卡片檢視要求「同一個老師的課要放在一起」，**取代 12-24 的依時間排序**，不要改回）：每天的課用 `classes.by_teacher` 排，同一位老師的課相鄰、依時間從早到晚，老師之間最早開始上課的在前面，沒有老師的排最後；卡片與表格檢視、列印、匯出、週課表、學生端月課表都同一個順序。下一則的排序說明已不適用，隱藏已結業的規則照舊
- **月課表自動隱藏已結業的課、每天依時間從早到晚排序**（2026-12-21 使用者要求「已結業的課程要自動消失」；2026-12-24 使用者要求「課表時間都要從早到晚」，取代 12-21 的依老師排序）：`month_sheet` 看本月或之後的月份時，結束日在今天以前的課不列（今天是最後一堂照樣列）；看過去的月份照舊列出當月上過的課。每天（每個星期欄）的課依開始時間、結束時間排序，時間相同才依老師名稱，沒有老師的排最後；卡片檢視、列印、學生端月課表都一樣。**只有畫面的表格檢視照老師排**（同一天使用者看表格檢視要求「這裡也要照老師排」，`month_sheet(…, by_teacher=True)`）：同一位老師的課排在一起、依時間從早到晚，老師之間最早開始上課的在前面
- **月課表週欄卡片壓縮、每張一樣大**（2026-12-21 使用者要求「每一格大小要一樣，資訊盡量壓縮」）：卡片固定為時間／課名兩行／老師・教材一行／教室一行／同步線上「+Zoom n ↗」一行（有上課連結時標籤本身是藍色連結、點了進入會議室，不另放「進入」按鈕：窄欄會被切掉）／日期與進度格同一行／本月全部；會議 ID、密碼收進滑鼠提示（表格檢視與列印照舊顯示），超出的字截斷、滑過看完整
- **月課表週欄卡片單一顏色、不留空白**（2026-12-23 使用者先說「有些地方空空的，要有點顏色」，看過依程度上色的版本後說「課表顏色有點太花，主要是整個卡片不要有太多空白的感覺」）：每張卡片同一個顏色（時間列與 Zoom 用官網的暖橘 `--brand-orange` 調淡、程度標籤白底細框；同一天的淡霧藍版使用者說「看起來有點死了，不要藍色」，**不要用藍色**），**不要再依程度或語言上色**；課名、老師、教材固定共三行，課名只有一行時老師與教材各佔一行（`.n1`，`cols` 的 script 依實際寬度判斷），沒教材寫「教材未填」；教室旁邊一律有「+Zoom n」或「僅實體」；本月其他上課日收在下一堂那一列右邊的「▾」（寬欄顯示「全月 ▾」）；每張仍一樣大，星期欄依課程數長短、不拉到一樣高。欄寬 215px 以下收掉「教室」二字與 Zoom 箭頭（container query；Windows 字型比開發環境寬，上線後曾被切掉，改這列要用較寬的字測）。取代下一則卡片內的排列方式
- **課表改成一整張白紙、不要框套框**（2026-12-28 使用者說「這個課表真的醜得要死」「不要框套框」，**取代下面各則月課表卡片的外框、底色與排列**）：參考 FullCalendar、Schedule-X、EventCalendar，
  整週是一張白底，星期之間一條細線，課程之間靠留白與進度線分開，沒有卡片外框、沒有色塊；每門課四行：時間｜教室、課名（粗體）、老師｜Zoom、教材｜程度，最下面是日期＋進度，進度底線橘色＝已填、虛線＝未填、灰＝停課；今天那欄淡底。
  標題、校區、月份、列印、匯出、更多、新增課程排在同一列。列印版（A4）不受影響
- **月課表卡片：米色課名、三列對齊、橘色進度**（2026-12-24 使用者先說「看進度的格子要清楚一點，整個版面太複雜眼睛會瞎掉」，再要「課程標題要底色」，最後說「你自己覺得長什麼樣比較好看」由 Claude 定案，取代前面幾則的卡片排列）：
  ①課名整條米色底（`--primary-100`）、每張同高（最多兩行、垂直置中）；②三列左右對齊的純文字：時間｜程度、老師｜教室、教材｜Zoom（沒有同步線上就空著，不寫「僅實體」；線上課表多一列校區教室）；③進度格日期小字在上、進度 16px 粗體在下佔滿整格寬，已填＝橘底（**橘色只給進度**）、未填＝虛線空格、停課＝灰底，▾ 在右上角。
  星期是文字加底線、今天那欄橘線，欄位沒有外框。上方只留校區、月份、列印、匯出、新增課程，「全部展開、編輯程度・教材、表格檢視」收進「更多」，圖例只在表格檢視顯示。不要再加小框或標籤
- **表格檢視的進度字要大**（2026-12-24 使用者要求「這個字大一點」）：進度 22px 粗體（視窗 1500px 以下 19px），太長的自動縮到放得下，整格都能點；列印版字級不變
- **月課表可直接進入線上會議室**（2026-12-17 使用者要求「從這裡也要可以加入會議室」）：畫面版的會議室欄、週欄卡片在有上課連結時顯示藍色「進入會議室」（`_month_m.html` 的 `join`，開新分頁），列印版不顯示
- **月課表不顯示堂數、格子一樣大、教材放大**（2026-12-17 使用者看表格檢視說「堂數不用顯示，每個格子忽大忽小很不清楚，顯示教材要大一點」）：表格與週欄卡片都不顯示「第 N 堂」（只留新一期開始／本期最後一堂標籤），卡片的展開文字是「展開本月全部」；表格每列固定高度（`.ms tbody tr td` 的 `height`），時間欄只放時間，「＋線上 Zoom n」與會議 ID、密碼移到教室欄（`.ms-rm`，加寬）；教材另起一行、字放大（`.bk`）；週欄卡片每張一樣大（課名最多兩行、老師與教材各一行、教室區固定高度，沒有的內容也保留位置，`.mw-more-pad` 補齊沒有「展開」的卡片），只有展開的那張變長
- **合併方案拆成各語言一張**（2026-12-17 使用者看「TE全方位192堂+JPN5-N3」說「這個方案是兩個方案，要分開，每個方案都要可以單獨編輯」）：`split_card`：一張方案卡含兩種以上語言（`SPLIT_GROUPS` 英文、日文、韓文）就拆成每個語言一張，名稱照「+」拆開（`_split_names`，對不上時「原名稱（語言）」），期間、補課期限、請假照抄，該語言的科目、已上堂數、調整過的剩餘堂數（`card_group_pools`→新卡的 `pool`）、一般贈課、報到（`attendance.card_id`）、雲端觀看、單一課程停課延期紀錄跟著搬；全校停課延期紀錄兩張都留，「雲端」科目與贈送雲端課留在原卡。`give_plan` 加完自動拆；已存在的在學員頁標「合併方案・可拆分」、方案編輯頁按「拆成 N 張方案」，或主機跑 `tools/split_combined_cards.py --apply` 一次全部拆
- **每張方案單獨編輯**（2026-12-17 使用者要求「學生每個方案要可以單獨設定、單編輯該方案期限等」）：學員頁每張方案右上「編輯方案」→ `/admin/classes/learner/<lid>/card/<卡id>`（`card_edit`，樣板 `card_edit.html`）：方案名稱、開始／結束日、補課期限（`cards.makeup_end`，空白＝自動依 `MAKEUP_RATIO`；`CARD_UNTIL`、`makeup_until` 都先看它）、各語言剩餘堂數、開放請假與天數、使用中／停用、備註（`cards.note`），改期間、補課期限或堂數要填原因，一次記一筆學員紀錄；學員頁「調整科目堂數」只留改不限堂數、加入科目
- **方案可以刪除，也可以復原**（2026-12-29 使用者要求「方案要可以刪」）：學員頁每張方案「編輯方案」旁的「⋯ → 刪除方案」，確認視窗列出剩餘堂數、贈送雲端課、已有的上課紀錄、刪除後沒有方案可扣的選課；權限同編輯方案。
  不是真的刪：`cards.deleted_at`／`deleted_by`，同時 `active=0`（`deleted_was` 記原本狀態），報到、選課、學生端都不再使用；堂數、上課紀錄、選課原樣保留，方案清單下面「已刪除的方案」可復原，刪除與復原都記異動紀錄。
  `cards_of` 一律不含已刪除的（`deleted=True` 才列）；直接查 `cards` 又沒有 `active=1` 條件的地方要自己加 `deleted_at IS NULL`。AI學習系統的開通不會跟著關閉
- **週課表顯示每堂進度**（2026-12-16 使用者要求「週課表也要看到課程進度或當天範圍」）：課表頁 `?week=日期` 切換週（上一週／下一週／回本週），星期標日期，每門課顯示那一週是第幾堂（本期第 n/總數、新一期、本期最後）與月課表填的進度（`session_notes`），停課、新班登記中、已結業也標出；和月課表共用 `session_cells`，進度在月課表填
- **線上與實體同步的課、校區顏色**（2026-12-16 使用者要求「大部分線上課同時還有線下，要標出線下哪一間教室、哪個校區，印出來每個校區顏色要不一樣」「ZOOM 幾都要加上會議室跟密碼，印出來要是彩色的」）：每個校區一個顏色（`theme.css` 的 `--campus-1`～`6`，2026-12-17 使用者要求改成暖色系：磚紅、橘、芥末、咖啡、玫瑰、橄欖；線上 `--campus-on`；`classes.campus_tone(校區)` 依校區排序給編號，`.cp1`～`.cp6`／`.cpon` 設 `--cp`，標籤 `.cp-tag`；`campus_tone`、`campus_short` 是 Jinja 全域函式）。線上的列印課表與月課表：Zoom 會議室下面附會議 ID 與密碼（教室設定的 `meeting`），再列同步上課的實體校區（校區顏色標籤）與教室，沒有實體的寫「純線上」，課程左邊色條是同步校區的顏色；校區課表與月課表的「＋線上」也附會議 ID 與密碼（列印版的週課表、月課表 2026-12-23 起都不印）；標題用該校區顏色；月課表的星期列是系統的米色淺底（`--primary-50`）黑字，校區顏色只留下方細色條與「週一」前的小色塊（2026-12-21 使用者說整條校區色「不好看，配色像系統一點」，試過近黑底也說「好醜」），列印 `print-color-adjust: exact` 印彩色。課表頁的上課方式標籤也照校區上色
- **列印頁一律在同一頁開啟**（2026-12-15 使用者反映「按列印課表沒反應」：新分頁被瀏覽器或內建瀏覽器擋下）：列印課表、實體簽到表、點名單、講義列印都不用 `target="_blank"`，列印頁上方有「返回」按鈕、開啟後自動跳出列印
- **停課只記錄、到期前手動延期**（2026-12-21 使用者要求「因為國定假日跟老師請假造成的，在學生端只要顯示紀錄，日期不要做變化；管理後台學生資料要看到每個學生被影響的上課日紀錄，等方案要到期了再由工作人員手動調整，判斷應該延期多久」，**取代 12-16 的「停課自動延長方案期限」**）：
  登記單一課程停課（`suspend_course`）與全校停課（`breaks` 的 create）都**不改方案結束日**，只在學員紀錄寫一筆「停課紀錄」；紀錄由 `owed_sessions()` 即時算出（`OWED_BACK` 約 3 年）。
  學生端只看得到原本方案期間＋補課期間（`MAKEUP_RATIO`），「課程」頁的停課補課顯示「已記錄／即將停課／櫃台已處理」，停課公告說明期限不自動變動。
  **後台只列「當月這門課出席 3 次以上」的學員**（同一天使用者追加「該堂課要一個月出席三次或以上才會算在給補課的紀錄裡面」，`STOP_MIN_MONTHLY`：停課日所在月份整個月、這門課實際出席不含缺課；未滿的收在學員頁「未列入 N 筆」，學生端照常全部顯示）。
  **即將停課的也一樣**（2026-12-30 使用者看到元旦停課的課全部列出，要求「一個月有出席三次的課才在補課範圍」）：當月還沒出席滿 3 次先收在「未列入」，滿了自動列入，不要再把未來的停課一律先列著；雲端補課算出席，缺課、請假不算。
  **12 月起的停課看前兩個月的出席率**（同一天使用者要求「本月的停課補課 看上兩個月的出席超過50% 就補給他」「沒有的話看之後或本月」，`STOP_RATE_FROM`）：當月還沒過完、停課又少一次，所以看停課月份的前兩個月、同一門課**合計**出席超過一半（剛好一半不算）就列入；前兩個月沒有出席紀錄的（剛報名、課剛開）看停課當月與下個月，不再看當月次數（取代上面兩則的「滿 3 次」）。算法在 `stop_rate.py`。
  分母是實際開課次數（不含停課日、還沒到的日子與換系統以前的連假 `old_ext_courses.off_days`；最近才選課的從選課日算起，舊系統搬來的看舊系統選課異動）；出席含 `old_logs` 裡沒對到課程的報到（課名、星期、時間相同），開課日是換期日的以最早出席為準，畫面寫「10、11月出席 6/8 次」。2026 年 11 月以前的停課與舊系統延長紀錄照舊只看當月滿 3 次。列入後仍由工作人員同意才延期。
  學生端停課補課的說明同樣寫明列入條件（同一天使用者看原本的說明要求「要重新說明清楚」：一段一個問題、附例子，只寫這位學員的停課用得到的規則），停課公告照舊全部顯示。舊系統延長紀錄只在每堂課旁邊標「N月出席 N 次」，未滿 3 次的另外標示，不自動改期限。
  後台學員頁「停課影響紀錄」（`stop_records`，依負責的方案分組 `_card_for_record`）：勾選紀錄、填延期天數按「延長方案期限」（`action=stop_extend`，結束日往後延、紀錄標「已延期」存 `owed_marks.status='extended'`）、「不需延期」（`waived`）、「改回待處理」（不自動扣回已延的天數）。
  方案結束日在 `STOP_DUE_DAYS`（30）天內還有待處理紀錄的：學員頁標紅「方案快到期・請判斷延期」、後台首頁待辦「停課影響・方案快到期待判斷延期」、出缺管理選單「停課影響紀錄」總表（`/admin/classes/stop-records`，`stop_due_list`）。
  12-16～12-21 自動延長的天數（`suspension_items`、`extension_items`）用 `tools/revert_auto_extend.py --apply` 在主機扣回；取消停課／撤銷全校停課時舊的延長照樣扣回。`tools/backfill_suspension_extend.py` 已刪除
- **「停課影響紀錄」依停課事件列出，展開看受影響的學員**（2026-12-31 使用者要求「列出事件 展開看被影響的學員」，取代一位學員一列，不要改回）：`classes.stop_events`，單一課程停課一門課一天一筆、
  全校停課同名且日期連續的合成一筆，新的在前。展開後一位學員的一張方案一列，建議延至哪天是整張方案合計，和學員頁相同。只算帳號看得到的學員（`learner_ok`）；展開哪幾筆記在 sessionStorage，從學員頁返回時不會收起來。
  **待處理只列快到期、而且建議日期還沒過去的方案**（同一天使用者要求「這種建議延後日期也還是過去的話就不出現」「剩即將到期的 還有一段時間也不出現」）：結束日在 `STOP_DUE_DAYS`（30）天內或剛過期，照建議延長後的日期是今天以後（`stop_records` 的 `due`，
  清單、首頁待辦、學員頁方塊的件數共用）。不列的只是不顯示，紀錄都在學員頁、沒有自動標成不延長；較晚到期的進入期限內自動出現。沒有結束日、找不到方案的不列。處理過的收在最下面「已處理」，寫結果、處理人與日期
- **學生端叫「停課補課」，依課程列出補課狀態**（2026-12-31 使用者要求「名稱改成停課補課 顯示該學生有被影響到的課程 以及補課狀態」，取代「停課紀錄」與上方整塊規則說明，不要改回）：一門課一張卡片，每次停課一列：日期、原因、狀態（`stop_courses`）；
  狀態只有：即將停課、確認中、可以補課（寫延長幾天、可上幾堂）、已補課、不延期、不符合補課條件（寫出席次數）、請洽櫃台（同一天使用者選的：照建議延長後的日期也已過去、不會再列入後台待處理的，寫「原方案已到期」，不要改回一直「確認中」；`mark_past`，只影響顯示）。查不到課的放最後「其他停課」。規則收在最下面「補課規則」，點了才展開。下文的「已確認補課」「…，不列入」已改成這組文字；後台的「停課・請假紀錄」名稱不變
- **學員頁的停課延期：選日期、按鈕寫出延長到哪一天**（同一天使用者反映「判斷延期的地方很奇怪」）：日期與天數互相帶入，按「延長到 某日」要再按一次確認（寫出原結束日、新結束日、處理幾堂），「不延長」、處理人與日期；
  延長後仍是過去日期的標紅提醒。使用者決定過期的方案也**一律從原結束日起算**，不要改成從處理當天起算；每停課一週 7 天（同一週停幾堂都算一週）
- **舊系統停課自動延長的期限，學生端顯示延長前的日期**（2026-12-28 使用者要求「學生端顯示的期限全部用回最一開始買課程設定的那個，有被影響到的紀錄都在停課影響那邊列出來，方便之後判斷延期」）：
  舊系統（BrainBox）的期限調整存在 `old_extends`（`tools/import_old_extends.py` 匯入，只新增紀錄），分四種：`auto` 停課批次自動延長、`stop` 人工延長但原因是停課、`leave` 學員請假、`manual` 其他人工調整。
  **只有 `auto` 且「待處理」的天數不顯示給學生**（`cards_of` 的 `auto_days`、`show_end`），另外三種照舊算進期限、分開列。`cards.end_date` 仍是延長後的日期，報到、選課、請假照它；
  **學生頁面與 LINE 要顯示期限一律用 `student_cards`**，不要直接用 `cards_of`（會露出延長後的日期）；顯示的期限已過、實際還沒過時標「仍可上課」。
  後台「停課・請假紀錄 → 舊系統延長」（`?tab=old`）列出每張方案的學生端期限、延長後日期與每一筆；學員頁「舊系統延長紀錄」逐筆判斷：同意延期（學生端改顯示含那幾天）、不延期（這時才把方案結束日扣回）、改回待處理。
  工作人員直接改方案結束日＝待處理的視為已判斷，學生端顯示改好的日期（`old_ext_settle`）。快到期還沒判斷的列在首頁待辦。最舊系統搬來的方案沒有延長紀錄，查不到，維持原樣
- **舊系統延長：顯示哪堂課、用＋－調整天數**（2026-12-30 使用者要求「這種的要顯示哪堂課」「一天以上的用加的」，選「用+-調整天數」；**不要把同一假期的紀錄合併**）：舊系統沒有記是哪堂課，
  `old_ext_courses.Finder` 只讀資料**推算**：當天有開、學員當時有選（舊系統選課異動還原）的課，前後 5 週有出席或有選課的都算（`seen` 分辨）；連假批次是第一天起連續幾天（`SPANS`），每人延長的天數＝其中有課的天數；
  只列這張方案的語言，沒有時另列其他語言的課（舊系統延長時不分語言），都查不到就寫「查不到課」，不要猜。畫面一律標「推算」，學生端不顯示。
  每筆都有－／＋（`old_extends.ok_days`，空白＝全部同意）：同意的天數生效、其餘從方案結束日扣回，調到 0＝不延期；原天數 `days` 不改，「改回待處理」完整還原（`old_ext_cut` 算每筆扣回幾天）
  **判斷畫面先寫結論**（2026-12-30 使用者看逐堂列出的版本說「這樣不好理解」）：每筆一行「光復節連假 10/24～10/26　建議延 1 天」，下面只列當月出席滿 3 次的課；未滿 3 次的收成「另有 N 門課未滿 3 次，不列入」，點開才看，日期、課名、次數對齊、不斷行（時間與老師在滑鼠提示）。
  **補課是補堂數加天數**（同一天使用者要求，並在決策卡選「每停課一週延 7 天、補 2 堂」，和新系統停課同一套，取代「停幾天延幾天」）：`old_ext_plan`：有任一門課當月滿 3 次的那一週延 7 天，不限堂數、時間制的方案那段期間可上 2 堂（`old_extends.ok_n`，
  同意時併入 `cards.stop_from`／`stop_n`，延長的天數只能上補的堂數）；堂數制停課沒有扣堂，堂數本來就還在，只延天數、不另外加。同一週停好幾天、或同一假期有好幾筆的只補一次（「同一週已補，不重複計算」）。
  天數、堂數各有－／＋（最多 `OLD_EXT_MAX`），0 天寫「建議不補」、查不到課寫「請自行判斷」（先帶一週），兩種都不預先勾選。最下方即時總結「共補幾堂、延幾天、到期日變成哪天」
  學生端「停課補課」上方照學生的方案寫清楚哪些可以補、補幾堂延幾天、何時更新（使用者看原本一句話的說明要求「這裡要說清楚」），每筆標狀態（`stop_chip`、`stop_why`）：
  **工作人員判斷前一律寫「確認中」，不寫補幾堂、延幾天**（避免之後判斷不延變成承諾落空，不要改回「將補課 2 堂・延 7 天」）；同意後寫「已確認補課」與實際延長天數、堂數，不延的寫「不延期」與原因，當月已過、出席未滿 3 次的寫「當月出席 N 次，不列入」。工作人員填的不延期原因是內部備註，學生端不顯示
  **學生端也列出換系統以前的停課**（同一天使用者看停課補課要求「之前的紀錄也要列出來」，取代上面的「學生端不顯示」）：`old_stop_rows` 讀 `old_extends` 停課造成的紀錄（`auto`、`stop`），一門課一列；查不到課的只列假期名稱與日期、標「確認中」。
  只讀不寫，**不要把這些假期補進 `extensions`／`suspensions`**（會變成新的待處理、重複補課）；舊系統延了幾天、延長後的日期照舊不能出現在學生端
  **一次 2 堂的課只上 1 堂，不計入「當月出席滿 3 次」**（同一天使用者要求「兩堂的課只來一堂的話不算」）：點名單已報到的學員按「只上 1 堂」（`attendance.part`，每次扣 2 堂以上的課才有，可取消標記），只影響出席次數，扣堂不變；新系統停課與舊系統延長都照算。
  不要用「扣堂數比課程設定少」判斷：課程改過每次扣堂數，會把正常出席誤判。以前沒有標記的照算 1 次
  不要放回「原日期 → 新日期」這類中間過程。沒按「同意延期」前不改任何資料，沒勾的維持待處理
  **「舊系統延長」清單只留一行摘要**（同一天使用者要求「收起來 進去判斷才看的到」）：只寫「3 筆，共 +3 天」，每筆停課、受影響的課、出席次數按「判斷延期」進學員頁才看，不要放回清單
  **「舊系統延長」清單依狀態分區**（2026-12-31 使用者要求「每種狀態都分開列出來」；同一天先說剩餘 0 堂的要拿掉、隨後收回「先不要拿掉好了」，**不要自動移除或隱藏**）：`OLD_EXT_SECS`：學生端期限已過仍可上課、30 天內到期、尚未到期、剩餘 0 堂、方案已結束或停用、已同意延期、不延期，
  一張方案只在一區，每區標張數、上方可點選跳到該區，不分頁、預設列出全部狀態。剩餘 0 堂（`used_up_cards`）＝每一科都限堂數、各語言（含贈課）與贈送雲端課都剩 0 堂，不限堂數、時間制的不算；只影響顯示，不改學員資料
- **清單裡的學員姓名都能點進學員頁**（2026-12-30 使用者要求「要可以點進個人資訊」）：姓名與學號用 `templates/classes/_who.html` 的 `who_link`（藍字加底線，別校區看不到的學員傳 `ok=False` 只顯示文字）；
  學員頁左上角自動變成「返回某清單」，篩選、頁數、捲動位置保留（`static/learner_back.js`，後台每頁載入）。新的學員清單照用；點名單與簽到表編輯的姓名不連（點名字是勾選、離開會遺失未儲存的內容），點名單另有「學員頁」連結
- **扣堂數的方案停課一次補一週**（2026-12-24 使用者要求「扣堂數的學生通常一週固定某一天上課，遇到該課程被停就補一個禮拜，英文的學生也是；紀錄留在學生那提醒會補課，後台列出來＋計算好延到什麼時候，方案結束前再讓工作人員決定要放多少補課期間，然後再更新」）：`STOP_WEEK_DAYS`（7）。
  仍然**不自動改方案期限**，只是 `stop_records` 算好建議：待處理的停課每一週補 7 天（同一週停好幾堂算一週、已延期過的那一週不重複算；當月出席 3 次以上才列入的規則不變），學員頁與總表顯示「建議延長 N 天、上課至、可補課至」，天數先填好、可以改，按「延長方案期限」才更新。
  上課與補課期限都只多同樣天數（`shift_card_end(…, same_makeup=True)`；英文堂數制的補課期間和上課期間一樣長，不這樣會多出兩倍）；單獨設定過的補課期限也跟著往後。算時間的方案見下一則。學生端停課補課在確認前標「確認中」
- **停課補課的堂數跟著課程一次扣幾堂**（2026-12-30 使用者要求「英文是扣一堂 所以是建議扣一堂」，**取代上下文的「每停課一週補 2 堂」**，不要改回固定 2 堂）：`stop_lessons_of`，英文課扣 1 堂就補 1 堂、扣 2 堂的補 2 堂，同一次停課符合條件的每門課相加（不符合的不算）；
  天數照舊每停課一週 7 天、同一週不重複延。同一週的天數已延過、又有另一門課要補時只補堂數（0 天，`keep`）。舊系統查不到課的，日文、韓文方案先帶 2 堂，其他先帶 1 堂。堂數制方案停課沒有扣堂，仍不另外加堂數
- **算時間的方案停課補課：延一週、可上 2 堂**（2026-12-24 使用者要求「時間制方案，課程被國定假日或老師請假影響的學生，補課那段時間用補堂數的方法，期間延一個禮拜，然後可以上兩堂課的概念」）：`STOP_TIMED_LESSONS`（2），適用雙語密集班與多益、雅思、托福不限堂數（`by_time`／`CARD_BY_TIME`，和請假規則同一套判斷）。
  建議與確認流程同上一則（每停課一週 7 天，工作人員按下才更新），另多一欄可上幾堂。延長後 `cards.stop_from`＝原結束日、`stop_n`＝可上堂數（多次累加）：stop_from 以前照舊不限堂數，之後到結束日依課程設定的扣堂數計算，用完就擋下「停課補課堂數不足」（`stop_left`，缺課也算）；方案編輯頁可改。
  **算時間的方案到期後不另給補課期間**（`TIMED_NO_MAKEUP`，否則堂數限制沒有作用；工作人員單獨設定的補課期限仍有效）。停課延長的天數不影響請假上限的方案長短判斷（`card_days`）
- **停課公告**（2026-12-16 使用者要求「停課公告要放在學生端明顯的地方」；位置與樣子 2026-12-30 改成「下一堂課」下面一行，見「學生端四大區」）：接下來 `STOP_NOTICE_DAYS`（14）天內的全校停課與自己選的課停課（`stop_notices`，Jinja 全域 `cls_stop_notices`）
- **學生看校區課表**（2026-12-16 使用者要求「學生也要可以看課表，哪個校區就只能看哪個校區的」）：學生「課程」頁的「校區課表」分段，只列學員所屬校區（`student_branch`：學員資料的校區，其次 AI學習系統帳號的校區）有實體上課的課（`campus_timetable`），已選的標「已選」；沒有校區的學員不顯示
- **學生選課只能選線上課與所屬校區的實體課**（2026-12-21 使用者要求）：選課頁每門課的上課方式只列「線上」與學員所屬校區（`student_branch`）＋轉區另外開放的校區（`pick_branches`），只開別校區實體課的課程不列，伺服器也擋（`pickable_modes`）；已經選好的方式（櫃台安排在別校區）照樣保留，儲存時不會被自動退選。沒有所屬校區時只有線上。**轉區**（使用者：「轉區台北再幫他開台北加當區加線上課」）：工作人員在學員「修改資料」勾「轉區・另外開放選課的校區」（`learners.extra_branches`，JSON），學員頁標出
- **選課一次就固定每週，學生自己加退選**（2026-12-16 使用者要求「學生選課選第一次之後自動帶入這個行程，後面要退要加學生自己改」）：選課就是每週固定上課；第一次（從沒選過課、有有效方案）進「課程」頁直接帶到選課系統並顯示「第一次選課」說明。櫃台安排的課學生也能自己退選或改上課方式（原本上鎖，已拿掉）
- **請假**（2026-12-16 使用者要求「學生端也要有」「工作人員要可以設定學生請假期限的長度」）：**只有時間制、不限堂數方案的學生看得到、能送出請假**（2026-12-30 使用者要求「只有時間制跟不限堂數的學生有這個」，`leave_range(…, student=True)`，取代 12-26「方案有開放就顯示」）：堂數制方案勾了「可請假」也只能由工作人員在請假專區登記；同時有兩種方案時，核准只延長時間制、不限堂數的那張。一次最多幾天：方案設定「一次請假最多 N 天」（`plans.leave_max`），加方案時帶到方案卡（`cards.leave_max`），學員頁每張方案可「設定請假天數」；空白＝`LEAVE_MAX_DEFAULT`（120）天，學生申請超過上限擋下（`leave_range`）；和待審核、已核准的請假日期重疊也擋下（避免重複延長）
- **請假天數是整張方案合計**（2026-12-30 使用者要求「7-90天是不限的學生 最低請7天總共可以請90天 要在後台顯示剩餘天數 學生端點進請假也要顯示」「學生申請後跳到後台核准過後自動延長」，**取代上下文的「一次最多 N 天」**，不要改回一次）：
  時間制、不限堂數的方案一次最少 7 天、所有請假**合計**最多 90 天（3 個月方案合計 30 天；雙語密集班同樣合計 90 天，和協議書「密集班及時間制 累加最長」一致。協議書另寫 18～24 個月以上累加最長 180 天，系統照使用者說的 90 天，要給 180 天時在方案編輯填合計天數）；`cards.leave_max` 有填時是這張方案的合計上限。堂數制（只能由工作人員登記）照舊是一次最多幾天。
  剩餘＝上限－已核准－待審核（`cards_of` 的 `leave_used`、`leave_wait`、`leave_left`，算法在 `leave_days_used`，含舊系統 `old_extends` 的請假延長）；取消、未通過的退回天數，剩不到 7 天就不能再請（`leave_short`）。
  學員頁、方案編輯、請假專區、學生端請假頁與方案表都顯示剩餘天數。核准時每張方案各自延長、最多延到自己的剩餘天數（`leave_grant`），待審核清單先列出核准後的結束日；已核准的不能再按一次。以前請超過的不改資料，剩餘顯示 0
- **雙語密集班是時間制**（2026-12-24 使用者要求「雙語密集班的學生不是走堂數是走時間的，如果他們不上課的話就需要請假，最短請 7 天、課程結束補 7 天給他，最長請 90 天」）：`is_timed`，方案名稱含「雙語密集」的（拆成日文、韓文各一張的卡也算；英/韓密集班、日文密集班等不算）不看方案填的堂數，每科當成不限堂數（報到、缺課照留紀錄並累計已上堂數，雲端課程不扣堂），`card_subjects.quota` 的資料不改。
  一律可請假、不看「開放請假」設定，**一次** `TIMED_LEAVE_MIN`～`TIMED_LEAVE_MAX`（7～90）天（方案或方案卡另設上限時以它為準），核准後結束日延後請假天數（日文、韓文兩張都延，補課期限跟著往後）
  **多益、雅思、托福不限堂數的方案也走時間**（同一天使用者要求「三個月不限堂數請假 7-30 天，6 個月 12 個月是 7-90 天」「走時間的學生要有申請請假區，我們看到再幫他們核准」）：`exam_unlimited`、`leave_rule`，一律可請假；上課期間不到 `EXAM_SHORT_DAYS`（約 4 個半月，2M、3M）一次 7～30 天，較長的 7～90 天，期間不含請假延長的天數（`card_days`）；名稱含 TE、IELTS、TF 等且科目全部不限堂數才算（TE/JP 雙修拆開的兩張都算）；限堂數的（IELTS3M、TE全方位192堂）、終身班、三修不算（2026-12-28 起三修、英語密集班等不限堂數的也可以請假，見「請假專區」）。學生在「個人資料 → 請假」申請，工作人員在請假審核核准後才延後結束日
- **不限堂數、時間制的方案可設定每週最多上幾堂**（2026-12-28 使用者要求「不限堂數或時間制的 員工可以設定一個禮拜上幾堂」）：學員頁「編輯方案」的「每週堂數」（`cards.week_max`，空白＝不限制），方案建立頁也能設預設（`plans.week_max`，加方案時帶入，雙修拆開後各張各自計算）。
  依上課日週一～週日算、含缺課、不含取消的（`week_used`、`week_left`），上滿時 `usable_card` 擋下「已達每週 N 堂上限」，工作人員改大即可再報到；同方案裡有限堂數的科目不算、不擋。看雲端課程不受限（`weekly=False`）。點名單、學員頁、學生的方案表都顯示
- **請假專區**（2026-12-28 使用者要求「非扣堂制方案的學生需要請假，專員也要可以幫忙 KEY，加入請假專區」「請假紀錄要在影響紀錄裡面」，**取代 12-23「請假審核從選單拿掉」**）：出缺管理「請假專區」`/admin/classes/leaves`（`leaves_page`）：
  ①工作人員代學生登記，**直接生效、不用再審核**（`_leave_add`，天數與重疊規則和學生申請共用 `leave_error`）；②學生自己申請的在下面審核。學員清單 `leave_people` 只列期間內、可請假的方案。
  **非扣堂制＝科目全部不限堂數**（`no_deduct`；贈課、沒有結束日的終身班不算；**只看實際堂數、不看名稱**：名稱寫「堂數制」但科目全部不限的也可以請假，同一天使用者反映學員沒辦法請假後改的，不要改回看名稱），一律可請假，天數同下面多益雅思的規則；停課補課、補課期間的規則仍只看 `by_time`，沒有跟著改。
  處理過的紀錄在出缺管理「停課・請假紀錄」（`stop_records_page?tab=leave`，可搜尋、篩選）與學員頁的「停課・請假紀錄」，核准時每張方案延幾天記在 `leaves.items`，「取消請假」照數扣回（以前核准的沒有記，請到編輯方案調整）。都照帳號可看的校區過濾
- **停課電話名單**（2026-12-16 使用者要求「要顯示近三個月有出席或選課紀錄的學生」）：`phone_list` 列出目前選課的學員，加上近 `PHONE_BACK_DAYS`（90）天在這門課報到過（不含缺課）或退選過的學員、在這門課扣過堂的舊系統學員，每人標「列入原因」，CSV 也有這一欄
- **舊系統搬來的方案先不顯示補課期間**（2026-12-26 使用者要求「移過來的資料只先顯示課程起始日，補課期間先不算」）：`cards.makeup_off=1`（`created_by`＝`MOVED_BY` 的方案，啟動時標記一次，拆開的方案照抄），後台與學生端只顯示課程起訖日（`cards_of` 的 `hide_makeup`）；
  結束日已過、還在補課期間內的照常報到扣堂，標「結束日已過・仍可報到」（直接停用會有 54 位學員完全不能報到）。工作人員在方案編輯頁單獨填的補課期限照樣有效並顯示；之後在新系統加的方案照下一則規則。使用者說要恢復時把 `makeup_off` 改回 0
  **提醒工作人員設定補課日期**（同一天使用者要求）：後台首頁待辦與「學員管理 → 設定補課日期」`/admin/classes/makeup-dates`（`makeup_todo`），結束日早的排前面、日期先帶依規則算的建議值，可逐筆或勾選多筆儲存（寫進 `makeup_end`、記學員紀錄），或「不另給補課期間」；
  學員頁方案標「尚未設定補課日期」。設定後才顯示補課期限、不再提醒；算時間的方案沒有補課期間，不列
- **補課期間**（2026-12-16 使用者要求「學員買的課程是一年期間，可以補課的期間就是半年，以此類推，等方案時間結束畫面自動顯示補課期間」）：方案卡結束日之後再給「方案期間 × `MAKEUP_RATIO`（0.5）」天（`makeup_until`，SQL 用 `CARD_UNTIL`，兩邊同一個函式）。
  **日韓文方案改看級數**（2026-12-24 使用者要求）：兩個級數或以下 3 個月、三個級數以上 6 個月（`makeup_months`，已開的方案也適用）；N5 初級一、初級二算同一級，發音課是贈送的不算級數，方案有列的級數都算；贈課方案、只有發音課的方案照舊是期間的一半，合併方案拆開後各語言分別算。
  **英文堂數制補課期間和上課期間一樣長**（同一天使用者要求「上課期間是 6 個月，補課期間就是 6 個月，以此類推，從開課日起算」）：1/1 開課、上課到 6/30，可補課到 12/31（`same_again`）；英文科目有限堂數的、或方案名稱寫「堂數制」的都算，英文不限堂數的方案照舊是期間的一半。**192 堂以上統一一年**（同一天使用者補充，`MAKEUP_EN_BIG`，不看上課期間；堂數取方案卡與原方案英文科目加總較大的，不含贈課）。工作人員單獨設定的補課期限優先。期間內照樣報到扣堂、雲端補課、看雲端課程、選課，剩餘堂數照算進總堂數；不能請假延長。`cards_of` 的 `state` 自動變 `makeup`（`makeup_until`、`makeup_left`），後台學員頁、學員列表、學生端錢包卡與方案都標「補課期間・至 日期」；過了才是「已到期」
- **缺課**（2026-12-16 使用者要求「剩餘總堂數＝總堂數－已上的堂數－缺課堂數，缺課可以補的堂數寫在旁邊」，和停課／國定假日的補課名單、方案的補課期間是分開的邏輯）：點名單勾選沒來的學員按「標記缺課」（`action=absent`、`mark_absent`）→ 照扣堂，記成 attendance 的 `mode='缺課'`（`ABSENT_MODE`、`absent_at`）；當天已核准請假、未來的課不能標。**學生之後雲端補課那一堂另外再扣一次**（2026-12-30 使用者要求「再看一次就是要扣」，取代「不再扣」，不要改回）：缺課那筆不動，另外多一筆 `mode='雲端補課'`、`makeup_of` 指到缺課那筆，取消補看只補回補看的堂數，同一堂補過就不再列出、重看錄影不重複扣；不占不限堂數方案的每週堂數。工作人員事後把缺課改成報到是更正紀錄，不再扣；同一堂可能有兩筆，查狀態要用 `ABSENT_LAST`；取消缺課＝補回堂數。標了缺課的那一堂在方案（含補課期間）有效時都能雲端補課，不受 `MAKEUP_BACK` 限制。`cards_of` 有 `attended`、`absent`、`absent_owed`、`can_makeup`（`absence_numbers`），後台方案卡寫「總－已上－缺課＝剩」並標「可補課 N 堂」，學生端錢包卡在剩餘總堂數旁邊顯示「缺課 N 堂・可補課 N 堂」。報到人數、上次上課人數（講義份數）、簽到表名單都不算缺課列
- **停課工作人員都能登記**（2026-12-28 使用者要求「停課工作人員也要可以 KEY」）：單一課程停課與全校停課，工作人員、管理者都能登記與取消（唯讀人員、教師不能）；全校停課填好可直接按「登記停課」，試算改成選用的「先看受影響學員」，沒有學員受影響時也能登記
- **停課登記先選老師**（2026-12-15 使用者要求）：停課管理「登記停課」先選老師、課程下拉只列該老師的課，選了課程停課日期自動帶下一次上課日
- **線上教室**（2026-12-15 使用者要求「學生選該課程後需要自動給該課程的線上連結或 Zoom 會議代碼」「Zoom 的教室跟會議代碼在課程資訊裡、全部資訊連動」）：課程設定的「線上上課資訊」（`courses.live_url` 上課連結、`meeting` 會議號碼／密碼，連結須 http(s)://）；學生端「課程」頁的「線上教室」分段直接讀課程資料（改一次所有學生同步），只列自己選「線上」上課的課，有連結顯示「進入教室」、沒設定顯示待櫃台設定；選了線上課儲存後帶到 `#online`。後台課程頁標「尚未設定上課連結」
- **課堂資訊頁**（2026-12-15 使用者要求「學生從課表點進去也要可以看到課堂資訊」）：`/classes/<id>/course/<課程id>?day=`（`my_course`，樣板 `student_course.html`），只能看自己選的課（否則 404）：該堂日期與狀態（停課、已上課、雲端補課）、線上教室（選線上才顯示連結與會議號碼）或上課地點（`campus_info` 對應官網 site_info 的地址電話）、課程資訊、接下來的上課日、講義、我的上課紀錄。課表每一列（整列可點）、線上教室、講義的課名都連到這頁
- **學生電話名單**（2026-12-15 使用者要求「老師請假時工作人員需要知道這堂課所有學生的電話，要寄簡訊通知」）：`/admin/classes/course/<id>/phones?day=`（`course_phones`、`phone_list`：學員資料沒電話時用 AI學習系統帳號的電話），一鍵複製全部電話（逗號或一行一個）、可修改的停課通知範本（帶入日期與停課原因）、下載 CSV；登記停課（點名單或停課管理）後直接帶到這頁，點名單、班級學生、停課紀錄也有入口。電話是個資：頁面 no-store、查看與下載都記操作紀錄，教師帳號與學生看不到
- **學生端 APP 外觀**（2026-12-15 使用者要求「依照後台系統的邏輯重新設計學生端」「學生端要像手機 APP」）：`templates/classes/_student_app.html` 的 `appbar`（手機是固定在最上面的 APP 標題列、取代品牌列）、`wallet`（總堂數錢包卡：所有有效方案合計，和後台 `learner_total` 同一套算法）、（頁內分段切換 2026-12-30 已改成 `pane_script`）；樣式在 classes.css 的 `.sa-*`、`.sp-*`。課程頁：錢包卡＋下一堂課＋「課表資訊／雲端補課／講義」三段；個人資料：錢包卡＋「方案／扣課紀錄／請假／基本資料」；選課系統照後台邏輯：搜尋、全部／線上課／實體課／已選、科目分類（`SUBJECT_GROUP_ORDER`）→科目、實體課再選校區，清單式一列一堂，下方儲存列顯示每週約扣幾堂
- **總堂數池**（2026-12-15 使用者要求「不管選甚麼課，有買相關課程，堂數都是可以互補的」，取代原本的每科堂數上限）：一張方案卡上的科目共用一個總堂數，
  上卡上任一科（報到、雲端補課、雲端課程）都從同一個池子扣（`pool_numbers`、`pool_left`、`usable_card`）。總堂數＝各科 `card_subjects.quota` 加總（方案頁照樣逐科填，畫面顯示加總），
  **日韓文先扣同級、再扣最接近的較高級數**（2026-12-29 使用者要求「買韓文 123 級，1 級快上完還想回去上，就優先扣 2 級，也就是級數比較低的課程」，**日韓文取代下面兩條的「不同方案不共用」「先到期的先扣」「記成 lent」**）：
  `level_options`／`level_pick`：同級 → 最近的較高級數（1 → 2 → 3），不分同一張方案或分開買的方案，同一級才比到期日；低級數不能上高級數的課。`charge_subject` 是實際扣的科目，`attendance.subject_id`、`cloud_views.subject_id` 記的是**扣的那一級**，不一定是課程的科目。
  各級都用完但方案總堂數還有（贈課、加過堂數）排最後、記在原本那一級（`LEVEL_LAST`）。報到、缺課、雲端補課、選課提示、雲端課程（雲端額度與扣堂制各自照級數）共用，提示與紀錄寫「扣○級的堂數」（`level_note`）。英文照舊。
  **日韓文買高級數可以上低級數的課**（2026-12-16 使用者要求）：`classes.subject_level` 依科目名稱排級數（日文：發音 0、N5 初級一 11／二 12、N4 進階一 21／二 22、N3 30、N2 40、N1 50；韓文：發音 0、n 級 n×10，只看日文、韓文分類），
  `lower_level_ids` 讓方案有較高級數科目的學員也能選同語言較低級數的課（`subject_ids_of_learner`），報到時 `usable_card` 找不到直接含該科的方案就找「有更高級數」的方案扣（`covering_quota`，涵蓋科目不限堂數就不扣），記成那張卡的 `lent` 列（畫面標「方案外科目」）；不跨語言、不能往上選。
  **不同方案不共用堂數**（2026-12-16 使用者更正「方案不能共用堂數」，取代 12-15 的「不同方案課程數都可以互用」）：只扣含該科的有效方案（先到期的先，`usable_card`、`pool_card`），那些方案堂數不夠就擋下，不會改扣學員其他方案。
  **同一張方案依語言分開扣**（2026-12-16 使用者看「TE全方位192堂+JPN5-N3」顯示共 366 堂說「方案沒有分開」）：一張方案卡裡同一語言（科目分類 `subjects.grp`：英文、日文、韓文、雲端）的科目共用該語言的堂數，不同語言不互相借用（`group_pools`、`pool_left(c, card_id, subject_id)`、`pool_card(…, subject_id)`）；只有一種語言的方案照舊整張共用。工作人員調整剩餘堂數：單一語言寫 `cards.pool`，多種語言選語言後寫 `card_group_pools`（`set_group_total`）。方案卡顯示各語言一條（`cards_of` 的 `groups`），學生錢包卡寫「英文剩 N 堂・日文剩 N 堂」。
  舊的跨方案代扣紀錄 `card_subjects.lent=1` 保留顯示（「其他方案科目」），所有「方案含哪些科目」的查詢仍要排除 lent；學員頁與學生頁最上面的總堂數只是各方案剩餘加總，註明「各方案分開扣」。
  工作人員在學員頁「改總剩餘堂數」時寫進 `cards.pool`（有值時以它為總堂數）；`used` 仍逐科記，畫面顯示各科「已上 N 堂」。科目堂數空白＝該科不限、不動總堂數池（報到仍累計已上堂數），
  學員頁可把某科改成不限或改回從總堂數扣（總剩餘不變）。池子只在同一張卡內共用，不跨方案卡
- **英文多益方案互選英文科目**（2026-12-24 使用者要求「只要是買英文多益方案的學生，除了雅思托福，英文相關課程都可以互選」）：`classes.english_ids`，方案有一般英文科目就能選分類「英文」的全部科目（含之後新增的），雅思、托福要方案本身有列才能上；
  雅思／托福保證班這類方案（名稱含 IELTS、TOEFL、TF、雅思、托福又沒有 TE、多益）不套用。選課、報到、停課紀錄都走 `extra_ids`（日韓文往下級數＋英文互選）。報到從同一張方案扣，記成 `lent` 列（方案外科目）。
  **日韓文只能選同級與往下的級數、不能往上選**（同一天使用者再次確認，規則照 `lower_level_ids`）
- **不限堂數也要有出席紀錄、照樣扣堂**（2026-12-24 使用者要求，取代「不限堂數不扣」）：報到、缺課、雲端補課都記 `attendance.deducted` 並累計 `card_subjects.used`，不動總堂數池與贈課、不會因堂數擋下，剩餘仍顯示「不限」（`charge(…, unlimited=True)`、`cards_of` 的 `free_used`／`free_absent`）。
  雲端課程對不限堂數的科目照舊不扣、沒有 48 小時期限。上線前的不限堂數報到紀錄是 0 堂，沒有回頭補算
  **不限堂數的學員，畫面不寫「不扣堂」也不寫「扣 N 堂」**（2026-12-30 使用者要求「不限堂數不扣堂 不扣堂拿掉」）：只寫「不限」；選課、雲端補課、扣課紀錄、課堂資訊、錄影課、點名單、學員頁、LINE 通知都一樣，已上堂數照樣累計。
  學員頁異動紀錄也是：新紀錄只寫「不限堂數」，以前與舊系統的紀錄由 `log_show` 在顯示時省略，資料庫裡的內容不改。
  判斷用 `classes.charge_free`（還沒上的課）與 `mark_free`（出席紀錄的 `free`），新增顯示扣堂的地方要套用；停課補課期間有固定堂數，照常寫。「停課不扣堂」是另一件事，保留
- **學員審核開通併進學員管理**（2026-12-17 使用者問「學員審核開通在哪裡」並要求「AI學習系統開通也直接融合到這裡」）：側邊選單「學員管理 → 學員審核開通」`/admin/classes/approvals`（`learner_approvals`，樣板 `classes/approvals.html`）列出 AI學習系統待校區設定／待管理者核准的申請（照帳號可看的校區），附對應的排課選課學員與方案，按「設定開通／核准開通」進原本的兩階段審核頁 `admin.student_review`（審核頁有「返回學員審核開通」）；選單標件數（`nav_counts` 的 `ai`：待校區設定＋管理者另加待核准）。學員列表上方有待審核提示，「AI學習系統」欄顯示帳號狀態（待校區設定、待管理者核准、已開通…）、點了直接進審核頁。**AI學習系統區原本的「學生審核開通」2026-12-28 使用者要求拿掉**，不要加回去（只有看不到排課選課的帳號才留入口）；原頁 `/admin/students` 保留給已開通、退回停用、刪除垃圾申請，由學員審核開通右上角「更多」進入，側邊選單標在「學員審核開通」；首頁待辦也改連到這裡
- **學員審核開通的版面**（2026-12-28 使用者看最上面那一排按鈕說「依照之前你學習的內容優化這一塊」）：上方只有三個分頁「待校區設定、待檢查、尚未綁定」（`theme.css` 的 `.cx-tabs`，文字加底線、件數淡字），不再和連到別頁的連結混成一排膠囊；
  「已開通的學生、退回・停用的學生、刪除申請」收進右上角「更多」。搜尋框加寬、可選校區，切換分頁保留條件，分頁件數跟著條件變（看得出要找的人在哪一頁）；待檢查與尚未綁定一頁 100 位。分頁已經說明的狀態不再逐列重複標示
- **學生本人還沒註冊的帳號標「尚未綁定」**（2026-12-26 使用者要求「不能寫待校區設定，要寫上未綁定或尚未轉移」，指從舊系統搬來的學員）：`status='pending'` 且沒有密碼（`accounts.is_unbound`、`unbound_filter`），審核頁另列一個分頁，**不算進待校區設定的件數、側邊選單與首頁待辦**；學生註冊或用「忘記密碼」設定密碼後自動移到「待校區設定」（舊系統搬來的直接開通，見「舊系統搬過來的學生重新綁定後直接開通」）。仍可先按「預先開通」。狀態名稱一律用 `accounts.account_label`
- **等待開通的學生直接列在後台首頁最上面**（2026-12-26 使用者要求「寫在清楚一點的地方」）：`classes.waiting_students()`，每位標姓名、校區、方案與「可以開通／查無方案」，點了進審核頁；待辦事項不再重複列件數。學員審核開通的「待校區設定」也分成這兩組
- **審核開通以選課系統為主、AI學習系統為細項**（2026-12-17 使用者說明「選課系統跟 AI學習系統現在是同一個系統，以選課系統作為主要功能，審核開通是開通選課系統，AI學習系統的開通是作為細項進行設定」）：排課選課看得到時（`classes.can_see`），審核頁 `admin.student_review` 最上面是「選課系統開通」（`accounts.cls_review_hook` → `classes.approval_panel`）：對應的學員與使用中的方案，沒有方案時直接用 `plan_picker` 選班別（`classes.approval_apply`：沒有學員就依申請資料建立學員、校區換成全名 `BRANCH_OF_CAMPUS`、連結帳號），儲存或送出時一起加入；AI學習系統的考試與功能收在下面的「AI學習系統開通細項」（`<details>`，待校區設定時展開），剛加入的方案對應但尚未開通的考試自動依預設開好、使用期限帶入方案（`_prefill_from_purchases`）。送出／核准要有選課方案，或至少開通一項 AI 課程（只買 AI學習系統的學生）。後台只開放給工作人員時（`staff_open`）審核頁也依購課預先勾選（`purchases_for_student_open`）
- **已開通、沒有學員資料的帳號在學員列表也查得到**（2026-12-30 使用者反映帳號能登入學生端、後台卻查不到，要求「要」「他們也要可以查到」）：學員列表原本只讀 `learners`；
  排課選課上線前開通、或只開 AI 課程的帳號沒有學員資料（`classes.accounts_without_learner`），現在列在所有學員後面（最後一頁最下面，2026-12-31 使用者要求「這些資料移到下面」，不要移回最前面；搜尋得到）標「尚無學員資料」，照帳號可看的校區（沒填校區的只有看全部的人看得到），不自動建立。
  點進審核頁可「建立學員資料」（`add_learner_of`）；有同名或同手機的學員（`alike_learners`）標「未連結學員・有相似學員」，確認後按「是同一人，連結」（`link_learner_of`）：
  舊系統搬移時只比對電子郵件，信箱不同的同一人另建了沒人用過的空帳號，學員連到那一筆；連結時換成本人在用的帳號，空帳號標成已退回、不刪除，兩邊資料與學習紀錄都不改。
  之後按「開通」時沒選班別也會建立學員資料；有相似學員時不自動建立、提醒確認。沒有方案、沒選過課的 AI 學生主頁照舊是選科目頁（`home_is_class`）
- **學員頁的「AI學習系統」是右上角的小按鈕**（2026-12-30 使用者要求「有一個小的按鈕 點進去可以編輯，新學生有AI學習系統就會有，舊生如果要開就去小按鈕裡面編輯就好」，取代原本整條的「AI學習系統帳號」）：
  按鈕標開通狀態（`classes.ai_account` 的 `label`，詳細在滑鼠提示），點進 `admin.student_review?back=learner#ai`：只留開通內容、學生資料收合，存好回到學員頁。
  新學員照舊依購課帶入；舊生預設不開，沒有帳號的先填電子郵件（`action=ai_open`、`open_ai_account`，不看有沒有購課）。不要改回整條
- **開通編輯：科目打勾、輸入使用時間、模考回數用 －／＋**（同一天使用者要求「要打勾科目輸入時間 回數用加減的 不要一個一個勾」）：＋ 開放最前面還沒開的一回、－ 收回最後一回。
  存的仍是 `mock_open` 逐回清單，以前指定特定回數（例如第 1、3 回）的沒按就不變。剛勾選、還沒設定過的科目先帶入全部功能、等級與回數
- **有多益方案的學員自動開通 AI學習系統**（2026-12-30 使用者要求「有多益的學員自動開單字庫 模考開10回 沒有背單字神器」）：`classes.ai_auto_sweep`（每次送出資料後檢查，任何入口加的方案都不會漏）：
  新加入的多益方案直接開通「單字庫」＋「模擬考」Part 1～7 各前 `accounts.TOEIC_ROUNDS`（10）回，**不開「背單字神器」**，不用等校區設定；學員頁按鈕標「已自動開通」、異動紀錄寫開了什麼，照舊列入管理者「待檢查」。
  多益方案＝含一般英文科目、又不是雅思／托福專班（`is_toeic_card`，和英文互選同一套判斷）。英文各科照舊從開課日起可用；使用期限＝學生看到的方案結束日（`CARD_SHOWN`），方案延長時一起延長，工作人員另外改過期限的不動。
  只加不減，每張方案只自動開一次（`cards.ai_auto`），工作人員之後在小按鈕裡的調整不會被蓋回去；協議書上取消多益的不開；審核頁加的方案照工作人員勾的。電話不一致、停用或退回的帳號不開並寫明原因，沒有電子郵件的補上後才開。
  雙修的其他科目照舊由校區設定，帳號列入「待校區修正」並在備註寫明。審核頁、協議書剛勾多益時的預設也是這一組（`accounts.default_entry('toeic')`）。
  上線前就有的方案、舊系統搬來的方案不自動開：`tools/open_toeic.py` 只統計人數，使用者同意後才用 `--apply` 批次開通
- **測試學員**（2026-12-15 使用者要求「先放幾個學生當測試帳號」）：「老師・校區・系統開放」頁的「測試學員」區，管理者一鍵建立 5 位（測試學員A～E，學號 TEST01～，`created_by='測試資料'`，
  各配一個不同分類的方案、選 2～3 門課；學員列表標「測試」），可試點名扣堂、選課、請假；沒有電子郵件所以不送 AI學習系統開通申請。一鍵刪除連同方案卡、選課、報到、紀錄一起刪
- **舊系統搬過來的學生預設沒有 AI學習系統權限**（2026-12-28 使用者要求「我們沒有特別去打開就是沒有」）：`accounts.is_moved`（`classes.is_moved`：學員或方案的 `created_by` 是 `MOVED_BY`），審核頁不依搬來的方案與報名課程預先勾 AI 科目，按「開通」只開選課系統；加方案時也不連帶開通，學員頁、核對方案不提醒「尚未開通」。
  工作人員自己勾選、協議書勾的科目照開；在新系統另外加的方案照舊預先勾好（`auto_open_exams`）
- 示範帳號（`/dashboard/1`）自動配一個測試學員與方案，點名、名額不算進去
- **異動紀錄分類**（2026-12-24 使用者給舊系統「變更紀錄」畫面，要求「異動紀錄跟舊系統一樣要分類」）：學員頁最下面整排寬度，上方分類列（全部、扣堂、堂數調整、方案、補課、資料異動、狀態變更、課程異動照舊系統，另加停課・請假、協議書・講義）標筆數，點了篩選；一筆一列、點開看完整內容，一次列 20 筆。
  分類在 `classes.LOG_CATS`（依 `logs.kind` 對應，雲端補課由 `log_cat` 看內容判斷），以前的紀錄不用轉；**新增 log 種類時要加進 `LOG_CATS`**（檢查程式會擋）。修改學員資料會寫出改了哪些欄位，在學狀態改變另記一筆「狀態」
- **舊系統的紀錄一起搬**（2026-12-23 使用者要求「要搬的話就全部搬，所有資料」）：舊系統 BrainBox 的變更紀錄存在 `old_logs`（`add_old_logs`，來源＋舊編號不重複），併進學員頁「異動紀錄」的同一套分類、依時間排在一起並標「BrainBox（舊系統）」，點開看變更前後。**只供查閱**，不扣堂、不影響方案；剩餘堂數以匯入時的數字為準。舊系統沒有匯出功能，資料由櫃台電腦桌面 `old-system-export` 的程式逐頁讀取（只看不改，含個資，不進 git）
  搬移程式 `tools/import_brainbox.py`（預設試算，`--apply` 才寫入，可重跑更新堂數；規則寫在檔頭）：人工加過方案的學員不動方案，同一人兩筆的自動用有方案的那筆（兩筆都有方案用 `--main`／`--both` 指定）；信箱或學號和別人重複的先不搬，使用者同意留白時加 `--no-email`。2026-12-26 使用者同意的參數：`--main 352,415 --both 434 --no-email 823`，切換日重跑要用同一組；報到寫進 `attendance` 但不綁方案卡、不再扣堂
  **最舊的系統**（驅勢後台 sys.tlc.tw，BrainBox 之前用的）還沒搬、課程還沒到期的學員（2026-12-28 使用者選「搬成一般學員」，過期的都不搬）：`tools/import_oldest.py`（預設試算，`--apply` 才寫入，可重跑、搬過的略過）。新竹校要用另一個帳號才看得到，2026-12-30 起用同一支程式搬。
  只新增學員，不改網站上已有的（學號、電話、信箱一樣就不搬並列出來）；一筆套裝＝一張方案卡，堂數＝剩餘堂數，AI學習系統預設不開；航空培訓班、每週堂數、沒開的贈課只寫在備註。來源標「最舊系統」，資料含個資不進 git
- **學員列表可篩選來源系統**（2026-12-28 使用者要求「可以篩選系統資料」）：校區、狀態旁的「全部系統」選單（`?origin=`）：新系統（沒有來源，直接在網站建立的）、舊系統（BrainBox）、最舊系統，選項依 `learners.origin` 實際有的列；
  兩個系統合併成一人的（A＋B）兩邊都篩得到（`origins_of`），可和搜尋、校區、狀態一起用
- **學員列表的方案欄一個語言一行**（2026-12-28 使用者看到一位學員列出十幾項，說「方案就不用全部展示 太亂」）：`plan_lines`，寫「韓文 7 項 至 日期」，只有一項時寫方案名稱；
  到期日不同寫「最近至」，已過結束日、補課期間照樣標示，滑鼠停留看得到全部。不要改回逐項列出，完整方案在學員頁
- **以前內湖校的學員每個校區都看得到**（2026-12-28 使用者要求「內湖的就全部人都能看到」）：學號 B 加數字開頭就是（`admin.is_neihu`），校區照舊登記（多半是台北）。判斷「這位學員看不看得到」一律用 `classes.learner_ok(學員)`、AI學習系統帳號用 `admin.student_ok`，不要直接用 `branch_ok`；協議書所有工作人員都能查看，修改照舊限負責的校區
  **舊系統另外剩的雲端堂數搬成雲端專用堂數**（2026-12-26 使用者選「要，搬成雲端專用堂數」）：`tools/import_cloud_lessons.py`（預設試算，`--apply` 才寫入，只做一次）把匯入紀錄裡的「舊系統雲端課程：剩 N 堂」寫進 `cards.gift_cloud`，看雲端課程先扣、用完才扣一般堂數；
  科目全部不限堂數、或算時間的方案（雙語密集班）不補（看雲端本來就不扣堂）
  **待辦：雲端影片全部上傳後，補登舊系統的雲端扣堂**（2026-12-26 使用者說明「現在扣課會在這個系統扣，但因為雲端課還沒有全部上傳完成，所以雲端課會沒有辦法扣到，到時候需要重讀舊系統補登」）：12/26 切換後實體與線上課只在新系統扣，雲端課暫時仍在舊系統看、在舊系統扣。
  使用者說影片都上傳好、學員改到新系統看之後才做：重讀舊系統的異動紀錄（只看不改），只取切換後的雲端扣堂（`CLOUD_MAKEUP_DEDUCTION`，先確認實際看影片的扣堂也是這種），依舊系統實際扣的堂數從 `cards.gift_cloud` 扣（加 `gift_cloud_used`）、記學員紀錄；用舊紀錄編號避免重複，可分次補。
  先試算、和舊系統剩餘雲端堂數核對、備份再寫入；堂數不足、切換後才在舊系統新增的學員、舊系統切換後的實體扣堂都列出來給使用者確認，不自動扣。**不要重跑 `import_brainbox.py --apply` 或 `import_cloud_lessons.py --apply`**（會動到新系統已扣的堂數）
- 改完必跑 `python tools/check_classes.py`（暫存資料庫，不動真的資料）

## LINE 通知與登入（line_notify.py）

**LINE 目前沒有上線，等使用者說正式換才開**（2026-12-28 使用者要求「LINE先不要上線 等到我說正式換再換」）：程式與連線設定都留著，三個自動通知、查詢選單、傳訊息綁定都已關閉，
官方帳號的選單與 Webhook 已還原成舊系統 BrainBox 的，學生主頁不會出現「綁定 LINE」。在那之前不要在 `/admin/classes/line` 開啟任何一項。
正式換時依序：啟用傳訊息綁定 → 開啟查詢選單 → 請學員綁定 → 開啟自動通知。

2026-12-26 使用者要求：沿用補習班自己的 LINE 官方帳號，**請學員重新綁定一次**（舊系統 BrainBox 搬來的資料沒有綁定名單），要上課提醒、扣課通知、停課通知、LINE 登入：

- 後台「系統設定 › LINE 通知」`/admin/classes/line`：四個開關各自獨立、**預設全部關閉**；只有擁有者能填連線設定（Messaging API 與 LINE Login 的 Channel ID／secret，存 `instance/line.json`、加密、不進 git，畫面不再顯示）。
  不要請使用者把 secret 貼在對話裡。兩個 Channel 要在同一個 Provider，否則登入拿到的 User ID 不能用來推播
- 綁定（classes.db 的 `line_links`）：共用連結 `/line/login`（第一次用電子郵件登入一次就自動綁定）、學員頁的個人綁定連結（7 天、只能用一次）、學生端「基本資料」；一個 LINE 可綁多位學員（兄弟姊妹），登入時先選人
- 傳送：`line_outbox` 由網站內的背景執行緒傳（收到第一個請求才啟動）。扣課、停課延後 3 分鐘才傳，按錯馬上取消就不傳；已傳出的取消會傳更正；夜間 23:00～8:00 不傳；上課提醒前一天 19:00，一人一則。
  通知出錯不能影響報到扣堂（`_safe`）。用 15 分鐘的 stateless token，不影響其他系統的 token
- **傳訊息綁定**（2026-12-28 使用者說「DEVELOPERS是原本的工程師那邊 大概率要不回來」，拿不到 LINE Login）：只要 Messaging API 的 Channel ID／secret（官方帳號後台就能複製）。綁定頁帶出一則「驅勢綁定碼 XXXXXXXX」（24 小時、只能用一次），
  學員按傳送，`/line/webhook` 驗簽章後綁定並回覆（回覆不計則數）。擁有者在設定頁按「啟用」，程式先請 LINE 測試連得到本站才改 webhook；一個官方帳號只有一個 webhook，
  所以**其他訊息原封不動轉給原本的網址**（settings `line_forward`，舊系統 BrainBox），「停用並還原」會改回去。共用連結是 `/line/connect`。
  **還沒綁定的學生，主頁（選擇考試頁）科目上方顯示「綁定 LINE」**（同一天使用者要求，`needs_bind`），綁定後自動消失；解除綁定會再出現，示範帳號與尚未啟用綁定時不顯示，工作人員預覽只看得到、不能按。「LINE 登入」仍需要 LINE Login，之後拿到再填
- **查詢選單**（2026-12-28 使用者要求「內建按鈕，可以在 LINE 上面看課表查堂數停課通知」）：聊天室下方的圖文選單「近期課表（7 天）、剩餘堂數、停課通知」，按了由 `/line/webhook` 收到 postback（`tlc:` 開頭，不轉給舊系統）直接回覆，不計則數；
  綁兩位學員各回一則，尚未綁定的回綁定連結。擁有者在設定頁開啟／關閉（`menu_on`、`menu_off`，要先啟用傳訊息綁定），原本用 API 設定的選單記在 settings `line_menu_old`、關閉時還原；
  官方帳號後台做的選單查不到，會被蓋過、關閉後自動恢復。圖片 `static/images/line_menu.png`（2500×843、1 MB 以內），改按鈕時圖與 `MENU` 順序要一致。
  最右邊第四格「學員登入」（`MENU_LINK`，直接開 `/login`，用手機瀏覽器開）：同一天使用者選「取代舊系統的選單並加上學員登入」，舊選單原本有平台登入
  **回覆是表格卡片**（同一天使用者說純文字「太陽春了」「做成表格之類的」）：LINE Flex Message，內容由 `week_blocks`／`left_blocks`／`stop_blocks` 整理一次，`_bubble` 畫成卡片、`_plain` 是純文字（LINE 不收卡片時改傳）；
  課表分「時間／課程／上課地點」、堂數分「總堂數／已使用／剩餘」（和學生端方案表同一套數字）。文字不能是空字串、一張卡片 30 KB 以內。自動傳送的提醒、扣課、停課通知與綁定訊息照舊是文字
- 主動推播會算官方帳號的每月則數；群發請學員綁定也算，放圖文選單不算
- 「全部開放」連按曾讓同一位學員重複建立開通申請（222 筆，`tools/dedupe_applications.py` 清掉），`sync_ai_application` 一次只處理一位、已開放時再按不重跑
- 改完必跑 `python tools/check_line.py`（假的 LINE，不會真的傳）

## 線上協議書・權益書（agreements.py）

2026-12-24 使用者要求：紙本服務契約書轉成電子版（空格可填、內文也能改），傳連結給學生線上填寫簽名，收到後自動錄進學員資訊，學生端看得到，後台可列印：

- 後台「業務專區 → 線上協議書」（2026-12-26 使用者要求從學員管理拉出來；業務專區是側邊選單的獨立一區，和打卡區、排課選課同一層，之後業務用的功能放這裡）`/admin/classes/agreements`：建立 → 填櫃台欄位（可「修改內文」只改這一份）→ 複製連結傳給學生 → 簽好後標「新收到」（側邊選單件數、首頁待辦）→ 列印。
  已簽署的要學生重新確認時按「退回重簽」（同一連結重簽，原版本作廢留底 `copy_of`）
- **學生簽完名就不能修改**（2026-12-26 使用者要求「沒簽名的學生協議書我們還能更改，但簽完名的就不可以改」，**取代 12-24 的「學生簽署後 我們還要可以編輯內容」**）：已簽署的只有查看畫面，`agreement_save` 也一律擋（409），管理者也不行；
  要更正時按「退回重簽」：變回待簽署、可以修改，學生用同一個連結重新簽名，原簽署版本留底（`_keep_copy`）。列印、歸入學員、錄入方案、AI學習系統開通、複製、刪除不改協議書內容，照舊可用。以前改過的仍標示「簽署後修改」（`edited_at`），標示與留底不要拿掉
- **所有工作人員都看得到所有校區的協議書・權益書**（2026-12-30 使用者要求「所有工作人員都可以看到所有權益書」，**取代 12-26「各校區只能看自己校區的」**，不要改回）：清單、搜尋、內容、簽名、列印、權益書檔案都不限校區（含唯讀人員與沒有設定校區的帳號；教師照舊看不到）。
  學員頁上傳的權益書掃描檔列在清單的「上傳檔案」分頁（`?tab=files`，可搜尋、依校區與日期篩選，只能查看列印），因為別校區的學員頁沒有開放。
  **只有查看放寬**：建立、修改、複製、歸入學員、退回重簽、刪除、復原仍限自己負責的校區（`agreements.can_edit`、`get_or_404` 對 POST 回 404），別校區打開時標「僅供查看與列印」、不給簽署連結，也不會把「新收到」標成已看；「新收到」件數只算自己校區。新增學號、訪客建檔、P+ 紀錄的校區限制不變（共用 `my_campuses`）。負責校區的判斷：
  帳號設定過「學生校區」或申請時填了校區的照那個；工作人員、唯讀人員的帳號沒填校區時看打卡區建檔的任職校區（含另外勾的校區，`staff_hr.work_campuses`；當時 25 個帳號有 23 個沒填），兩邊都沒有的只能查看並提示洽管理者；管理者全部都能修改。
  帳號管理每列標「修改協議書：僅限某校區」，要跨校區修改的在「學生・協議書校區」改成全部校區；員工自己改任職校區會記操作紀錄。學員列表、審核開通仍照 `admin.student_campuses`，沒有跟著改
- 清單可篩選（同一天使用者要求「協議書要可以篩查」）：狀態（含「新收到」）、關鍵字、校區、是否已歸入學員、協議書種類、日期區間（已簽署看簽署日，其他看建立日），選單選了立即篩選，狀態件數跟著篩選結果
- 可以刪除（同一天使用者要求「線上協議書要可以刪」）：清單每一列與協議書頁的「刪除」（唯讀人員不能），移到「已刪除」分頁、連結失效、學員頁與學生端都看不到，可按「復原」回到刪除前的狀態；退回重簽留底的版本跟著刪除與復原。
  資料是 `status='void'`＋`deleted_at`＋`old_status`，沒有真的從資料庫移除（已簽署的是契約）；已錄入學員的方案、堂數不會跟著移除
- **學生端顯示開關**（同一天使用者要求「學生端那邊看不看得到的開關」）：線上協議書標題旁的小按鈕「學生端顯示：開啟／關閉」（2026-12-29 使用者要求把開關與「建立新的協議書」兩大塊改成小按鈕，建立表單按「＋ 建立協議書」開視窗 `#new`，不要改回整塊；「＋ 建立協議書」是黑底白字的大按鈕，2026-12-30 使用者要求「做的明顯一點」，不要改回淺橘小按鈕；下面的篩選列每一欄同高、日期標題在欄位左邊，整排水平對齊），只有管理者能切換（settings `agr_student`，預設開，`student_visible()`）；關閉時學生端「個人資料 → 協議書」與網址都看不到，後台與簽署連結不受影響
- **學生端「個人資料 → 協議書」改成「學員須知」，內容是協議書第一張**（2026-12-31 使用者要求「改成學員須知 內容用協議書第一張」）：每位有學員資料的學生都看得到，不再顯示「尚無協議書」。
  條文由 `agreements.notice_of(校區)` 直接讀範本第一張（新竹學員讀新竹版，其他沒有專用範本的讀館前版），逐字不改寫，後台改範本就跟著變；只拿掉頁首標題與簽名那一行，**讀的是範本、不是學員的協議書**，不會出現任何人的資料。
  自己的協議書、待簽名與權益書檔案列在同一頁最上面「我的協議書」；上一則的開關關閉時只藏這一塊，學員須知照常。網址代號仍是 `agreements`
- 範本 `agr_templates`：第一次啟動從 `agreements_seed/service_contract.html` 匯入館前分校 20260826 版（照原文逐字，紙本原有的漏字也保留），之後都在後台改，改種子檔不會影響已匯入的；其他校區用「複製成新範本」。改範本不影響已建立的協議書
- **各校區的最後一張不同**（2026-12-28 使用者要求「每個分校的最後一張內容都不一樣，幫我做一版新竹分校版的，內容只有最後一個不一樣」）：範本有「適用校區」（`agr_templates.campus`，空白＝沒有專用範本的校區），建立協議書時依校區自動選；校區專用的範本一律看得到，直接選它校區就跟著帶入（同一天使用者反映校區還沒選時「這裡不能選新竹欸」，不要改回先藏起來；帳號沒有那個校區、或校區已由學號決定時才不列），校區不符伺服器也擋。
  **新竹版共三頁：館前版第一頁（2-1）＋新竹自己的兩頁**（同一天使用者更正「新竹總共有三張，台北的第一張加檔案裡的兩張」，原本多放的 2-2 拿掉、不要加回去）；新竹兩頁是 `agreements_seed/last_hsinchu.html`（20240821 版，照紙本逐字含錯字），`LAST_SHEETS` 的 `front` 是館前版要留幾頁。
  兩邊寫法不同時以新竹為準（同一天使用者決定）：第一頁的上課證補辦費在新竹版是 100 元（`card`，館前版仍是 20 元）；第一頁簽名那一行上面有一句「本頁內容與後附新竹分校服務契約條文不一致時，以新竹分校服務契約條文為準」（`prevail`，使用者選的做法，其他條文照紙本不動）；核准字號 0980004634 使用者確認過。
  新竹版沒有課程表與 AI學習系統開通表（`no_course_table`）：堂數、雙修各語言期間記在 `plan_opt`，AI學習系統依班別自動帶入、專員在協議書頁「AI學習系統開通」調整（`ai_opt`），不印在協議書上，簽署後照樣自動開通。
  第三條的空格名稱叫「第三條修業開始日／結束日」，不能叫「修業開始日」（雙修時整行會被拿掉）。
  **桃園、中壢、南崁版**（同一天使用者給三校紙本「幫我做其他校的協議書」）：前兩頁與收費手續沿用館前版，只換最後一頁的桃園市退費規定（30 日前全退、29 日～前 1 日退 90%、第 5 日內退 80%、第 6 日起退 50%）與乙方資料（電話、立案名稱、核准字號、地址、電子郵件，照紙本逐字），另換分校名稱與上課地點；
  資料在 `CITY_SHEETS`，`city_body` 由目前的館前範本換出來，有一處對不上就不建立。南崁的紙本缺「二、(三)」到「附件」那一段，用桃園、中壢相同的文字。
  加其他校區：放 `last_<校區>.html`、在 `LAST_SHEETS` 加一列（第一次啟動自動建立），或在後台複製範本後設定適用校區。之後改前兩頁的條文時各校區的範本要一起改（一次性更新本來就會逐份處理）
- **法定代理人不用強制簽名**（2026-12-30 使用者要求）：法定代理人的簽名與資料（關係、身分證、電話、地址）一律選填，不論學員年齡都不擋送出與自動開通；學生本人簽名、手機照舊必填（`agreements.must`、`guardian`）。
  勾了「未滿 18 歲」或出生日期未滿 18 歲、又沒有簽的（`data['kx']`），查看與列印在簽名格寫「未簽」，協議書頁上方有提示、不擋流程；要補簽按「退回重簽」。以前簽署的不變
- 空格是 `<span class="f" data-…>`（種類、由誰填 o 櫃台／s 學生、必填、minor＝法定代理人那一欄），種子檔簡寫 `[[who:type:標籤:寬度:選項]]`；內文存檔一律經過 `clean()` 白名單，不要直接把 HTML 存進去
- 第一頁簽名列的「身分證字號」2026-12-24 使用者要求拿掉，不要加回去（第三頁立約書人的「身分證統一編號」照紙本保留）
- 簽署頁 `/agreement/<代碼>`（不用登入，獨立藍圖 `agr`，不受排課選課開放開關影響）：橘框標出要填要簽的地方、「下一處」帶著走；簽完後連結不再顯示內容（有身分證字號），只有當下那個瀏覽器能看
- **傳給學生的連結有姓名與說明，簽完直接註冊開通**（2026-12-26 使用者要求「貼上協議書連結要有學生名字然後加上字樣只需簽名+手機號碼→按確認→直接註冊→直接開通」）：
  待簽署的連結預覽標題是「某某 的線上協議書」、說明是 `agreements.SHARE_NOTE`（已簽署、失效的不顯示姓名）；後台「複製連結」連同這兩行一起複製，網址尾巴 `?n=` 避開 LINE 的舊預覽；連結下方可補填學生的電子郵件（登入帳號）。
  簽完在同一頁設定密碼（`sign_account`，帳號＝電子郵件）就登入，不用再填註冊表單，也不用等核准；勾的 AI 科目由 `ai_open` 開通、照舊列入「待檢查」，沒勾的只開選課系統。
  只有簽署當下的瀏覽器能設定；`account_for` 判斷：已有密碼的一律請用原密碼登入、**不能從這裡改密碼**，電話不同、停用、姓名電話都對不上的請洽櫃台。`/register?agr=` 保留
- 開註冊頁（`/register?agr=<id>`）時自動帶入學號、姓名、電子郵件、電話、校區，課程由協議書的課程名稱判斷（2026-12-24 使用者要求「有填過的資料就自動帶入」，`register_values`）；只有簽署當下的瀏覽器帶得到，密碼仍由學生自己設定
- 自動歸入學員：姓名相同且（電子郵件或手機末 9 碼）相同、只有一位符合才自動（`link_for`、`link_all`，開學員頁、學生個人資料、協議書清單、簽署完成時比對），其他由工作人員按「歸入」
- 學員頁「協議書・權益書」卡片可上傳紙本掃描檔（`agr_files`）；已有協議書（作廢的不算）或權益書時不顯示「建立線上協議書」，上傳收成「上傳其他檔案」（同一天使用者要求「已經有協議書了就不用再新增了」），續約要另建一份時從「線上協議書」頁建立。填寫內容、簽名、檔案都用 `staff_hr` 的金鑰加密，檔案在 `instance/agreement_files/`（不進 git，`update.sh` 與每日備份都會備份，連同 `hr_key.txt`）
- **已自行註冊、等待開通的學生：簽完協議書自動合併並開通**（2026-12-26 使用者要求「AI學習系統跟選課系統之後就是一個系統了，所以不需要再另外開通」）：電子郵件相同（手機沒有不一致），或電子郵件不同但姓名、手機都相同且只有一個已註冊的帳號＝同一人，
  方案與協議書勾的 AI 科目直接合併到原本的帳號、變成已開通、用原本的密碼登入；協議書沒勾 AI 科目的也一樣開通選課系統（`_open_pending`、`_activate`），不再停在「待校區設定」。只有姓名相同、或手機不一致的不自動合併。
  後台首頁、學員審核開通、審核頁用 `agreements.pending_notes` 標出「協議書待簽署，簽完自動開通」或「請先核對」
- **方案、堂數、期間直接錄入學員資料**（同一天使用者要求「協議書會寫上方案堂數、期間、開課期間等等，就都直接錄入學生資料」，`agreement_plan.py`）：協議書頁「方案・堂數・期間」選班別 → `fill` 把課程名稱、期間、各科堂數、補課期間帶進協議書（可再改）；
  學生簽署並歸入學員後 `agreements.record` 自動加方案卡，**以協議書上寫的內容為準**：修業起訖日、各語言「共幾堂」加總（贈送的發音課：級數列照班別寫時另外加上；合計已達班別含發音課的總數時就是已經含在裡面，不再加一次，`ap.with_sound`，2026-12-30 使用者反映韓文 126 變 132；簽署前「錄入學員」那一列看得到最後的總堂數）、贈送課程堂數（內容寫雲端＝贈送雲端課）、補課結束日、開課日（記在方案備註）。
  簽署時沒有姓名、電話、信箱、學號相同的學員就直接建立學員（`make_learner`，取代「等註冊後才歸入」），有相似的由工作人員確認後歸入。
  **一份只錄入一次**（`plan_rec`）：退回重簽只更新有改的項目；學員已有同班別、期間重疊的方案時不重複加入，工作人員可按「仍要加入」。沒選班別時只認課程名稱和班別名稱完全相同，其他不猜，清單標「方案待錄入」。靠欄位名稱（`日文N5 共幾堂`、`修業開始日`…）辨認，改範本時不要改這些名稱；作廢協議書不會移除已錄入的方案
- **還沒簽協議書也可以扣課**（2026-12-28 使用者要求「學生還沒簽協議書也要可以扣課」）：待簽署的協議書選好班別後，「方案・堂數・期間」按「先錄入學員資料」（`action=early`，`_record_early`）就建立學員與方案卡，馬上可以報到扣堂；
  已有同一人的學員時歸入、不另建，只有同名等不確定的先由工作人員歸入。簽署後接續同一張方案卡（`plan_rec`），只更新有改的內容，已扣的堂數保留、不重複給堂數；簽署前改過協議書時按「依協議書更新學員方案」（填寫頁自動儲存不會直接動學員堂數）。
  還沒扣過堂可以「取消錄入・更換班別」（方案卡停用）。由協議書建立的學員，學生簽署時更正的姓名、手機、電子郵件會跟著更新（`_follow_signed`）。沒有自動錄入，是因為協議書可能只是先建立、學生最後沒報名
- **雙修的各語言期間、開課日分開寫**（2026-12-26 使用者要求「雙修的兩個語言的開課日期要分開來寫」）：班別含兩種以上語言時（`ap.plan_langs`），「方案・堂數・期間」一個語言一列填開始日、結束日；
  帶入時協議書「修業期間」下面多一段各語言的期間與開課日（`with_langs`，欄位名稱 `韓文修業開始日`、`韓文開課日`…），整份的修業期間寫最早開始日到最晚結束日，換成單一語言的班別時拿掉。
  錄入時各語言的方案卡照自己的期間（`terms` 的 `langs`、`span`）
- **雙修時整份的「自中華民國＿至＿止(共分＿期)，開課日為＿」那一行拿掉**（2026-12-26 使用者要求「上面那個自民國幾年幾月那個就拉掉，但還是要 6 個月為一期算期數」，`with_term_lines`）：期數寫在各課程那一行（空格 `韓文共分幾期`，依那個語言的修業期間每 6 個月一期，`ap.period_labels`）；整份期間由 `ap.terms` 取各語言最早開始日～最晚結束日。換回單一語言的班別時放回整份那一行（`WHOLE`）。不要把整份那一行加回雙修
- **學生簽到一半、工作人員修改了內容：學生的畫面自動換成最新版，簽過的不用重簽**（2026-12-31 使用者要求「學生簽協議書的過程中我們有改動 就再刷新一次 但簽過的不用重簽」）：
  簽署頁每 5 秒問一次 `/agreement/<代碼>/live`（工作人員停下 4 秒才換；學生正在簽名、打字時等他停下來），只換內文，已簽的名、填寫的內容、捲動位置都保留（簽名存在 sessionStorage，重新整理也還在，關掉分頁就清掉）。
  跳出「協議書內容已更新」列出每一項改前、改後（`agreements.changes`，空格、內文、貸款條款畫叉、請假選項），學生按「我已看過更新內容」（`/seen`）才能送出；不是最新版、還沒確認的，伺服器一律擋（409）。改了又改回來的不用確認。
  改前、改後、修改人、修改與確認時間加密存在 `agr_acks`，後台協議書頁「簽署過程中的內容更新」看得到；已完成簽署的不受影響、不重開。
  **之後新增會改 `agreements` 的 body、data 的程式，要把 `rev` 加一並呼叫 `edited(c, aid)`**，學生的畫面才會更新、才有修改人
- 學員資料表的「手機」標紅色「必填」（填寫頁、簽署頁；查看與列印不顯示），學生送出時檢查格式：09 開頭 10 碼或 + 開頭的國外號碼（2026-12-26 使用者要求手機必填，`PHONE_OK`）；櫃台沒填不擋，學生可以自己填
- 約定事項第 3 點「堂數制課程約定」（每週時數、堂數、補課期限幾個月）雙修時每個語言各列一行（2026-12-26 使用者要求「有兩個課程的情況要列兩個」，`with_lang_clause`，空格名稱 `韓文堂數制每週時數`…），換回單一語言的班別時回到一行
- 堂數制課程約定寫「每週＿堂課，一堂課1.5小時」（2026-12-26 使用者要求「改成每周幾堂課一堂課1.5小時」，`LESSON_HOURS`、`with_lesson_hours`）：1.5 是固定文字，「每週時數」的空格拿掉，不要加回去；辨認這一條與各語言那一行改看「堂數制每週堂數」
- 雙修的堂數制課程約定：各課程的補課期限與日期寫在「逾期恕無法辦理補課。」後面、各課程一行（2026-12-26 使用者要求「補課期間是要接在這個後面」，`with_makeup_after`；各語言那一行只寫每週幾堂課）；單一語言照舊寫在句子裡
- 信託期間自動帶入：從開課日起算一年（2026-12-26 使用者要求「信託就是帶入開課日期開始起算一年」，`ap.trust_dates`，併在 `auto_labels`：帶入班別時填、改修業期間時跟著重算、自己改過的保留；雙修從最早的開始日）
- 「6個月為1期」的分期表雙修時每個語言各一列（2026-12-26 使用者要求「如果有兩個課的話要分兩個」，`with_lang_periods`，空格名稱 `韓文第1期學費`…）：各期課程期間依各語言自己的修業期間切（`ap.period_labels(…, langs)`）；
  原本那一列改給第一個語言用（空格代號不變，填好的學費、時數留著），換回單一語言的班別時留第一列；下面的「※若同時購買2期以上課程」說明列不動。「共分幾期」仍寫整份修業期間的期數
- 填寫頁同一項資料的幾格（`data-key`）互相帶入時，**清空不帶到其他格**（2026-12-26 改日期途中欄位暫時變空白，其他幾格跟著被清掉又被自動儲存存起來）
- 約定事項第 5、6 點（2026-12-26 使用者給的文字，`with_leave_clause`、`agr_leave_clause_v1`）：第 5 點是時間制或密集班的請假制度與退費算法，第 6 點「在課程期間內請假 ☐7天至30天 ☐7天至90天」由櫃台自己勾、系統不自動勾；原本的「課程＿開課日＿～＿」三格與自動帶入已拿掉，不要加回去
- **堂數制的協議書，第 6 點「7天至30天」「7天至90天」兩格自動打叉（☒）、不能勾**（2026-12-28 使用者要求「如果是堂數制的學生這兩格都叉叉」，取代上一則的「系統不自動勾」）：`agreements.no_leave`、`ap.by_lessons`：每個語言都限堂數才算（協議書上改填的堂數優先），名稱含「密集」的、不限堂數的照舊由櫃台勾；雙修有一個語言不限堂數就不打叉。
  填寫頁改堂數存檔後即時切換；簽署時記在 `data['lx']`，以前簽署的不變。新竹版沒有這兩格
- **「課程科目內容／課程名稱」下面有一列「雲端課：共＿堂（僅限觀看雲端課程，不可用於實體課程）」**（2026-12-28 使用者要求，`with_cloud_row`、`agr_cloud_row_v1`、空格 `雲端課堂數`）：簽署後錄入方案卡的 `gift_cloud`（只有看雲端課程能扣），贈送課程內容寫「雲端」的堂數相加、一般贈課分開。填的是堂數不是單元數（日韓文一個單元扣 2 堂）。新竹版沒有這張表，等使用者決定要不要加
- 「關於補課事項」的兩行「補課期間：＿～＿」2026-12-26 使用者要求拿掉（範本與尚未簽署的一起改，後面條款往前編號，`_drop_makeup`），不要加回「關於補課事項」；**補課期間的起訖日寫在約定事項第 3 點「堂數制課程約定」的「補課期限＿個月內」後面**（同一天使用者先要求放在開課日後面、「之前在系統有設定所以自動帶入，但我們還是要自己改」，看過後改成「放在這裡」，`agreements.with_makeup`；不要再放回開課日後面）：
  空格 `補課開始日`／`補課結束日`，雙修寫在那一條各語言的那一行（`韓文補課開始日`…）；範本沒有那一條時才寫在開課日後面；帶入班別時依系統規則算好（`ap.makeup_spans`，算時間的方案沒有補課期間＝空白），可以再改，錄入學員時以協議書填的補課結束日為準。
  同一個班別重新帶入、或之後改修業期間時，還是系統帶入的那一組會跟著重算，自己改過的保留（`ap.auto_labels`、`_follow_makeup`，存檔回傳 `set` 讓畫面同步）
- **各期課程期間自動帶入**（2026-12-26 使用者要求「自動用教育局的規定 6 個月為一期，依照學生上課的時間填，金額我們自己」）：帶入班別時依修業期間每 6 個月切一期（`ap.periods`，每期從開始日起算、最後一期到修業結束日；雙修用最早開始日到最晚結束日），
  填「第 N 期開始日／結束日」與「共分幾期」，沒用到的期清空；**學費與時數不帶**，由工作人員填。表格只有 6 期，超過時提示另外註明。重算與保留手改的規則同補課期間
- **各期課程期間依開課日帶入，建立後才填日期也帶**（2026-12-26 使用者要求「這個部分都要依照開課日自動帶入日期」；原本只有「原本有日期、之後再改」才重算，第一次填反而不帶）：`_follow_makeup` 在日期由空白變成有填時也帶入（只帶空白或仍是系統帶入的格子），沒選班別的也帶各期課程期間、共分幾期與信託期間（`ap.auto_labels(None, t)`）；各期從開課日起算（沒填用修業開始日，雙修用各語言的），只填開始日時結束日照班別的期間。上線前空白的由 `_fill_periods` 一次補上（`agr_period_fill_v1`）
- **堂數可手動輸入**（2026-12-26 使用者要求「堂數工作人員 KEY 在線上合約書要可以手動加入」）：「方案・堂數・期間」有堂數欄（雙修各語言一欄，空白＝依班別），帶入時寫進協議書課程表該語言的列（多列時前面照班別、差額算在最後一列，`ap.spread`，可再改）；
  「雅思口說線上一對一 20 分鐘」對到課程表模考欄的「線上口試20分鐘」那一列（`ap.SPEAK_ROW`，自動勾選、堂數寫在「次數」，錄入到同名分類的堂數池；同一天使用者要求「加入之後要在協議書可以勾選然後 KEY 堂數」）；
  課程表沒有對應列的班別或已簽署才補選班別時，記在 `plan_opt` 的 `lessons`，錄入時套用到方案卡
- **課程表最右邊的「AI學習系統模考」四欄已拿掉**（2027-01-02 使用者要求「把最右邊那些用不到的刪掉」，取代下一則，不要加回去；各校區範本與尚未簽署的一起拿掉 `without_mock_cols`，已簽署的不動）：模考看下面的「AI學習系統開通科目」表；
  雅思口說線上一對一沒有對應的列，堂數在「方案・堂數・期間」輸入（記在 `plan_opt`），協議書上由課程名稱表示。「修改內文」多了「刪除此欄」，整欄內容刪光後儲存也會自動拿掉空欄（`without_blank_cols`）。
  同一天館前範本不小心被刪掉的第一列（會話課程、N5、1 級）已補回（`with_first_row`）
- 課程表最右邊一欄是「AI學習系統模考」（2026-12-26 使用者要求「模考拉掉，這邊要變成AI學習系統的模考」，`with_ai_mock`）：多益、托福、雅思、日檢、韓檢模考＋線上口試20分鐘＋一列自填，原本的「模擬考試」「韓檢高級」不要加回去
- 「繳費總金額」自動帶入「完成註冊金額」（2026-12-26 使用者要求「這個金額要自動帶入」）：兩格是同一項資料（`data-key=total`），填寫頁填其中一格另一格跟著帶入，可再改；收費手續「分期繳納」的期數、月付金同樣帶入繳費方式填的期數、月付金（使用者要求「這個要帶入前面KEY過的」），**繳費方式的分期填的是月付金、不是總金額**（同一天使用者要求「金額改月付金，然後下面自動帶入」，`with_monthly`、`agr_monthly_v1`），下面的總金額＝月付金×期數，自己改過的不動；「一次全部繳納／分期繳納」的勾選跟著繳費方式（有勾分期＝分期繳納，只勾現金、刷卡或轉帳＝一次全部繳納，自己勾過就不再自動改）。對應在 `agreements.SAME_KEYS`，同步在 `agreement.js`；分期方式選「MOMO分期」時「貸款機構名稱」帶入 MOMO（使用者要求「貸款的部分如果前面有選MOMO就自動帶入」）
- **沒有辦理分期時消費貸款那一段自動畫叉**（2026-12-26 使用者要求「如果前面沒有跟分期相關，那貸款相關的內容都自動畫叉叉」）：繳費方式的分期與「分期繳納」都沒勾、而且勾了現金／刷卡／轉帳／一次全部繳納時（都還沒填先不畫），「分期繳納」到甲方簽章之前的貸款條款包成 `.loan.xo`（`agreements.loan_box`、`no_instal`，填寫頁即時切換，簽署頁、列印都一樣）；簽署時記在 `data['x']`，以前簽署的不畫
- **填寫頁自動儲存**（2026-12-26 使用者要求）：尚未簽署的協議書在填寫頁（`data-auto`）停下 2.5 秒自動儲存，離開頁面時用 sendBeacon 送出最後一次，斷線或網站更新中存不進去時每 5 秒自動再試；「修改內文」仍要按儲存
- **按「儲存」後跳到最上面的簽署連結**（2026-12-26 使用者要求「填完按儲存後介面跳到最上面，就可以直接複製連結」，`#agr-link`、`#agr-saved`）：只有尚未簽署的填寫頁、自己按儲存且存成功時才跳；自動儲存不跳、存不進去時留在原處
- **系統更新不能讓工作人員正在填的內容消失**（2026-12-26 使用者要求「更新之後我剛剛填的內容不要消失」）：啟動時的一次性更新會讓 `rev` 加一，更新前就開著的填寫頁（尚未簽署、只送空格內容）儲存時照樣收下（`agreement_save` 的 `stale`），送來的空白不蓋掉已存的內容；修改內文與已簽署的仍要重新整理。不要改回一律擋下。**填寫頁只送這個頁面改過的空格**（同一天：開著的舊頁面自動儲存把系統重新帶入的各期日期蓋回舊值；`agreement.js` 的 `base`、payload 帶 `changed`），沒碰的空格不會被舊畫面蓋回去，清空也照樣清空
- **補課期限有填幾個月，補課期間就照填的月數算**（2026-12-26 使用者要求「從課程結束後開始結算，自動帶入前面我填的月數」，`ap.month_spans`）：從修業結束日隔天起算那幾個月（3/31 結束、3 個月＝4/1～6/30），雙修各語言用自己的結束日與月數；改月數或修業期間會重算，沒填月數的照班別計算，日期仍可自己改
- 贈送課程「(1.5小時)」是固定文字、不是空格（2026-12-26 使用者要求「贈課1.5小時要寫死」，`GIFT_HOURS`、`with_gift_hours`）
- 課程表每一列的「(1.5小時)/共＿堂」也是固定文字（同一天使用者要求「一堂幾小時都改成1.5小時」，`with_course_hours`、`agr_course_hours_v1`），不要改回空格
- **複製給另一位學員**（2026-12-26 使用者要求「有時候學員是兩個人一起來報名，他們的合約方案除了名字學號其他都一樣」）：協議書頁最上面與最下面各有「複製內容給下一位學生」按鈕，開同一個視窗（同一天使用者要求改名、最上面也要有；`data-copy-next`、`<dialog id="copy">`、`action=copy`、`_copy`），填下一位的姓名（必填）、學號、手機、電子郵件；內文、班別（`plan_id`／`plan_opt`／`ai_opt`）與櫃台填的內容照抄，學生自己填的欄位、簽名、收據編號（`COPY_SKIP`）不抄；新的一份待簽署、有自己的連結，之後兩份各自獨立；已簽署的也能複製。唯讀人員不能用。協議書清單每一列也有「複製」按鈕，直接開同一個視窗（同一天使用者要求「移到外面可以直接按複製」，共用 `_agr_copy.html`）
- 贈送課程那一列的「☐原課程結束後開啟(最晚需課程結束1個月內開啟)」2026-12-26 使用者要求拿掉（`without_gift_after`，範本與尚未簽署的一起改 `agr_gift_after_v1`），不要加回去；「贈送課程直接開啟，原課程期限+＿個月」保留
- 立約書人（甲方）那一行：聯絡電話帶入前面的手機（同一個 `key=phone`），身分證統一編號、地址不一定要填（2026-12-26 使用者要求「連絡電話自動帶入，其他不一定要填」，`with_party_optional`）；簽名仍必填
- 退費規定最後「甲方簽章：＿」後面的「資料保護：…」另起一行（2026-12-26 使用者要求，`with_privacy_line`）
- 繳費方式有現金、刷卡、轉帳（2026-12-26 使用者要求「要加一個轉帳」，`with_transfer`）、分期，各有金額欄；分期那一行是勾選＋下拉選單「銀行分期／MOMO分期」＋期數＋金額（同一天使用者要求「可以選擇銀行或是MOMO分期（下拉式選單）」；`CHOICES` 裡的空格名稱填寫時顯示成下拉選單，資料仍是文字空格，`with_instal`）
- 建立協議書時「契約攜回審閱日」「收受契約日」自動帶入當天（2026-12-26 使用者要求「這些日期就直接帶入當天」，`TODAY_LABELS`，可再改；其他日期不帶）
- **協議書寫入 AI學習系統、簽署後自動開通**（2026-12-26 使用者要求「權益書裡面要寫入AI學習系統的部分，根據學員買的課程自動帶入科目，然後讓專員手動調整細節開通，如果合約書填完要自動開通」）：
  課程表下面有「AI學習系統開通科目」表格，**每科一列：勾選、使用期間、開通程度、開通功能，程度與功能都用勾的**（同一天使用者要求「這個部分要很詳細，每科的日期跟開到甚麼程度跟功能」「這邊用勾的」，試過文字欄不要；`with_ai_section`，空格 `AI學習系統 多益`、`…多益開始日／結束日`、`AI學習系統 韓檢｜3級`、`AI學習系統 多益｜單字庫`（`ap.ai_item`，可勾的功能 `ap.AI_FEATS` 要和 `accounts.OPTIONS` 相同）；沒有分級的科目寫「不分級」；**開通內容以協議書上勾的為準**（`ai_checked`，存檔時 `ai_opt` 跟著更新，模考回數仍在「AI學習系統開通」逐回勾）；剛勾科目時依專員調整或班別預設勾好（`ai_fill`），取消科目整列清空；各科使用期間跟著修業期間，雙修跟著那個語言；簽署、查看、列印只列有勾的科目；舊版一排勾選＋一組使用期間只剩已簽署的舊協議書有）
  **單字庫、背單字神器（日檢原本合成一格「A 單字庫與背單字神器」，同一天使用者要求分開，`split_jlpt_words`；已簽署的仍是舊名稱，`AI_FEATS_OLD` 要留著）和等級放在「開通程度」同一格**（同一天使用者要求「單字庫跟背單字神器的選項移到左邊格子」，`_AI_WORDS`）：**單字庫、背單字神器在上面一行，等級（或「不分級」）在下面一行**（同一天使用者看過後要求「這兩個要放在級數上面」，不要再對調）；「開通功能」只留模考、學發音，沒有的寫「—」。只換位置，空格代號不變（`agr_ai_cols_v2`），不要移回去。
  換成別的班別時舊班別勾的細項不沿用（清掉 `ai_opt`，同班別重新帶入則保留）；只有剛勾科目時才帶入預設，功能全部取消不會勾回來（那一科不開通）；日韓檢勾了單字庫或背單字神器卻沒勾等級時存檔自動補上班別的級數；逐回設定過的模考回數跟著勾的功能增減（`_mock_rounds`）。
  **雙修時各科的使用期間跟著那個語言的方案**（同一天使用者要求「英文的開通期間要跟方案一樣」）：英文各科（含另外加勾的英文零基礎、一般英文）跟英文的修業期間、韓檢跟韓文，改該語言的修業期間時一起跟著（`ap.ai_dates(…, every=True)`）；上線前還是整份期間的由 `_ai_span` 一次換好（`agr_ai_span_v1`，自己改過的不動）。勾選框和後面的短文字不拆行（`render` 的 `_NOWRAP`、`.nw`）。
  協議書頁「AI學習系統開通」（`#ai`，`ai_state`）：待簽署時專員可調整科目、功能、等級、模考回數（和審核頁同一組欄位與檢查 `accounts._access_from_form`，存 `agreements.ai_opt`，科目勾選同步回協議書）；沒調整過的用預設（`accounts.default_entry`：全部功能，日韓文依方案級數與較簡單的級數，對不出級數就全開）。
  **「填完」＝學生簽署完成**（不是專員存檔）：簽署時 `ai_open` 依協議書勾的科目開通（`ai_want`），帳號直接 `active`、列入管理者「待檢查」、備註與處理紀錄寫「協議書簽署後自動開通」；**只加不減**（`accounts.merge_access`），一份只自動做一次（`ai_rec`，專員之後在審核頁調整的不會被蓋回去）。
  學生沒有帳號時建立尚未設定密碼的帳號（同信箱註冊或「忘記密碼」設定密碼後可用）。只開確定是同一人的：已連結的帳號或同信箱、而且電話沒有不一致；電話不同、同信箱多個帳號、停用／示範帳號不自動開，協議書頁列出原因，專員確認後按「確認為同一人，依協議書開通」。上線前已簽署的不會回頭開通。排課選課學生端沒開放時也照樣開通
- **簽約後的開通時間**（2026-12-29 使用者要求，`exams.open_from_for`；協議書自動開通與審核頁帶入的開通日期都用它）：
  **日檢、韓檢簽完當天就能用**，等開班的期間是多送的，結束日照約定期間不縮短（韓文 15 個月、約定 3/1 開課、1/1 簽約＝1/1 就能用，用到 15 個月期滿）；
  **英文各科（多益、雅思、托福、零基礎、一般英文）從約定開課日起才能用**，已過開課日就是簽約當天；英文續約時之前的課程還沒結束的不中斷。協議書頁「AI學習系統開通」列出各科實際可使用期間。
  **排課選課簽完就能用**：方案還沒開始（`soon`）也能選課，第一次進「課程」帶到選課系統；方案開始日以前的課標「M/D 起上課」、不列為下一堂課（`begins_on`），報到照舊擋下並寫「方案 M/D 才開始」
- **紙本已簽**（2026-12-31 使用者：「有些專員會列印下來給家長簽名 要怎麼辦」，同意這個做法）：待簽署的協議書在清單「⋯」與協議書頁有「紙本已簽」（`action=paper`、`_paper`、`_agr_paper.html`），填簽名日期、上傳簽好的照片或掃描檔（**沒有檔案不能完成**，一個檔案不合格就整個不登記），
  變成「已簽署（紙本）」：`status='signed'`＋`paper_at`／`paper_by`，`signed_at` 是紙本上的日期；狀態文字用 `agr_status`。之後和線上簽署走同一套 `_after_signed`（歸入學員、錄入方案、自動開通 AI學習系統），已先錄入的不重複加堂數，線上連結不能再簽。
  簽好的檔案在 `agr_files`（`agr_id` 有值、`learner_id` 空白，加密、不列在「上傳檔案」分頁、不能從學員頁刪除），學生端看的是這些檔案；漏掉的頁可「補上漏掉的檔案」。登記有誤**只有管理者**能「改回待簽署」，原登記與檔案留底。
- 列印（`agreement_print.html`）一頁內容固定一張 A4，字級自動縮到放得下
- 改完必跑 `python tools/check_agreements.py`

## 新增學號（student_numbers.py）

2026-12-28 使用者要求「在業務專區加一個新增學號的功能」，取代專員在 LINE 記事本自己往下編號：

- 後台「業務專區 → 新增學號」`/admin/classes/student-numbers`（表 classes.db `student_numbers`）。學號＝校區代號＋固定 213＋民國年 3 碼＋月 2 碼＋本月第幾位 3 碼，例如 D21311512029；代號 `LETTERS`：A 台北、B 內湖（已停）、C 桃園、D 中壢、E 新竹、G 南崁
- **116 年 1 月起的日期自動跳學號**（2026-12-29 使用者要求「下個月開始新增學號的區域要跟我製作的原版一樣 自動跳學號」，`AUTO_FROM`，看「日期」欄位判斷，不用到時再更新）：
  全區共用一組流水號、每個月從 001 開始，儲存當下在寫入鎖裡取下一號（兩人同時新增不重號）；「本月第幾位」可以修改，代號跟著校區；日期只能選上個月～下個月，已登記的不能換月份。作廢的號碼保留。下一則「自己填」只適用 115 年 12 月以前的日期
- **學號由專員自己填**（2026-12-29 使用者要求「學號讓專員自己填」，**取代系統自動編號**，不要改回）：檢查格式、代號與校區、年月與日期相符、沒有重複（全區共用同一組流水號，不分校區；作廢的號碼保留）。欄位旁提示「12 月已編到 N」（`next_seq`－1，`FLOOR`、`JUMP` 只影響這個提示）
- **這一頁先填好資料，直接帶入協議書**（同一天使用者要求「在這個介面先設定填多一點資料 可以直接帶到協議書裡面」）：學員（手機、電子郵件、公司學校、科系、年級、地址、家長）、課程（班別、期間、堂數，雙修分語言；保證分數、雲端課、贈送課程）、費用（付款方式、分期期數、月付金、收據編號）。
  按「新增並建立協議書」就建立並開到那一份（範本照校區），也可「僅新增學號」之後再建立。欄位對應在 `PERSON`／`COURSE`／`MONEY`（協議書的空格名稱）與 `values_for`；班別走 `agreements._plan_action`。另外填的資料（含身分證字號）加密存在 `info`
- **手機不必填**（2026-12-31 使用者要求「手機不用填」，取代 12-29 的「手機標必填」，不要改回）：收在「其他學員資料」，有填才檢查格式。學生在線上簽署頁仍要填自己的手機（12-26 使用者要求），會補進學員資料；
  紙本已簽不檢查手機，沒填的學員資料就沒有電話。比對是不是同一人時空白的手機一律不算相同；協議書沒有電話、同信箱的帳號姓名又不同時，不自動開通、由專員確認（兄弟姊妹共用家長信箱）
- **權益書要人工填的內容全部在這一頁填完**（2026-12-29 使用者要求「就是基本上從這裡填完權益書需要填的內容這樣」，取代「身分證字號不在這裡填」）：其餘空格列在 `MORE`、`TERM`、`FEES`（雙修各語言一份），
  畫面只顯示所選校區範本有的格子（`labels_of`）；建立協議書、帶入班別後由 `finish` 再帶一次。課程表、AI學習系統、各期與補課日期照舊依班別自動帶入，簽名與簽署日期由學生完成。
  **範本新增空格時要加進 `MORE`**（檢查程式會逐校比對有沒有漏）
  **學員區的選填欄位平常收合**（同一天使用者要求「這裡用收縮的」）：「其他學員資料」（出生年月日、電子郵件、身分證字號、地址、家長…）點一下才展開，標題寫「已填 N 項」（滑鼠停留看得到是哪些），格式不對時自動展開；必填的一直看得到。不要改回全部攤開。
  **收合標題橫向排在同一列**（同一天使用者要求「橫向擺放 不要垂直」，`.sn-folds`，課程區也一樣），點開的內容在標題列下面用整個寬度顯示，不要改回一個標題一列
  「如何得知驅勢」也收在這裡，「未到班上課傳簡訊告知家長」放在「法定代理人（未滿 18 歲填寫）」裡（同一天使用者要求）。
  課程區除了班別與期間、堂數、學費，其他也依性質分組收合（同一天使用者要求「同性質的選項一起收起來」，`COURSE_GROUPS`）：贈送課程、時間制・補課・請假（選了時間制、密集班、不限堂數的班別自動展開）、課程科目・時數・教室（新竹版才有）、其他課程資料；新增課程欄位要放進其中一組
  費用區同樣做法（同一天使用者要求「這裡也是同理」，`MONEY_GROUPS`）：實收費用、專員、備註・來源直接顯示，其他收成繳費資料、分期資料（付款方式選分期才出現並自動展開）、退費・贈品
- **填完這一頁，協議書由工作人員填的內容就完成**（2027-01-02 使用者要求）：送出按鈕上面即時列出「協議書尚缺 N 項」，點了直接到那一格（收合的自動展開，小組標題寫待填幾項）；缺的也可以先建立，建立後的訊息再列一次。
  判斷在 `student_numbers.missing`（表單 `action=check`，不存檔）：依校區範本、班別（堂數制／時間制、雙修各語言、共幾期）與付款方式，用不到的不列；選填的（保證分數、贈課、插班日、贈品、新竹的雜費・講義費等）不列。範本新增工作人員必填的空格時要加進去。
  自動帶入：補課期限幾個月（沒填＝依班別）、一次繳納期限（沒填＝登記日期）、新竹版每週時數兩處只填一處；新竹版繳費方式加了「轉帳」（`with_transfer_hc`）。
  **各期學費、時數依期數平均自動帶入**（同一天使用者要求，取代「金額我們自己」；`student_numbers.split`，協議書頁另外選班別時不帶）：欄位空白＝平均，欄位裡先寫出數字，自己填了某一期其他期平均分剩下的。
  學費總額＝實收費用合計，除不盡時前面幾期多 1 元、合計等於總額，雙修兩個語言每一期金額相同；時數＝協議書課程表的總堂數（不含贈送的發音課）× 1.5，每期都是整數堂，不限堂數的由工作人員填
- 可修改學號：尚未簽署的協議書一起改；已簽署、或學號已用於學員資料的不能改。已建立協議書後不能改校區，其他資料到協議書上改
- 「方案簡稱」欄位拿掉（2026-12-29 使用者看欄位說「這個可以不用」），不要加回去：LINE 那一行的方案用班別名稱，沒選班別就省略；以前填的簡稱保留
- 「複製這一行」的格式照使用者的例子（`D21311512029 姓名 kor 189小時 momo 36100 現金313`，`line_of`），清單與剛建立的協議書頁上方都有
- 協議書建立表單的「選擇學員」列出還沒有協議書的學號（`pickable`，只列自己校區、作廢的不列），選了帶入姓名、校區、學號與填過的資料；可看的校區同線上協議書（`agreements.my_campuses`）
- **各入口帶入的內容一致**（2026-12-30 使用者反映「我在新增學中填寫的資訊沒有全部帶入到協議書」）：「新增並建立協議書」、協議書頁「選擇學員」、自行填寫（姓名、手機、校區和某一筆學號相同）、從學員頁建立（學號、姓名、校區相同），都帶入新增學號時填的資料（`find`）。
  從學員頁建立時另外帶入學員的方案（`agreements.learner_plan`、`learner_values`）：班別、期間、堂數、雙修各語言、贈課、贈送雲端課、單獨設定的補課期限、專員，走 `_plan_action` 同一套；有好幾個方案取最近加入的並提醒。沒選班別就建立時提醒，之後選班別會補上先前填的程度、每週堂數（`fill_rows`）。
  協議書上沒有欄位的「時數／堂數、備註」（新竹版以外也沒有「專員」）顯示在協議書頁上方，不印在協議書上。建立協議書後在這一頁改姓名、費用、專員，尚未簽署的協議書跟著換；工作人員在協議書上另外改過的格子不蓋掉（`_carry`），已簽署的完全不動
- 改完必跑 `python tools/check_student_numbers.py`

## 訪客建檔・P+ 紀錄（選單合併）

2026-12-31 使用者看選單上的「訪客建檔」「P+ 紀錄」要求「合併」：「業務專區」只有一項「訪客建檔・P+ 紀錄」，進去先是訪客建檔，上方分頁（`templates/classes/_visit_tabs.html`）切換兩邊；
不要改回選單兩項。兩個網址、資料表、欄位、權限都沒變，資料不合在一起（訪客還不是學員，P+ 一定要選現有學員）。改完兩支檢查（`check_visitors.py`、`check_pplus.py`）都要跑

**右上角只有一顆「新增」，按了先選要建立「訪客」還是「P+ 紀錄」**（同一天使用者看「新增訪客」按鈕要求「改成新增 選要建立哪種」，`templates/classes/_visit_new.html`，兩個分頁共用）：
選目前這一頁的直接開表單，選另一種換到那一頁並自動開表單（網址 `#new`）

## 訪客建檔（visitors.py）

2026-12-29 使用者要求「業務專區加入一個訪客建檔 姓名電話 詢問的課程 服務專員」：

- 後台「業務專區 → 訪客建檔・P+ 紀錄 → 訪客建檔」`/admin/classes/visitors`（表 classes.db `visitors`）。右上「新增」選「訪客」才開視窗，修改用同一個視窗；清單可搜尋姓名、電話，篩選課程、專員、校區
- 欄位只有姓名、電話、詢問的課程（可複選，官網課程＋「其他／尚未確定」）、服務專員、校區、備註（選填、可多行，2026-12-29 使用者要求）；建檔日期自動記錄。校區預設帶入登入者的任職校區，選單只列帳號看得到的校區
- **服務專員直接填空**（和 P+ 紀錄相同；2026-12-29 使用者要求「服務專員不要下拉式 直接填空」）：一般文字欄位、必填，新增時是空的，修改時帶出原本的名字。不要加下拉選單或建議名單（datalist、`<select>` 都試過）；清單上方的專員篩選照舊是選單
- 看得到哪些校區同線上協議書（`agreements.my_campuses`），唯讀人員只能看、教師看不到。和官網訪客自己填的「官網諮詢名單」（leads.db）分開
- 改完必跑 `python tools/check_visitors.py`

## P+ 紀錄（pplus.py）

2026-12-29 使用者要求「加入一個P+紀錄 對象是已經是學員的學生」（使用者確認：P+ 是現有學員續報或加購的洽談紀錄）：

- 後台「業務專區 → 訪客建檔・P+ 紀錄 → P+ 紀錄」`/admin/classes/pplus`（表 classes.db `pplus_records`），版面同訪客建檔。只能搜尋並選擇現有學員，姓名、學號、電話讀學員資料（之後修改學員資料會跟著更新），另填詢問的課程（可複選）與服務專員，日期自動記錄
- **校區、備註**（同一天使用者要求「還要校區跟備註欄」）：校區是這次洽談的校區，選學員後先帶入學員的校區、可改成任何校區，只影響這筆紀錄與校區篩選，不改學員資料；加欄位前的紀錄是空白，照學員的校區顯示。備註選填、可多行，只有後台看得到
- 誰看得到一律依**學員的校區**（同訪客建檔的權限，以前內湖校的學員每個校區都看得到），紀錄改成別的校區也不變；修改時不能換學員，選錯要刪除重建
- **P+ 紀錄顯示在後台學員頁的「學員服務紀錄」方塊，學生看不到**（2026-12-31 使用者要求「P+紀錄到學員個人資訊 學員服務紀錄」「學生看不到」）：`pplus.of_learner` 直接讀同一份資料，**不要複製成兩份**，修改、刪除仍在 P+ 紀錄頁；
  舊系統搬來的服務紀錄（`old_logs`）列在下面。學生端任何頁面、資料、LINE 都不能出現 P+ 紀錄，`check_pplus.py` 會用學生身分逐頁檢查
- 改完必跑 `python tools/check_pplus.py`

## 優惠活動（promos.py）

2026-12-31 使用者給週年慶優惠的 PDF，要求「優化排版 然後加入業務專區 變成可更改內文」：

- 後台「業務專區 → 優惠活動」`/admin/classes/promos`（表 classes.db `promos`、`promo_history`）：給專員報價用，所有校區看同一份；一個活動分成幾個區塊（標題＋內文），電腦兩欄、手機一欄，可列印（一張 A4）。有兩個以上活動時上方出現分頁
- **優惠內容標明禁止外傳，而 repo 是公開的：折扣、金額不要寫進程式、檢查程式、commit 或 PR**，只存在主機的資料庫。第一次由 `tools/import_promo.py`（標準輸入讀 JSON，`--apply` 才寫入）放進去，之後都在後台修改
- 只有管理者能修改（「修改內文」直接在版面上打字，`static/promos.js`）；工作人員、唯讀人員只能看，教師看不到。`<i>` 代表紅字；內文存檔一律經過 `promos.clean` 白名單
- 每次儲存前的版本留最近 50 份，「⋯ → 修改紀錄」可還原；下一檔活動用「複製成新活動」再改
- 改完必跑 `python tools/check_promos.py`

## 課表匯出列印（業務專區）

2026-12-29 使用者要求「在業務專區加入各校課表匯出列印區」：

- 後台「業務專區 → 課表匯出列印」`/admin/classes/sales-timetable`（`classes.sales_timetable`，樣板 `sales_timetable.html`）：上方選月份，下面直接預覽印出來的 A4 月課表，按「列印」「下載 PDF」「下載 Excel」
- **校區也是篩選條件**（同一天使用者要求「這裡學校也用成篩選」，不要改回上方一排校區分頁）：可複選（含線上課），沒選＝全部；**一校一張 A4、Excel 一校一張工作表**，標題都寫校區，沒有符合課程的校區不印空白的一張。
  網址的 `branch` 可重複（`_sheet_branches`、`_picked_pages`），列印樣板用 `pages` 一次畫好幾張（`.a4`）；帳號限定校區的剛打開先選那個校區
- 和課表管理的月課表共用同一個列印版面（`month_print.html`、`_month_view`）與 Excel（`month_export`），不要另做一套；會議 ID、密碼、上課連結不顯示
- 可以篩選（同一天使用者要求「要可以篩查 只匯出指定的課程」「還有時間」「跟程度」）：科目（依語言分組）、程度、星期、時段、指定課程，都可複選、各項同時符合，沒選＝全部；**有勾選課程時，勾了哪幾門就印哪幾門**，科目、程度、星期、時段只用來找課、不擋已勾的（2026-12-30 使用者勾了 11 門、程度還選著 5 級，只印出 2 門，`filter_sheet`）；預覽、列印、PDF、Excel 只出現選到的課。
  條件都在網址（`branch`、`s`、`lv`、`wd`、`tp`、`c`，`classes.SHEET_FILTERS`），換月份全部保留；只選幾門課時列高有上限，不撐滿整張 A4
- **篩選後的課合成一張**（2026-12-30 使用者勾了 8 門課只看到 2 門，反映「怪怪的不會跑出來」「桃園兩個校區課表都出不來」）：只要有篩選或勾選課程，不管選哪些校區（含線上課）都合併、不依校區分張（同一天使用者要求「勾起來的要合併成一張」）；一張 A4 最多 30 門（`classes.MERGE_MAX`），超過才接續下一張，Excel 一律一張工作表（`_merge_pages`、`_split_page`），
  同一門課只列一次、教室欄寫校區；完全沒篩選時照舊一校一張。預覽好幾張時每張只留到內容結束，不要改回隔著一大片空白。
  換校區時已勾的課程跟著換（`follow`：加選校區＝該校符合條件的課一起勾，取消校區＝取消只在那裡的課）；某校區沒有符合的課會寫在門數旁邊，全部沒有時可按「顯示這些校區的全部課程」
- 給業務用：每個校區都能看，只能看與匯出、不能改；老師簽到表、錄影簽名表留在課表管理。唯讀人員可用，教師不能用。在這裡切換校區、月份不影響課表管理記住的位置
- 改完必跑 `python tools/check_sales_timetable.py`

## 打卡區（staff_hr.py）

2026-12 使用者要求打卡區做在後台裡。**後台首頁 `/admin`（`templates/admin/hub.html`）是今日總覽**（2026-12-15 使用者說原本三個區塊入口卡片「首頁內容無意義」，入口都在側邊選單）：我的今日（打卡狀態、今天的班、前往打卡）、待辦事項（公告待簽名、請假／排班待審核、學生待校區設定／待管理者核准、工作人員待開通、諮詢名單尚未聯絡、學員請假待審核，只列有件數的、點了直接去處理）、今日員工打卡（打卡區管理者）、今日課程（看得到排課選課的人；堂數、報到人次、接下來的課，點了進點名）；教師帳號的待辦換成「上傳課程講義」。資料在 `admin.home()`，新增需要處理的事項時加進 `todos`
  - **排版**（2026-12-29 使用者說「首頁排版好醜」）：由上到下是「我的今日」一橫條、等待開通的學生、左右兩欄（左：待辦事項；右：今日課程＋今日員工打卡），兩欄等高、不留空白；標題與內容左緣對齊，學生狀態用固定欄寬的圓點加文字，待辦件數是靠右的紅底白字圓圈（使用者要求「數字要紅色圈圈」），不用橢圓底
  - **字精簡、只留重點**（同一天使用者要求）：不放說明句；方案或課程超過兩項寫「第一項 等 N 項」，狀態只寫「可以開通／待簽協議書／協議書待核對／查無方案」，完整內容放在滑鼠提示與審核頁；待辦名稱約 10 字以內；今日課程只列開始時間、課名、老師、報到人數。新增待辦照這個長度寫
  - **手機版一個畫面看完**（同一天使用者要求「手機介面整體都要小 要一個畫面能看到所有資訊」）：字級 12.5～15、一筆一行、待辦排兩欄、打卡按鈕在右邊；等待開通與今日課程各列前 3 筆（標題有總數，其餘點「查看全部」「課程報到」）。改版時用 390×664 截圖，不能需要往下捲
  - **字不要塞滿**（同一天使用者看過一個畫面的版本說「字看起來太滿很不舒服」）：手機每列只留兩、三樣（姓名＋狀態、待辦項目＋件數、開始時間＋課名＋人數），校區、方案、老師、報到總數只在電腦版顯示；手機的列與列之間用留白、不畫線，標題不放圖示、連結只留「›」；
    列上的字用一般粗細，粗體只給標題與件數。待辦名稱顯示時省略「待…」（`label` 照舊寫完整，放在滑鼠提示），課程只寫開始時間。要加資訊時先想能不能放到點進去的那一頁
  - **和學生端同一套風格**（2026-12-30 使用者要求「這裡跟學生端統一」，取代上面的一橫條與左右兩欄）：由上到下是打卡狀態（紫色主視覺 `.sa-next`）、等待開通的學生（白底一列一位、姓名字頭像）、待辦（圓形圖示 `.sa-zone`，件數照舊是紅色圓圈）、今日課程（彩色課程卡 `.wk-c`，手機左右滑）、今日員工打卡（四個色塊 `.me-num`）。
    直接用 `static/classes.css` 的學生端樣式，學生端改版會跟著變，不要在 `hub.html` 另外複製一份；手機一個畫面看完、字不要塞滿照舊

- 網址 `/admin/hr`，樣板 `templates/hr/`；資料在 **`instance/hr.db`（不進 git，每日備份與 `deploy/update.sh` 都會備份）**
- **建檔**（`/onboarding`）：第一次進打卡區一定要先填，依勞基法第 7 條工人名卡：姓名、性別、出生日期、身分證字號（檢查碼）、手機、地址、緊急聯絡人、到職日期、任職校區、身分證正反面照片；
  **最高學歷、學校科系正職與兼職（PT）都要填**（2026-12-09 使用者要求「都要填學歷」，原本兼職不用）；畢業證書照片只有正職有。之後本人可以在「我的資料」更新
- **證件照片：新進員工必傳、現職員工免傳**（2026-12-09 使用者先要求拿掉上傳，同一天依公告改成：新進員工必須上傳身分證正反面（正職另加畢業證書）才能完成建檔，現職員工免上傳）：`staff_hr.PHOTO_UPLOAD = True`，`NEW_HIRE_FROM = '2026-12-10'`，到職日期在這天（含）以後＝新進員工（`is_new_hire`、`required_files(emp_type, start_date)`）；**同一天使用者再改：新進員工上傳證件也不是必填**（`PHOTO_REQUIRED = False`，誰都可以不傳、想傳可以傳；改回 True 才恢復新進員工必傳）；**到職日期不必填**（2026-12-09 使用者要求）：沒填＝當現職員工、免上傳，特休填了才算；表單依填的到職日期即時切換必填，現職員工也可以自願上傳。`PHOTO_UPLOAD = False` 會完全不收照片
- **2026-12-10 使用者要求「身分證跟畢業證書上傳這些都拉掉」**：`PHOTO_UPLOAD = False`，建檔不再收任何證件照片（上面新進員工上傳的說明目前不適用；已上傳的管理者照樣看得到），不要再打開，除非使用者要求
- **下班打卡只看定位**（2026-12-09 上線當晚全體下不了班）：手機綁定、辦公室網路只檢查上班打卡；下班的確認不用瀏覽器 `confirm()`（LINE 等內建瀏覽器會當成取消、按了沒反應），改成按鈕再按一次。當晚 9 台辦公室電腦全部移除（位址多數對不上），要重設時一個校區一台、先用 `/admin/hr/myip` 比對位址
- **個資**：身分證字號與證件照片用 Fernet 加密（`cryptography` 套件，金鑰 `instance/hr_key.txt`，不進 git、**金鑰掉了照片就打不開，主機備份要一起留**），照片存在 `instance/hr_files/`（不進 git），
  **只有打卡區管理者能看**（`/manage/file/<id>`，每次看都記操作紀錄、no-store）
- **員工畫面／管理者畫面切換**：2026-12-15 改成後台側邊選單後拿掉（員工打卡、打卡管理兩組都在側邊選單，見「管理員後台」）
- **打卡區管理者**：擁有者與帳號 `admin`（`HR_FULL_ACCOUNTS`，2026-12 使用者要求「admin 帳號有全部權限」）一定是，也都能指定別人；其他人由**擁有者**在「校區與設定」指定（帳號的 `hr_admin`，沒設定時 `DEFAULT_HR_ADMINS`＝felicity.e）。使用者說還有一位管理者還沒註冊：他先自己申請工作人員帳號、在帳號管理開通後，擁有者再按「設為打卡區管理者」
- **GPS 打卡**（`/clock`，JSON＋`X-CSRF` 標頭）：上下班都要在任職校區 `radius`（預設 150 公尺，定位誤差最多抵 50 公尺；誤差超過 300 公尺不收）內；休息開始／結束不用定位，工時＝上班到下班扣休息。
  校區座標 `CAMPUS_COORDS` 是 2026-12 用 Google 地圖查 `site_info.json` 地址得到的，管理者可在「校區與設定」改座標、範圍或「用我現在的位置」。唯讀人員也能打卡（打卡區不套唯讀規則）。按上班／下班打卡時瀏覽器會自動跳出允許位置的詢問；**按過「不允許」之後瀏覽器不會再問、網站也沒辦法強迫它問**，所以被拒絕時打卡頁依手機種類（iPhone、Android、LINE／FB 內建瀏覽器、電腦）顯示怎麼重新允許（`home.html` 的 `geoHelp()`，2026-12 使用者要求）。**用電腦開打卡頁**（電腦沒有 GPS、定位常差好幾公里，打卡通常失敗）：按鈕上方顯示橘框「請用個人手機打卡」，電腦上定位失敗或上下班打卡被擋時訊息也加一句請改用手機（`home.html` 的 `isPC`，看 User-Agent，iPad 偽裝成 Mac 的算手機；2026-12 使用者要求）
- **僅限個人手機打卡**（2026-12-09 使用者決定「綁定個人手機＋擋電腦」）：開關在「校區與設定」（hr.db `settings` 的 `device_lock`，預設開）。上下班打卡時 `device_check`：電腦（User-Agent 不是手機）一律擋下；每位員工第一次打卡成功的手機瀏覽器綁定為打卡手機（長期 cookie `hr_dev`，`devices` 表只存雜湊），之後只能用那支手機、同一個瀏覽器；同一支手機不能綁兩個人（防代打卡）。換手機、清過瀏覽器資料由打卡區管理者在設定頁「重設綁定」。休息開始／結束不檢查。測試用 `clock(…, ua=PHONE_UA)`
- **打卡網路標示**（2026-12-10 使用者要求「一定要連到任意 Wi-Fi」，討論後決定「不擋，只標示給管理者」）：打卡頁把瀏覽器的連線種類（`navigator.connection.type`，只有 Android Chrome 有，iPhone 讀不到）跟上下班打卡一起送，存在 `shifts.start_net`／`end_net`（`net_kind`：wifi、cellular、other、空白＝無法判斷）；即時打卡狀態標「疑似行動網路」，工時日曆明細（只有管理者）顯示「打卡網路」。**不會擋打卡**，不要改成擋，除非使用者要求
- **辦公室網路驗證**（2026-12 主管要求「進到辦公室才能打卡」，使用者決定「連著辦公室網路＋定位都要符合」）：網頁讀不到 Wi-Fi 名稱，改看連線進來的對外 IP（Caddy 放進 `Cf-Connecting-Ip`，`admin.client_ip()`）。管理者人在校區、連著辦公室 Wi-Fi，在「校區與設定」按「登記我現在連的網路」（hr.db 的 `campus_networks`，一個校區可登記多個、可移除）；校區有登記就要符合其中一個才能上下班打卡（`check_network`，IPv4 完全一樣、IPv6 同一個 /64），沒登記的校區照舊只看定位；休息開始／結束不檢查。打卡紀錄存 `shifts.start_ip`／`end_ip`，打卡頁顯示「已連上／沒有連上辦公室網路」。**2026-12-09 使用者決定放寬**（辦公室是浮動 IP，隔天位址就換、大家打不了卡）：位址對不上但定位在校區範圍內照樣可以打卡，新位址自動記成該校區的網路（`remember_network`，標「自動記下」、每校區最多留 10 個），主要靠定位把關；不要改回「位址不符就擋」，除非使用者要求。**辦公室電腦**（`staff_hr.OFFICE_PC_ENABLED`，開著；**設定連結**：使用者要求「簡單的方法設定電腦」，設定頁每個校區有一條可複製的連結 `/admin/hr/office/setup/<簽章>`（7 天有效、不用登入），傳給校區同事在辦公室電腦點開、按一個按鈕就設好；GET 只顯示確認、POST 才設定。同一天加的選用功能，給堅持「以網路為準」的校區）：管理者在校區一台不會帶走的電腦上，到「校區與設定」按「把這台電腦設成某校區的辦公室電腦」（hr.db 的 `campus_beacons`，那個瀏覽器存長期 cookie `hr_office`，資料庫只存雜湊），之後那台電腦每次開網站就自動回報現在的對外位址（`beacon_ping`，`/admin/hr/office` 頁面開著每 3 分鐘回報一次）；**有設辦公室電腦的校區不放寬**：要和辦公室電腦或登記的網路同一個位址才能上下班打卡，沒設的校區照舊放寬。**提示文字不要叫員工關行動網路**（連上 Wi-Fi 就走 Wi-Fi，2026-12 使用者要求「可以不關這兩個嗎」）；VPN 教他們把 www.tlc.tw 設成排除、iCloud 私密轉送只在辦公室網路關「限制 IP 位址追蹤」。**手動登記**（2026-12 使用者要求，不用管理者親自跑每個校區；網頁讀不到 Wi-Fi 名稱，所以不能用名稱／密碼判斷）：校區同事連著 Wi-Fi 打開 `/admin/hr/myip`（查我的網路位址，**不用登入**（使用者要求）、可複製；登入的工作人員才會看到「已登記的某某校區網路」），傳給管理者貼進設定頁該校區的「手動輸入」（只收公開 IP，192.168 這類內部位址擋掉）
- **一個員工可以在多個校區打卡**（2026-12-09 使用者要求「有時候在台北有時候在桃園，兩個校區都能打卡」）：管理者在員工資料「任職」下面勾「其他可打卡校區」（`profiles.extra_campuses`，JSON 陣列；員工自己存資料不會改到）。上下班打卡時定位符合哪一個就算在那個校區（`staff_hr.staff_campuses`、`locate_campus`，打卡紀錄的 `campus` 記那個校區），辦公室網路也照那個校區檢查；下班優先看上班打卡的校區。打卡頁地圖畫出每個校區、對準離你最近的那個；員工列表與即時打卡狀態列出全部校區（上班中顯示現在所在的校區）
- **打卡地圖**（2026-12 使用者要求「打卡的時候要出現地圖，加上打卡時所定位的位置」）：打卡頁有地圖，標出校區打卡範圍（虛線圓）、你現在的位置（藍點＋定位誤差圈，進頁面就開始定位）、今天上班／下班打卡的位置，下面寫離校區幾公尺、在不在範圍內；工時日曆點開某天的明細也有當天打卡位置的地圖。用 Leaflet（放在 `static/vendor/leaflet/`，BSD 授權）＋OpenStreetMap 圖資，共用 `static/hr_map.js`，點的資料由 `staff_hr.shift_points()` 產生。地圖出錯也不能影響打卡（`try`）
- **即時打卡狀態**（2026-12 使用者要求「管理者要看到員工即時打卡狀態以及休息時間」）：「員工與工時」頁最上面，今天每位建檔員工一列：狀態（休息中／上班中／還沒打卡／還沒到上班時間／已下班／今天請假／今天沒排班，照這個順序排）、今天的班、上下班打卡時間、每一段休息的起訖與分鐘數、休息合計、已扣休息的工時；上方有各狀態人數。`staff_hr.live_board()`，樣板 `_live.html`，頁面每 30 秒抓 `/manage/live` 換掉那一塊（只有打卡區管理者能看）；跨夜還沒下班的班也算進來
- **員工與工時列表可篩選校區、身分**（2026-12-12 使用者要求）：列表上方兩個下拉選單（`?campus=`、`?type=full|part`，選了立即送出、換月份保留），校區含「其他可打卡校區」；有篩選時尚未建檔的帳號不列。即時打卡狀態不受篩選影響
- **工時日曆**（`/calendar`）：一個月一格一天，綠色數字是實際工時、灰色小字是排班；管理者可以看每個人並修正打卡（忘記下班打卡等，要寫原因）
  **已下班打卡的日期同時顯示「排班」與「打卡」兩組時間**（2027-01-02 使用者要求「要顯示原排班時間跟實際打卡時間」）：沒有排班寫「未排班」、排休寫「排休」，同一天打卡兩段各一行，跨夜標「次日」，手機也要看得到；尚未下班打卡的照舊只標「上班中」。點開的明細也有原排班，尚未公布的月份不顯示排班
- **管理者手動調整上班時間**（2026-12 使用者要求「管理者可以手動調整員工上班時間」）：①工時日曆（看某位員工時）點任何一天：已有的打卡紀錄可以改上下班時間、休息分鐘數（換成一段休息）、刪除，**一定要寫原因**；沒有紀錄的日子可以「補登一段上班」（`/shift/new`：上下班、休息、原因必填，不能和已有紀錄重疊、不能登記未來），補登的沒有定位、標「管理者補登」。②排班審核每個人有「調整班表」（`/manage/schedule/<帳號>`）：直接改某一天的班／請假或固定班表，存檔就是核准狀態（`review_note`＝管理者直接調整），同一天或固定班表還在等審核的申請一併結案。都記操作紀錄
  **帳號 `admin` 自己的打卡不顯示更改標示**（2027-01-02 使用者要求「admin這個帳號的打卡如果時間有更改紀錄一律不顯示」）：`staff_hr.HIDE_EDIT_MARKS`，工時日曆不標「管理者修正／補登」、原因與修改人，即時打卡狀態不標「補登」；只是不顯示，`shifts` 的 `note`／`edited_by` 與操作紀錄照樣保留，其他員工照常標示
- **點方塊直接改某一天**（2026-12 使用者要求「管理者要可以直接按這些方塊改內容」）：排班審核的大家班表、調整班表頁的兩週班表，管理者點任何一天跳出修改視窗（`_week.html` 的 `dated_weeks(…, edit_user, edit_name)`＋頁面放一次 `day_editor()`，手機從下方滑出）：改班／加班／請假／恢復照固定班表（`day_type=reset`：那天核准的改動標 `cancelled`、留紀錄），送到 `/manage/schedule/<帳號>`，改完由 `next`（只收 `/admin/hr/` 開頭）回到原本那頁、捲到那個人。員工自己的排班頁不能點
- **加班**（2026-12 使用者例子「原本只上二三四、主管叫我星期六加班」，選了標成「加班」而不是「改班」，月底好算）：管理者在「調整班表」改某一天時「這一天是」選改班／加班／請假；加班時數由程式算（那天排的時數－固定班表那天的時數，休假日整段都算，`overtime_hours`），存在 `schedules.overtime`、`ot_hours`；排班表藍框「加班 Nh」、工時日曆藍色標籤、員工工時列表「本月加班」欄（`overtime_month`）。沒有比固定班表多的時段不算加班，會請管理者改選「改班」
- **手機版**（640px 以下，2026-12 使用者要求「切換到手機介面要符合手機介面的設計」）：員工選單是固定在畫面最下面的分頁列（打卡、公告、日曆、排班、我的；`z-index` 要高過 Leaflet 地圖的 1000），管理選單四格圖示在上、短名稱（`.t-l`／`.t-s`），表單送出鈕整排 48px 高。工時日曆的標籤 class 是 `.ctag`（`.lv` 會撞到學生頁樣式）。改畫面用 390px 寬截圖檢查
- **公告**：管理者發布（`/manage/announcements`），員工要手寫簽名（canvas PNG）確認；管理者看得到誰簽了、誰還沒簽
- **員工自己改班表直接生效**（2026-12-09 使用者決定，`staff_hr.SELF_SCHEDULE = True`）：固定班表、長期更改、單日改班送出就是核准狀態（`reviewed_by`＝本人、`review_note`＝員工自行修改），管理者照樣收到通知信、可以事後調整；**請假（有假別）仍要管理者審核**。下面「要申請、管理者審核」的說明只適用請假，或把開關改回 False 時
- **排班表（校區共用）**（2026-12-10 使用者要求「台北校做一個排班表，員工、管理者都能看，大家都可以直接改，可以排好幾個月」「加入誰上班、大家都看得到」「可以設定哪天公司放假不排班」）：`/admin/hr/roster`（`roster.html`，員工選單「排班表」），目前只開台北（`staff_hr.ROSTER_CAMPUSES`，其他校區要用就加代號）。一個月一張表：一人一列、一天一格（上班時間／休／請假／放假），最上面列出今日上班的人，最下面是每天上班人數；可切換月份，排到 `ROSTER_MONTHS`（12）個月後。該校區建檔員工與打卡區管理者都能看、都能改：點多格（可跨人）→ 下方設定「設為上班（時間）／設為休假／恢復固定班表」，直接生效（寫成 `schedules` 的單日改班，`review_note`＝排班表修改，和固定班表一樣就不另存）；已核准的請假、過去的日子（管理者可改當月）不能在這裡改。**公司放假日**：點上方日期設定（hr.db 的 `closures`，可填原因、再點可取消），任職該校區的人那天 `schedule_for_day` 回 `closed`、不排班。都記操作紀錄
  **管理者確認公布後，工作人員才看得到**（2026-12-29 使用者要求「這個排班表等管理者確定上傳之後 其他工作人員才看的到」，取代上面管理者的修改「直接生效」）：每個校區每個月分開公布（hr.db `roster_pubs`）。
  **排班表在「打卡管理」，員工看班表在「我的排班」**（2026-12-29 使用者要求「排班表移到打卡管理 我的排班變成員工可以看到的日曆式班表」，取代下面「排班表在員工選單」與「我的排班直接是整個校區的排班表」）：
  排班表頁（`/admin/hr/roster`）只給打卡區管理者排班、公布；工作人員開舊連結自動帶到 `/admin/hr/schedule?who=all` 的同一個月（送出修改仍用原網址）。
  「我的排班」最上面是整個月的日曆（`_week.html` 的 `month_cal`），預設「我的班」，有排班表的校區可切換「全校區」（`who=all`，工作人員照舊可以修改已公布的月份、匯出、列印）；尚未公布的月份註明「尚未公布」。
  管理者在「我的排班」看到的也是公布後的內容、只能看（`roster_view(…, public=True)`）。請假／改班、固定班表、申請紀錄在日曆下面
  打卡區管理者在排班表（月曆、表格、放假日）的修改先存成草稿（`roster_drafts`、`roster_draft_closures`），按「確認公布」（`action=publish`、`roster_publish`）才寫進 `schedules`／`closures`；公布後再改，工作人員先看到上次公布的版本，按「公布修改」才更新，也可「捨棄未公布的修改」。
  `schedules` 永遠是已生效的班表，打卡、工時、即時打卡狀態、加班不用知道草稿。尚未公布的月份，工作人員在排班表、我的排班、匯出、工時日曆、打卡區首頁、後台首頁都看不到（`roster_hidden`、`my_schedule_for_day`；內容在伺服器端就不送出），也不能修改；已公布的月份工作人員照舊可以直接改，管理者有草稿的那一格除外。
  上線當月（含）以前視為已公布（settings `roster_pub_base`）。「調整班表」頁的個人調整、請假核准照舊立即生效。這個月或 7 天內到來的下個月尚未公布、或有修改尚未公布時，管理者的後台首頁待辦會提醒（`roster_todos`）。新增會顯示班表的地方要先用 `roster_hidden` 判斷
- **排班**：員工第一次填每週固定班表（一天最多三段）→ 管理者審核；之後要改都要申請：長期更改（從哪天起＋原因）或某一天臨時變動（請假、代班）。核准的臨時變動優先於固定班表（`schedule_for_day`）。
  **有開放排班表的校區（台北），「我的排班」頁那一區直接是整個校區的排班表**（2026-12-10 使用者要求「台北校的都可以看到整個台北校的班表、都可以改，管理者也可以，包含調整放假日」「台北校的人才能看到」）：`roster_view()` 與 `_roster_body.html`／`_roster_css.html` 和排班表頁共用，存檔後由 `next` 回到「我的排班」；其他校區的人照舊看自己的月曆、看不到台北的。
  **標題、今日上班和月曆在同一塊白底**（2026-12-29 使用者要求「把背景格子合併」，原本上下分成兩塊）：`#roster` 是裡面的月曆區（列印只印這一塊、換月份的錨點），不要再拆成兩塊。
  **排班表預設是一般月曆樣式**（2026-12-10 使用者要求「做成一般日曆那樣，點進去可以看到跟安排誰上班」）：一天一格、格內列出當日上班的人與時間；點某一天跳出視窗（`#rs-dlg`），勾選誰上班並填時間（取消勾選＝休假），也在同一個視窗設定／取消公司放假日；送 `action=day`＋`plan`（只送有改的人，`roster_set()` 寫入）。原本一人一列的表格留在「表格檢視（一次排多天）」（`?view=table`）。不要把預設改回表格。
  **每位員工不同顏色**（2026-12-15 使用者要求「每個員工顏色要不一樣」）：`staff_hr.roster_colors()` 依帳號排序配色（誰在看都一樣，超過 12 人才重複），顏色是 `theme.css` 的 `--who-1`～`--who-12`；月曆的名字色塊（左邊色條＋淡底）、今日上班、表格檢視的姓名欄、點開某一天的視窗都用同一個顏色；與固定班表不同仍是橘框、請假仍是黑底。
  **排班表可匯出 Excel 與列印**（2026-12-12 使用者要求「這裡要可以匯出跟列印」）：月份旁的「匯出 Excel」（`/admin/hr/roster/export?campus=&month=`，`roster_xlsx()` 用 openpyxl：「月曆」一天一格、「名單」一人一列含上班天數與時數；看得到排班表的人才能匯出、記操作紀錄）與「列印」（`window.print()`，`_roster_css.html` 的 `@media print` 只印 `#roster` 那一塊、A4 橫向，月曆檢視與表格檢視都能印）。
  **我的班表是整個月的日曆**（2026-12-10 使用者要求「直接變成日曆形式，不只顯示兩週」）：「我的排班」與管理者的「調整班表」頁改成一個月一張（`staff_hr.month_days()`，週一到週日、可切換上個月／下個月 `?month=`，`_week.html` 的 `month_nav`；別的月份的日子變淡、公司放假日標出原因）；排班審核的大家班表仍是兩週。
  **排班表標出請假與改班**（2026-12 使用者要求「排班表那邊要標示是改動、請假」）：「我的排班」與「排班審核」的大家班表都有這週＋下週的實際班表（`staff_hr.two_weeks()`，樣板 `_week.html` 的 `dated_weeks`）：請假深色框並寫假別與時數、某一天改班橘框、申請還在等審核虛線；排班審核的固定班表收在「看固定班表」
- **請假／排班申請寄信通知**（2026-12 使用者要求「有新的請假或排班申請時寄信通知管理者，不用每天上去看」「信箱另外定」）：員工送出固定班表、長期更改、請假／單日改班時，在背景寄信到「校區與設定」填的通知信箱（hr.db 的 `settings` 表 `notify_email`，逗號隔開可多個；**沒填就不寄**，不沿用官網諮詢信箱），信裡有申請人、種類、日期、假別、原因與審核連結，不放個資；寄件帳號沿用 `instance/mail.json`（`lead_mail.send`），結果記在 `instance/mail_log.txt`，寄失敗不影響申請。設定頁可寄測試信
- **特休時數先停用**（2026-12-28 使用者要求「特休時數先拉掉」）：`staff_hr.ANNUAL_LEAVE_ON = False`，打卡區首頁、請假表單、員工列表都不顯示特休，也不計算剩餘、不因時數不足擋下；假別照樣可選「特休」、填時數、由管理者審核。計算程式保留，使用者要求恢復時改成 True。下一則是恢復後的規則
- **特休**（2026-12 使用者要求「正職員工依勞基法根據年資拿特休」）：`annual_leave(到職日期)` 照勞基法第 38 條、週年制（滿 6 個月 3 天、1 年 7、2 年 10、3～4 年 14、5～9 年 15、10 年起每年加 1 天到 30 天，`leave_days_for`）；只有正職（`emp_type='full'`），兼職顯示「依工時比例」。一天以 8 小時計（`DAY_HOURS`），剩餘＝該年度天數 × 8 －已核准與等審核的特休時數（`leave_balance`）。員工打卡區首頁「我的特休」、員工列表「特休」欄、請假表單都顯示剩多少
- **請假／改班與假別**（2026-12 使用者要求「請假可以選特休或其他假別」「排班表要標示是改動請假區」）：排班頁的某一天變動叫「請假／單日改班」（不要再叫「臨時變動」），可以選假別（`LEAVE_TYPES`：特休、事假、病假、生理假、婚假、喪假、公假、公傷病假、產假、陪產檢及陪產假、家庭照顧假、補休、其他）並填請假時數（半小時為單位，存在 `schedules.leave_type`、`leave_hours`）；特休超過剩餘時數、未滿 6 個月都擋下。審核頁、申請紀錄、工時日曆、今天的班都標出假別
- 改完跑 `python tools/check_staff_hr.py`（暫存資料、不動真的資料）

## 後台題庫編輯（admin_bank.py、bank_store.py）—— 目前暫停

- 2026-11 起後台改成學生審核開通，單字與題庫編輯的網址會導回審核頁（`admin.EDITOR_ENABLED = False`）。程式與 `instance/bank_edits/` 都保留，改成 True 就恢復


- **所有讀題庫的程式都要走 `bank_store`**，不要直接開 `listening/`、`reading/` 的檔案，否則讀不到後台改的內容
- 後台存檔寫到 `instance/bank_edits/<技能>/<測驗>/`，原始題庫檔不動，所以 `run.bat` 的 `git pull` 不會衝突；
  每次覆寫前舊版留在 `_history/`（每個檔留 20 份），測驗頁的「還原」會回到原始題庫
- 新增的測驗代號是 LX01、RX01、WX01、SX01（多一個 X，避免和之後進 git 的 L03、R02 撞名），先是草稿，檢查通過才能上架
- 聽力、閱讀存檔時依頁面順序把整回重新編號（`renumber_test`），「Questions 1–6」也一起更新；學生舊成績的分數不變，
  但檢討頁顯示的是新題目
- 存檔檢查：缺答案、答案不是有效選項、圖表數據數量不符等會擋住；答案或引句在原文找不到、沒寫解析只提醒
- 聽力改逐字稿後，測驗頁會出現「重新產生音檔」（背景跑 `tools/make_listening_audio.py`）；地圖題的圖片不能在後台換

## 管理員後台（admin.py）

- 網址 `/admin`，入口在登入頁最下面「工作人員登入」。學生審核開通在「學員管理 → 學員審核開通」（單字、題庫編輯暫停）
- **一定要帳號密碼**：網站會用公開連結分享、學生靠網址編號辨識，不能讓拿到連結的人改資料。
- **每個人一組帳號**（2026-12 使用者要求，取代原本的共用密碼）：角色有「管理者」（admin）、「工作人員」（staff）與「唯讀人員」（viewer，見下面）。
  兩者都能審核開通學生、看諮詢名單；只有管理者能進 `/admin/staff` 新增帳號、停用／恢復、重設密碼、改角色（`admin.admin_required`）。
  **工作人員自己註冊**（2026-12 使用者要求）：登入頁「申請工作人員帳號」`/admin/register`，自己設帳號密碼，送出後 `status='pending'`、`active=False`，
  不能登入；**任何一位管理者**（不只帳號 admin）審核開通。**2026-12-15 使用者要求「不管是學生還是工作人員老師都要審核開通，開通介面要簡潔、跟開 AI學習系統相似」**：申請頁要選申請身分（工作人員／教師，`admin.APPLY_ROLES`）、任職校區、聯絡電話（存 `apply_role`、`campus`、`phone`）；`/admin/staff` 的「等待開通」只列申請與「審核」按鈕，開通在 `/admin/staff/review/<帳號>`（`staff_review.html`，左邊待開通名單、右邊申請資料、身分四選一卡片（預設勾申請的身分，說明 `ROLE_DESC`）、勾「已確認為本班人員」才能「核准開通」（`action=approve`＋`role`＋`confirm`，伺服器也擋）、退回可寫原因），核准或退回後直接跳下一筆；後台首頁待辦「工作人員／教師帳號待開通」直接進審核頁。舊的 `approve_staff` 等動作照樣認。檢查 `python tools/check_staff_approval.py`。
  申請一律是工作人員身分，不能自己變管理者；同來源一小時最多申請 5 次，有 csrf 與隱藏欄位擋機器人。
  **修改名稱、更改登入帳號**（2026-12-09 使用者要求改 felicity.e 的帳號）：`/admin/staff` 每個帳號操作區「名稱」改畫面上顯示的名字（`action=rename`，不登出）；「登入帳號」改帳號本身（`action=rename_user`；**更改時可以用大寫、中間的空格與句點**（`admin.RENAME_RE`，使用者堅持帳號要「felicity E.」），自己申請、新增帳號仍是小寫不含空格的 `USERNAME_RE`；登入一律不分大小寫、空格多打少打都找得到（`admin.find_username`），只差大小寫的帳號算重複；本人要用新帳號重新登入、密碼不變），打卡區綁在帳號上的資料由 `staff_hr.rename_user` 轉到新帳號，預設的打卡區管理者（`DEFAULT_HR_ADMINS`）換帳號時寫進 `hr_admin` 保留身分。
  **介面文字用正式書面語**（2026-12-09 使用者要求「整個系統的文字都要去口語化」）：尚未、無須、僅、方可、點選、查看、您…，不要寫「還沒、不用、就好、看得到、點一下、你」；新文字照這個風格。
  管理者也能直接新增帳號：給臨時密碼，本人第一次登入會被導去改密碼（`must_change`）。不能停用或降級自己，至少留一個可用的管理者。
  帳號存在 `instance/admin.json` 的 `users`（只存 werkzeug 雜湊，不進 git；**不要放進 quiz.db，它有進 git**）；
  舊版的共用密碼會自動轉成帳號 `admin`（密碼不變）。每個帳號有自己的 `version`，停用、重設、改密碼後該帳號所有裝置登出。**改身分、開通、恢復不登出**（身分每個請求重新讀、馬上生效；2026-12-09 員工建檔填到一半按確認跳回登入頁，以前改身分也會登出）。
  第一個管理者帳號只能在櫃台電腦本機建立（`/admin/setup`，看 `Cf-Connecting-Ip` 等標頭分辨是不是經過 Cloudflare 通道）；
  session 金鑰存 `instance/secret_key.txt`；同來源輸錯 5 次、同帳號輸錯 10 次鎖 10 分鐘；表單都帶 csrf
- **LINE／FB／IG 裡面開的後台頁面**（2026-12-09 員工從 LINE 點連結建檔，按確認一直被踢回登入頁：內建瀏覽器留不住登入）：`admin/base.html` 開頭的 script 看 User-Agent，LINE 自動加 `openExternalBrowser=1` 改用手機瀏覽器開（LINE 支援的參數），仍在內建瀏覽器裡就顯示橘色提示 `.inapp-note` 請改用 Safari／Chrome；打卡區也套用（同一個 base）
- **刪除帳號**（2026-12-26 使用者要求刪掉沒有在用的帳號 hsinchu）：`/admin/staff` 每個帳號的「刪除此帳號」（只有管理者，不能刪自己與擁有者），`admin.move_account` 把資料移到 admin.json 的 `deleted`，立即登出、各處不列，可在「已刪除的帳號」復原（復原後先是停用）；打卡區紀錄保留，帳號名稱不能給別人用
- **操作紀錄**：`admin.log_action()` 寫進 `instance/staff_log.jsonl`（不進 git）：登入、開通／修改／退回／停用學生、諮詢名單、帳號管理。
  學生審核頁下方有該學生的「處理紀錄」，`/admin/staff` 有最近的操作紀錄。新增後台操作時記得呼叫 `log_action`
- **唯讀人員**（`viewer`，2026-12 使用者要求「只能瀏覽學生資料、不能開通任何權限」）：看得到學生列表、學生資料、預覽學生畫面；
  不能開通／修改／退回／停用學生、改權限（考試、模考回數）、改諮詢名單、進帳號管理。**擋在伺服器端**：`admin.login_required` 對唯讀人員一律拒絕 POST（只放行改自己密碼、登出），
  `accounts.guard` 擋唯讀人員預覽學生畫面時替學生送出資料（作答、標熟不熟、呼叫 AI），AI 次數照一般學生限制。
  樣板用 `staff_readonly()`：審核頁欄位整個 `<fieldset disabled>`、只留預覽按鈕。管理者在 `/admin/staff` 可「開通為唯讀人員」「改成唯讀」，新增帳號也能選。
  檢查程式 `tools/check_staff_readonly.py`（也檢查諮詢名單權限）。
- **唯讀人員可以登記學員出席**（2026-12-30 使用者要求「唯讀人員可以KEY出席」）：只開放點名頁（`cls.roll_call`）的報到、標記缺課、臨時報到、舊系統學員扣課與取消，扣堂和工作人員同一套，登記人記在 `attendance.by`。
  允許的動作列在 `admin.READONLY_POST_ACTIONS`（用表單的 `action` 判斷），其他一律照舊 403：停課、臨時報到時同時加入課程、學員頁的取消、堂數、方案都不行。
  **取消與更正只限本人登記的**（`classes.locked`，看帳號、改過名字也認得）；別人登記的不顯示取消按鈕，伺服器也擋。檢查 `python tools/check_viewer_attendance.py`
- **官網諮詢名單是另外開的權限**（2026-12 使用者要求「官網諮詢名單的權限要另外開」）：帳號的 `leads`（true／false），管理者在 `/admin/staff` 每個人按「開放／關閉諮詢名單」；
  管理者也能被關（使用者要求「就算是管理者也要編輯是否能看諮詢名單」）；沒設定過時管理者、工作人員預設開，唯讀人員預設關（`admin.can_view_leads`）。**只有「擁有者」能按開放／關閉**（使用者要求「只有我能設置」，伺服器也擋）：擁有者＝帳號有 `owner: true` 的那個，沒有標記時是最早建立、還能用的管理者（`admin.owner_of`；`/admin/setup` 建立的第一個管理者會標 owner）。擁有者一定看得到名單；其他管理者不能停用、降級、重設擁有者的密碼，帳號頁擁有者那列標「擁有者」、沒有操作按鈕。**可以限定看哪些校區的名單**（2026-12-09 使用者要求「BELLA 只能看到新竹的諮詢名單」）：擁有者在 `/admin/staff` 每個帳號的「諮詢名單校區」下拉選單選「全部校區」或「只看某校區」（操作區一列一項：重設密碼、身分／權限下拉選單、諮詢名單校區、停用）（帳號的 `leads_campuses`，校區名稱如「新竹」；都不勾＝全部），`admin.leads_campuses()` 回傳限定的校區，`school_site.lead_rows`、名單數字、CSV、修改都照它過濾（沒選校區的名單限定的人看不到、改別校區的回 404）；擁有者一定全部看得到。名單頁、CSV、修改都用 `admin.leads_required`；唯讀人員開了也只能看（名單頁不顯示修改表單）。**諮詢名單權限管理者**（2026-12-21 使用者要求「FELICITY 這位管理者也要可以更改各校區工作人員可以看諮詢名單的地區跟權限」）：除了擁有者，帳號 felicity E.（`admin.DEFAULT_LEADS_ADMINS`，比對不分大小寫與空格）也能開放／關閉別人的諮詢名單、設定可看的校區（`admin.can_manage_leads`）；擁有者可在帳號的「身分／權限」設為或取消別人（帳號的 `leads_admin`，有設定時以設定為準）。管理者本身固定看全部校區、不能被限定；不能改擁有者與自己。就算是工作人員身分也能進 `/admin/staff`（`staff_page_required`，側邊選單「諮詢名單權限」），但只看得到諮詢名單的設定，其他帳號管理（新增、停用、重設密碼、改身分）照舊只有管理者，伺服器也擋（`LEADS_ACTIONS`）。擁有者切到工作人員視角時不算**新增後台頁面時：會改資料的一律用 POST**，唯讀規則才擋得到
- **後台側邊選單**（2026-12-15 使用者要求「後台版面都改成側邊選單跟現有系統一樣」「三個區塊…能收納就收納」，取代原本的頂端分頁）：`templates/admin/base.html` 的 `<aside class="side">`，電腦版左側固定 248px：首頁 → 打卡區（員工打卡、打卡管理兩組）→ 排課選課（教務設定、學員管理、出缺管理、系統設定，照舊系統）→ 業務專區（線上協議書、新增學號、訪客建檔・P+ 紀錄、課表匯出列印、優惠活動、官網諮詢名單；2026-12-29 使用者要求「官網諮詢名單直接並到業務專區」，原本的「官網資訊」一區拿掉、不要加回去，網址與權限不變；2026-12-28 使用者要求「工作人員帳號放在打卡設定」：工作人員帳號在「打卡區 → 打卡管理」，原本的「AI學習系統／學員系統」一區拿掉，系統功能介紹、選課・上課介紹也不要加回去；審核開通在「學員管理 → 學員審核開通」），**三大區與各組都是可收合的 `<details>`，只展開目前所在的區與組**；最下面是登入的人、身分、修改密碼、登出。手機（960px 以下）上方一條 `.mbar`（選單鈕＋目前所在「區／頁」），點選單鈕從左邊滑出同一份選單；打卡區員工的手機下方分頁列照舊（電腦版不顯示）。原本擁有者的「員工畫面／管理者畫面」切換拿掉（兩組都在側邊）。新增後台頁面時把 endpoint 加進側邊選單對應的組（`cls_groups`、`hr_me`、`hr_adm`），子頁面加在第 4 欄讓它標成目前所在
- **後台手機版**（640px 以下，2026-12 使用者要求「工作人員後台介面手機板也要重新調整」）：學生列表表格變成一人一張卡片（`td[data-label]` 顯示欄名，名字＋狀態在上、按鈕整排）；審核頁勾選格子排成格狀（功能兩欄、等級與模考回數三欄 `.checks.lvl`，注意 `.lv` 是學生頁用過的 class，不要撞名）、按鈕列平均分寬；諮詢名單分頁三格、備註框整排；按鈕至少 44px 高、輸入框 16px 字（iPhone 才不會自動放大）、表單送出鈕整排。電腦版不變。改後台畫面時要用 360px 寬截圖檢查
- **擁有者切換視角**（2026-12-15 使用者要求「我的帳號可以同時切換老師、管理者、工作人員三個視角」）：側邊選單左下角「視角」三顆按鈕（`/admin/view-as`，session 的 `view_as`），`admin.current_user()` 對擁有者把 `role` 換成該視角、加 `view_as`，所以權限與畫面照那個身分；擁有者身分不變（諮詢名單、尚未開放的排課選課照樣看得到），打卡區管理在工作人員／老師視角不顯示（`staff_hr.is_hr_full`）。帳號檔裡的身分不會被改
- **工作人員帳號列表**（2026-12-15 使用者反映「間隔太大」）：每列只顯示帳號、名稱與身分、最後登入，操作收在「管理此帳號」展開
- 後台路由用 `admin.login_required`（工作人員以上，唯讀人員只能 GET）、`admin.leads_required`（有諮詢名單權限）或 `admin.admin_required`（只有管理者）；樣板用 `staff_user()` 取得目前登入的人
- **刪除不是真的刪**：課程改成 `TRASH:原課程`，所有用課程篩選的查詢自然就看不到，學生的學習紀錄、收藏不動，
  回收區可以救回。不要改成真的刪除，學生紀錄綁在 vocab_id 上
- **後台動過的字不會被 run.bat 的匯入蓋回去**：`Vocabulary.admin_locked` 標記，`src_key` 記下第一次動它之前
  在單字檔裡的「課程|主題|單字」。`import_sheet.py` 依編號、`src_key`、或（課程,主題,單字）找到的字只要是
  admin_locked 就跳過，所以改拼字、換主題、刪除之後都不會被重新加回來；`dedupe_vocab.py` 合併時優先留後台改過的那筆
- 同一課程不能有重複拼字（新增、改拼字、救回時都會檢查）
- 新增的零基礎／一般英文單字沒有 KK 音標，要重跑 `tools/make_pronunciation.py`

### 給專員看的功能介紹（/admin/ai-guide）

**2026-12-28 使用者要求「介紹都拉掉」：側邊選單不放這兩頁的入口**，頁面保留、知道網址仍可開啟；下文提到的選單入口已不適用。

2026-12-23 使用者要求「可以給各個專員看的AI學習系統功能介紹，盡可能條列式、簡單一點但要詳細」：後台側邊選單「AI學習系統 → 系統功能介紹」，
內容在 `templates/admin/ai_guide.html`（各科內容、學生功能、AI 次數、開通步驟、常見問題），可列印成 PDF；工作人員以上與唯讀人員看得到，教師看不到。
**同一天使用者要求「要圖文結合，很像使用者引導那樣」**：每個功能一張系統實際畫面（四周變暗、橘框圈出按鈕、黑底編號），下面是同編號的說明；開通步驟也是。
**文字要少**（使用者看了第一版圖文說「字太多，說明簡單一點」）：每個編號只寫一句短語，不要再加補充說明。
圖在 `static/images/staff_guide/`，由 `python tools/make_staff_guide_shots.py`（可加名稱只做幾張）在暫存資料庫上用示範學生自動截圖，不碰真的資料、不呼叫真的 AI；要圈的地方與順序在那支程式的 `SHOTS`，要和樣板的說明順序一致。
**學生端其他功能另外一頁**（同一天使用者要求「學生端的其他功能另外寫一個」）：側邊選單「選課・上課介紹」`/admin/class-guide`（`templates/admin/class_guide.html`）：課程、課堂資訊、雲端補課、校區課表、停課公告、選課系統、雲端課程、方案、扣課紀錄、請假、扣堂規則、常見問題；版面與巨集和 AI 那頁共用（`_guide_m.html`、`_guide_css.html`），圖是 `cls_` 開頭（暫存 classes.db、老師用示範名稱），堂數與天數讀 `classes.py` 的設定；學生端尚未全部開放時頁面自動註明。
**桃園校專員使用說明**（2026-12-31 使用者要求「給桃園校專員簡單圖文系統使用說明」）：`/admin/taoyuan-guide`（`templates/admin/taoyuan_guide.html`），同一套版面、同樣不放選單入口；只寫每天用得到的：選單、查學員、幫學員選課、報到扣堂、學生登入、請假、新生報名與簽協議書（線上、紙本已簽）、訪客建檔・P+、優惠活動（圖只能用示範內容，真正的優惠不能外傳）。
圖是 `br_` 開頭（暫存資料庫的示範學員）。桃園學員由最舊系統搬來，沒有選課、沒有登入帳號（**有電子郵件的也要在「修改資料」儲存一次**才會建立帳號，學生才收得到設定密碼的信），所以有「先做一次」的兩步；`check_staff_ai_guide.py` 會照說明走一遍登入流程。
**雲端課程影片的合併、上傳、分段步驟不放進系統**（2026-12-23 上線後使用者要求拿掉，改用 PDF 發給工作人員）；剪輯功能照舊，不要再加說明頁。
**學生端功能、畫面、模考回數、單字數或開通流程有變動時要一起改這兩頁並重做相關的圖**，改完跑 `python tools/check_staff_ai_guide.py`。

## 建構式字彙：字根字首（word_roots.py）

- 2026-11 使用者要求：單字庫拿掉 A–Z 分頁，英文加入「建構式字彙」，學到一個字時同字根、同字首的字會跳出來推薦
- **英文主題不分頁**：A–Z 分頁拿掉後，使用者也不要「1–200、201–311」這種頁碼，整個主題一頁看完（`pages_by_letter()` 只對日韓回 True）；
  日檢、韓檢照舊依字首（あ行、ㄱ）分頁（`pages_by_letter()`）
- 資料在 `morphology/roots.txt`：`種類|字形|意思|單字…`，約 190 組（字首、字根、字尾）。**每組的字都依字源人工挑**，
  不用字串比對自動猜（opportunity、passport 的 port 是「港口」，不算進 port＝拿；important 卻算）。加字前先查字源，改完跑 `python tools/check_word_roots.py`
- 只顯示目前考試字庫裡有的字（`course_words`）；只有英文的考試（雅思、多益、零基礎、一般英文）有，日檢、韓檢不顯示
- **每個英文字點開都有「字的組成」**（2026-11 使用者要求「英文的都要」）：列出字首／字根／字尾和意思，去掉字首或字尾後是字庫裡的字就寫成
  `happiness ＝ happy（快樂的）＋ -ness`（`stem_of`，找字時看所有英文考試的字 `all_english_words`）；沒得拆的字顯示「沒有常見的字首、字根、字尾」。
  -tion、-ment、-ness、-ly 等 20 個常見字尾是先用「去掉字尾後還是一個字」的規則找、再逐字人工刪改，資料寫成 `happiness=happy`；
  超過 `BIG_SUFFIX`（40）字的大字尾只顯示組成，不列同組字、也不推薦整組背
- 單字卡（`ielts.html`）裡只放「字的組成」；「同一家族的字」放在整張單字卡**下方**，畫成和單字卡一樣的**大字卡**（單字、詞性、中文、例句、發音鍵，2026-12 使用者要求，不要改回小標籤）：`/learn/<id>/roots/api/word/<vocab_id>`，還沒學、不熟的字優先，最多 3 組、每組 8 字；
  單字卡模式點大字卡可打開，滑卡模式只看與聽發音。滑完一輪的結算頁依剛滑過的字推薦整組接著背（`recommend_api`）
- 單字庫首頁只有「字根字首」按鈕（總覽 `/learn/<id>/roots`）；首頁原本的「同字根推薦」2026-11 使用者要求拿掉，不要加回去；
  每組一頁 `/learn/<id>/roots/<代號>`，可以「一起背這組字」滑卡；從組裡點開的單字卡（`from=root&root=代號`）可以在同一組前後翻

## 單字測驗區怎麼運作

- **系統名稱是「AI學習系統」**（2026-12 使用者要求，原本頁面標題寫「測驗系統」、官網寫「AI 學習系統」「AI 線上學習系統」「AI 智慧學習系統」）：學生系統各頁標題、品牌列右邊、官網選單按鈕與介紹區一律寫「AI學習系統」（中間不空格），新文字照用
- 介面名稱：單字學習區叫「**單字庫**」、單字測驗區叫「**背單字神器**」（2026-11 改名，按鈕「開始闖關」），新文字請用同一組名稱

- 網址 `/vocab-quiz/<學生id>`，入口在主介面、單字學習區首頁、滑卡結算頁（主題圖鑑頁不放，按鈕只留「開始」和「只練不熟區」）
- **學生自己選範圍**（2026-12 使用者要求，原本只考學過的字）：①範圍依考試設定（`vocab_quiz.RANGE_NAMES`：日檢 N5～N1、韓檢 1～6 級選級數，雅思、多益、零基礎、一般英文選主題，可複選，都不勾＝全部，沒開通的級數不列）；②來源 `src`：all 範圍內全部的字（預設，沒背過的也出）、learned 只考背過的、weak 只考不熟的、fav 只考收藏。網址參數 `src` 與 `t`（可重複），舊的 `scope=all|weak|fav|theme:01` 照樣認（`parse_range`）。all 隨機出；其他來源不熟的優先。同拼字只出一題；沒背過的字答錯也會進不熟區
- 題型：拼寫、聽寫（`UI.speak` 發音）、例句填空、選意思、選單字。例句填空只給例句裡
  找得到這個字的字（`find_cloze` 會處理 -s／-ed／-ing／-ies 等詞形變化）
  （不規則變化如 knelt、fled 抓不到，例句請用原形或規則變化）；作答後回饋區會顯示完整例句和播放鍵
- **聽寫題一出現就自動播放發音**（2026-12-23 使用者要求「不要等使用者按播放才有聲音」）：`autoSay()`；iPhone 只准點擊當下解鎖過的播放器自動出聲，
  所以按「開始」時先呼叫 `UI.unlockSpeech()`，換題時直接播、不要用 `setTimeout` 延後；打開測驗頁就用 `UI.preloadSpeech()` 先請伺服器產生音檔。播放鍵留著重聽用
- 選擇題的干擾選項與答案同語言（中文配中文、英文解釋配英文）
- 交卷時伺服器依存在 `VocabQuizAttempt.questions` 的題目重新批改；**答錯的字自動移到不熟區**
  （`set_progress`），回單字學習區滑卡會優先出現
- 前端即時判分的 `norm()` 要和 `vocab_quiz.normalize()` 保持一致
- 打字題（拼寫、聽寫、例句填空，每個語言都一樣）答錯或按「打不出來？看答案」：輸入框上方先顯示正確答案，
  輸入框清空讓學生照著再打一次，打對自動下一題（也可以按「跳過」）。**成績照第一次算**，看答案送出的是空白，算答錯、進不熟區
- 英文打字題的底線提示：題目 JSON 的 `mask`（`letter_mask()`，一個字母一條底線，空白、連字號照原樣；拼寫與填空給第一個字母，
  聽寫不給），前端邊打邊把字母填進底線。日文、韓文沒有 `mask`，照舊用假名數與子音提示

## 聽力題庫怎麼運作

**核心原則：音檔由逐字稿產生，所以音檔內容與題目必定一致。** 不要手動配音檔。

每個 Part 的 JSON 有三塊：

- `cues` — 逐字稿。`v` 是說話者代號（`narrator` / `f1` / `m1` …），
  `v: "pause"` 代表停頓，`t` 是秒數
- `groups` — 題組。型別有 `gapfill`（表格或筆記填空，用 `{3}` 標記空格）、
  `mcq`（單選）、`matching`（配對，選項 A–F）、`map`（地圖題，配 SVG 圖）
- `questions` — 每題的 `answers`（可接受答案陣列）、`explain`（解析，可含 HTML）、
  `quote`（原文引用）

### 新增一回測驗

1. 在 `listening/` 下建 `L02/`，寫 `meta.json` 與 `part1~4.json`
2. 在 `listening/tests.json` 加一筆
3. 跑 `python tools/check_listening.py` — **必過才能繼續**。它會驗證每題答案都
   真的出現在對應 Part 的逐字稿裡、題號 1–40 完整、選項字母有效
4. 跑 `python tools/make_listening_audio.py L02` 產生音檔（每回約 4 分鐘）

### 音檔

用 `edge-tts`（免註冊、免金鑰，就是 Edge 那套微軟神經語音）。
語音對應表在 `tools/make_listening_audio.py` 的 `VOICES`。

注意：**微軟的英式語音只有 Ryan 和 Thomas 兩個男聲**。需要第二個男性角色時
用其他英語系口音（愛爾蘭 Connor、紐西蘭 Mitchell、澳洲 William）——雅思聽力
本來就混用口音，這樣反而更真實。腳本會在合成前先驗證語音存在。

產生的 mp3 不進 git（`.gitignore` 排除 `static/audio/listening/`），
因為 10 回約 80MB，而且隨時可以重新產生。

## 閱讀題庫怎麼運作

每篇文章一個 JSON（`reading/R01/passage1.json`…），三塊內容：

- `paragraphs` — 文章段落，`label` 是段落字母（A、B…，不需要時留空字串）
- `groups` — 題組。型別有 `tfng`（TRUE/FALSE/NOT GIVEN）、`ynng`（YES/NO/NOT GIVEN）、
  `mcq`（單選 A–D）、`matching`（配對）、`headings`（段落標題 i–x）、
  `gapfill`（筆記／句子／摘要填空，用 `{3}` 標空格；有 `options` 時變成摘要選詞下拉選單）
- `questions` — 與聽力相同：`answers`、`explain`、`quote`（引句必須逐字出自同一篇文章）

新增一回：建 `reading/R02/`、在 `reading/tests.json` 加一筆，然後跑
`python tools/check_reading.py`，**必過**（填空題的第一個答案要逐字出自文章，後面可列其他可接受的拼法）。正式考試比照：3 篇共 40 題（13／13／14），
每篇約 700–900 字，題型混搭，NOT GIVEN 與干擾項的陷阱要在解析裡點明。

## 寫作題庫與 AI 老師

- 作答頁 `write_test.html` 比照雅思電腦考：上方考生列與倒數 60 分鐘、左題目右作答、
  下方 Part 1／Part 2 切換、字數即時統計、關閉拼字檢查、時間到自動交卷。
  草稿每 15 秒存到 `WritingDraft`，本機另有 localStorage 暫存
- `task1.json` 的 `chart` 是圖表資料（`line` 或 `bar`），由 `writing_bank.chart_svg` 畫圖，
  同一份資料也以文字表格交給 AI 老師，所以 AI 看到的數據與學生看到的圖必定一致
- 交卷存成 `WritingSubmission`，結果頁再呼叫 `/grade` 請 AI 批改（兩個 Task 同時送），
  結果存進資料庫，重開不會重複扣費
- **免費額度用完自動改用付費**：主要金鑰是免費 Gemini，回 429 時（`writing_bank.FreeQuotaError`）
  `writing_bank.run_ai` 改用 `paid_config()` 的備用付費金鑰（`ai_key_paid.txt`，雙擊 `set_ai_paid_key.bat` 設定；
  可以是 Claude 或有開帳單的 Gemini 專案）再問一次，每次記在 `instance/ai_paid_log.txt`。所有 AI 呼叫都要走 `run_ai`／`ask_json`；
  備用是 Claude 時口說作答頁也會開瀏覽器語音辨識（Claude 聽不到錄音）
- AI 老師支援兩家，依金鑰開頭自動判斷：Google Gemini（`AIza` 或新格式 `AQ.`，免費額度，模型依序試
  `GEMINI_MODELS`，可用環境變數 `GEMINI_MODEL` 指定）與 Anthropic Claude（`sk-ant-`，
  模型 `claude-sonnet-5-5`，中階、比 Opus 便宜一半；AI 學習教練的錯題解釋、練習題、記憶法用 `ask_json(light=True)` 走最便宜的 `claude-haiku-5-5`，學習報告維持 Sonnet）。金鑰讀 `ai_key.txt`，其次是環境變數 `GEMINI_API_KEY`／
  `ANTHROPIC_API_KEY`。兩家共用同一份評分規則 `writing_bank.SYSTEM_PROMPT`（刻意從嚴）與
  JSON 輸出格式；
  Task 分數與總分（Task 2 兩倍權重）在 Python 端計算，不讓 AI 自己算
- 頁面一定要保留「AI 老師的評分不等於真實考試，只是模擬」的提示

## 口說題庫與 AI 老師

- 每回一個 `speaking/S01/test.json`：`part1`（3 個話題，第一個固定是住所或工作／學業，每個 3–4 題）、
  `part2`（`cue` 題卡、`points` 三個 You should say、`final` and explain…、`followups` 收尾問題）、
  `part3`（2 個延伸 Part 2 的抽象議題，每個 3 題）。新增一回後在 `speaking/tests.json` 加一筆
- `speaking_bank.build_steps` 把題庫展開成考官逐句台詞（含官方流程的開場、轉場、Part 2 指示語），
  作答頁 `speak_test.html` 用瀏覽器語音唸出（`UI.speak`，Edge 最自然）。題目文字預設模糊，比照考場只用聽的
- 每題用 MediaRecorder 錄一段（32kbps），有上限秒數（`LIMITS`，Part 2 到 2 分鐘自動停）；Part 2 有 1 分鐘準備與筆記。
  交卷時一次上傳全部錄音，存在 `instance/speaking_audio/<交卷 id>/`（不進 git），紀錄在 `SpeakingSubmission`
- AI 老師依金鑰自動選：**Gemini 直接聽錄音**（自己做逐字稿、發音真的有聽）；
  **Claude 聽不到音檔**，作答時改用瀏覽器語音辨識（Edge 送微軟、Chrome 送 Google）產生逐字稿，發音分數標示「推估」
- 四項標準 FC／LR／GRA／P 由 AI 給整數 Band，總分在 Python 端平均後進位
- 頁面一定要保留「AI 評分不等於真實考試，只是模擬」；用 Gemini 時要提醒「免費方案的內容可能被 Google 使用」，
  並請學生不要在錄音裡說個資（問姓名時用英文名或化名）
- 麥克風只能在 https 或本機網址（127.0.0.1）使用：正式網站都是 https，手機直接用 www.tlc.tw

## 出題要求

雅思聽說讀寫目標各 10 回（2026-11 起逐回增加，寫好一回上線一回）。**各回內容不能重複**：
`tools/check_ielts_unique.py` 比對主題、逐字稿與文章句子、題幹、選項組、填空句、地圖地點、寫作題目（關鍵字重疊太高也擋）、
口說每一題與話題，聽力與閱讀之間也互相比。出新的一回前先看各 `tests.json` 的主題避開，寫完必跑。

題目全部原創，**不要**從任何市售教材或考古題轉錄內容。
（專案原本有一回從採購書轉錄的 Test 3，已在 PR #15 全部移除。資料庫裡
`test_key='test3'` 的舊紀錄沒刪，但一律從成績與錯題本過濾，見
`RETIRED_TEST_KEYS`。）

出題時比照正式雅思：

- Part 1 日常對話（表格填空）、Part 2 日常獨白（單選＋地圖）、
  Part 3 學術對話（單選＋配對）、Part 4 學術講座（筆記填空）
- 每個 Part 約 700 字逐字稿、10 題，整回約 24 分鐘
- **一定要埋干擾項**：先說一個答案再更正、用 `but` 轉折、被否定的選項。
  解析要明確點出陷阱在哪，這是學生最需要的部分
- 答案要能在逐字稿中逐字找到（`check_listening.py` 會驗）

## 手機版 APP 外殼（app_shell.py）

2026-12-21 使用者要求「整個系統的後台跟學生端的電腦跟手機板界面都要區分好，手機板就要比照 APP 的排版跟操作模式，不能跟著網頁亂動」：

- 電腦版只多了學生端的上方分頁列（見下面「整理清楚版」）；手機（760px 以下，`<head>` 裡就判斷好加 `html.as-m`，不會載入後才跳動）才套用 `static/app_shell.css`／`app_shell.js`
- 做法是 `app_shell.inject`（after_request）：學生端與後台、登入註冊頁的每個 HTML 回應自動插入樣式、程式與外殼，**不用改各樣板**；官網公開頁（`school_site.is_public`）、列印頁（endpoint 結尾 `_print` 或 `?print=`）不動
- 全部（學生、後台、登入）：viewport 換成 `maximum-scale=1`（不縮放）、`overscroll-behavior: none`（不回彈）、`overflow-x: clip`（不左右晃）、`touch-action: manipulation`（連點不放大）、輸入框 16px（iPhone 點了不放大）、body 不做位移動畫（固定列才不會跟著跑）、按鈕按下回饋、寬表格包進 `.as-scroll` 自己左右滑
- （學生主頁已由下面「照參考圖改版」取代：標題列是 Hello 與頭像）**標題列不放「？」與姓名圓圈，AI學習系統頁只留 Logo、不寫「AI學習系統」**（2026-12-30 使用者要求「中間標題不需要 右邊那個驅也不需要問號也不需要」），不要加回去；其他頁照舊有返回鍵與頁名
- 學生端：上方固定標題列 `.as-bar`（返回鍵＝頁面原本的「回主介面」連結、頁名取 `<title>`「｜」前面；`.nav-back` 與品牌列在手機收起）、下方固定分頁列 `.as-tabs`：首頁／該考試主選單／學發音／單字庫／背單字／模考（依開通功能）；排課選課看得到時改成主頁／錄影課／AI學習系統／個人資料（見下面「四大區」），取代 `_app_nav.html` 的手機分頁列。排課選課學生頁自己有 `.sa-bar` 時不加標題列
- **學生端每一個介面都有功能列**（2026-12-30 使用者要求「每個介面都幫我套模板 有下方功能列的模板」）：手機在最下面、電腦在上方。滑卡、單字卡（`CARD_ENDPOINTS`）也有，單字卡自動縮到兩者之間，頁面自己有返回鍵所以不加標題列；多益正式模考的規則說明頁（`.sec-intro`，還沒計時）也有。
  只有作答中的測驗頁（`FOCUS_ENDPOINTS`：計時、錄音只播一次）不放，避免誤觸離開；新增作答頁要加進去，其他新頁面自動會有。改完跑 `python tools/check_bottom_tabs.py`
- **左上角是漢堡選單**（2026-12-30 使用者要求「房子改成漢堡選單」，手機）：沒有返回鍵的頁面（主頁、錄影課、AI學習系統、個人資料）左上角是三條線，點開從左邊滑出（`app_shell._menu`、`data-as-menu`）：功能列的項目，加上基本資料、方案、每週課程、扣課紀錄、請假、協議書、選課、月課表、使用引導、登出（只有學生本人）。有上一頁的照舊是返回鍵；作答中的頁面不放
- **錄影課先選語言字卡，點進去才看得到課程**（2026-12-30 使用者要求「改成字卡 課程不要直接展開 點進字卡才看得到」，取代橢圓語言標籤與一次列出全部課程）：`/classes/<id>/cloud` 只放字卡（樣式同 AI學習系統的科目方塊）與搜尋，`?grp=韓文` 是該語言的課程；在字卡頁搜尋時直接列出符合的課程
- **錄影課上方只寫「雲端剩餘堂數 N」一行小字**（同一天使用者要求），不要放回可觀看單元、已觀看的大數字
- **主頁與個人檔案照使用者給的參考圖改版**（2026-12-30 使用者要求「頁面跟個人檔案要這樣做」，取代同一天稍早「參考第5張」的四格圖示版與原本的分段切換列）：
  **主頁（`student_home.html`）**：標題列左邊漢堡選單、中間「Hello, 姓名」與今天日期、右邊姓名字頭像（點了進個人資料）→ 紫色主視覺「下一堂課」（`.sa-next`，右邊是自己畫的簡單圖形，停課那一行在色塊最下面）→
  圓形功能圖示（`.sa-zone`：選課、月課表、請假、線上教室、講義、校區課表、停課補課，點了都開小視窗，`pane_script`，網址 `#units` 這類照樣直接打開）→ **「我的課程」週日曆**（`.wk-cal`）。
  **週日曆**（2026-12-31 使用者要求「星期幾跟下面課程通常是固定的 做成日曆式的 內容簡單」，取代日期膠囊加彩色課程卡，不要改回）：**只列有課的日期**（同一天使用者要求「學員沒有上課的日期刪掉」，今天沒課也不列；停課、未到課的日子照樣列，整週沒課寫一行「這一週沒有課」），電腦、手機都是一個日期一欄（手機整張等比例縮小），課程放在當天底下，每格只有時間、課名、狀態（停課、未到課、已上課…），地點與老師點進課堂資訊看；今天是黑底圓圈，**日期上不放小火焰**（同一天使用者要求「拿掉」）。
  圓形圖示放在日曆上面，課再多也不會被往下推（使用者要求過「點進來不要擋到下面的圈圈按鈕」），不要移到最下面。頁面開著過了半夜，再切回來會自動重新整理，「今天」不會停在前一天（`pane_script` 的 `fresh`）。畫面高 700px 以下自動收緊間距（`classes.css`）。
  **卡片的字分三層**（同一天使用者要求「卡片中的字要有層次」）：後台今日課程卡為課名 18 粗體 → 時間 16 粗體 → 其他 14 較淡；下一堂課為時間 20 → 課名 16 → 老師、地點 14 較淡（整張卡片 2026-12-30 使用者要求「小一點」，不要放回大卡片）
  **個人檔案**：標題列右邊齒輪與頭像、姓名都進「基本資料」→ 三個彩色數字塊（有效方案、每週課程、上課次數，**不放各方案加總的堂數**）→ 一列一列的清單（`.me-list`：方案、扣課紀錄、請假、協議書、選課、月課表、登出，名稱下一行小字狀態）。原本的「基本資料」黑色按鈕使用者要求刪掉，不要加回去。
  **內容不在這一頁展開**，都是點了跳到各自的資訊頁 `/classes/<id>/profile/<plans|weekly|hist|leave|agreements|me>`（`cls.my_info`、`INFO_PAGES`），左上角返回；沒有開放的項目（請假、協議書）導回個人資料，以前的 `#leave` 網址自動轉過去。
  **功能列是白底細框的圓角浮動列**、目前所在頁淡橘底黑字（同一天使用者說原本的黑底「顏色太突兀」，不要改回；配色 `theme.css` 的 `--nav-*`，`.as-tabs`，電腦上方的 `.as-dtabs`／`.app-tabs` 同色）。彩色色塊用 `theme.css` 的 `--tile-hero`、`--tile-1`～`5`，字一律黑色；不要用別人的照片與 3D 圖
- **學生端卡片縮小、留白加大**（同一天使用者要求「這種字卡都太大 直接縮小留出呼吸感」）：科目、語言方塊大小與留白見「全站統一邊界」「少量字卡放在畫面正中間」；錄影課課程卡手機一排兩張。新卡片照這個大小，不要放回大卡片。
  下一堂課卡片不放「無法出席」按鈕（同一天使用者要求拿掉），請假從圓形按鈕「請假」進入
- 個人資料的「基本資料」卡片不放標題（上方分段已寫），欄位名稱與內容同一列、不換行（`.cx-me`，同一天使用者要求）
- 後台手機本來就有上方選單列與側邊抽屜（`admin/base.html`），只套不縮放、不回彈等共用規則

### 學生端四大區（2026-12-29）

- **線上課併進主頁，有什麼課就顯示什麼課**（2026-12-31 使用者看下方功能列的「主頁、線上課」要求「主頁要跟線上課合併 有甚麼課顯示甚麼課」，**取代下面各則的「線上課」分頁與「主頁就是實體課」**，不要改回兩頁）：
  分頁是 主頁／錄影課／AI學習系統／個人資料。主頁的下一堂課、週日曆、停課補課、雲端補課、講義同時列實體課與線上課，週日曆的線上課標「線上」（`.wk-cal .ol`）；只選其中一種的學生就只看到那一種，圓形圖示「線上教室」選了線上課才出現。
  只選線上課的學生，選課與月課表先列線上課（`only_online`）。以前的 `/classes/<id>/online`（書籤、通知）轉到主頁，`#online` 這類小視窗照樣打開。選課、扣堂、請假規則沒有變

- **主頁就是實體課**（2026-12-30 使用者要求「主頁是實課，AI學習往下放，然後下面也要主頁按鈕」，**取代下面「AI學習系統是主頁 `/dashboard/<id>`、登入後先到這裡」與「實課」分頁**）：分頁是 主頁／錄影課／AI學習系統／個人資料（手機在下方、電腦在上方，同一組）；
  `/dashboard/<id>`（給主管的分享連結也是）直接顯示自己選的課，最上面是 Hello、綁定 LINE 與下一堂課，`/classes/<id>/onsite` 是同一頁；選科目頁搬到 `/dashboard/<id>/ai`（`ai_home`），各科「返回選擇考試」、功能沒開通的說明都到這裡。
  排課選課看不到、或沒有學員資料（只用 AI學習系統）的學生，主頁照舊是選科目頁，不另放 AI學習系統分頁（`classes.home_is_class`）。還沒選過課的學生在主頁不會被帶去選課頁，由頁面上的「去選課」進入。登出在「個人資料」與 AI學習系統頁最下面
- **停課公告接在「下一堂課」下面、平常只有一行**（2026-12-30 使用者要求「停課公告幫我放在不會突兀又合理的地方」，取代每一頁最上方的卡片）：`_stop_notice.html`，只在主頁；點開看全部，今天、明天停課的每一則不用點開就看得到，沒有停課不顯示。不要再做成最上方的大卡片，也不要放回每一頁
- **錄影課、AI學習系統和主頁同一套樣式**（2026-12-30 使用者要求「錄影課介面依照其他介面優化」「AI學習系統也是」「裡面排版也優化」）：共用的在 `theme.css`：`.lh`＝紫色標題區（圖形 `templates/_art.html`）、`.tk`＝彩色方塊的容器（依序輪流 `--tile-1`～`5`，沒開通的灰色），用在科目、功能選單、單字庫主題、模擬考首頁、題庫各回、錄影課語言與課程；手機一排兩張。新的學習頁直接加這兩個 class，不要另寫。
  錄影課首頁的紫色區是「繼續觀看」（最近看的單元，沒看過的顯示幾門課程），右側沒有封面圖的課程只放圖示與名稱。只剩返回鍵的那一列在手機收起，上方不留空白
- **科目方塊顯示單字進度條與百分比**（同一天使用者要求「封面的單字量用%顯示」「標示進度條跟%數」，不放字數）：有進度但很少時也看得到一小段，0% 是空的；`app.learn_pct`＝已熟 ÷ 總字數（無條件捨去，全部熟才 100%，有熟的字但不到 1% 也寫 1%，不顯示「<」）
- **AI學習系統不顯示單字數，進度條是橘色**（同一天使用者要求「AI學習系統的單字數都不要顯示」「進度條不要黑色」，取代原本內頁保留的「已熟 23 / 311 字」）：封面、各科選單、單字庫、主題頁分區、收藏、字根字首、背單字神器選範圍、學發音只留進度條與百分比；
  滑卡與測驗「第幾題／共幾題」、答對題數不是單字數，照舊。進度條顏色一律用 `--prog`。單字庫、收藏、字根字首的搜尋欄右邊有「搜尋」按鈕（`.sr-row`，使用者要求「加搜尋紐」），打字照樣即時搜尋
- **學生端要有動起來的感覺**（2026-12-30 使用者要求「學生介面整體要有動起來的感覺 例如今天的會有一個動態小標示」）：全部寫在 `static/motion.css`，由 `app_shell.py` 插入學生端每一頁，**作答中的測驗頁不載入**。
  「今天」是**一朵原地輕輕搖曳的小火焰**（位置固定、不跳動也不回彈，同一天使用者看過會跳的版本後要求「不要跳」；同一天使用者要求「要參考多鄰國的那種動態 火的」，取代一直擴散的圓點；`templates/classes/_flame.html` 自己畫的 SVG，**不用多鄰國的圖案與角色，也沒有連續天數**），用在下一堂課、課堂資訊的日期（主頁的日期 2026-12-31 使用者要求拿掉），不能蓋到數字；其他動態用有彈性的 `--spring`。
  按下的水波裁在自己的一層（`ui.js` 的 `.ui-ripple-box`），**不要替按鈕本身加 `overflow: hidden`**：曾把圓圈外的「今天」標示與件數切掉（使用者反映「點別格再點進來點點會被遮住」）；標題區、方塊、課程卡、清單依序進場；進度條由左往右長出來；選取的日期、功能圖示、功能列按了有回饋。
  只動 `transform`、`opacity`、`clip-path`，進場 0.45 秒以內，會一直重複的只有「今天」的火焰與紫色標題區圖形的小圓，不要再加其他一直動的東西；裝置設定「減少動態效果」時不動，標示仍在。新的學習頁用 `.lh`、`.tk`、`.ui-stagger` 就會自動有進場
- **小視窗裡面和主頁同一套設計**（2026-12-30 使用者看雲端補課說「小視窗要外面的設計」，不要改回一條條橫線的列表）：一堂課一張彩色卡片（`classes.css` 的 `.pp`、`.pp-c`，顏色依序輪流 `--tile-1`～`5`）、
  左邊日期膠囊（`pday()`，上面星期、下面日期，不寫成「12月・一」）、課名 18 粗體 → 時間 16 → 老師與科目 14，按鈕白底同寬（手機在卡片下面）、狀態用 `.pp-st`；說明框白底。
  選課的課程卡也是同一套顏色；月課表是 A4 版的表格，手機、電腦相同。小視窗新增內容時照用，改完用 390 與 1200 寬逐一打開看
- **主頁的圓形按鈕點了都開小視窗**（2026-12-30 使用者要求「點了後都跳小視窗」，取代「在下方打開」與連到別頁）：`student_home.html` 的 `dialog#sa-pop`、`_student_app.html` 的 `pane_script`。
  線上教室、講義、校區課表、停課補課的內容就在這一頁（`data-pane`，網址 `#units` 照樣直接打開）；選課、月課表、請假是原本的頁面放進內嵌框架（`data-pop`），
  框架裡加 `html.as-pop` 收起標題列、功能列與引導，網址照舊可以單獨打開。在小視窗裡存選課由 `classes.pop_redirect` 更新外面那一頁；選課尚未儲存就關閉會先提醒。
  選課是整張表單一起送出，改這裡必跑 `tools/check_classes.py` 並實際存一次。方案與堂數卡的標題列是紫色 `--tile-hero`、堂數條 `--prog`（同一天使用者要求「方案卡顏色也要改」）
- **其餘學習頁、作答頁、成績頁也是同一套**（2026-12-30 使用者要求「單字卡跟其他舊頁面也要改」）：背單字神器（「開始闖關」在紫色標題區裡）、字根字首、各科模擬考首頁與題庫、錯題本、弱點練習用 `.lh`；
  學發音、50 音、40 音的大卡片是紫色。**不再用黑底**：選取中的分頁、切換鈕是紫色 `--tile-hero`，主要動作（聽、交卷、開始）是橘色 `--cta`，成績是 `--tile-1`，規則集中在 `theme.css` 的「其餘學習頁、作答頁、成績頁」段。
  作答頁只換顏色，題目、計時、版面、批改不變。弱點練習的入口一律在模擬考首頁的紫色標題區，不要放回錯題本下面
- **單字卡是新版樣式**（同一天使用者要求「單字卡跟其他舊頁面也要改」）：上半紫色放單字、詞性，下半白色放意思與例句，例句撐滿不留空白；不熟、熟用 `--tile-1`、`--tile-3`；
  點開的單字卡用進度條表示位置，不寫「1 / 311」。按鈕不能被下方功能列蓋住
- **學生端登入後的頁面都不放「工作人員後台」入口**（2026-12-30 使用者要求「這個不能放在學生端」）：工作人員直接開 www.tlc.tw/admin；只有登入頁 `/login` 最下面保留「工作人員登入」（員工走錯入口時的提示會指到它）
- **方案與堂數只放在個人資料**（2026-12-30 使用者要求「方案與堂數在個人檔案就好」）：主頁、選課頁都不顯示，不要放回去；選課、雲端補課、錄影課扣堂前的「扣哪一級、剩幾堂」提示照留

使用者要求「學員操作介面分為實課／線上課／錄影課／AI學習系統」（取代原本的學習、個人資料、課程、選課系統、月課表、雲端課程六個分頁）：

- 分頁只在 `app_shell.zone_tabs` 定義一次，電腦（`_app_nav.html`、`.as-dtabs`）與手機（`.as-tabs`）共用；第五個是個人資料。只有看得到排課選課的人才有四大區，其他人（含主管分享連結）照舊
- **名稱是「實體課」，不要寫「實課」**（2026-12-30 使用者看選課頁說「是實體課」）：畫面文字一律用 `classes.ZONES` 的名稱，代號 `onsite` 不變
- **主頁** `/dashboard/<id>`＝`/classes/<id>/onsite`＝舊網址 `/classes/<id>`，都是 `classes.my_classes`；`/classes/<id>/online` 轉到主頁（`my_online`）。學生端連回課程頁一律用 `class_url`
- **選課、月課表**收在主頁的功能列（`.sa-zone`）。選課頁上方切換實體課／線上課只是換列出來的課，**兩區的選課在同一張表單一起送出**（沒送出的課會被退選，不要改成只送一區）
- **錄影課**就是原本學生端的「雲端課程」（後台仍叫雲端課程）；**AI學習系統**是主頁 `/dashboard/<id>`，登入後仍先到這裡
- 頁面屬於哪一區記在 `g.cls_zone`

### 學生端「整理清楚版」（2026-12-23）

使用者反映「學生端看起來不清楚不好操作」，看過三個方案後選「A 整理清楚版」：分頁與功能位置不變，字放大、重點移到最上面、次要的收起來。

- **主頁**（`exam_select.html`）：歡迎區塊放最上面（在分頁列之前，使用者要求）→ 分頁列 → 科目（**APP 小方塊**，2026-12-30 使用者要求「科目用成 APP 小方塊」，取代一科一列：手機一排三個，圖示在上、名稱與學習百分比在下，不放說明文字；韓檢、日檢的圖示是「가」「あ」，不要改回同一個）→ AI學習報告縮成一列、點開才選科目（使用者說原本一排橘色按鈕「要放別的地方或排版換一下」），不要再放回科目前面
- **課程頁**：最上面是下一堂課（`classes.next_class`，跨週也找得到；線上課有連結就能「進入教室」），方案與堂數在個人資料（`_student_app.html` 的 `wallet`：「方案與堂數」表格，每個方案列期限、狀態、總堂數／已使用／剩餘與進度條（圓頭粗條、橘色，使用者試過細線後說「用原本那種胖胖的比較好看」，不要改細）；2026-12-23 使用者說只列剩餘數字的版本「有點簡陋、不嚴謹」。個人資料的「方案」分段用同一張表 `detail=True`，加列各科已上堂數與已到期方案，不再重複顯示兩份）
- **選課頁是和主頁一樣的週日曆，一個畫面看到整週**（2026-12-31 使用者要求「跟主頁一樣用日曆」「一個畫面就可以點看全部」，取代星期列、「清單／週曆」切換與每格的下拉選單，不要改回）：
  **星期在左邊、一個星期一列，當天的課往右排**（同一天使用者看一個星期一欄的版本要求「星期在左邊」，不要改回直欄；主頁照舊是一個日期一欄）、沒有課的星期不列；點格子就選、再點取消，已選的是彩色加勾。下方固定列顯示剛點的那門課的完整內容，開兩種以上上課方式時在那裡換（線上／校區），右邊是已選門數與儲存。
  電腦放不下時格子自動縮級（`student_pick.html` 的 `fit()`，`data-z` 0～4），課再多也不用捲動。每門課的選擇存在格子裡隱藏的 `select`（`c_<id>`），實體課、線上課仍是同一張表單一起送出
  **選課要說清楚有沒有成功**（同一天使用者要求「加入選成功的說明」）：點了課寫「已選線上，儲存後才完成」，下方列「尚未儲存：加選 N 門…」；按儲存用 fetch 送出（`X-Pick`），
  存好才回主頁並跳出一次「選課成功」（`pick_result`、`#pk-ok`），列出加選、更改、取消與沒有選成的課、目前共幾門；存不進去時留在選課頁寫原因，已選的不會消失。離開前有未儲存的變更會提醒。存好後不再自動打開「線上教室」
  **格子底色＝程度**（同一天使用者要求「顏色用程度顯示」，取代已選的課輪流上色）：`classes.pick_level` 分 1～6 階、由淺到深，色系同月課表的程度標籤（`--lv1`～`--lv6` 調淡），跨兩級的算較低那級；日韓文看級數（程度欄、科目），
  沒填程度的英文課是白底、不猜。格子上一定寫出程度文字，上方有顏色對照；已選用打勾加粗黑框，不要改回用底色表示已選
- **手機和電腦同一種排法，整張等比例縮小**（同一天使用者要求「手機端跟電腦端的排版要一樣」「整體縮小不要壓縮」）：手機和電腦同一種排法（選課頁用自己的 `fit()`：一排放不下時整張縮小，課太多才折成兩排）；主頁週日曆在手機也是一個日期一欄，每欄至少留 106px 的版面再用 `zoom` 縮到畫面寬（`_student_app.html` 的 `week_script`）；
  主頁不要改回一天一列，也不要擠窄欄位、拆開英文單字。月課表照同樣做法
- **灰字加深、小字至少 14px**：`app_shell.py` 替學生端每頁加 `html.as-student`，規則在 `app_shell.css` 最前面（`--muted-strong`）
- **電腦版每一頁上方都有分頁列**（`.as-dtabs`，`app_shell.py` 插入；作答中的頁不放），和手機分頁列同一組配色（`--nav-*`）

## 第一次操作的使用引導（guide.py）

2026-12-23 使用者要求「AI學習系統第一次操作的功能要有使用引導」：

- 學生第一次打開主頁與每個功能（單字庫、主題頁、滑卡、背單字神器、學發音、五十音、40 音、各科模擬考首頁、AI 弱點練習、學習報告、問 AI 老師…）時，自動一步一步圈出按鈕並說明；可「略過」、可「關閉所有引導」。每頁都有「使用引導」按鈕可以重看（手機在頁面最下面，主頁在「登出」旁邊）
- 內容在 `guide.py` 的 `GUIDES`（每步一個 CSS 選擇器＋標題＋說明），`PAGES` 是頁面對應哪一份；畫面上沒有的元素自動跳過，沒開通的功能不會被介紹。由 `app_shell.inject` 插入 `static/guide.js`／`guide.css`，不用改樣板
- 看過的紀錄在 `GuideSeen`（quiz.db，一人一個功能一筆，換裝置不重複）；示範帳號與工作人員預覽只記在瀏覽器
- 作答中的測驗頁有計時，**不要放引導**，考試規則寫在模擬考首頁的引導
- 改了學生頁面的 class／id 或新增功能頁時，要一起改 `guide.py`，並跑 `python tools/check_guide.py`

## 全站視覺與色系

### 介面原則：一層底、少框線、少說明（2026-12-28）

使用者要求「把多餘的提示字都刪掉」「不要框套框」「各個大廠 UI 取其精髓，把我的介面用好」。新頁面、新功能都照這幾條：

- **全站統一邊界**（2026-12-30 使用者要求「整個系統的資料邊界都要訂好 統一邊界變寬」）：數值只在 `theme.css` 最上面定義，學生端與後台共用：`--page-x`（頁面左右 40／手機 24px）、`--page-y`（上方 36／22）、`--gap-sec`（區塊間距 28／24）、`--card-pad`（卡片內距）、`--gap-tile`（方塊間距 20／16）。
  新頁面用這幾個變數，**不要自己寫頁面留白的數字**；手機的後台首頁因為要一個畫面看完，只有左右邊界跟著、上下維持緊湊；列印版面不受影響
- **少量字卡放在畫面正中間**（同一天使用者要求「依照課程數量 置於介面中間」）：外層 `.tile-page`、字卡 `.tile-set`（`theme.css`），依張數自動決定一排幾張與大小，放不下時從上面開始排；錄影課語言字卡、AI學習系統科目共用。錄影課搜尋欄右邊有「搜尋」按鈕（使用者要求「要有搜尋按鍵」），打字照樣即時篩選
- **只有兩層底**：灰白（`--bg`）＝頁面、白＝一塊內容。白底裡用留白或一條細線分組，**不要再放有外框、底色或左側色條的小框**（Apple HIG Boxes、Fluent 2 Layout）
- **頁面標題直接寫在底色上**（`.cx-head`、`.hero`、`.banner`、`.summary`），不加格線底、不加外框；手機標題列已有同名頁名時，頁內大標題自動收起（`app_shell.js` 的 `hideSameTitle`）
- **一個畫面一個主要按鈕**（橘色 `.cx-btn.go`、`.btn`），清單每一列的小按鈕一律中性（`.cx-btn.sm`、`.btn.small`）（Fluent、Primer 的按鈕準則）
- **清單每一列右邊最多一顆按鈕**（2026-12-28 使用者看協議書清單說「常常會有最右邊那樣的按鈕，很亂」）：只留最常用的那顆，其他收進「⋯」選單（`templates/_row_menu.html` 的 `row_menu`、`static/row_menu.js`，樣式在 `theme.css`），刪除、取消停課這類放最後、紅字、用線隔開；
  外層用 `.row-act`（靠右、不換行）。講義下載直接點檔名，不另放按鈕；「修改」用 `data-edit-row` 展開該列下面的表單（`details.row-edit`）。工具列的次要功能收進「更多」（`row_menu(…, '更多')`，排班表）；工作人員帳號的設定展開在整列下面。核准／未通過這種二選一的照舊並排。下文說的「每個單元的 ↑ ↓、剪輯、預覽、下架」「列印、複製、刪除按鈕」現在都在「⋯」裡
- **後台的分頁與篩選標籤用「文字加底線」，不要做橢圓**（2026-12-29 使用者看協議書清單的橢圓標籤說「橢圓都改成這種」，指雲端課程的「課程 20／講義庫 28」）：
  **分頁右邊的按鈕和分頁放在同一排、底部貼齊分隔線**（2026-12-30 使用者看線上協議書要求「貼齊線」，外層 `.cx-tabbar`；窄視窗與手機自動移到分頁上面），不要放回標題那一排，會多出一大塊空白；
  一律用 `theme.css` 的 `.cx-tabs`（`<a>` 或 `<button>`，選中的加 `.on`，件數包 `<span class="n">`），選中的是黑色底線；電腦放不下時換行、手機左右滑。執行動作的按鈕、狀態小標籤、勾選框不套用；學生端的橢圓標籤（`.cx-pill`）沒有跟著改
- **可展開的標題箭頭用藍色**（2026-12-29 使用者要求「這種箭頭顏色要做出區分 不然不知道這邊可以展開」）：`theme.css` 的 `summary::marker`，全系統共用（`--accent-ink`、放大），各頁不要改回黑色
- **學員頁右欄的功能是正方形方塊**（2026-12-30 使用者要求「這種介面不要空著 想辦法排版」「右邊那些功能都變成正方形方塊可以進去確認」，**取代下一則裡後台學員頁的收合卡片**，不要改回）：選課、上課紀錄、協議書・權益書、學員服務紀錄、停課・請假、LINE 通知、舊系統匯入、備註各一塊（`.lr-tile`），寫名稱與重點狀態（門數、待簽署、快到期…），
  點了開視窗（`dialog.lr-dlg`）看內容與操作；送出後網址帶 `#courses` 這類區塊回來會自動開同一個視窗。最後一排不滿時最後一塊加寬，不留空格。
  左右兩欄一律對齊（`learner.html` 的 `fit()`）：方案多時「異動紀錄」移到方塊下面、和左欄一樣高（清單自己捲），方案少時在下面佔滿整排。新增學員頁的功能就加一塊方塊，不要再往右欄加卡片
  **方塊要小、圖示和文字靠在一起置中**（2026-12-30 使用者看圖示在上、文字在下、中間空一大塊的版本說「這裡不協調」）：每塊高 140px 上下，底色用學生端共用的 `--tile-1`～`--tile-5`、圓形淡白底圖示；待簽署、尚未綁定、待處理這類狀態是白底標籤，快到期與方案外課程是紅底，不要改回白底大方塊
- **上課紀錄一律預設收合**（2026-12-29 使用者要求「學員個人資訊的上課紀錄都收起來不要展開」）：後台學員頁、學生端個人資料的扣課紀錄、舊系統學員的扣課紀錄，以及學員頁的「舊系統匯入紀錄」（2026-12-30 使用者要求「這個也要收起來」）都用 `details.cx-fold`（`classes.css`），標題寫筆數，點了才展開；方案的各科已上堂數與贈課用量（已用、剩餘、付費堂剩幾堂）也收在進度條下面的「堂數明細」（同一天使用者要求「收起來」，`details.cx-subs`），總堂數、已上、缺課、剩餘那一行與贈課總堂數照常顯示；「選課」移到右欄最上面並預設收合（同一天使用者要求「收起來」「移到右邊」），選課、退選後自動展開
- **清單用細線分隔的列**，不要一筆一個框；搜尋與篩選列直接放在頁面上，不包卡片
- **標題與內文的字級要分得出層次**（2026-12-29 使用者要求「標題內文大小要做出區分」）：學員頁為卡片標題 20 → 區塊標題 17 → 方案、課程名稱 15 粗體 → 每筆紀錄 14 一般粗細 → 日期與說明 12.5 灰字（`classes.css` 的 `.lr`）；清單裡的每筆紀錄不要和標題一樣大、一樣粗
- **提示字只留必要的**：扣堂、費用、期限、不可復原、考試規則、個資、「AI 評分只是模擬」「AI 內容可能有錯」、錯誤訊息、空白狀態、圖例。**不要寫**頁面介紹、操作教學、重複標題或按鈕的句子、宣傳語；看按鈕就懂的不再解釋
- 規則集中在 `theme.css` 的「一層底、少框線」段、`classes.css`、`admin/base.html`，先改那裡，不要各頁自己加外框

### 介面細節檢查表（2026-12-28，取自 9 個開源設計 skill）

使用者貼小紅書「讓 Vibe Coding 審美開掛的 9 個 skill」說「去這些開源學習」。來源：anthropics/skills（frontend-design）、nextlevelbuilder/ui-ux-pro-max-skill、
Leonxlnx/taste-skill、pbakaus/impeccable、Nutlope/hallmark、emilkowalski/skills、vercel-labs/web-interface-guidelines、jakubkrehel/skills、ibelick/skills。
只學規則，沒有安裝；和使用者已經定案的風格衝突時，以使用者的為準。改介面時照這幾條檢查：

- **字的對比至少 4.5**：小字不要用 `--accent`（圖示、進度條用），文字用 `--accent-ink`；`--muted-2`、`--ok`、`--warn`、`--dex-ok`、`--dex-weak`、`--star-ink` 已調深到可以當字色，不要調淺
- **不加裝飾**：淺底框左側色條、卡片上緣色條、等寬字加字距的英文小標、漸層、光暈都不要；狀態用底色加文字表示，不只靠顏色
- **動畫**：換頁只做很短的淡入淡出（`ui.css`、`ui.js` 的 `LEAVE_MS`）；回饋 200ms 以內；用 `ease-out`，不用 `ease-in`；`transition` 寫明屬性，不寫 `all` 或只寫秒數；只動 `transform`、`opacity`；浮起效果放在 `@media (hover: hover)`
- **手機按鈕至少 40px 高**；圓形小鈕外觀不變時用 `::after` 放大可點範圍
- **表單**：每個輸入框都有名稱（`<label for>` 或 `aria-label`），只有圖示的按鈕要有 `aria-label`；鍵盤操作看得到目前位置
- 數字等寬（`tabular-nums`）、標題 `text-wrap: balance`、面板捲到底不帶動後面的頁面（`overscroll-behavior: contain`）；共用規則在 `theme.css` 的「細節打磨」段

- **學生端與後台的底色是很淺的灰白 `#f5f6f7`**（2026-12-30 使用者看過米色、純白、灰白三種對照圖後選「C 很淺的灰白」，不要改回米色或純白）：`theme.css` 的 `--bg`，線條 `--line`、`--line-strong` 與淺色區塊 `--surface-2` 是同色調的灰；
  米色只留在選取、標題列這類小地方（`--primary-50`）。**官網維持米白**（`--brand-bg`、`--brand-soft`、`--brand-line`、`--brand-paper` 只給官網用，系統頁面不要用），列印的課表不受影響。
  LINE 卡片（`line_notify.PAPER`）、`_app_head.html` 的 theme-color、兩份 webmanifest 讀不到變數，改底色時要一起改
- **學習系統和官網同一套風格**（2026-11 使用者要求「測驗系統的設計直接跟官網風格一樣」，只改外觀、不動功能）：近黑字、細灰線、
  圓角卡片與膠囊按鈕；主要按鈕是橘底黑字（`--cta`），圖示、進度條用霧藍（`--accent`），卡片邊上的細色條與編號用芥末黃（`--bar`）；
  標題不加底、不加框（2026-12-28 拿掉原本的細格線橫幅）。選擇考試、各考試主選單、登入註冊頁最上面有品牌列 `templates/_brand.html`（透明底 Logo）
- 顏色全部來自 `static/theme.css` 的變數：主色 `--primary`（近黑）、文字 `--ink`／`--muted`、框線 `--line`、底色 `--bg`，
  以及狀態色 `--ok`（對）、`--bad`（錯）、`--warn`（提醒）、`--star`（收藏），各有 `-50` 淺底與 `-ink` 深字
- 各頁的樣式寫在自己的 `<style>` 裡；全系統共用的外觀（按鈕形狀、卡片圓角、品牌列）寫在 `theme.css` 最後的「學習系統的官網風格外觀」，
  選擇器一律用 `body:not(.site)` 開頭，才蓋得過各頁樣式、又不會影響官網（官網是 `<body class="site">`）
- **不用漸層、不用模糊陰影**，層次用細線框：頁面上的白底卡片不加外框、浮在白底上的小元件才用 `box-shadow: var(--edge)`、滑過或選取 `var(--edge-raised)`、橫幅 `var(--edge-hero)`、浮動面板 `var(--edge-pop)`
- **不用 emoji**，圖示一律用線條圖示：樣板寫 `{{ icon('book-open') }}`，JS 寫 `UI.icon('book-open')`，
  圖示在 `static/icons.svg`（缺的就照格式加一個 symbol）。樣板的 `icon()` 會把圖形直接寫進網頁（2026-12-29：以前每次換頁另外下載 `icons.svg`，下載失敗時整頁沒有圖示），輸出不帶引號，不要改回 `<use>`。✓ ✗ ★ ☆ 這類文字符號可以照用
- 新頁面或新樣式**不要寫死色碼**，一律用 `var(--…)`；白色 `#fff` 可以直接寫
- 新樣板的 `<head>` 第一個樣式表要是 `theme.css`，再接 `ui.css`／`exam.css`
- 考試作答頁（聽讀寫說）維持比照雅思電腦考的版面，只套色系
- 寫作 PDF 輸出畫在 canvas 上，`writing_export.js` 用 `themeColor()` 讀同一組變數

## 開發慣例

- 改完一定要實測。本機起 server 後用 `curl` 確認路由、實際送出表單驗證批改
- 有畫面的改動要截圖看過（無頭 Chrome `--screenshot`）
- 每個功能開一個 branch，開 PR 合併進 main，不要直接推 main
- commit 訊息用繁體中文，說明「為什麼改」而不只是「改了什麼」
- **確認按鈕不靠瀏覽器對話框**（2026-12-17 使用者反映「取消停課」按了沒反應：內建瀏覽器或擋掉對話框的瀏覽器 `confirm()` 直接回 false）：`static/confirm_btn.js`（由 `_app_head.html` 載入，後台與學生頁都有）把 `window.confirm` 換成「第一次按，按鈕變「再按一次確認」並在上方顯示提示，6 秒內再按同一顆才送出」。樣板照舊寫 `onclick="return confirm('…')"` 即可
- **不要用行號範圍刪除大段程式碼**。曾經這樣移除 Test 3，結果把夾在中間的
  單字學習函式一起刪掉（PR #15 後的 hotfix 829156d）。用函式名稱定位

## 目前進度

- ✅ 單字學習與圖鑑（滑卡、熟／不熟分區、收藏、音效動畫）；搜尋在單字學習區首頁，跨主題邊打邊搜，拼法相近（打錯字）也找得到，中文意思字不連在一起也算（`learn_search`）；主題圖鑑裡還沒學的字直接顯示單字與意思（灰色卡片，可點開單字卡），熟（綠）、不熟（橘）整張上色，**顏色用低彩度的 `--dex-ok`／`--dex-weak`**（`theme.css`；2026-12 使用者反映 `--ok`／`--warn` 太突兀，試過白底只留小標籤也不要，要「原本的模式但調顏色」；收藏頁、字根整組頁同款）；單字卡（`learn_word`，`ielts.html` 的 view 模式）從圖鑑、收藏（from=favorites）、搜尋（from=search＆q）點進來都帶整份清單，**可以直接滑卡**（右滑熟、左滑不熟、鍵盤左右鍵也是，標完自動換下一張），另有「上一題／下一題」只翻不標，順序和來源頁一樣；**主題的「開始」滑卡、只練不熟區、收藏等滑卡模式也有「上一題／下一題」**（2026-12 使用者要求：下一題＝先跳過不標、上一題＝回去看或改標，改標時熟／不熟數字不重複算；最後一題按下一題就結束這一輪），不要拿掉；**手機滑卡是固定一頁、不捲動**（2026-12 使用者反映手機滑卡會被當成往下捲、卡片沒滑過去）：滑卡模式（開始、只練不熟區、收藏、字根整組背）（點開的單字卡也是）在窄螢幕或觸控螢幕加 `html.fixed-ui`，整頁 `position: fixed` 不捲、卡片 `touch-action: none` 撐滿中間；**一個手機畫面放不下時整張卡的內容一起等比例縮小**（`fitCard()` 對 `.card-inner` 設 `zoom`，最小 0.55 倍，2026-12 使用者要求「容納不下就整體縮小」）；**卡片版面每個字都一樣**（2026-12 使用者反映卡片上字的組成塞太多、換字時整個版面「瞬間縮小」）：卡片只放單字、詞性、意思、例句，最下面固定一排小按鈕 `.tools`（「字的組成」「同家族 N」「動詞變化」（日檢）「AI 記憶法」，沒有的就不出現），字的組成、同家族的字卡、動詞變化、AI 記憶法的細節一律在按了才打開的下方面板 `#more-sheet`（電腦在畫面中間；面板自己可以捲），不要再把這些放回卡片上；手機縮放比例依螢幕算一次（`CARD_REF`，每個字同一個比例），只有特別長的字才多縮；「回主題」和主題標籤排同一行。主題頁的「開始」「只練不熟區」是同高同形的一組膠囊按鈕（橘底／白底細灰框，字數用灰字，不放圖示；2026-12 使用者說原本「好醜」、要求「把 ICON 拿掉」）。單字學習的進度條、熟／不熟按鈕與標籤一律用 `--dex-ok`／`--dex-weak`（2026-12 使用者要求符合系統配色）。結算頁恢復可以捲。電腦版不變。改這頁要用 iPhone／Pixel 模擬實際觸控滑動測試
- ✅ 雅思高頻字庫（原 11，4,324 字）拆進各主題：主題字庫 01–10、12，加上新增的 13 人物性格與情緒、14 日常生活與物品、
  15 通用核心字彙（放不進特定主題的常用字）。改的是 `vocab_master.xlsx` 的「主題」欄，靠「編號」原地更新，學習紀錄不動；
  和主題原本重複的約 240 字放進同一主題，`theme_words` 同拼字只顯示一張卡、字數也只算一次
- ✅ 雅思字庫每個字都有中文意思、詞性、原創例句與中譯（原 11 的 4,080 字原本只有英文解釋，2026-11 補齊，見 `ielts/README.md`）
- ✅ 雅思字庫擴充到 **7,037 個不重複單字**（2026-11 從多益、一般英文字庫補 2,004 字＋新寫 33 字，跨考試重複沒關係，見 `ielts/README.md`）；先前到 5,000 字：從 NGSL 補 488 字（原創中文意思與例句，CC BY-SA 4.0），
  重複字合併成一筆。`run.bat` 匯入後會跑 `tools/dedupe_vocab.py`：同課程同拼字只留一筆（內容最完整、編號最小），
  學習紀錄、收藏、測驗作答與題目 JSON 都轉到留下的那筆。**雅思字庫不能有重複字**，換主題改「主題」欄就好
- ✅ 單字測驗區（拼寫、聽寫、例句填空、選擇題；答錯回不熟區）
- ✅ 建構式字彙：英文字根字首約 190 組（依字源人工挑字），單字卡顯示同家族的字並推薦整組背；英文單字庫拿掉 A–Z 分頁
- ✅ 考試類型選擇頁；多益區（藍色）：5,005 字單字學習＋單字測驗（TSL＋BSL＋NGSL）
- ✅ 英文零基礎（橘色）：學發音（單字＋KK 音標＋正常／慢速發音），加上 2,006 字單字學習＋單字測驗
- ✅ 一般英文（青綠色）：4,032 個日常生活字單字學習＋單字測驗（和零基礎不重複）
- ✅ 管理員後台：單字新增、編輯、刪除（回收區可救回），密碼保護
- ✅ 後台編輯題庫（聽說讀寫）：新增、編輯、刪除題目與整份測驗，草稿上架、回收區可救回
- ✅ 韓檢（莓果紅）：1～6 級分級字庫＋單字學習＋單字測驗（韓語發音、韓文鍵盤、逐級開通的資料欄位）
  - 1～6 級全部完成（6,630 字：796／1,230／1,701／1,182／1,172／549；2026-12 依常用度、衍生字、生活常用字重新分級 1,265 字，規則見 `topik/README.md`）
- ✅ 日檢（抹茶綠）：N5～N1 分級字庫＋單字學習＋單字測驗（讀音、日語發音、羅馬拼音輸入、逐級開通）
  - N5～N1 完成，共 10,097 字（692＋801＋2,432＋3,226＋2,946）：Waller 字表 7,430 字＋JMdict 常用字補充 2,667 字；2026-11 依常用度與漢字難度重新分級，1,240 字換等級，2026-12 再把招呼語等 73 字調低（見 `jlpt/README.md`）。
    換等級只要改 CSV 的「主題」，`import_sheet.py` 會把同課程唯一的同拼字搬過去，不會多出重複字
- ✅ 2026-12-29 例句改成實用句子（使用者要求）：各字庫最短、沒情境的約 3,600 句（英文 4 個字以內、韓文 2 個語節以內、日文 8 個字以內）改寫成
  點餐、購物、問路、看醫生、上班、面試、考試時真的會說的句子；一般句子還沒改。**之後新增或改例句都照這個方向寫**：學生能直接拿去用，不要「He's a good lad.」這種看不出情境的短句。
  雅思例句改 `vocab_master.xlsx`（托福專屬字改 `toefl/toefl_academic.tsv`）後，要重跑 `tools/make_toefl_vocab.py`，托福才會一起更新
- ✅ 2026-12 全部單字庫再檢查（分級與內容）：韓檢重新分級 1,265 字、日檢 73 字；讀音、詞性、例句挖空、重複字、簡體字、意思逐庫比對字典。
  **改單字拼法要列進 `tools/vocab_renames.py`**（`deploy/update.sh` 匯入前會跑），否則會變成新字、舊的那筆和學生紀錄留在舊拼法
- ✅ 學生註冊／登入與工作人員審核開通（依課程開功能、等級、開通與課程日期）；原本的單字、題庫編輯後台暫停
- ✅ 韓檢模擬考 TOPIK I、TOPIK II 各十回（2026-11 從三回逐回補到十回，每回 70／104 題，各回題目不重複；交卷顯示正解與解析、總分與級數；寫作 AI 批改；聽力音檔在櫃台電腦雙擊 `topik_audio.bat` 產生）
- ✅ 日檢模擬考 N5～N1 各 10 回（共 50 回，每回 67／85／102／105／107 題，各回題目不重複）（交卷顯示正解與解析、估計分數；聽解音檔在櫃台電腦雙擊 `jlpt_audio.bat` 產生）
- ✅ 多益模擬考 Part 1～7（每回 200 題拆成七個 Part，聽力美英澳加口音逐句錄音、交卷看解析、錯題本、AI 解釋錯題）
- ✅ 托福單字（2026-12）：約 8,000 字、F01–F16 共 16 個學科主題（校園生活、生物、地科、天文物化…），單字庫＋背單字神器＋字根字首（主選單原本有「托福要背多少字？」，2026-12 使用者要求刪掉，不要加回去）。字庫 `toefl/toefl_vocab.csv` 由 `tools/make_toefl_vocab.py` 產生（雅思字庫重新分主題＋`toefl/toefl_academic.tsv` 新寫的托福學科字，見 `toefl/README.md`），**不要手改 csv**。後台審核頁托福可開「單字庫」「背單字神器」，報名托福全方位的申請會先勾好
- ✅ 托福模擬考（2026-12）：2026 新制閱讀、聽力各 5 回（每回 50／47 題，各回不重複；交卷看解析、錯題本、AI 解釋錯題、1～6 級參考級數）
- ✅ 托福模擬考寫作（Build a Sentence、Write an Email、Academic Discussion）與口說（Listen and Repeat、Take an Interview）各 5 回，AI 老師評分（2026-12）
- ✅ 聽力題庫 **10 回**（L01–L10 完成，各 40 題解析；音檔在櫃台電腦雙擊 `listening_audio.bat` 產生）
- ✅ 閱讀題庫 **10 回**（R01–R10 完成，各 3 篇 40 題含解析；主題不重複，也避開聽力題庫的主題）
- ✅ 寫作題庫 **10 回**（W01–W10 完成；Task 1 線圖與長條圖輪替、Task 2 題型涵蓋同意與否／正反討論／原因對策／雙問題，主題不重複也避開聽力閱讀；電腦考作答介面＋AI 老師批改，作答可輸出 PDF／圖片）
- ✅ 口說題庫 **10 回**（S01–S10；Part 1–3 話題互不重複；比照官方 Part 1–3 流程、錄音作答、AI 老師辨識語音並依四項標準評分）

## 常用指令

```bash
python tools/check_listening.py          # 檢查題庫一致性（改完題目必跑）
python tools/check_ielts_unique.py       # 檢查雅思聽說讀寫各回內容不重複（出新的一回必跑）
python tools/make_listening_audio.py L01 # 產生某回音檔
python tools/make_listening_audio.py --voices   # 列出可用語音
python tools/check_jlpt_mock.py          # 檢查日檢模擬考題庫（改完題目必跑）
python tools/make_jlpt_audio.py          # 產生日檢模擬考聽解音檔
python tools/check_topik_mock.py         # 檢查韓檢模擬考題庫（改完題目必跑）
python tools/make_yonsei.py              # 檢查延世韓語課次表與單字卡（改完 topik/yonsei 必跑）
python tools/check_textbook.py           # 檢查延世韓語選冊、選課、滑卡、測驗與開通權限
python tools/make_textbook_ja.py         # 檢查日文課本課次表與單字卡（改完 jlpt/textbook 必跑）
python tools/check_textbook_ja.py        # 檢查日文課本選冊、選課、順序、測驗與開通權限
python tools/check_word_roots.py         # 檢查字根字首資料（改完 morphology/roots.txt 必跑）
python tools/make_topik_audio.py         # 產生韓檢模擬考聽力音檔
python tools/check_toeic_mock.py         # 檢查多益模擬考題庫（改完題目必跑）
python tools/check_toefl_mock.py          # 檢查托福模擬考題庫（改完題目必跑；櫃台電腦加 --audio 逐句產生錄音並比對）
python tools/check_toefl_ws.py            # 檢查托福寫作、口說題庫（改完必跑；櫃台電腦加 --audio）
python tools/make_kana_audio.py --check   # 量五十音發音檔的音高與長度（重做發音檔後必跑）
python tools/check_ig_pages.py            # 檢查 IG、脆專用頁與名單來源標示
python tools/check_school_mock.py --audio # 檢查官網迷你模考題庫，並實際產生每句錄音比對（改完題目必跑）
python tools/make_toeic_audio.py         # 一次產生多益模擬考全部聽力錄音（平常網站會自己產生）
python tools/check_mock_audio.py --fix   # 全科模擬考錄音逐句重新產生並比對（櫃台電腦跑，約 1 小時；雙擊 mock_audio_check.bat）
python tools/check_ai_tutor.py           # 檢查 AI 學習教練（假 AI，不花錢；--real 用真金鑰）
python tools/check_guide.py              # 檢查第一次操作的使用引導（改學生頁面的 class／id 後必跑）
python tools/make_staff_guide_shots.py   # 重做功能介紹頁的圖（學生頁面改版後在開發環境跑，需要 playwright）
python tools/check_staff_ai_guide.py     # 檢查給專員看的功能介紹（回數、單字數和題庫一致、權限）
python tools/check_bottom_tabs.py        # 檢查學生端每一頁都有功能列（作答中除外）
python tools/check_usage_term.py         # 檢查學生看得到的使用期限與到期提醒
python tools/check_student_login.py      # 檢查學生電子郵件登入、沒信箱／重複的提醒（在資料庫複本上）
python tools/check_bot_check.py          # 檢查防機器人驗證（登入、註冊、忘記密碼、申請帳號）
python tools/check_login_lock.py         # 檢查輸錯鎖定不會同一個網路一起被鎖、走錯入口的提示
python tools/check_register_spam.py      # 檢查擋機器人註冊與後台刪除垃圾註冊（真實學生不能被誤判）
python tools/check_staff_approval.py     # 檢查工作人員／教師帳號申請與開通審核
python tools/check_two_step_approval.py  # 檢查學生開通流程（校區開通→管理者事後檢查）與諮詢表單校區必填
python tools/check_classes.py            # 檢查排課選課扣課系統（點名扣堂、雲端補課、和 AI學習系統同步）
python tools/check_handouts.py           # 檢查拿講義視同扣課的提示、記錄與月底盤點
node tools/check_smart_cut.js            # 檢查雲端課程智慧剪輯的判斷（改 static/smart_cut.js 後必跑，開發環境跑）
python tools/simulate_learners.py 資料夾  # 用正式資料的複本替每位學員模擬扣課、選課、請假、雲端課程與每一頁（主機上跑，不動正式資料）
python tools/check_branch_scope.py       # 檢查各分校只看得到自己分校的學員（清單、件數、直接開網址、新增、匯入）
python tools/check_viewer_attendance.py  # 檢查唯讀人員只能登記出席、只能取消自己登記的，其他修改照舊擋下
python tools/check_line.py               # 檢查 LINE 綁定、通知、登入（假的 LINE，不會真的傳訊息）
python tools/check_agreements.py         # 檢查線上協議書（簽署、加密、自動歸入學員、學生端開關、權限、方案錄入）
python tools/check_student_numbers.py    # 檢查業務專區「新增學號」（編號規則、不重號、帶入協議書、權限）
python tools/check_visitors.py           # 檢查業務專區「訪客建檔」（欄位檢查、搜尋、校區限制、權限）
python tools/check_pplus.py              # 檢查業務專區「P+ 紀錄」（選學員、搜尋、校區限制、權限）
python tools/check_promos.py             # 檢查業務專區「優惠活動」（修改、還原、內文清理、權限）
python tools/check_sales_timetable.py    # 檢查業務專區「課表匯出列印」（各校區、列印、匯出、不外流會議密碼、權限）
python tools/check_staff_hr.py           # 檢查打卡區（建檔、加密、GPS 打卡、公告簽名、排班審核、權限）
python app.py                            # 開發時本機起 server（正式網站在雲端主機，部署用 deploy/update.sh）
```
