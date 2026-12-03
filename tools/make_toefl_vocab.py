"""產生托福單字檔 toefl/toefl_vocab.csv（run.bat 會匯入）。

托福字庫 ＝ 雅思字庫（vocab_master.xlsx 的 IELTS 字，內容沿用）重新分到托福的學術主題
         ＋ toefl/toefl_academic.tsv（托福專屬的學科字與校園生活字，本專案新寫）。
- 托福字庫內部不重複（不分大小寫；英式／美式拼法只留一個）
- 主題：先看雅思原本的主題，再用中文意思裡的關鍵字細分到學科（生物、地科、天文…）
- 改挑字或分主題規則就改這支程式再重跑，不要手改 toefl_vocab.csv：
    python tools/make_toefl_vocab.py
"""
import csv
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'toefl', 'toefl_vocab.csv')
NEW = os.path.join(ROOT, 'toefl', 'toefl_academic.tsv')

THEMES = {
    'F01': '校園生活',
    'F02': '生物與生命科學',
    'F03': '地球科學與地理',
    'F04': '天文、物理與化學',
    'F05': '自然、環境與農業',
    'F06': '歷史與考古',
    'F07': '人類學與社會',
    'F08': '心理與教育',
    'F09': '藝術、文學與媒體',
    'F10': '經濟、商業與職場',
    'F11': '政治與法律',
    'F12': '醫學與健康',
    'F13': '科技、工程與城市',
    'F14': '學術寫作與論證',
    'F15': '人物、情緒與日常',
    'F16': '通用核心字彙',
}

# 雅思主題 → 托福主題（預設）
FROM_IELTS = {'01': 'F10', '02': 'F05', '03': 'F13', '04': 'F12', '05': 'F07', '06': 'F10', '07': 'F11',
              '08': 'F13', '09': 'F09', '10': 'F15', '12': 'F14', '13': 'F15', '14': 'F15', '15': 'F16'}

# 中文意思的關鍵字 → 學科主題（依序比對，先中先贏）。只用意思很明確的詞，避免一般字被分錯
KEYWORDS = [
    ('F01', ['宿舍', '學費', '獎學金', '學期', '選課', '教授', '講師', '大學部', '研究所', '畢業', '學位', '校園', '學分', '註冊',
             '圖書館', '論文', '作業', '課程', '主修', '輔修', '學院', '系所', '助教', '成績單', '講堂']),
    ('F02', ['細胞', '基因', '遺傳', '物種', '演化', '進化', '生物', '器官', '蛋白質', '昆蟲', '哺乳', '爬蟲', '兩棲', '鳥類', '魚類',
             '植物', '動物', '細菌', '病毒', '微生物', '光合', '酵素', '胚胎', '繁殖', '授粉', '寄生', '捕食', '獵物', '肌肉', '骨骼',
             'DNA', '染色體', '神經', '荷爾蒙', '激素', '物種', '品種', '花粉', '種子', '根莖', '樹葉']),
    ('F03', ['地質', '岩石', '岩', '礦物', '礦', '火山', '地震', '冰河', '冰川', '侵蝕', '沉積', '地殼', '板塊', '化石', '大陸', '海洋',
             '海岸', '河流', '峽谷', '沙漠', '高原', '山脈', '地形', '地理', '赤道', '緯度', '經度', '氣象', '颱風', '颶風', '龍捲',
             '降雨', '降水', '氣候', '潮汐', '洋流', '半島', '島嶼', '盆地', '平原', '地下水', '土壤']),
    ('F04', ['行星', '恆星', '星系', '宇宙', '天文', '太陽系', '月球', '彗星', '隕石', '軌道', '銀河', '物理', '化學', '原子', '分子',
             '元素', '電子（粒子）', '質子', '中子', '化合物', '溶液', '溶解', '重力', '萬有引力', '磁性', '磁場', '輻射', '能量', '頻率', '波長', '粒子',
             '光譜', '密度', '質量', '速度', '加速', '溫度', '熱量', '氧', '氫', '碳', '氮', '金屬', '液體', '氣體', '固體', '蒸發', '凝結']),
    ('F05', ['生態', '棲息', '保育', '瀕臨', '絕種', '滅絕', '污染', '汙染', '環保', '永續', '農業', '農作', '作物', '耕種', '灌溉',
             '收成', '肥料', '畜牧', '森林', '砍伐', '溫室', '碳排', '再生能源', '回收', '生物多樣']),
    ('F06', ['歷史', '古代', '考古', '王朝', '帝國', '殖民', '文明', '遺址', '遺跡', '中世紀', '史前', '朝代', '君主', '國王', '皇帝',
             '貴族', '奴隸', '革命', '戰爭', '世紀', '古老', '祖先', '移民', '拓荒', '開拓', '騎士', '封建', '文物', '年代']),
    ('F07', ['人類學', '社會學', '部落', '族群', '種族', '習俗', '儀式', '宗教', '神話', '傳統', '文化', '社群', '社區', '人口',
             '階級', '家族', '親屬', '婚姻', '性別', '移居', '遊牧']),
    ('F08', ['心理', '認知', '記憶', '知覺', '感知', '動機', '行為', '學習', '教育', '兒童發展', '智力', '智商', '潛意識', '意識',
             '注意力', '教學', '學生', '老師', '教師', '學校', '測驗', '考試']),
    ('F09', ['藝術', '繪畫', '雕刻', '雕塑', '建築', '音樂', '樂器', '旋律', '文學', '小說', '詩', '戲劇', '劇場', '舞蹈', '電影',
             '攝影', '畫家', '作家', '詩人', '作曲', '美術', '陶藝', '新聞', '媒體', '廣告', '出版']),
    ('F12', ['疾病', '醫療', '醫學', '醫院', '醫生', '病人', '病患', '藥', '治療', '症狀', '感染', '傳染', '疫苗', '免疫', '手術',
             '診斷', '營養', '維生素', '健康', '慢性']),
]
KEYWORD_THEMES = {'F01', 'F02', 'F03', 'F04', 'F05', 'F06', 'F07', 'F08', 'F09', 'F12'}
# 這些雅思主題的字才用關鍵字細分到學科；日常、情緒、商業、政治的字留在原本對應的主題
REFINE_FROM = {'01', '02', '03', '04', '05', '08', '09', '10', '12', '15'}

# 英式拼法 → 美式（托福用美式）；兩種都在時只留美式
BRITISH = [('our', 'or'), ('ise', 'ize'), ('isation', 'ization'), ('tre', 'ter'), ('ogue', 'og')]
# 雅思字庫裡只有英式拼法的字：托福改成美式（單字和例句一起改）
TO_AMERICAN = {'globalisation': 'globalization', 'marginalise': 'marginalize', 'behaviour': 'behavior',
               'commercialise': 'commercialize', 'theatre': 'theater', 'urbanisation': 'urbanization',
               'armour': 'armor', 'colour': 'color', 'odour': 'odor', 'fertiliser': 'fertilizer',
               'enrolment': 'enrollment', 'paralyse': 'paralyze', 'mould': 'mold', 'favourite': 'favorite',
               'fulfil': 'fulfill'}
# 托福不收的字（明顯偏日常、多益或不適合學術考試）
SKIP = {'plough', 'cheque', 'defence', 'gaol', 'offence', 'petrol', 'storey', 'tyre', 'rubbish', 'enrol'}


def american(word, words):
    w = word.lower()
    for br, am in BRITISH:
        if w.endswith(br):
            alt = w[: -len(br)] + am
            if alt in words:
                return alt
    return w


def classify(ielts_theme, meaning):
    code = ielts_theme.split(' ', 1)[0]
    if code in REFINE_FROM:
        # 只看第一個意思（「；」之前），避免冷門字義把字分錯（例如 range 的「山脈」）
        first = re.split('[；;，,]', meaning, maxsplit=1)[0]
        for theme, keys in KEYWORDS:
            if any(k in first for k in keys):
                return theme
    return FROM_IELTS.get(code, 'F16')


def ielts_rows():
    from openpyxl import load_workbook
    wb = load_workbook(os.path.join(ROOT, 'vocab_master.xlsx'), read_only=True, data_only=True)
    ws = wb['單字總表']
    table = list(ws.iter_rows(values_only=True))
    head = [str(h) for h in table[0]]
    for r in table[1:]:
        d = dict(zip(head, ['' if v is None else str(v).strip() for v in r]))
        if d.get('課程') == 'IELTS' and d.get('單字'):
            yield d


def main():
    rows, seen = [], {}
    src = list(ielts_rows())
    ielts_words = {d['單字'].lower() for d in src}
    for d in src:
        word = d['單字']
        # 雅思字庫有少數字開頭大寫（Curriculum），托福字庫一律小寫（專有名詞除外：整個字只有第一個字母大寫且是一般字）
        if len(word) > 1 and word[0].isupper() and word[1:].islower() and not re.search(r'[A-Z]', d.get('英文解釋', '')[:1] or ''):
            word = word[0].lower() + word[1:]
        sentence = d['例句']
        for br, am in TO_AMERICAN.items():
            sentence = re.sub(r'\b' + br, am, sentence)
            sentence = re.sub(r'\b' + br.capitalize(), am.capitalize(), sentence)
        meaning = d['中文意思']
        if word.lower() in TO_AMERICAN:
            word = TO_AMERICAN[word.lower()]
            meaning = re.sub(r'（英式拼法[^）]*）', '', meaning)
        if word.lower() in SKIP:
            continue
        key = american(word, ielts_words)
        if key in SKIP or key in seen:
            continue
        theme = classify(d['主題'], meaning)
        seen[key] = len(rows)
        rows.append(['TOEFL', f"{theme} {THEMES[theme]}", d.get('程度') or '不分級', word, d['詞性'],
                     meaning, '', sentence, d['例句中譯']])
    added = 0
    problems = []
    with open(NEW, encoding='utf-8') as f:
        for n, line in enumerate(f, 1):
            line = line.rstrip('\n')
            if not line.strip() or line.startswith('#'):
                continue
            parts = line.split('\t')
            if len(parts) != 6:
                problems.append(f'toefl_academic.tsv 第 {n} 行欄位數 {len(parts)}，應該是 6：{line[:60]}')
                continue
            theme, word, pos, zh, sent, sent_zh = [p.strip() for p in parts]
            if theme not in THEMES:
                problems.append(f'第 {n} 行主題 {theme} 不存在')
                continue
            key = word.lower()
            if key in seen:
                # 雅思已經有的字：改分到托福專屬檔指定的主題（內容沿用雅思）
                rows[seen[key]][1] = f"{theme} {THEMES[theme]}"
                continue
            seen[key] = len(rows)
            rows.append(['TOEFL', f"{theme} {THEMES[theme]}", '不分級', word, pos, zh, '', sent, sent_zh])
            added += 1
    if problems:
        print('\n'.join(problems))
        sys.exit(1)
    rows.sort(key=lambda r: (r[1], r[3].lower()))
    with open(OUT, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['課程', '主題', '程度', '單字', '詞性', '中文意思', '英文解釋', '例句', '例句中譯'])
        w.writerows(rows)
    from collections import Counter
    c = Counter(r[1] for r in rows)
    for k in sorted(c):
        print(f'{k}：{c[k]}')
    print(f'共 {len(rows)} 字（沿用雅思 {len(rows) - added}、托福新寫 {added}）')


if __name__ == '__main__':
    main()
