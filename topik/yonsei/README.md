# 延世韓語課本單字（第 1～4 冊）

學生在韓檢單字庫選冊數、選課次複習課本單字。程式在 `textbook.py`。

- `books.json`：哪幾冊給學生看。**`published` 要和補習班實際用的課本對照過才改成 true**
- `lessons.csv`：冊、課、單元、單字，順序照課本
- `extra_vocab.csv`：課本有、`topik_vocab.csv` 沒有的字（欄位相同，主題固定是「延世韓語課本」），`deploy/update.sh` 會匯入

## 來源

課次與單字順序取自 [Open Yonsei Korean Vocabulary](https://github.com/Amulopapa67/open-yonsei-korean-vocabulary) v0.1.0
（Open Yonsei Korean Vocabulary contributors，CC BY-SA 3.0），`lessons.csv` 以同樣授權分享。
改動：只取第 1～4 冊的韓文單字；去掉助詞、語尾與活用形；改正錯字；統一寫法（清單在 `tools/make_yonsei.py`）。
原資料沒有註明課本是新版或舊版，也註明部分內容仍待核對。

2027-01 核對結果：補習班用的是**舊版**（聯經「最權威的延世大學韓國語課本」1～4，使用者確認）。
課次主題和聯經課本的公開目錄一致；第 1、4 冊再和聯經公開的課本解答比對語彙題，答案裡的字分別有 97／111、224／256 在同一課找得到
（其餘多半是複習別課的字，少數這份課次表沒有收）。**沒有逐字對過課本**，老師發現漏字或多字直接改 `lessons.csv`。
新版是「새 연세한국어」（冊數寫 1-1、1-2），內容不同，不能用這份。

中文意思、例句、例句中譯都是本專案自己寫的，沒有收錄課本的課文、例句、圖片或音檔。
本專案與延世大學、延世大學韓國語學堂沒有從屬或合作關係，「延世」只用來說明對應的教材。

## 增加或公開一冊

1. 課本版本不同時，直接改 `lessons.csv` 那一冊的內容
2. 跑 `python tools/make_yonsei.py`，把列出的缺字補進 `extra_vocab.csv`（例句用 `[ ]` 標填空處）
3. 和課本對照後，把 `books.json` 該冊改成 true，再跑一次檢查
