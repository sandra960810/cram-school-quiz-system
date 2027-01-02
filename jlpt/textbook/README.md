# 日文課本單字

學生在日檢單字庫選冊數、選課次複習課本單字（2027-01-02 使用者要求「日文同理 N4-N5是用大家的日本語 初階I 到進階II 剩下用TRY」）。
程式在 `textbook.py`（和韓語課本同一套），冊的代號、名稱、跟著哪一級登記在 `textbook_books.py`。
**畫面上一律叫「日文課本」「日文 初階I」，不寫教材書名**。

| 代號 | 畫面名稱 | 教材 | 課次 | 級數 |
|---|---|---|---|---|
| J1 | 初階I | 大家的日本語 初級I 改訂版 | 1～12 | N5 |
| J2 | 初階II | 大家的日本語 初級II 改訂版 | 13～25 | N5 |
| J3 | 進階I | 大家的日本語 進階I 改訂版 | 26～38 | N4 |
| J4 | 進階II | 大家的日本語 進階II 改訂版 | 39～50 | N4 |
| J5～J7 | N3、N2、N1 | TRY! 系列 | 依章節 | N3～N1 |

- `books.json`：哪幾冊給學生看（鍵是代號的數字）。`published` 是 false 的學生完全看不到
- `lessons.csv`：冊、課、單元、單字，順序照來源的課本單字表。寫法統一成 `jlpt_vocab.csv` 的寫法（きのう→昨日、〜ます→原形）
- `extra_vocab.csv`：課本有、`jlpt_vocab.csv` 沒有的字（欄位相同，主題固定「日文課本」），`deploy/update.sh` 會匯入
- `pending.csv`：**只有一份來源有、還沒公開的字**。老師核對課本後，把要的字加進 `lessons.csv`（字庫沒有的同時補 `extra_vocab.csv`）

## 來源與整理方式（J1～J4）

只取「哪一課有哪些單字」，每一課都用兩份獨立整理的公開單字表比對，**兩份都有的才公開**：

- 第 1～25 課：[pixel404dot/learnjp](https://github.com/pixel404dot/learnjp)（MIT）、[LeoWahatta/shinko-maindo](https://github.com/LeoWahatta/shinko-maindo)（MIT）
- 第 26～50 課：[D-EVIKAA/n4-kotoba](https://github.com/D-EVIKAA/n4-kotoba)、[Kaos1105/Minna-no-nihongo-n4](https://github.com/Kaos1105/Minna-no-nihongo-n4)（兩份都沒有標示授權，只拿來比對單字所在的課次，沒有收錄它們的翻譯或說明）

註明「禁止商業使用」或「僅限個人」的單字表沒有使用。教材本身的著作權屬於原出版社，上面的 MIT 只代表整理者的授權，不代表出版社授權。

略過不收：課本裡虛構的公司、店名、人名、節目名稱，城市與景點名稱，單獨背沒有意義的助詞，以及整句的會話。

**沒有逐字對過課本**，老師發現漏字或多字直接改 `lessons.csv`。中文意思、例句、例句中譯都是本專案自己寫的，
沒有收錄課本的課文、例句、圖片或音檔。本專案與原出版社沒有從屬或合作關係。

## 改完必跑

    python tools/make_textbook_ja.py     # 資料：缺單字卡、重複、讀音、例句標記
    python tools/check_textbook_ja.py    # 網頁：選冊、選課、順序、測驗、開通權限
