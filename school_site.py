"""趨勢補習班的公開官網（給 Google 搜尋得到的那一面）。

- 首頁 /、課程 /courses/<考試>、校區 /campus/<校區>、免費諮詢表單 /contact、迷你模考入口 /mock-test、個資說明 /privacy
- SEO：每頁的 title／description／canonical／Open Graph、JSON-LD 結構化資料、/sitemap.xml、/robots.txt
  學生的測驗系統（/dashboard、/learn…）一律加 X-Robots-Tag: noindex，不讓 Google 收錄學生頁面
- 補習班資料（電話、地址、LINE…）在 public_site/site_info.json，空白的欄位網頁顯示「待填」，結構化資料會略過
- 諮詢名單是個資：存在 instance/leads.db（獨立的檔案、不進 git，不和 quiz.db 放一起，因為 quiz.db 有進 git），
  只有工作人員登入後台才看得到（/admin/leads），可以匯出 Excel 用的 CSV
"""
import csv
import io
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from flask import (Blueprint, Response, abort, redirect, render_template, request, session, url_for)

import admin

bp = Blueprint('site', __name__)
_ = {}

HERE = os.path.dirname(os.path.abspath(__file__))
INFO_PATH = os.path.join(HERE, 'public_site', 'site_info.json')
TW = timezone(timedelta(hours=8))

# 課程頁：只寫網站上真的有的東西，上課時間、師資、費用由 site_info.json 填
# points 是學員線上學習系統（單字學習、模擬考）在該科的功能。2026-11 使用者決定系統上線，官網要介紹：
# 各科專屬頁面與課程頁只列該科，主頁面列全部。只寫系統真的有的東西
COURSES = [
    {"key": "toeic", "name": "多益", "en": "TOEIC", "title": "多益補習班｜多益全方位課程",
     "lead": "從職場情境單字到聽力閱讀，一步步把多益分數往上拉。",
     "kw": ["多益補習班", "多益課程", "TOEIC 補習", "多益單字"],
     "sys": ["單字 5,005 字", "Part 1～7 模考各 5 回", "背單字神器 5 種題型", "AI 錯題解釋"],
     "points": ["5,005 個多益職場單字，依主題分類，滑卡就能背",
                "「背單字神器」拼寫、聽寫、例句填空、選擇題輪流練",
                "答錯的字自動回到不熟區，下次優先複習",
                "多益模擬考 Part 1～7 各 5 回、共 1,000 題，交卷看解析，錯題自動收進錯題本"]},
    {"key": "ielts", "name": "雅思", "en": "IELTS", "title": "雅思補習班｜雅思全方位課程",
     "lead": "聽說讀寫四科完整備考，比照電腦考介面練習。",
     "kw": ["雅思補習班", "雅思課程", "IELTS 補習", "雅思口說", "雅思寫作"],
     "sys": ["單字 7,037 字", "聽說讀寫模考各 10 回", "AI 批改寫作", "AI 評分口說"],
     "points": ["7,037 個雅思不重複單字，分 14 個主題",
                "聽力、閱讀、寫作、口說各 10 回自製模擬題，比照電腦考版面",
                "寫作、口說有 AI 老師依官方標準評分（模擬，不等於真實考試）"]},
    {"key": "toefl", "name": "托福", "en": "TOEFL", "title": "托福補習班｜托福全方位課程",
     "lead": "托福全方位課程。",
     "kw": ["托福補習班", "托福課程", "TOEFL 補習"],
     "sys": ["單字 7,973 字", "新制閱讀・聽力模考各 5 回", "AI 錯題解釋", "AI 記憶法"],
     "points": []},
    {"key": "jlpt", "name": "日文", "exam": "日檢", "form": "日文", "en": "JLPT", "title": "日文補習班｜日檢 N5～N1 課程",
     "lead": "從五十音到 N1，依等級學單字、做模擬考。",
     "kw": ["日文補習班", "日檢補習班", "JLPT", "日檢 N1", "日檢 N2", "日語課程"],
     "sys": ["單字 10,097 字", "N5～N1 模考各 10 回", "AI 錯題解釋", "AI 記憶法"],
     "points": ["N5～N1 分級單字共 10,097 字，附假名讀音與動詞變化",
                "日檢模擬考 N5～N1 各 10 回，交卷看正解、解析與估計分數",
                "羅馬拼音自動轉假名，沒有日文輸入法也能練打字"]},
    {"key": "topik", "name": "韓文", "exam": "韓檢", "form": "韓文", "en": "TOPIK", "title": "韓文補習班｜韓檢 TOPIK 課程",
     "lead": "TOPIK I、II 一次準備，1～6 級分級學習。",
     "kw": ["韓文補習班", "韓檢補習班", "TOPIK", "韓語課程", "韓檢中級"],
     "sys": ["單字 6,630 字", "TOPIK I／II 模考各 10 回", "AI 批改寫作", "AI 錯題解釋"],
     "points": ["1～6 級分級單字共 6,630 字，韓語發音",
                "TOPIK I、TOPIK II 模擬考各 10 回，算總分與級數",
                "韓檢寫作有 AI 老師批改（模擬，不等於真實考試）"]},
    # 零基礎英文（2026-11 使用者要求「加入零基礎英文的區塊，算一個科目」）：系統裡的英文零基礎＋一般英文
    {"key": "basic", "name": "零基礎英文", "en": "BASIC", "title": "英文補習班｜零基礎英文課程",
     "hero": ["零基礎英文", "從發音開始學"],
     "lead": "英文從零開始：發音、KK 音標、生活單字，一步步把基礎打穩。",
     "kw": ["英文零基礎", "英文補習班", "英文發音", "KK 音標", "成人英文"],
     "sys": ["零基礎 2,006 字＋KK 音標", "一般英文 4,032 字", "AI 記憶法"],
     "points": ["英文零基礎 2,006 字，每個字有 KK 音標，可以正常速度或慢慢聽",
                "一般英文 4,032 個日常生活字，和零基礎不重複",
                "「背單字神器」拼寫、聽寫、例句填空、選擇題輪流練，答錯的字自動回到不熟區"]},
]
COURSE_MAP = {c['key']: c for c in COURSES}
# 為什麼選驅勢（2026-11 使用者提供補習班手冊「Trinity is the best choice」，說「這裡面的內容都可以用」）。
# (標題, 說明, 短說明)：主頁面「為什麼選驅勢」用說明，各科專屬頁面的學校介紹用短說明。只寫手冊上有的；使用者要求只放前六點，第七點是線上直播課（原本在「課程招生中」，該區塊使用者要求拿掉）
# 各科課程介紹（使用者提供的文案，照原文放；2026-11 使用者先給多益）。有的科目在各科頁面（?exam=）的「關於驅勢」右邊與下方顯示，
# 取代原本的照片課程卡。其他科目之後照同樣格式加
PROGRAMS = {
    "toeic": {
        "title": "多益 TOEIC 700-900 高分攻略",
        "tags": ["實體課", "線上直播", "專屬 AI學習系統"],
        "sub": "從英文基礎建立到多益高分，打造完整的多益學習計畫！",
        "intro": "驅勢英日韓結合專業師資、系統化教學、線上單字庫及 AI 多益模考系統，讓學員不只學會解題技巧，更能有效提升英文實力，朝多益 650、750、900 分的目標邁進！",
        "feat_title": "八大多益課程特色",
        "features": [
            ("完整分級教學，循序漸進提升實力", "依照學員的英文程度及目標分數，規劃適合的學習課程，從基礎文法、核心字彙到進階解題技巧，有系統地建立多益應考能力。", [], "layers"),
            ("專業多益師資，掌握高分解題技巧", "透過老師的專業教學，掌握常考題型、出題方向、關鍵字辨識及時間分配技巧，提升答題速度與正確率。", [], "teacher"),
            ("多益 Part 1～7 完整題型訓練", "全面強化聽力與閱讀能力，熟悉各類題型及解題策略。",
             [("Part 1", "照片描述"), ("Part 2", "應答問題"), ("Part 3", "簡短對話"), ("Part 4", "簡短獨白"),
              ("Part 5", "句子填空"), ("Part 6", "段落填空"), ("Part 7", "閱讀理解")], "clipboard"),
            ("多益核心 5,000 字彙，建立高分基礎", "結合商務、職場、旅遊、金融、行銷及日常生活等多益常考主題，補充高頻單字、同義詞、近義詞及常用搭配詞，提升字彙理解與應用能力。", [], "library"),
            ("多益必考文法與閱讀技巧", "系統化整理多益常考文法，包含詞性、時態、分詞、關係子句及各類句型，搭配長篇閱讀訓練，提升文章理解與快速解題能力。", [], "book-open"),
            ("AI 智慧多益模考系統", "結合線上模擬測驗與刷題練習，熟悉多益考試節奏，透過反覆練習掌握自身學習狀況，針對弱項加強訓練，讓每一次練習更有方向。", [], "bot"),
            ("線上英文單字庫，隨時隨地學習", "課堂學習搭配線上單字庫，善用通勤及零碎時間累積字彙量，讓課前預習、課後複習更有效率。", [], "swipe"),
            ("實體課程＋真人線上直播，彈性學習", "提供實體教室及真人線上直播課程，配合上班族與學生的生活時間，讓學習不受地點限制，兼顧工作、生活與英文進修。", [], "monitor"),
        ],
        "close_title": "不只是多益補習，更是完整的多益高分學習方案",
        "close_tags": ["英文實力提升", "多益核心題型解析", "專屬 AI學習系統"],
        "close": ["從課堂上的英文實力養成、多益核心題型解析與高分解題技巧，到課後自主複習、AI 智慧刷題及考前實戰模擬，打造完整且系統化的學習計畫。",
                  "不只掌握多益應試技巧，更能全面提升英文實力，讓每一次學習都有效累積，穩步邁向多益高分目標！"],
    },
    # 雅思：2026-11 使用者提供的課程文案，照原文放（不要改寫）
    "ielts": {
        "title": "雅思 IELTS 課程｜邁向雅思6.5-8分",
        "tags": ["全面英文實力提升", "雅思核心題型解析", "專屬 AI學習系統"],
        "tag_sep": "×",
        "sub": "",
        "intro": "無論是出國留學、海外工作、移民申請，或提升國際英語競爭力，驅勢英日韓結合專業師資、系統化教學、AI學習系統及知識背景單字庫，全面強化聽、說、讀、寫四大能力，協助學員朝 IELTS 6.5-8分的目標邁進！",
        "feat_title": "八大雅思課程特色",
        "features": [
            {"t": "完整分級教學，建立英文核心實力", "icon": "layers",
             "d": ["依照學員的英文程度及目標分數，規劃適合的學習方向，從初階~高階文法、核心字彙、從日常生活到高階知識背景英文，循序漸進提升語言實力。"]},
            {"t": "專業雅思師資，掌握高分應試技巧", "icon": "teacher",
             "d": ["深入解析雅思核心題型、評分標準及常見失分原因，透過系統化教學，掌握答題策略、時間分配及高分解題技巧。"]},
            {"t": "雅思聽說讀寫四大能力訓練", "icon": "clipboard", "wide": True, "list": True,
             "parts": [("Listening 聽力", "強化關鍵字辨識、同義詞轉換、不同口音理解及聽力解題技巧。"),
                       ("Speaking 口說", "針對 Part 1～3 進行主題式口說訓練，提升流暢度、邏輯表達、字彙運用及發音能力。"),
                       ("Reading 閱讀", "掌握文章架構、快速定位、長篇閱讀理解及各類題型解題技巧。"),
                       ("Writing 寫作", "針對 Academic Task 1 圖表分析及 Task 2 議論文寫作，強化文章架構、論點發展及進階句型應用。")]},
            {"t": "專屬 AI學習系統", "icon": "bot", "wide": True, "list": True,
             "d": ["突破傳統課堂學習限制，結合 AI 科技與自主學習，讓學員在課後也能持續強化英文實力。"],
             "parts": [("AI 聽寫訓練", "透過單字、句型及聽寫題練習，強化聽力辨識、拼字正確率及語音理解能力。"),
                       ("AI 口說練習", "結合雅思常考主題，反覆練習英文口說，提升表達流暢度及語言組織能力。"),
                       ("AI 寫作練習", "透過主題式寫作訓練，加強文法、字彙運用、文章架構及邏輯表達能力。")],
             "after": ["讓學習不再受限於課堂時間，隨時隨地練習，持續累積英文實力。"]},
            {"t": "雅思知識背景單字庫", "icon": "library",
             "d": ["系統化整理雅思及學術英文常見主題字彙，涵蓋教育、科技、人工智慧、環境、能源、醫療健康、經濟、文化、心理學、社會議題及全球化等領域。",
                   "結合高頻字彙、同義詞、近義詞、學術用語及主題背景知識，不只是背單字，更能理解單字在不同情境中的實際應用，全面提升閱讀、口說及寫作能力。"]},
            {"t": "主題式教學，建立國際視野", "icon": "globe",
             "d": ["透過新聞閱讀、國際時事及學術議題討論，累積多元知識背景，培養獨立思考、議題分析及邏輯表達能力，讓雅思口說更有內容、寫作更有深度。"]},
            {"t": "口說與寫作實戰訓練", "icon": "mic",
             "d": ["結合專業教師指導與 AI 自主練習，透過主題式口說、寫作架構分析及實戰演練，改善文法錯誤、字彙運用及表達方式，逐步提升口說與寫作表現。"]},
            {"t": "實體課程×真人線上直播×專屬AI 智慧學習", "icon": "monitor", "full": True,
             "d": ["提供實體教室與真人線上直播課程，搭配專屬 AI學習系統及線上知識背景單字庫，打造不受時間與地點限制的多元學習環境。"]},
        ],
        "close_title": "不只是雅思補習，更是完整的國際英語學習方案",
        "close_tags": ["專業師資授課", "雅思核心題型解析", "專屬AI 智慧學習", "知識背景單字庫"],
        "close": [
            "從課堂上的英文實力養成、學術英文應用及雅思核心題型解析，到課後 AI 聽寫、口說、寫作練習與考前實戰演練，建立完整且系統化的學習循環。",
            "不只掌握雅思高分應試技巧，更能全面提升英文實力、累積國際知識背景，讓英文成為未來海外留學、國際職涯及跨文化溝通的重要競爭力！",
        ],
    },
    # 韓文：2026-11 使用者提供的課程文案，照原文放（不要改寫；只拿掉原文裡多出來的 ** 記號）
    "topik": {
        "title": "韓文課程｜從零基礎到 TOPIK 韓檢 6 級，完整韓語學習計畫",
        "tags": ["實體課程", "真人線上直播課程", "專屬 AI學習系統"],
        "tag_sep": "×",
        "sub": "",
        "intro": ["無論是喜歡韓國文化、韓劇、K-POP，想赴韓旅遊、留學、工作，或取得 TOPIK 韓國語能力檢定證照，驅勢英日韓提供從零基礎到高階的完整分級課程，結合專業韓文師資、系統化教材及專屬 AI學習系統，打造全方位的韓語學習環境。",
                  "從基礎發音、文法、字彙、生活會話，到進階閱讀、主題討論及韓檢題型解析，搭配線上韓文單字庫、韓檢模考、題庫刷題及 AI 寫作批改，讓學員不只學會韓文，更能真正運用韓文！"],
        "feat_title": "6大韓文課程特色",
        "features": [
            {"t": "零基礎至高階，完整分級教學", "icon": "layers", "wide": True, "list": True,
             "d": ["從韓文 40 音發音入門到 TOPIK 韓檢 6 級，依照學員的韓文程度及學習目標，提供系統化、階段式的課程規劃。"],
             "parts": [("零基礎入門班", "韓文 40 音、收尾音、發音規則及單字拼讀。"),
                       ("初級 1～2 級", "基礎文法及日常用語、生活字彙。"),
                       ("中級 3～4 級", "進階文法、情境會話、文章閱讀。"),
                       ("中高級 5 級", "中高階文法、進階閱讀、主題式會話。"),
                       ("高級 6 級", "高階文法、深度閱讀、新聞討論。")]},
            {"t": "專業韓文師資，系統化教材", "icon": "teacher",
             "d": ["結合延世韓國語教材與教師補充教材，透過循序漸進的教學方式，建立扎實的韓文文法、字彙及句型基礎，兼顧韓語實際應用與檢定需求。"]},
            {"t": "文法＋會話整合式教學", "icon": "book-open",
             "d": ["不再只是死背單字與文法，而是將文法、句型與生活情境相互結合，透過課堂互動及反覆練習，讓學員從理解韓文到自然開口說韓文，真正將所學運用於日常生活。"]},
            {"t": "中高級主題閱讀與深度會話", "icon": "globe",
             "d": ["針對具備韓文基礎、希望持續精進的學員，規劃中高級及高階韓語課程。",
                   "透過韓國新聞、文化、社會時事及多元主題文章，累積進階字彙、背景知識與道地韓語表達方式，培養閱讀理解、獨立思考及深度溝通能力。",
                   "讓已取得韓檢證照的學員，也能持續突破語言學習瓶頸，進一步提升高階韓語應用能力。"]},
            {"t": "精緻小班制，增加口說互動機會", "icon": "mic",
             "d": ["採用小班制教學，讓老師能掌握每位學員的學習狀況，透過課堂問答、情境演練及口說互動，增加實際開口練習的機會，建立使用韓文的自信。"]},
            {"t": "專屬 AI學習系統", "icon": "bot", "full": True, "list": True,
             "d": ["結合專業教師授課與 AI 智慧科技，打造專屬韓語自主學習平台，讓學員從課堂學習延伸至課後複習及考前實戰演練。"],
             "parts": [("韓文核心單字庫｜系統化累積字彙實力", "涵蓋韓檢初級、中級及高級核心字彙，搭配日常生活常用單字，隨時隨地進行單字學習與複習。"),
                       ("TOPIK I／TOPIK II 線上韓檢模考｜考前實戰演練", "提供 TOPIK I（1～2 級）及 TOPIK II（3～6 級）線上模擬測驗，熟悉考試架構、題型及時間分配，掌握自身應試實力。"),
                       ("韓檢選擇題題庫｜反覆刷題強化解題能力", "透過韓檢聽力及閱讀選擇題練習，熟悉常見出題方向，強化文法、字彙及閱讀理解能力，提升答題速度與正確率。"),
                       ("AI 韓檢寫作批改｜提升高階寫作實力", "透過 AI 智慧修改及寫作建議，針對文法、字彙運用、句型表達、文章架構及邏輯組織進行練習與修正，逐步提升韓檢寫作能力。")]},
        ],
        # 原文的「09｜實體課程 × 真人線上直播 × AI 自主學習」放在結語區的標籤
        "close_title": "不只是韓文補習，更是結合 AI 科技的完整韓語學習方案",
        "close_tags": ["實體課程", "真人線上直播", "AI 自主學習"],
        "close": [
            "結合三大學習模式，突破傳統課堂學習的時間與空間限制，打造更完整、更彈性的韓語學習環境。",
            "從基礎發音、文法及字彙累積，到生活會話、進階閱讀、主題討論及韓檢核心題型解析，搭配課後單字複習、線上刷題、AI 寫作批改及考前實戰模考，建立完整且系統化的韓語學習循環。",
            "不只為了取得理想的韓檢成績，更讓學員真正具備運用韓語的能力，讓韓文成為日常生活、海外留學、國際職涯及跨文化交流的重要競爭力！",
        ],
        "close_parts": [("實體課程", "面對面專業教學，增加師生互動與口說練習機會。"),
                        ("真人線上直播課程", "不受地點限制，即時與老師及同學互動學習。"),
                        ("專屬 AI學習系統", "善用零碎時間進行單字複習、韓檢刷題、線上模考及 AI 寫作練習。")],
    },
    # 日文：2026-11 使用者提供的課程文案，照原文放（不要改寫；只拿掉原文裡多出來的 ** 記號與空白條列）。使用者附的長條圖「圖片參考就好」，沒放；
    # 使用者同意：標題「九大」改「六大」（實際六點），拿掉系統還沒有的「AI 日語口說練習」「AI 日文造句與文法修改」
    "jlpt": {
        "title": "從零基礎到 JLPT 日檢 N1，完整日語學習計畫",
        "tags": ["實體課程", "真人線上直播課程", "專屬 AI學習系統"],
        "tag_sep": "×",
        "sub": "日語實力提升 × 文法與會話整合式教學 × JLPT 日檢高分攻略",
        "intro": ["無論是喜歡日本文化、動漫、日劇，想赴日旅遊、留學、工作，或取得 JLPT 日本語能力試驗證照，驅勢英日韓提供從零基礎到高階的完整分級課程，結合專業日文師資、系統化教材及專屬 AI學習系統，打造全方位的日語學習環境。",
                  "透過文法與會話整合式教學，從日文 50 音、基礎文法、核心字彙、生活會話，到進階閱讀、主題討論及日檢題型解析，讓學員不只學會日文文法，更能自然開口說日文，真正將日語運用於生活與職場！"],
        "feat_title": "六大日文課程特色",
        "features": [
            {"t": "零基礎至 N1，完整分級教學", "icon": "layers", "wide": True, "list": True,
             "d": ["從日文 50 音發音入門到 JLPT 日檢 N1，依照學員的日文程度及學習目標，提供系統化、階段式的課程規劃。"],
             "parts": [("零基礎入門班", "平假名、片假名、發音規則及基礎單字拼讀。"),
                       ("N5 初級班", "基礎文法、常用句型、生活字彙及簡易日語會話。"),
                       ("N4 初中級班", "進階基礎文法、日常情境會話及短篇閱讀。"),
                       ("N3 中級班", "進階文法、主題式會話、文章閱讀及日檢題型訓練。"),
                       ("N2 中高級班", "進階字彙、主題討論、新聞閱讀及日語綜合應用。"),
                       ("N1 高級班", "高階文法、深度閱讀、進階會話及日語表達能力訓練。")]},
            {"t": "專業日文師資，系統化教材", "icon": "teacher",
             "d": ["結合《大家的日本語》《TRY》系列教材及教師補充教材，透過循序漸進的教學方式，建立扎實的日文文法、字彙及句型基礎，兼顧日語實際應用與檢定需求。"]},
            {"t": "文法＋主題會話整合式課程，學了就能用", "icon": "book-open", "list": True,
             "d": ["驅勢日文課程採用文法與會話整合式教學，不將文法與口說分開學習，而是透過文法觀念解析、句型變化、情境對話及實際口說練習，讓學員將所學直接運用於日常溝通。"],
             "parts": ["學習文法，同時練習實用會話。",
                       "學習單字，同時掌握句型應用。",
                       "透過情境對話，強化口說反應能力。",
                       "透過課堂互動，培養自然的日語表達能力。",
                       "透過多元生活情境及主題式會話訓練，提升日語表達能力、反應速度及口說流暢度。",
                       "課程主題涵蓋日本旅遊、交通、購物、美食、日常生活、職場溝通、商務應對、日本文化及社會時事等，讓日文不只是課本上的知識，更是生活中能實際運用的語言。"],
             "after": ["不再只是看得懂日文、會做日文考題，更要能開口說日文、靈活運用日文！"]},
            {"t": "中高級主題閱讀與深度會話", "icon": "globe",
             "d": ["針對具備日文基礎、希望持續精進的學員，規劃中高級及高階日語課程。",
                   "透過日本新聞、文化、社會時事及多元主題文章，累積進階字彙、背景知識及道地日語表達方式，培養閱讀理解、獨立思考及深度溝通能力。",
                   "讓已取得日檢證照的學員，也能持續突破語言學習瓶頸，進一步提升高階日語應用能力。"]},
            {"t": "精緻小班制，增加口說互動機會", "icon": "mic",
             "d": ["採用小班制教學，讓老師能掌握每位學員的學習狀況，透過課堂問答、文法應用、情境演練及口說互動，增加實際開口練習的機會，建立使用日文的自信。"]},
            {"t": "專屬 AI學習系統", "icon": "bot", "full": True, "list": True,
             "d": ["結合專業教師授課與 AI 智慧科技，打造專屬日語自主學習平台，讓學員從課堂學習延伸至課後複習及考前實戰演練。"],
             "parts": [("日文核心單字庫｜N5～N1 分級字彙學習", "系統化累積各級日檢核心字彙、常用漢字及生活實用單字，強化課前預習與課後複習。"),
                       ("JLPT 日檢線上模考｜考前實戰演練", "透過 N5～N1 分級模擬測驗，熟悉日檢考試架構、題型及時間分配，掌握自身應試實力。"),
                       ("日檢選擇題題庫｜反覆刷題強化解題能力", "透過字彙、漢字、文法及閱讀等核心題型練習，熟悉常見出題方向，提升答題速度與正確率。")]},
        ],
        # 原文的「09｜實體課程 × 真人線上直播 × AI 自主學習」放在結語區的標籤
        "close_title": "不只是日文補習，更是結合 AI 科技的完整日語學習方案",
        "close_tags": ["實體課程", "真人線上直播", "AI 自主學習"],
        "close": [
            "結合三大學習模式，突破傳統課堂學習的時間與空間限制，打造更完整、更彈性的日語學習環境。",
            "從基礎發音、文法及字彙累積，到生活會話、進階閱讀、主題討論及日檢核心題型解析，搭配課後單字複習、AI 自主學習、線上刷題及考前實戰模考，建立完整且系統化的日語學習循環。",
            "不只為了取得理想的日檢成績，更讓學員真正具備運用日語的能力，讓日文成為日常生活、日本旅遊、海外留學、國際職涯及跨文化交流的重要競爭力！",
        ],
        "close_parts": [("實體課程", "面對面專業教學，增加師生互動及文法、會話練習機會。"),
                        ("真人線上直播課程", "不受地點限制，即時與老師及同學互動學習。"),
                        ("專屬 AI學習系統", "善用零碎時間進行單字複習、日檢刷題、線上模考及日語應用練習。")],
    },
}
# 特色卡統一成 dict：t 標題、d 段落（list）、parts 小項目、icon 圖示、after 小項目後面的段落、wide 佔兩列、list 小項目排成條列
for _pg in PROGRAMS.values():
    _pg["features"] = [f if isinstance(f, dict) else {"t": f[0], "d": [f[1]], "parts": f[2], "icon": f[3], "wide": bool(f[2])}
                       for f in _pg["features"]]

# 學習系統的實際畫面（2026-11 使用者要求「介紹學習系統的地方要放系統預覽圖」）：用示範帳號從系統本身截圖，
# 圖在 static/images/site/system/（2026-11 系統改成官網風格後全部重截；手機圖 420×798、電腦圖 1100×688）。kind：phone 手機畫面、desk 電腦畫面；exams：哪些科目的頁面顯示（主頁面全部顯示）
SYSTEM_SHOTS = [
    # 每一科放自己那一科的系統畫面（2026-11 使用者要求「每一科的預覽圖都要不一樣、要符合系統」）；
    # exams 是要出現在哪些頁面，main＝主頁面（沒帶 ?exam=），主頁面每科挑一張
    {"file": "toeic-learn.webp", "kind": "phone", "title": "單字庫", "sub": "多益 5,005 字滑卡", "exams": {"toeic", "main"}},
    {"file": "toeic-quiz.webp", "kind": "phone", "title": "背單字神器", "sub": "闖關測驗", "exams": {"toeic"}},
    {"file": "toeic-theme.webp", "kind": "phone", "title": "主題圖鑑", "sub": "熟／不熟分區", "exams": {"toeic"}},
    {"file": "toeic-roots.webp", "kind": "desk", "title": "字根字首", "sub": "一次記住一整組字", "exams": {"toeic"}},
    # 2026-12 使用者要求多益區也要介紹模擬考（比照雅思、托福）：示範帳號的多益模擬考首頁
    {"file": "toeic-mock.webp", "kind": "desk", "title": "多益模擬考", "sub": "Part 1～7 各 5 回・1,000 題", "exams": {"toeic"}},
    {"file": "ielts-learn.webp", "kind": "phone", "title": "單字庫", "sub": "雅思 7,037 字滑卡", "exams": {"ielts"}},
    {"file": "ielts-quiz.webp", "kind": "phone", "title": "背單字神器", "sub": "闖關測驗", "exams": {"ielts"}},
    {"file": "ielts-theme.webp", "kind": "phone", "title": "主題圖鑑", "sub": "熟／不熟分區", "exams": {"ielts"}},
    {"file": "ielts-reading.webp", "kind": "desk", "title": "雅思閱讀模考", "sub": "比照電腦考介面", "exams": {"ielts", "main"}},
    {"file": "ielts-writing.webp", "kind": "desk", "title": "雅思寫作模考", "sub": "交卷後 AI 老師批改", "exams": {"ielts"}},
    # 托福（2026-12 使用者要求官網托福也要有 AI學習系統說明）：示範帳號在托福區截的畫面
    {"file": "toefl-learn.webp", "kind": "phone", "title": "單字庫", "sub": "托福 7,973 字滑卡", "exams": {"toefl"}},
    {"file": "toefl-quiz.webp", "kind": "phone", "title": "背單字神器", "sub": "闖關測驗", "exams": {"toefl"}},
    {"file": "toefl-theme.webp", "kind": "phone", "title": "學科主題圖鑑", "sub": "16 個學科主題", "exams": {"toefl"}},
    {"file": "toefl-reading.webp", "kind": "desk", "title": "托福閱讀模考", "sub": "2026 新制補完單字題", "exams": {"toefl", "main"}},
    {"file": "toefl-mock.webp", "kind": "desk", "title": "托福模擬考", "sub": "閱讀、聽力各 5 回", "exams": {"toefl"}},
    {"file": "jlpt-learn.webp", "kind": "phone", "title": "單字庫", "sub": "N5～N1 讀音＋發音", "exams": {"jlpt", "main"}},
    {"file": "jlpt-quiz.webp", "kind": "phone", "title": "背單字神器", "sub": "羅馬拼音打假名", "exams": {"jlpt"}},
    {"file": "jlpt-theme.webp", "kind": "phone", "title": "等級圖鑑", "sub": "依五十音分頁", "exams": {"jlpt"}},
    {"file": "jlpt-mock.webp", "kind": "desk", "title": "日檢模擬考", "sub": "N5～N1 各 10 回", "exams": {"jlpt"}},
    {"file": "jlpt-mock2.webp", "kind": "desk", "title": "文法・讀解", "sub": "交卷看正解與解析", "exams": {"jlpt"}},
    {"file": "topik-learn.webp", "kind": "phone", "title": "單字庫", "sub": "1～6 級韓語發音", "exams": {"topik"}},
    {"file": "topik-quiz.webp", "kind": "phone", "title": "背單字神器", "sub": "闖關測驗", "exams": {"topik"}},
    {"file": "topik-theme.webp", "kind": "phone", "title": "等級圖鑑", "sub": "依子音分頁", "exams": {"topik"}},
    {"file": "topik-reading.webp", "kind": "desk", "title": "韓檢模擬考", "sub": "TOPIK I／II 各 10 回", "exams": {"topik"}},
    {"file": "topik-writing.webp", "kind": "desk", "title": "TOPIK II 寫作", "sub": "韓文鍵盤＋AI 批改", "exams": {"topik", "main"}},
    {"file": "basic-phonics.webp", "kind": "phone", "title": "學發音", "sub": "KK 音標＋慢慢聽", "exams": {"basic", "main"}},
    {"file": "basic-learn.webp", "kind": "phone", "title": "單字庫", "sub": "國中小程度單字", "exams": {"basic"}},
    {"file": "basic-quiz.webp", "kind": "phone", "title": "背單字神器", "sub": "闖關測驗", "exams": {"basic"}},
    {"file": "basic-theme.webp", "kind": "phone", "title": "主題圖鑑", "sub": "熟／不熟分區", "exams": {"basic"}},
]

# （標題, 說明, 短說明, 圖示）圖示是 static/icons.svg 的名稱；各科頁面的學校介紹橫排、每點前面配小圖（2026-11 使用者要求）
WHY = [
    ("學員權益履約保證", "與遠東、永豐銀行簽訂 1,600 萬學員權益履約保證，讓學員更安心。", "與遠東、永豐銀行簽訂 1,600 萬履約保證", "shield"),
    ("專業面談程度分級", "除了電腦與紙筆測驗，每個課程都有專業面談，評估口說、字彙與句型，確實分級，不浪費時間與金錢。", "測驗加專業面談，確實分級", "layers"),
    ("學員導向排課系統", "線上排課系統，在家就能選課排課；教師評比與意見反應功能，和學員一起把關教學品質。", "在家就能線上選課、排課", "calendar"),
    ("專業師資精緻教學", "專任教師團隊全時間專注於教學準備與課程研發。", "專任教師專注教學與課程研發", "teacher"),
    ("循環開課多元課程", "每週超過 100 堂全外語聽說讀寫課程，持續循環開課，隨時都有新班。", "每週超過 100 堂，隨時有新班", "refresh"),
    ("口說課程絕對小班", "認證與實力養成的口說班堅持小班制，互動最充分、練習最有效。", "口說班堅持小班制", "users"),
    ("實體課＋線上直播課", "除了面對面授課、即時提問互動，也有線上直播課，即時互動、彈性上課不受地點限制。", "實體課＋線上直播，上課不受地點限制", "monitor"),
]
# 程度分級制度（2026-11 使用者提供補習班手冊「TRINITY 專業程度分級制度」，要求放在主頁面）。依 CEFR 分 6 級；只寫手冊上有的
CEFR_LEVELS = [
    (1, "Fundamental", "基礎", "A1", ["自然發音", "實用生活字彙"]),
    (2, "Basic 1", "初級", "A2", ["實用生活字彙", "生活會話", "旅遊會話", "初級文法"]),
    (3, "Basic 2", "初中級", "B1", ["字彙倍增法", "生活會話", "旅遊會話", "片語會話", "主題式閱讀", "初中級文法"]),
    (4, "Intermediate 1", "中級", "B2", ["字彙倍增法", "Movie", "新聞會話", "國際新聞閱讀", "主題式討論", "寫作", "學術英文（托福／雅思先修班）", "中級文法"]),
    (5, "Intermediate 2", "中高級", "C1", ["學術英文（托福／雅思先修班）", "主題式討論", "主題式閱讀", "Movie English（影音英文）", "商用英文", "高階文法"]),
    (6, "Advanced", "高級", "C2", ["TED Talks（影音英文）", "CNN／BBC 新聞時事", "主題式討論", "主題式閱讀", "高階會話", "英文雜誌"]),
]
# 各檢定對照：四個分數依序對齊 B1、B2、C1、C2（第 3～6 級）
CEFR_EXAMS = [
    ("全民英檢 GEPT", ["初級", "中級", "中高級", "高級"]),
    ("多益 TOEIC", ["550 以上", "650 以上", "750 以上", "850 以上"]),
    ("雅思 IELTS", ["4 以上", "4.5～5 以上", "5.5～6 以上", "7 以上"]),
    ("托福 TOEFL-iBT", ["44 以上", "72 以上", "95 以上", "114 以上"]),   # 2026-11 使用者同意改用 ETS 官方 CEFR 門檻（舊制 0～120 分），和托福頁一致
]
# 各科專屬頁面的 CEFR 對照（2026-11 使用者要求「每一科要放每科的 CEFR」）：A1～C2 六格，沒有對照的留空。
# 多益、雅思、托福照補習班手冊「TRINITY 專業程度分級制度」；日檢照日本語能力試驗官方公告：
# 2025 年 12 月起合格者的成績單附 CEFR 參考等級（jpf.go.jp 2026-01 公告，依總分）。韓檢官方沒有公布 CEFR 對照，不放
CEFR_BY_EXAM = {
    "toeic": {"cells": ["", "", "550 以上", "650 以上", "750 以上", "850 以上"], "src": "依驅勢程度分級制度（補習班手冊）",
              # 卡片顏色照多益證書顏色（依該格的分數落在哪個顏色；2026-11 使用者要求「對照多益證書顏色」）
              "colors": ["", "", "green", "green", "blue", "blue"],
              # 多益分數介紹（2026-11 使用者要求「順便做多益分數介紹」）：ETS 官方的聽力與閱讀測驗架構與證書顏色
              "title": "多益分數介紹",
              "parts": [("總分", "10–990", "聽力＋閱讀，共 200 題、約 2 小時，全部是選擇題"),
                        ("聽力 Listening", "5–495", "100 題、約 45 分鐘：照片描述、應答問題、簡短對話、簡短獨白"),
                        ("閱讀 Reading", "5–495", "100 題、75 分鐘：句子填空、段落填空、閱讀理解")],
              # 各色證書的能力說明（2026-11 使用者要求「多益分數區說明」）：照多益台灣代理忠欣公司的說明，不自己編
              "cert": [("橘色", 10, 215, "orange", "程度可能僅限於單字，無法使用英語工作或與他人溝通。"),
                       ("棕色", 220, 465, "brown", "可進行英文文字溝通，但口語能力限日常生活及少量工作相關語言。"),
                       ("綠色", 470, 725, "green", "英文文字溝通能力尚可，但口語能力可能侷限在日常生活及少量工作相關語言。"),
                       ("藍色", 730, 855, "blue", "可主持英語會議，聽取各方論點、調和不同意見做出結論，也能以英文流暢溝通、表達自己的意見；英語可勝任社交及工作所需。"),
                       ("金色", 860, 990, "gold", "英語能力近似母語。")],
              "cert_src": "各級說明參考多益台灣代理忠欣公司的證書級別說明"},
    # 2026-11 使用者要求「每個科目都跟多益一樣要加上等級說明」：各科的 parts（考試架構與分數）、grades（各級能力說明）
    # 都照官方公布的內容翻譯整理，不自己編；grades 每筆是（級數、分數、色階 1～6、說明），色階用 theme.css 的 --lv1～--lv6
    "ielts": {"cells": ["", "", "4 以上", "4.5～5 以上", "5.5～6 以上", "7 以上"], "src": "依驅勢程度分級制度（補習班手冊）",
              "title": "雅思分數介紹",
              "parts": [("總分 Overall", "Band 0–9", "四項分數平均，進位到最接近的 0.5 分"),
                        ("聽力 Listening", "Band 0–9", "4 個部分、40 題，約 30 分鐘"),
                        ("閱讀 Reading", "Band 0–9", "3 篇文章、40 題，60 分鐘"),
                        ("寫作 Writing", "Band 0–9", "Task 1、Task 2 兩題，60 分鐘"),
                        ("口說 Speaking", "Band 0–9", "和考官一對一面談，3 個部分、11–14 分鐘")],
              "grades_title": "各級分數說明",
              "grades": [("Band 9", "Expert 專家級", 6, "完全掌握英語，使用恰當、準確、流利，理解完整。"),
                         ("Band 8", "Very good 優秀", 5, "完全掌握英語，只偶爾有不成系統的錯誤或用法不當；不熟悉的情況可能誤解，能處理複雜、細節多的論證。"),
                         ("Band 7", "Good 良好", 5, "能掌握英語，但在某些情況偶有錯誤、用法不當或誤解；大致能處理複雜的語言，理解細節推理。"),
                         ("Band 6", "Competent 合格", 4, "雖有一些錯誤、用法不當和誤解，仍能有效運用英語；在熟悉的情況下，能使用和理解相當複雜的語言。"),
                         ("Band 5", "Modest 中等", 3, "部分掌握英語，大多數情況能理解整體意思，但可能常出錯；在自己的領域能處理基本溝通。"),
                         ("Band 4", "Limited 有限", 2, "基本能力只限於熟悉的情況，理解與表達經常出問題。"),
                         ("Band 3", "Extremely limited 極有限", 1, "在非常熟悉的情況下，只能傳達和理解大概的意思，溝通經常中斷。"),
                         ("Band 2", "Intermittent 斷續", 1, "很難理解英語的口語和文字。"),
                         ("Band 1", "Non-user 不會使用", 1, "除了零星幾個單字，無法使用英語。")],
              "grades_src": "各級說明翻譯自雅思官方（IELTS）的分數說明；Band 0 是沒有作答"},
    "toefl": {"cells": ["1–1.5 級\n舊制 0 分以上", "2–2.5 級\n舊制 24 分以上", "3–3.5 級\n舊制 44 分以上", "4–4.5 級\n舊制 72 分以上", "5–5.5 級\n舊制 95 分以上", "6 級\n舊制 114 分以上"],
              "src": "依 ETS 官方 2026 年新計分的 CEFR 對照",   # 2026-11 使用者同意改用官方門檻
              "title": "托福分數介紹",
              "parts": [("總分", "1–6 級", "2026 年 1 月起的新計分：四項分數平均，進位到最接近的 0.5 級；過渡期成績單同時列出舊制 0–120 分"),
                        ("各項分數", "1–6 級", "閱讀、聽力、寫作、口說各自 1–6 級，每 0.5 級一格"),
                        ("CEFR", "A1–C2", "新計分直接對齊 CEFR：同一個級數，在每一項代表同一個 CEFR 等級")],
              "grades_title": "各級分數說明",
              "grades": [("6 級", "C2｜舊制約 114 分以上", 6, "能讀懂範圍廣泛、篇幅長而複雜的文章。"),
                         ("5–5.5 級", "C1｜舊制約 95 分以上", 5, "能讀懂社會、職場或學術生活中篇幅長、內容複雜的文章。"),
                         ("4–4.5 級", "B2｜舊制約 72 分以上", 4, "能讀懂談論時事問題、帶有特定觀點的文章。"),
                         ("3–3.5 級", "B1｜舊制約 44 分以上", 3, "能讀懂對地點、事件的描述，以及敘事中明白表達的感受和觀點。"),
                         ("2–2.5 級", "A2｜舊制約 24 分以上", 2, "能讀懂內容具體、主題熟悉的短而簡單的文章（常用語或工作相關用語）。"),
                         ("1–1.5 級", "A1｜舊制 0 分以上", 1, "能在短文中找到並理解簡單、重要的資訊。")],
              "grades_src": "級數、CEFR 與舊制分數對照照 ETS 官方 2026 年新計分說明；能力說明以 ETS 公布的閱讀能力描述為例翻譯"},
    # 零基礎英文：每個 LEVEL 已寫出 CEFR，不另放 A1～C2 六格（不重複）
    "basic": {              "grades_title": "驅勢程度分級：從 LEVEL 1 開始",
              "grades": [(f"LEVEL {n}", f"{zh}｜{en}｜CEFR {cefr}", n, "、".join(items))
                         for n, en, zh, cefr, items in CEFR_LEVELS],
              "grades_src": "照補習班手冊「TRINITY 專業程度分級制度」；零基礎英文從 LEVEL 1 開始"},
    "jlpt": {"cells": ["N5 合格", "N4 合格\nN3 95～103 分", "N3 104 分以上\nN2 90～111 分", "N2 112 分以上\nN1 100～141 分", "N1 142 分以上", ""],
             "src": "日本語能力試驗官方：2025 年 12 月起，合格者的成績單依總分附上 CEFR 參考等級",
             "title": "日檢分數介紹",
             "parts": [("總分", "0–180", "每一級滿分都是 180 分；總分過合格分數，而且每一科都過門檻才算合格"),
                       ("N1～N3", "三科各 0–60", "言語知識（文字・語彙・文法）、讀解、聽解；每科門檻 19 分"),
                       ("N4、N5", "0–120＋0–60", "言語知識・讀解合計 0–120（門檻 38 分）、聽解 0–60（門檻 19 分）")],
             "grades_title": "各級合格分數與能力說明",
             "grades": [("N1", "合格 100／180 分", 5, "能理解各種場合使用的日語。讀：能讀懂報紙社論、評論等邏輯較複雜或抽象的文章，掌握結構與內容；聽：能聽懂自然速度的對話、新聞、講課，詳細理解內容與邏輯，掌握要點。"),
                        ("N2", "合格 90／180 分", 4, "除了日常場合，也能大致理解更廣泛場合使用的日語。讀：能讀懂報章雜誌的報導、解說與淺顯的評論；聽：能聽懂接近自然速度的對話和新聞，理解內容、人物關係與要點。"),
                        ("N3", "合格 95／180 分", 3, "能大致理解日常場合使用的日語。讀：能讀懂日常話題的具體文章，從報紙標題抓到大概資訊；聽：能聽懂接近自然速度的日常對話，大致理解內容與人物關係。"),
                        ("N4", "合格 90／180 分", 2, "能理解基本的日語。讀：能讀懂用基本單字和漢字寫成、日常生活中熟悉話題的文章；聽：說得稍慢的日常對話，大致都能聽懂。"),
                        ("N5", "合格 80／180 分", 1, "能大致理解基本的日語。讀：能讀懂用平假名、片假名和日常基本漢字寫成的固定詞句與短文；聽：在教室、身邊等常見場合，能從說得慢的簡短對話聽到需要的資訊。")],
             "grades_src": "合格分數與各級能力說明照日本語能力試驗官方的「認定の目安」與合格基準翻譯整理"},
    # 韓檢官方沒有公布 CEFR 對照，所以沒有 cells，只放分數與各級說明
    "topik": {"title": "韓檢分數介紹",
              "parts": [("TOPIK I（1～2 級）", "0–200", "聽力 30 題 40 分鐘、閱讀 40 題 60 分鐘，各 100 分；全部是選擇題"),
                        ("TOPIK II（3～6 級）", "0–300", "聽力 50 題 60 分鐘、寫作 4 題 50 分鐘、閱讀 50 題 70 分鐘，各 100 分"),
                        ("級數", "依總分", "不用選級數報名，考 TOPIK I 或 II，依總分判定級數；沒到最低分不給級")],
              "grades_title": "各級分數與能力說明",
              "grades": [("6 級", "TOPIK II 230 分以上", 6, "能比較準確、流暢地進行專業領域的研究或工作；政治、經濟、社會、文化等不熟悉的主題也能運用。雖然還不到母語者的程度，但表達意思沒有困難。"),
                         ("5 級", "TOPIK II 190 分以上", 5, "能進行一定程度的專業研究或工作；能理解並運用政治、經濟、社會、文化等不熟悉的主題，並依正式／非正式、口語／書面場合適當使用語言。"),
                         ("4 級", "TOPIK II 150 分以上", 4, "能使用公共設施、維持社會關係，也能做一般工作；能理解新聞、報紙中較淺顯的內容，對社會與抽象主題的表達比較準確流暢，理解常用慣用語與代表性的韓國文化。"),
                         ("3 級", "TOPIK II 120 分以上", 3, "日常生活沒有太大困難，能使用各種公共設施、維持社會關係；能以段落為單位理解和表達熟悉的具體主題與社會主題，分得出口語和書面語。"),
                         ("2 級", "TOPIK I 140 分以上", 2, "能打電話、拜託別人等日常生活所需，也能使用郵局、銀行等公共設施；用約 1,500～2,000 個單字，以段落為單位理解和使用熟悉的主題，能區分正式與非正式場合。"),
                         ("1 級", "TOPIK I 80 分以上", 1, "能自我介紹、買東西、點餐等生活必需的基本溝通；能理解和表達自己、家人、興趣、天氣等熟悉的主題，掌握約 800 個基本單字與基本文法，看得懂、寫得出簡單的句子。")],
              "grades_src": "級數門檻與各級說明照韓國國立國際教育院（TOPIK 官方）的等級評價標準翻譯整理；官方沒有公布 CEFR 對照"},
}
# 學員線上學習系統的 AI 功能（ai_tutor.py 真的有的才寫；2026-11 使用者要求系統介紹簡潔、強調 AI）。
# 各科的 sys 是短標籤，「AI」開頭的標籤會標成霧藍色
# 學員線上學習系統的功能（2026-11 使用者要求「每個功能都要寫清楚、排版要融合」）。只寫系統真的有的功能。
# exams：哪些科目有這個功能（basic＝英文基礎）；detail：各科專屬頁面改用的說明（沒寫就用 text）
ALL_SYS = {"toeic", "ielts", "toefl", "jlpt", "topik", "basic"}
SYSTEM_FEATURES = [
    {"title": "單字庫", "ai": False, "exams": ALL_SYS,
     "text": "依主題分類，像滑卡一樣背：右滑熟、左滑不熟，自動分成熟／不熟兩區，可以收藏、跨主題搜尋。多益 5,005、雅思 7,037、托福 7,973、日檢 10,097、韓檢 6,630 字。",
     "detail": {"toeic": "5,005 個多益職場單字依主題分類，像滑卡一樣背：右滑熟、左滑不熟，自動分成熟／不熟兩區，可以收藏、跨主題搜尋。",
                "ielts": "7,037 個雅思不重複單字分 14 個主題，像滑卡一樣背：右滑熟、左滑不熟，自動分成熟／不熟兩區，可以收藏、跨主題搜尋。",
                "toefl": "7,973 個托福單字分 16 個學科主題（校園生活、生物、地球科學、天文物化、歷史、心理…），像滑卡一樣背：右滑熟、左滑不熟，自動分成熟／不熟兩區，可以收藏、跨主題搜尋。",
                "jlpt": "N5～N1 分級共 10,097 字，附假名讀音與動詞變化，點一下就唸；右滑熟、左滑不熟，平假名、片假名、羅馬拼音都搜得到。",
                "topik": "1～6 級分級共 6,630 字，韓語發音、附漢字；右滑熟、左滑不熟，自動分成熟／不熟兩區，可以收藏、搜尋。",
                "basic": "英文零基礎 2,006 字、一般英文 4,032 個日常生活字，右滑熟、左滑不熟，自動分成熟／不熟兩區。"}},
    {"title": "字根字首", "ai": False, "exams": {"toeic", "ielts", "toefl", "basic"},
     "text": "英文單字拆成字首、字根、字尾，看懂一個字就認得同家族的字，系統還會推薦整組一起背。"},
    {"title": "背單字神器", "ai": False, "exams": ALL_SYS,
     "text": "只考學過的字，不熟的優先：拼寫、聽寫、例句填空、選意思、選單字五種題型輪流考，答錯的字自動回到不熟區。",
     "detail": {"jlpt": "只考學過的字，不熟的優先：拼寫、聽寫、例句填空、選擇題輪流考，漢字或假名都算對；沒有日文輸入法也能用羅馬拼音打。",
                "topik": "只考學過的字，不熟的優先：拼寫、聽寫、例句填空、選擇題輪流考，螢幕上有韓文鍵盤，答錯的字自動回到不熟區。"}},
    {"title": "線上模擬考", "ai": False, "exams": {"toeic", "ielts", "toefl", "jlpt", "topik"},
     "text": "多益 Part 1～7 各 5 回、雅思聽說讀寫各 10 回、托福新制閱讀與聽力各 5 回、日檢 N5～N1 各 10 回、韓檢 TOPIK I／II 各 10 回，題目原創，交卷看正解、中文解析與估計分數。",
     "detail": {"toeic": "比照正式多益的七大題型，Part 1～7 各 5 回、共 1,000 題原創題，一個 Part 一張大卡片分開練；聽力用美、英、澳、加四種口音真人語音、只播一次，交卷看正解、中文解析與錄音原文，答錯的題目自動收進錯題本，Part 1～7 都考完換算參考分數。",
                "ielts": "聽力、閱讀、寫作、口說各 10 回原創題，比照雅思電腦考版面；交卷看正解與中文解析，錯題自動收進錯題本。",
                "toefl": "比照托福 2026 年 1 月起的新制，閱讀、聽力各 5 回原創模考：補完單字打字題、生活短文、學術短文，聽力是美國口音真人語音、每組只播一次；交卷看正解、中文解析與錄音原文，換算新制 1～6 級，錯題自動收進錯題本。",
                "jlpt": "N5～N1 各 10 回原創模考，題型比照正式考試；交卷看正解、中文解析、聽解台詞，算出 180 分制估計分數。",
                "topik": "TOPIK I、TOPIK II 各 10 回原創模考，題型、配分比照正式考試；交卷看正解、中文解析、聽力原文，算總分與級數。"}},
    {"title": "學發音", "ai": False, "exams": {"basic"},
     "text": "每個字有 KK 音標，可以正常速度或慢慢聽；也有 -tion、-ed、-ture 等常見字尾的念法。"},
    {"title": "AI 錯題解釋", "ai": True, "viz": "explain", "exams": ALL_SYS,
     "text": "答錯的題目按「問 AI 老師」，用兩句話說明為什麼錯、下次怎麼判斷，還能再練一題類似的題目。"},
    {"title": "AI 弱點練習", "ai": True, "viz": "practice", "exams": ALL_SYS,
     "text": "系統統計你各題型的錯誤率、錯題和不熟的字，AI 針對最弱的地方出 8 題練習，交卷馬上批改。"},
    {"title": "AI 寫作批改", "ai": True, "viz": "writing", "exams": {"ielts", "topik"},
     "text": "雅思寫作依官方四項標準給 Band 分數與修改建議；韓檢寫作四題一次批改、給分數與建議。",
     "detail": {"ielts": "Task 1、Task 2 交卷後，AI 老師依官方四項標準給 Band 分數，指出問題並給修改建議。",
                "topik": "TOPIK II 寫作四題交卷後一次批改，AI 老師給分數、指出問題並給修改建議。"}},
    {"title": "AI 口說評分", "ai": True, "viz": "speaking", "exams": {"ielts"},
     "text": "比照考官流程 Part 1～3 錄音作答，AI 老師依流暢度、字彙、文法、發音四項標準評分並給建議。"},
    {"title": "AI 學習報告", "ai": True, "viz": "report", "exams": ALL_SYS,
     "text": "把學習紀錄整理成一頁報告：成績走勢、需要加強的題型和兩週讀書計畫，可以列印成 PDF。"},
    {"title": "AI 單字記憶法", "ai": True, "viz": "memory", "exams": ALL_SYS,
     "text": "單字卡上按一下，AI 給你一句好記的口訣和一個新例句。"},
]
# 迷你模考：多益、雅思、托福、日檢、韓檢（日檢、韓檢不分級，測完給預估級數；托福 2026-12 加入，照新制給 1–6 級）
MOCKS = [("toeic", "多益"), ("ielts", "雅思"), ("toefl", "托福"), ("jlpt", "日檢"), ("topik", "韓檢")]
MOCKS_READY = {"toeic", "ielts", "toefl", "jlpt", "topik"}   # 已經有題目的迷你模考（school_mock.py、public_site/mock/<考試>.json）
MOCK_BLURB = {"toeic": "聽力＋閱讀 22 題，約 12 分鐘，留資料看預估分數",
              "ielts": "聽力＋閱讀 20 題，約 15 分鐘，留資料看預估 Band",
              "toefl": "比照 2026 新制，聽力＋閱讀 21 題，約 15 分鐘，留資料看預估級數",
              "jlpt": "不用選級數，N5～N1 共 25 題，留資料看預估級數",
              "topik": "不用選級數，1～6 級共 24 題，留資料看預估級數"}
# 日檢、韓檢的分級版迷你模考（2026-12 使用者要求：「測 N5 還是 N4、N3 還是 N2、N2 還是 N1」各一份，韓檢照樣分三份）。
# 兩個級數各 10 題，交卷給建議報考的級數；題目由 tools/make_placement_mocks.py 產生（public_site/mock/jlpt54.json…）
MOCK_VARIANTS = {"jlpt": [("jlpt54", "N5 還是 N4？"), ("jlpt32", "N3 還是 N2？"), ("jlpt21", "N2 還是 N1？")],
                 "topik": [("topik12", "1 級還是 2 級？"), ("topik34", "3 級還是 4 級？"), ("topik56", "5 級還是 6 級？")]}
IDENTITIES = ['學生', '上班族', '家長（幫孩子詢問）', '其他']
CONTACT_TIMES = ['都可以', '平日白天', '平日晚上', '週末']
PUBLIC_PREFIXES = ('/courses', '/campus', '/contact', '/mock-test', '/privacy', '/thanks', '/guide', '/ig', '/threads')


# ---------------------------------------------------------------------------
# 補習班資料
# ---------------------------------------------------------------------------

def info():
    try:
        with open(INFO_PATH, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data.setdefault('name', '趨勢補習班')
    data.setdefault('campuses', [])
    data.setdefault('courses', {})
    for c in data['campuses']:
        c.setdefault('label', c.get('name', '') + '校')
        if not c.get('map_url') and c.get('address'):
            c['map_url'] = 'https://www.google.com/maps/search/?api=1&query=' + quote(f"{data['name']} {c['address']}")
    return data



# ---------------------------------------------------------------------------
# 追蹤碼（2026-12-21 使用者要求「官網設定 SEO 跟追蹤碼」）
# site_info.json 的 tracking 填代碼就啟用，空白＝不放任何追蹤程式。只放在官網公開頁（site/base.html），
# 學生系統與後台不放（個資、而且不需要）。代碼先用格式檢查，填錯的直接忽略，不會把奇怪的字塞進頁面。
# 轉換：送出諮詢表單、迷你模考留資料解鎖成績 → GA4 generate_lead、Google Ads 轉換、Meta 像素 Lead、GTM dataLayer；
# 點 LINE、電話 → GA4 contact／Meta Contact（前端 _tracking.html）。
# ---------------------------------------------------------------------------

TRACKING_FORMATS = {
    'ga4': r'G-[A-Z0-9]{4,20}',
    'gtm': r'GTM-[A-Z0-9]{4,12}',
    'google_ads': r'AW-\d{6,15}',
    'google_ads_lead_label': r'[A-Za-z0-9_-]{4,40}',
    'meta_pixel': r'\d{8,20}',
}


def tracking(d=None):
    """回傳格式正確的追蹤代碼 {ga4, gtm, google_ads, google_ads_lead_label, meta_pixel}，沒填或格式不對的是空字串。"""
    raw = (d or info()).get('tracking') or {}
    out = {}
    for k, pat in TRACKING_FORMATS.items():
        v = str(raw.get(k) or '').strip()
        if k in ('ga4', 'gtm', 'google_ads'):
            v = v.upper()
        out[k] = v if re.fullmatch(pat, v) else ''
    if not out['google_ads']:
        out['google_ads_lead_label'] = ''
    out['on'] = any(out[k] for k in ('ga4', 'gtm', 'google_ads', 'meta_pixel'))
    return out


def queue_lead_event(source, course=''):
    """表單送出成功後記下一筆「名單」轉換，下一個官網頁面（感謝頁、解鎖後的成績頁）送出一次，重新整理不會重複算。"""
    session['track_lead'] = {'source': str(source)[:60], 'course': str(course)[:20]}


def pop_track_events():
    ev = session.pop('track_lead', None)
    return [ev] if ev else []


def campus_of(slug):
    return next((c for c in info()['campuses'] if c.get('slug') == slug), None)


def base_url():
    """正式網址（site_info.json 的 site_url）；還沒有就用目前連進來的網址。"""
    url = (info().get('site_url') or '').strip().rstrip('/')
    return url or request.url_root.rstrip('/')


def abs_url(endpoint, **kw):
    return base_url() + url_for(endpoint, **kw)


def org_jsonld():
    d = info()
    org = {"@context": "https://schema.org", "@type": "EducationalOrganization",
           "name": d['name'], "url": base_url() + '/'}
    alt = [x for x in [d.get('name_en')] + d.get('alt_names', []) if x]
    if alt:
        org['alternateName'] = alt
    for k_src, k_out in ( ('phone', 'telephone'), ('email', 'email'),
                         ('intro', 'description'), ('founded', 'foundingDate')):
        if d.get(k_src):
            org[k_out] = d[k_src]
    if d.get('logo'):
        org['logo'] = base_url() + url_for('static', filename=d['logo'])
    same = [d[k] for k in ('line_url', 'facebook_url', 'instagram_url') if d.get(k)]
    if same:
        org['sameAs'] = same
    deps = [campus_jsonld(c, nested=True) for c in d['campuses']]
    if deps:
        org['department'] = deps
    return org


def campus_jsonld(c, nested=False):
    d = info()
    out = {"@type": "EducationalOrganization", "name": f"{d['name']} {c['label']}",
           "url": abs_url('site.campus', slug=c['slug'])}
    if not nested:
        out["@context"] = "https://schema.org"
    addr = {"@type": "PostalAddress", "addressCountry": "TW", "addressRegion": c.get('city', '')}
    if c.get('address'):
        addr['streetAddress'] = c['address']
    out['address'] = addr
    if c.get('phone') or d.get('phone'):
        out['telephone'] = c.get('phone') or d.get('phone')
    if c.get('map_url'):
        out['hasMap'] = c['map_url']
    geo = campus_geo(c.get('slug'))
    if geo:
        out['geo'] = {"@type": "GeoCoordinates", "latitude": geo[0], "longitude": geo[1]}
    return out


def campus_geo(slug):
    """校區座標（打卡區用的同一組，2026-12 用 Google 地圖查地址得到），給結構化資料的 geo。"""
    try:
        from staff_hr import CAMPUS_COORDS
    except Exception:
        return None
    return CAMPUS_COORDS.get(slug or '')


def map_embed(c):
    """校區頁嵌入的 Google 地圖（不用金鑰的 output=embed）。"""
    if not c.get('address'):
        return ''
    return 'https://www.google.com/maps?output=embed&q=' + quote(f"{info()['name']} {c['address']}")


def breadcrumb(*items):
    """items：(名稱, 網址)…，首頁會自動加在最前面。"""
    items = (('首頁', base_url() + '/'),) + items
    return {"@context": "https://schema.org", "@type": "BreadcrumbList",
            "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": n, "item": u}
                                for i, (n, u) in enumerate(items)]}


def page(template, *, title, description, keywords=(), jsonld=(), **kw):
    d = info()
    full_title = title if d['name'] in title else f"{title}｜{d['name']}"
    track = tracking(d)
    return render_template(template, s=d, track=track, track_events=pop_track_events() if track['on'] else [], courses=COURSES, mocks=MOCKS, mocks_ready=MOCKS_READY, system_features=SYSTEM_FEATURES, system_shots=SYSTEM_SHOTS, cefr_by_exam=CEFR_BY_EXAM, why=WHY, programs=PROGRAMS, cefr_levels=CEFR_LEVELS, cefr_exams=CEFR_EXAMS, mock_blurb=MOCK_BLURB, mock_variants=MOCK_VARIANTS, page_title=full_title,
                           description=description, keywords=', '.join(keywords),
                           canonical=base_url() + request.path,
                           jsonld=[json.dumps(j, ensure_ascii=False).replace('<', '\\u003c') for j in jsonld], **kw)


# ---------------------------------------------------------------------------
# 公開頁面
# ---------------------------------------------------------------------------

@bp.route('/')
def home():
    # 2026-11 使用者要求：官網（含校區）不連到學生系統，已登入的學生也照樣看官網
    d = info()
    towns = '、'.join(c['name'] for c in d['campuses'])
    if not session.get('site_csrf'):          # 首頁主視覺下面直接有諮詢表單（送到 /contact），和諮詢頁共用同一個 csrf
        session['site_csrf'] = secrets.token_hex(16)
    hero = hero_course()
    return page('site/home.html', csrf=session['site_csrf'],
                title=f"{d['name']}｜{towns}多益、雅思、托福、日文、韓文補習班",
                description=f"{d['name']}在{towns}設有校區，提供多益、雅思、托福、日文、韓文課程，"
                            f"專屬學習規劃、免費多益程度測驗。免費諮詢、加 LINE 了解課程。",
                keywords=[f"{c['name']}{k}" for c in d['campuses'][:5] for k in ('補習班', '多益補習班', '英文補習班')]
                         + ['多益補習班', '雅思補習班', '日文補習班', '韓文補習班', '托福補習班'],
                jsonld=[org_jsonld()], hero=hero, reviews=reviews_for(d, hero['c']['key']), promo=current_promo())


# 首頁主視覺的活動輪播（2026-12 使用者要求：主視覺那塊和週年慶訊息輪播，內容參考 FB 封面、排版照官網風格）。
# 只在 start～end（台灣日期，含頭尾）顯示，過了自動消失、主視覺回到只有科技感面板；下次活動改這裡即可
PROMO = {
    'start': '2026-12-03', 'end': '2026-12-25',
    'eyebrow': 'DECEMBER ANNIVERSARY',
    'title': '週年慶',
    'dates': '12/3 – 12/25',
    'tags': ['實體課', '線上直播課', 'AI學習系統'],
    'discount': ('最高享', '85', '折'),
    'benefits': ['加碼送 英日韓課程', '加碼送 專屬 AI學習系統', '第 2 套再享 5 折', '分期付款 0 利率'],
    'line_id': '@qty24085h',
}


def current_promo():
    from datetime import date
    from exams import today_tw
    p = PROMO
    if not p:
        return None
    today, end = today_tw(), date.fromisoformat(p['end'])
    if date.fromisoformat(p['start']) <= today <= end:
        return dict(p, days_left=(end - today).days)   # 倒數天數（最後一天是 0，顯示「最後一天」）
    return None


def reviews_for(d, key, n=9):
    """學員心得（2026-11 使用者要求：廣告進來的首頁，學校與課程介紹下面放學員心得）。
    資料在 site_info.json 的 testimonials，只放補習班提供的真實心得，不要自己編；
    同一個考試的心得排前面，最多 n 則（2026-11 使用者要求每科 9 則，一次看 3 則、左右滑）。沒有資料時樣板顯示「待填」。"""
    rows = [t for t in d.get('testimonials') or [] if isinstance(t, dict) and (t.get('text') or '').strip()]
    rows.sort(key=lambda t: t.get('course') != key)
    for t in rows:
        c = COURSE_MAP.get(t.get('course') or '')
        t['course_name'] = c['name'] if c else ''
    return rows[:n]


def hero_course():
    """首頁最上面顯示哪個考試（2026-11 使用者要求：之後下廣告，從多益廣告點進來最上面就是多益，以此類推）。
    廣告連結加 ?exam=ielts（或 toeic、toefl、jlpt、topik、basic），也認 utm_content／utm_campaign 等於考試代號；
    沒帶或看不懂就是多益、沒有下面的學校與課程介紹、學員心得。網址參數不影響 canonical，搜尋引擎只看到一個首頁。"""
    for k in ('exam', 'utm_content', 'utm_campaign'):
        key = (request.args.get(k) or '').strip().lower()
        if key in COURSE_MAP:
            return {'c': COURSE_MAP[key], 'ad': True}
    return {'c': COURSE_MAP['toeic'], 'ad': False}


@bp.route('/courses')
def courses():
    return page('site/courses.html', title='課程介紹｜多益、雅思、托福、日文、韓文、零基礎英文',
                description=f"{info()['name']}的語言課程：多益、雅思、托福、日文（日檢 N5～N1）、韓文（韓檢 TOPIK），以及零基礎英文。",
                keywords=[k for c in COURSES for k in c['kw'][:2]],
                jsonld=[breadcrumb(('課程介紹', abs_url('site.courses')))])


@bp.route('/courses/<key>')
def course(key):
    c = COURSE_MAP.get(key)
    if not c:
        abort(404)
    d = info()
    towns = '、'.join(x['name'] for x in d['campuses'])
    extra = d['courses'].get(key, {})
    ld = {"@context": "https://schema.org", "@type": "Course", "name": f"{c['name']}（{c['en']}）課程",
          "description": c['lead'], "inLanguage": "zh-TW",
          "provider": {"@type": "EducationalOrganization", "name": d['name'], "url": base_url() + '/'}}
    return page('site/course.html', title=f"{towns.split('、')[0] if towns else ''}{c['title']}",
                description=f"{d['name']}{c['name']}課程：{c['lead']}{towns}校區開課，免費諮詢。",
                keywords=c['kw'] + [f"{x['name']}{c['kw'][0]}" for x in d['campuses']],
                jsonld=[ld, breadcrumb(('課程介紹', abs_url('site.courses')),
                                       (c['name'], abs_url('site.course', key=key)))],
                c=c, extra=extra, reviews=[r for r in reviews_for(d, key) if r.get('course') == key])


# 各校區 × 各課程的在地頁（2026-12-21 使用者要求「SEO 多放一點」）：「桃園多益補習班」這類搜尋直接進到
# 該校區＋該課程的頁面。內容＝課程頁（系統功能、CEFR／分數說明、迷你模考、學員心得）＋該校區地址電話地圖，
# 不另外編課程內容；諮詢按鈕先帶好校區與課程。
# 校區×課程在地頁的地名與科目說法（2026-12-21 使用者要求「桃園多益補習班，各科目加各校區的組合都要埋進去」）：
# 搜尋的人可能打城市（桃園）、車站、行政區或校區名（南崁），科目也有兩種說法（日文／日檢補習班），每種組合都寫進標題以外的關鍵字、說明與內文
CAMPUS_AREAS = {
    'taipei': ['台北', '台北車站', '中正區'],
    'taoyuan': ['桃園', '桃園車站', '桃園區'],
    'nankan': ['南崁', '桃園', '蘆竹'],
    'zhongli': ['中壢', '桃園', '中壢車站'],
    'hsinchu': ['新竹', '新竹車站', '新竹市'],
}


def campus_areas(cp):
    """這個校區附近的人會搜尋的地名，校區名稱排第一"""
    out = [cp['name']] + CAMPUS_AREAS.get(cp.get('slug'), [])
    return list(dict.fromkeys(a for a in out if a))


def course_kinds(c):
    """這個課程的「某某補習班」各種說法（例如日文補習班、日檢補習班）"""
    out = [k for k in c['kw'] if k.endswith('補習班')] or [c['kw'][0]]
    return out


@bp.route('/campus/<slug>/<key>')
def campus_course(slug, key):
    cp, c = campus_of(slug), COURSE_MAP.get(key)
    if not cp or not c:
        abort(404)
    d = info()
    place = f"{d['name']} {cp['label']}"
    loc = {"@type": "Place", "name": place,
           "address": {"@type": "PostalAddress", "addressCountry": "TW", "addressRegion": cp.get('city', ''),
                       "streetAddress": cp.get('address', '')}}
    geo = campus_geo(slug)
    if geo:
        loc['geo'] = {"@type": "GeoCoordinates", "latitude": geo[0], "longitude": geo[1]}
    ld = {"@context": "https://schema.org", "@type": "Course", "name": f"{cp['name']}{c['name']}（{c['en']}）課程",
          "description": c['lead'], "inLanguage": "zh-TW",
          "provider": campus_jsonld(cp, nested=True),
          "hasCourseInstance": [{"@type": "CourseInstance", "courseMode": "Onsite", "location": loc},
                                {"@type": "CourseInstance", "courseMode": "Online"}]}
    kw0 = c['kw'][0]                     # 例如「多益補習班」
    areas = campus_areas(cp)
    kinds = course_kinds(c)
    return page('site/course.html', title=f"{cp['name']}{kw0}｜{place}{c['name']}課程",
                description=f"{place}{c['name']}課程：{c['lead']}"
                            f"{'地址：' + cp['address'] + '。' if cp.get('address') else ''}"
                            f"{'電話 ' + cp['phone'] + '。' if cp.get('phone') else ''}"
                            f"{'、'.join(areas)}的{'、'.join(kinds)}，實體課＋線上直播課，免費諮詢。",
                keywords=[f"{a}{k}" for a in areas for k in list(dict.fromkeys([kw0] + kinds))] + [f"{cp['label']}{c['name']}", f"{cp['name']}{c['name']}課程"]
                         + c['kw'][:2],
                jsonld=[ld, breadcrumb((cp['label'], abs_url('site.campus', slug=slug)),
                                       (f"{cp['name']}{c['name']}課程", abs_url('site.campus_course', slug=slug, key=key)))],
                c=c, extra=d['courses'].get(key, {}), campus=cp, map_src=map_embed(cp), areas=areas, kinds=kinds,
                reviews=[r for r in reviews_for(d, key) if r.get('course') == key])


@bp.route('/campus/<slug>')
def campus(slug):
    c = campus_of(slug)
    if not c:
        abort(404)
    d = info()
    return page('site/campus.html', title=f"{c['name']}補習班｜{d['name']} {c['label']}",
                description=f"{d['name']} {c['label']}：{c['name']}多益、雅思、托福、日文、韓文補習班。"
                            f"地址、電話、上課時間與免費諮詢。",
                keywords=[f"{c['name']}{k}" for k in ('補習班', '多益補習班', '雅思補習班', '日文補習班',
                                                     '韓文補習班', '英文補習班')],
                jsonld=[campus_jsonld(c), breadcrumb((c['label'], abs_url('site.campus', slug=slug)))],
                c=c, map_src=map_embed(c))


# 考試小知識（2026-12-21 使用者要求「科普小知識，各科題型或分數算法的說明可以當 SEO」）：內容在 exam_guides.py
@bp.route('/guide')
def guides():
    import exam_guides as G
    items = [dict(G.GUIDES[k], key=k) for k in G.ORDER]
    return page('site/guides.html', title='考試小知識｜多益、雅思、托福、日檢、韓檢題型與分數怎麼算',
                description='整理多益、雅思、托福、日檢、韓檢的題型、考試時間與計分方式，看懂分數怎麼算、幾分合格、各級代表的程度。',
                keywords=[k for g in items for k in g['kw'][:2]],
                jsonld=[breadcrumb(('考試小知識', abs_url('site.guides')))], items=items)


@bp.route('/guide/<key>')
def guide(key):
    import exam_guides as G
    g = G.GUIDES.get(key)
    if not g:
        abort(404)
    c = COURSE_MAP[key]
    url = abs_url('site.guide', key=key)
    article = {"@context": "https://schema.org", "@type": "Article", "headline": g['h1'], "description": g['desc'],
               "inLanguage": "zh-TW", "dateModified": G.UPDATED, "mainEntityOfPage": url,
               "author": {"@type": "Organization", "name": info()['name'], "url": base_url() + '/'},
               "publisher": {"@type": "Organization", "name": info()['name']}}
    faq = {"@context": "https://schema.org", "@type": "FAQPage",
           "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                          for q, a in g['faq']]}
    return page('site/guide.html', title=g['title'], description=g['desc'], keywords=g['kw'],
                jsonld=[article, faq, breadcrumb(('考試小知識', abs_url('site.guides')), (g['h1'], url))],
                g=dict(g, key=key), c=c, others=[dict(G.GUIDES[k], key=k) for k in G.ORDER if k != key],
                updated=G.UPDATED)


@bp.route('/mock-test')
def mock_test():
    return page('site/mock.html', title='免費迷你模考｜多益、雅思、日檢、韓檢 10 分鐘測程度',
                description='10 分鐘迷你模考，測出多益、雅思、日檢、韓檢的程度，拿到分數、錯題與弱點分析報告。',
                keywords=['多益模擬考', '雅思模擬考', '日檢模擬考', '韓檢模擬考', '免費程度測驗'],
                jsonld=[breadcrumb(('免費迷你模考', abs_url('site.mock_test')))])


# ---------------------------------------------------------------------------
# IG、脆（Threads）專用頁（2027-01 使用者要求加強英文、日文招生，韓文與脆也要）：IG 用 /ig、/ig/japanese…，脆用 /threads、/threads/japanese…，內容相同。
# 從這裡進來的人，諮詢表單與迷你模考的名單 source 都會標「IG 日文」「脆 英文」，後台才分得出是哪個平台、哪個語言帶來的。
# 第一屏是「點一下就會唸」的五十音／字母（和影片同一個主題），有基礎的人再做免費測驗。頁面不給搜尋引擎收錄（內容和課程頁重複）。
# ---------------------------------------------------------------------------

LETTER_WORDS = ['apple 蘋果', 'bag 包包', 'cat 貓', 'dog 狗', 'egg 蛋', 'fish 魚', 'girl 女孩', 'hat 帽子', 'ink 墨水',
                'jam 果醬', 'key 鑰匙', 'lion 獅子', 'milk 牛奶', 'nose 鼻子', 'orange 柳橙', 'pen 筆', 'queen 女王',
                'rice 米飯', 'sun 太陽', 'tea 茶', 'umbrella 雨傘', 'van 廂型車', 'water 水', 'box 箱子', 'yellow 黃色', 'zoo 動物園']

IG_PAGES = {
    'japanese': {'name': '日文', 'course': 'jlpt', 'accent': 'JP', 'lang': 'ja', 'h1': ('日文五十音', '點一下就會唸'),
                 'lead': '從五十音開始，跟著唸就會。', 'pick': ['jlpt'], 'mock': '日檢迷你模考', 'mocks': ['jlpt']},
    'english': {'name': '英文', 'course': 'basic', 'accent': 'EN', 'lang': 'en', 'h1': ('英文 26 個字母', '點一下就會唸'),
                'lead': '從字母和單字開始，跟著唸就會。', 'pick': ['basic', 'toeic', 'ielts', 'toefl'],
                'mock': '多益迷你模考', 'mocks': ['toeic', 'ielts', 'toefl']},
    'korean': {'name': '韓文', 'course': 'topik', 'accent': 'KR', 'lang': 'ko', 'h1': ('韓文 40 音', '點一下就會唸'),
               'lead': '從 40 音開始，跟著唸就會。', 'pick': ['topik'], 'mock': '韓檢迷你模考', 'mocks': ['topik']},
}


def ig_sounds(key):
    """每格 (大字, 小字, 送去發音的文字, 事先做好的音檔或空白)；None 是空格。日文、韓文沿用學生系統的五十音／40 音資料（alphabet.py）。"""
    import alphabet
    if key == 'japanese':
        return 5, [None if c is None else (c[0], c[1], c[0], alphabet.kana_audio(c[0])) for _n, row in alphabet.KANA_BASIC for c in row]
    if key == 'korean':   # 子音單獨送語音會亂唸，照 alphabet.py 的規則唸名稱；母音配 ㅇ
        out = [(c[0], c[2], c[1]) for c in alphabet.HANGUL_CONSONANTS]
        return 5, out + [(v[0], v[1], alphabet.compose('ㅇ', v[0])) for v in alphabet.HANGUL_VOWELS]
    out = []
    for i, w in enumerate(LETTER_WORDS):
        big = chr(65 + i)
        en, zh = w.split(' ')
        out.append((f'{big}{big.lower()}', f'{en} {zh}', f'{big}, {en}'))
    return 4, out


IG_FROM = {'ig': 'IG', 'threads': '脆'}


def _ig_page(template, **kw):
    resp = Response(page(template, **kw))
    resp.headers['X-Robots-Tag'] = 'noindex'
    return resp


@bp.route('/<any(ig, threads):via>')
def ig_home(via):
    return _ig_page('site/ig_home.html', title='選你想學的語言', via=via,
                    description='日文五十音、英文字母、韓文 40 音點一下就會唸，還有免費程度測驗。', igs=IG_PAGES)


@bp.route('/<any(ig, threads):via>/<key>')
def ig_page(via, key):
    g = IG_PAGES.get(key)
    if not g:
        abort(404)
    if not session.get('site_csrf'):
        session['site_csrf'] = secrets.token_hex(16)
    src = session['lead_from'] = f"{IG_FROM[via]} {g['name']}"      # 之後做迷你模考留資料也算這裡來的（save_lead）
    cols, sounds = ig_sounds(key)
    d = info()
    return _ig_page('site/ig.html', title=f"{g['h1'][0]}{g['h1'][1]}",
                    description=f"{g['lead']}免費聽發音、免費測程度。", g=g, src=src, cols=cols, sounds=sounds,
                    csrf=session['site_csrf'], c=COURSE_MAP[g['course']], picks=[COURSE_MAP[k] for k in g['pick']],
                    reviews=[r for r in reviews_for(d, g['mocks'][0], 99) if r.get('course') in g['mocks']][:3])


def lead_source(source):
    """名單來源：看過 IG 專用頁的人，不管後來從哪個表單或迷你模考留資料，前面都標「IG 日文」這類。"""
    came = session.get('lead_from') or ''
    source = source or ''
    return source if not came or source.startswith(came) else f'{came}・{source}'.rstrip('・')


@bp.route('/privacy')
def privacy():
    return page('site/privacy.html', title='個人資料蒐集說明',
                description=f"{info()['name']}蒐集、使用與保護個人資料的說明。")


@bp.route('/contact', methods=['GET', 'POST'])
def contact():
    d = info()
    values, errors = {'courses': [request.args.get('course', '')], 'campus': request.args.get('campus', '')}, []
    if request.method == 'POST':
        if request.form.get('csrf') != session.get('site_csrf'):
            errors.append('表單已過期，請重新整理頁面再送出一次')
        elif request.form.get('website'):          # 機器人才會填的隱藏欄位：假裝成功，什麼都不存
            return redirect(url_for('site.thanks'))
        else:
            values, errors = validate(request.form, d)
            if not errors and too_many(client_ip()):
                errors.append('送出太多次了，請稍後再試，或直接加 LINE 聯絡我們')
            if not errors:
                save_lead(values)
                queue_lead_event(values.get('source') or '免費諮詢', ','.join(values.get('courses') or []))
                return redirect(url_for('site.thanks'))
    if not session.get('site_csrf'):
        session['site_csrf'] = secrets.token_hex(16)
    return page('site/contact.html', title='免費諮詢',
                description=f"填寫資料預約{d['name']}免費諮詢，或加 LINE 直接詢問多益、雅思、托福、日文、韓文課程。",
                keywords=['補習班諮詢', '多益課程諮詢', '雅思課程諮詢'],
                jsonld=[breadcrumb(('免費諮詢', abs_url('site.contact')))],
                v=values, errors=errors, csrf=session['site_csrf'],
                identities=IDENTITIES, contact_times=CONTACT_TIMES)


@bp.route('/thanks')
def thanks():
    resp = Response(page('site/thanks.html', title='已收到您的資料', description='已收到您的諮詢資料。'))
    resp.headers['X-Robots-Tag'] = 'noindex'
    return resp


@bp.route('/robots.txt')
def robots():
    lines = ['User-agent: *', 'Allow: /']
    for p in ('/dashboard/', '/learn/', '/vocab', '/exam/', '/jlpt-mock/', '/topik-mock/', '/ai/',
              '/phonics/', '/admin', '/login', '/register', '/api/', '/tts', '/thanks',
              '/mock-test/result/'):
        lines.append(f'Disallow: {p}')
    lines.append(f'Sitemap: {abs_url("site.sitemap")}')
    return Response('\n'.join(lines) + '\n', mimetype='text/plain')


@bp.route('/sitemap.xml')
def sitemap():
    today = datetime.now(TW).date().isoformat()
    urls = [(abs_url('site.home'), '1.0'), (abs_url('site.courses'), '0.9')]
    urls += [(abs_url('site.course', key=c['key']), '0.9') for c in COURSES]
    urls += [(abs_url('site.campus', slug=c['slug']), '0.8') for c in info()['campuses']]
    urls += [(abs_url('site.campus_course', slug=c['slug'], key=x['key']), '0.8') for c in info()['campuses'] for x in COURSES]
    urls += [(abs_url('site.mock_take', key=k), '0.8') for k, _n in MOCKS if k in MOCKS_READY]
    urls += [(abs_url('site.mock_take', key=v), '0.7') for k, _n in MOCKS if k in MOCKS_READY for v, _t in MOCK_VARIANTS.get(k, [])]
    import exam_guides
    urls += [(abs_url('site.guides'), '0.7')] + [(abs_url('site.guide', key=k), '0.8') for k in exam_guides.ORDER]
    urls += [(abs_url('site.mock_test'), '0.7'), (abs_url('site.contact'), '0.8'), (abs_url('site.privacy'), '0.2')]
    body = ''.join(f'<url><loc>{u}</loc><lastmod>{today}</lastmod><priority>{p}</priority></url>' for u, p in urls)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>'
    return Response(xml, mimetype='application/xml')


def is_public(path):
    return path in ('/', '/robots.txt', '/sitemap.xml') or path.startswith(PUBLIC_PREFIXES) \
        or path.startswith('/static/')


def noindex_private(resp):
    """學生的測驗系統、後台、登入頁都不讓搜尋引擎收錄。"""
    if not is_public(request.path):
        resp.headers.setdefault('X-Robots-Tag', 'noindex, nofollow')
    return resp


# ---------------------------------------------------------------------------
# 諮詢名單（個資）：獨立的 instance/leads.db，不進 git
# ---------------------------------------------------------------------------

LEAD_FIELDS = ['name', 'phone', 'email', 'line_id', 'identity', 'courses', 'campus', 'contact_time', 'message', 'source']


def client_ip():
    return request.headers.get('Cf-Connecting-Ip') or request.remote_addr or '?'


_hits = {}


def too_many(ip, limit=5, window=3600):
    """同一個 IP 一小時最多送 5 次，避免被灌假名單。"""
    now = time.time()
    hits = [t for t in _hits.get(ip, []) if now - t < window]
    if len(hits) >= limit:
        _hits[ip] = hits
        return True
    _hits[ip] = hits + [now]
    return False


def db_path():
    return os.path.join(_['app'].instance_path, 'leads.db')


def conn():
    os.makedirs(_['app'].instance_path, exist_ok=True)
    c = sqlite3.connect(db_path())
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS leads (
        id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
        name TEXT, phone TEXT, email TEXT, line_id TEXT, identity TEXT, courses TEXT, campus TEXT,
        contact_time TEXT, message TEXT, source TEXT, consent INTEGER DEFAULT 0,
        status TEXT DEFAULT 'new', staff_note TEXT DEFAULT '')""")
    cols = {r[1] for r in c.execute('PRAGMA table_info(leads)')}
    if 'mock' not in cols:   # 迷你模考的成績摘要（school_mock.py）
        c.execute("ALTER TABLE leads ADD COLUMN mock TEXT DEFAULT ''")
    if 'mailed' not in cols:   # 通知信寄過沒有（lead_mail.py；沒寄成功的之後會補寄）
        c.execute("ALTER TABLE leads ADD COLUMN mailed INTEGER DEFAULT 0")
    return c


PHONE_RE = re.compile(r'^(09\d{8}|0\d{1,2}\d{6,8}|\+?886\d{8,9})$')
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def validate(form, d):
    v = {k: (form.get(k) or '').strip()[:500] for k in LEAD_FIELDS if k != 'courses'}
    v['phone'] = re.sub(r'[\s\-()]', '', v['phone'])
    v['courses'] = [k for k in form.getlist('courses') if k in COURSE_MAP]
    v['consent'] = form.get('consent') == 'yes'
    errors = []
    if not v['name']:
        errors.append('請填姓名')
    if not PHONE_RE.match(v['phone']):
        errors.append('請填正確的電話（例如 0912345678）')
    if v['email'] and not EMAIL_RE.match(v['email']):
        errors.append('電子郵件格式不對')
    if v['campus'] not in [c['name'] for c in d['campuses']]:
        v['campus'] = ''
    if not v['campus']:       # 2026-12 使用者要求：諮詢名單一定要填校區才能送出
        errors.append('請選擇想上課的校區')
    if v['identity'] not in IDENTITIES:
        v['identity'] = ''
    if v['contact_time'] not in CONTACT_TIMES:
        v['contact_time'] = ''
    if not v['consent']:
        errors.append('請勾選同意個人資料蒐集說明')
    return v, errors


def save_lead(v, mock=''):
    with conn() as c:
        cur = c.execute("""INSERT INTO leads (created_at, name, phone, email, line_id, identity, courses, campus,
                     contact_time, message, source, consent, mock) VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?)""",
                        (datetime.now(TW).strftime('%Y-%m-%d %H:%M'), v['name'], v['phone'], v['email'], v['line_id'],
                         v['identity'], '、'.join(COURSE_MAP[k].get('form') or COURSE_MAP[k]['name'] for k in v['courses']), v['campus'],
                         v['contact_time'], v['message'], lead_source(v['source'])[:200], mock))
        lead_id = cur.lastrowid
        row = dict(c.execute('SELECT * FROM leads WHERE id=?', (lead_id,)).fetchone())
    import lead_mail
    lead_mail.notify_lead(row, info())
    return lead_id


def _scope_sql():
    """目前登入的帳號只能看哪些校區的名單（admin.leads_campuses）：回傳 (SQL 條件, 參數)，全部看得到時是 ('1=1', [])。"""
    scope = admin.leads_campuses()
    if scope is None:
        return '1=1', []
    return f"campus IN ({','.join('?' * len(scope))})", list(scope)


def lead_rows(status=None):
    where, args = _scope_sql()
    with conn() as c:
        if status in ('new', 'done'):
            return c.execute(f'SELECT * FROM leads WHERE status=? AND {where} ORDER BY id DESC', [status] + args).fetchall()
        return c.execute(f'SELECT * FROM leads WHERE {where} ORDER BY id DESC', args).fetchall()


@admin.bp.route('/leads')
@admin.leads_required
def leads():
    status = request.args.get('status', 'new')
    with conn() as c:
        where, args = _scope_sql()
        counts = dict(c.execute(f'SELECT status, COUNT(*) FROM leads WHERE {where} GROUP BY status', args).fetchall())
    return render_template('site/admin_leads.html', rows=lead_rows(status), status=status, counts=counts,
                           scope=admin.leads_campuses())


@admin.bp.route('/leads/<int:lead_id>', methods=['POST'])
@admin.leads_required
def lead_update(lead_id):
    status = 'done' if request.form.get('status') == 'done' else 'new'
    with conn() as c:
        where, args = _scope_sql()
        if not c.execute(f'SELECT 1 FROM leads WHERE id=? AND {where}', [lead_id] + args).fetchone():
            abort(404)      # 不是自己能看的校區的名單
        c.execute('UPDATE leads SET status=?, staff_note=? WHERE id=?',
                  (status, (request.form.get('staff_note') or '').strip()[:500], lead_id))
    admin.log_action('諮詢名單標成已聯絡' if status == 'done' else '修改諮詢名單', f'名單#{lead_id}')
    return redirect(url_for('admin.leads', status=request.args.get('back', 'new')))


def _cell(x):
    """擋 Excel 公式注入：表單填 =、+、-、@ 開頭的字，打開 CSV 時不會被當成公式執行。"""
    x = '' if x is None else str(x)
    return "'" + x if x[:1] in ('=', '+', '-', '@', '\t', '\r') else x


@admin.bp.route('/leads.csv')
@admin.leads_required
def leads_csv():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(['編號', '時間', '姓名', '電話', 'Email', 'LINE ID', '身分', '想了解的課程', '校區',
                '方便聯絡時段', '留言', '從哪一頁來', '模考成績', '狀態', '工作人員備註'])
    for r in lead_rows('all'):
        w.writerow([_cell(x) for x in [r['id'], r['created_at'], r['name'], r['phone'], r['email'], r['line_id'], r['identity'],
                    r['courses'], r['campus'], r['contact_time'], r['message'], r['source'], r['mock'],
                    '已聯絡' if r['status'] == 'done' else '未聯絡', r['staff_note']]])
    # 前面加 BOM，Excel 打開中文才不會亂碼
    return Response('﻿' + out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': 'attachment; filename=leads.csv',
                             'Cache-Control': 'no-store'})


def register(app, deps):
    """由 app.py 呼叫（要在 admin.register 之前，名單頁掛在後台的 bp 上）。deps：current_student。"""
    _.update(deps, app=app)
    app.after_request(noindex_private)
    import school_mock  # noqa: F401  迷你模考的路由掛在同一個 bp 上，要在註冊前載入
    app.register_blueprint(bp)
