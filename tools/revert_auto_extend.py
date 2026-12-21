"""還原以前「停課自動延長」加上去的方案天數（2026-12-21）。

使用者要求：國定假日、老師請假造成的停課，學生端只顯示紀錄，方案日期不變；到期前由工作人員手動判斷延期多久。
2026-12-16～12-21 期間停課會自動延長方案結束日（單一課程停課記在 suspension_items、全校停課記在 extension_items），
這支把那些天數扣回、刪掉延長紀錄；停課本身與停課影響紀錄都保留（學員頁「停課影響紀錄」照樣看得到、待處理）。

預設只列出會扣回哪些方案；加 --apply 才寫入。
用法（主機）：/opt/quiz-system/venv/bin/python tools/revert_auto_extend.py [--apply]
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import app  # noqa: E402,F401  （註冊排課系統、找到 instance 路徑）
import classes  # noqa: E402

BY = '系統（停課改成只記錄）'


def main():
    apply = '--apply' in sys.argv
    with app.app.app_context():
        n_cards = 0
        with classes.Tx() as c:
            items = []
            for it in c.execute('SELECT si.rowid AS rid, si.*, s.day, s.reason, co.name AS what FROM suspension_items si '
                                'LEFT JOIN suspensions s ON s.id=si.susp_id LEFT JOIN courses co ON co.id=s.course_id').fetchall():
                items.append(('suspension_items', it, f"{it['day']}「{it['what']}」停課"))
            for it in c.execute('SELECT ei.rowid AS rid, ei.*, e.name AS what, e.revoked_at FROM extension_items ei '
                                'LEFT JOIN extensions e ON e.id=ei.ext_id').fetchall():
                if it['revoked_at']:      # 撤銷時已經扣回
                    continue
                items.append(('extension_items', it, f"「{it['what']}」全校停課"))
            for table, it, what in items:
                card = c.execute('SELECT * FROM cards WHERE id=?', (it['card_id'],)).fetchone()
                if card and card['end_date']:
                    before, after = classes.shift_card_end(c, card['id'], -it['added'])
                    classes.log(c, card['learner_id'], '停課延期',
                                f"{what}當時自動延長的 {it['added']} 天已扣回，方案「{card['plan_name']}」{before} → {after}"
                                f"（停課改成只記錄，到期前由工作人員判斷延期）", by=BY)
                    print(f"學員 {card['learner_id']}「{card['plan_name']}」：{what} 扣回 {it['added']} 天（{before} → {after}）")
                    n_cards += 1
                c.execute(f'DELETE FROM {table} WHERE rowid=?', (it['rid'],))
            if not apply:
                c.rollback()
        print(f"共 {n_cards} 筆延長" + ('，已扣回' if apply else '（試算，加 --apply 才寫入）'))


if __name__ == '__main__':
    main()
