"""把一個優惠活動放進業務專區「優惠活動」（promos.py）。內容禁止外傳、repo 是公開的，所以從標準輸入讀 JSON，不要把 JSON 放進 git。

用法（在主機上）：
    venv/bin/python tools/import_promo.py < promo.json            # 只檢查
    venv/bin/python tools/import_promo.py --apply < promo.json    # 寫入
JSON：{"title": 活動名稱, "period": 期間, "note": 備註, "secs": [{"t": 區塊標題, "h": 內文 HTML}]}。已有同名活動時不寫入，之後一律在後台修改。
"""
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import promos  # noqa: E402

v, err = promos.tidy(json.loads(sys.stdin.buffer.read().decode('utf-8-sig')))
if err:
    sys.exit(err)
c = sqlite3.connect(os.environ.get('CLASSES_DB') or os.path.join(ROOT, 'instance', 'classes.db'), timeout=30)
promos.init_db(c)
if c.execute("SELECT 1 FROM promos WHERE title=? AND deleted_at=''", (v['title'],)).fetchone():
    sys.exit('已有同名的優惠活動，沒有寫入')
print(f"{v['title']}：{len(json.loads(v['secs']))} 個區塊")
if '--apply' in sys.argv:
    print('已寫入，編號', promos.add(c, v, '系統'))
    c.commit()
else:
    print('只檢查，加 --apply 才寫入')
