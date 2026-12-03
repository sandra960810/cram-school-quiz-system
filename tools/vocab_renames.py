"""單字改拼法：在匯入單字檔之前，先把資料庫裡的舊拼法改成新拼法。

import_sheet.py 是用「課程＋拼字」找字的，單字檔改了拼法會被當成新字，舊的那筆和學生紀錄就留在舊拼法。
所以改拼法的字列在 RENAMES，deploy/update.sh 匯入前先跑這支：同一筆字改名，學習紀錄、收藏跟著走。
可以重複執行（已經改過的就跳過）。只改大小寫（Curriculum → curriculum）不用列，匯入本來就不分大小寫。

用法：python tools/vocab_renames.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app, db, Vocabulary  # noqa: E402

# （課程, 舊拼法, 新拼法）
RENAMES = [
    ('JLPT', 'ＯＵＴ', 'アウト'),   # 2026-12 單字庫檢查：外來語用片假名寫，不寫全形英文字母
]


def run():
    done = 0
    with app.app_context():
        for course, old, new in RENAMES:
            rows = Vocabulary.query.filter_by(category=course, word=old).all()
            if not rows:
                continue
            if Vocabulary.query.filter_by(category=course, word=new).first():
                print(f'⚠️ {course} 已經有「{new}」，「{old}」不改名（請人工確認）')
                continue
            for v in rows:
                v.word = new
                if v.src_key and v.src_key.endswith('|' + old):
                    v.src_key = v.src_key[:-len(old)] + new
                done += 1
        db.session.commit()
    print(f'單字改拼法：{done} 筆')


if __name__ == '__main__':
    run()
