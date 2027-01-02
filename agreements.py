"""線上協議書・權益書（2026-12-24 使用者要求「新增一個協議書區」，紙本服務契約書改成線上填寫與簽名）。

流程：
- 範本（agr_templates）：第一次啟動從 agreements_seed/service_contract.html 匯入館前分校的服務契約書；工作人員在後台直接改內文、
  加減空格、簽名處。改範本不影響已建立的協議書（建立時整份內文複製一份）
- 協議書（agreements）：一位學生一份。櫃台建立 → 填櫃台的空格（也可以只改這一份的內文）→ 複製連結傳給學生
- 學生開 /agreement/<token>（不用登入）閱讀、填寫、手寫簽名、按送出 → 狀態變「已簽署」、內容鎖定，後台標「新收到」
- 學生的學員資料建立後自動歸到該學員（link_for：姓名相同，而且電子郵件或手機相同、只有一位符合才自動），
  學員頁、學生端「個人資料 → 學員須知」都看得到、可列印；對不上的由工作人員在協議書頁手動指定
- 學員頁另可上傳紙本權益書的掃描檔（agr_files）

個資：填寫內容（含身分證字號）、簽名、上傳的檔案都用 staff_hr 的金鑰（instance/hr_key.txt）加密後才存；
資料表在 instance/classes.db，檔案在 instance/agreement_files/，都不進 git。

內文格式：只允許 TAGS 的 HTML；空格是 <span class="f" data-f=代號 data-t=種類 data-who=o|s …></span>（_field_html），
agreements_seed 裡用簡寫 [[who:type:標籤:寬度:選項]]（_expand）。所有內文存檔前都經過 clean()。
"""
import base64
import difflib
import hashlib
import html as htmllib
import io
import json
import os
import re
import secrets
import time
import unicodedata
from datetime import date, datetime
from html.parser import HTMLParser

from flask import Blueprint, abort, flash, g, has_request_context, jsonify, redirect, render_template, request, send_file, session, url_for
from markupsafe import Markup

import admin
import agreement_plan as ap
import classes as cls
import staff_hr
from classes import Tx, log, now_str, q, q1, staff_only, today, who

pub = Blueprint('agr', __name__)      # 學生開的簽署連結（不用登入，不受排課選課開放開關影響）
SEED = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'agreements_seed', 'service_contract.html')
SEED_NAME = '服務契約書（館前分校・20260826版）'

# 各校區自己的最後一張（2026-12-28 使用者：「每個分校的最後一張內容都不一樣」「內容只有最後一個不一樣」）：
# 前面幾頁和館前分校版相同，最後一頁（2-3）換成該校區的檔案。加校區：放一個檔案、在這裡加一列；或在後台複製範本、設定適用校區。
# front＝館前分校版的前面幾頁要留幾頁（新竹：只有第一頁，使用者要求「新竹總共有三張，台北的第一張加檔案裡的兩張」）
LAST_SHEETS = {'新竹': dict(file='last_hsinchu.html', name='服務契約書（新竹分校・20240821版）', head='新竹分校', front=1, addr='新竹市中華路二段417號2樓、3樓', card='酌收工本費100元',
                           prevail='*本頁內容與後附新竹分校服務契約條文不一致時，以新竹分校服務契約條文為準。')}
CARD_FEE = '酌收工本費20元'      # 館前分校版第一頁的上課證補辦費，各校區不同時換成 card
HEAD_1, ADDR_1 = '館前分校', '台北市中正區館前路36號3樓'
# 桃園、中壢、南崁（同一天使用者給三校的紙本「幫我做其他校的協議書」）：只有最後一頁的退費規定與乙方資料不同，其他沿用館前分校版。
# info 照紙本逐字：聯絡電話、核准立案名稱全名、核准字號、地址（也是第二頁的上課地點）、電子郵件
REFUND_TAOYUAN = ('學生於開課日前第30日以前提出退費申請者，應退還當期開班約定繳納費用總額。',
                  '學生於開課日前第29日至實際開課日前1日提出退費申請者，應退還當期開班約定繳納費用總額百分之90。',
                  '學生於實際開課日期起第5日（含5日）提出退費申請者，應退還當期開班約定繳納費用總額百分之80。',
                  '學生於實際開課日期起第6日上課後且未逾全期（或總課程時數）3分之1期間內提出退費申請，應退還約定繳納費用百分之50。',
                  '學生於實際開課期間已逾全期（或總課程時數）3分之1者，所收取之當期費用得全數不予退還。')
CITY_SHEETS = {
    '桃園': dict(name='服務契約書（桃園分校）', head='桃園分校', city='桃園市', refund=REFUND_TAOYUAN,
               info=('03-3351431', '驅勢文教事業有限公司附設私立聖三一語文短期補習班', '府教終字第1120303022號', '桃園市桃園區大同路11號5樓之10', 'wanair11@ms37.hinet.net')),
    '中壢': dict(name='服務契約書（中壢分校）', head='中壢分校', city='桃園市', refund=REFUND_TAOYUAN,
               info=('03-4277190', '私立驅勢文教事業有限公司附設私立叁壹語文短期補習班', '府教終字第1040074435號換發', '桃園市中壢區中山路88號7樓', 'trinity.chungli@tlc.tw')),
    '南崁': dict(name='服務契約書（南崁分校）', head='南崁分校', city='桃園市', refund=REFUND_TAOYUAN,
               info=('03-3122323', '驅勢文教事業有限公司附設私立三合語文短期補習班', '府教終字第1060196627號', '桃園市蘆竹區南崁路一段77號1樓', 'trinna@wkedu.com.tw'))}
# 前面幾頁與最後一張都有的項目：設成同一項資料，填一格另一格跟著帶入
LAST_KEYS = {'公司/學校': 'company', '職稱/科系': 'jobtitle', '電話': 'tel', '收受契約日': 'received', '現金': 'paycash', '刷卡': 'paycard', '銀行分期': 'payinst',
             '現金金額': 'cashamt', '刷卡金額': 'cardamt'}

STATUS = {'open': '待簽署', 'signed': '已簽署', 'void': '已作廢'}
TYPES = {'text': '文字', 'area': '多行文字', 'date': '日期', 'check': '勾選框', 'sign': '簽名', 'signdate': '簽署日期（自動）'}
FILE_EXT = ('.pdf', '.jpg', '.jpeg', '.png', '.webp', '.heic', '.doc', '.docx')
PAPER_EXT = ('.pdf', '.jpg', '.jpeg', '.png', '.webp', '.heic')      # 紙本簽好的協議書：照片或掃描檔
FILE_MAX_MB = 20
PAPER_MAX = 20      # 一份紙本協議書最多幾個檔案
MAX_BODY = 400_000
MAX_SIGN = 300_000

TODAY_LABELS = ('契約攜回審閱日', '收受契約日', '收受定型化契約日')      # 建立協議書時自動帶入當天，可再修改

SCHEMA = """
CREATE TABLE IF NOT EXISTS agr_templates (id INTEGER PRIMARY KEY, name TEXT, body TEXT, active INTEGER DEFAULT 1,
    updated_at TEXT, updated_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS agreements (id INTEGER PRIMARY KEY, token TEXT UNIQUE, title TEXT, body TEXT, branch TEXT DEFAULT '',
    name TEXT DEFAULT '', phone TEXT DEFAULT '', email TEXT DEFAULT '', learner_id INTEGER, status TEXT DEFAULT 'open',
    data TEXT DEFAULT '', minor INTEGER DEFAULT 0, rev INTEGER DEFAULT 1, created_at TEXT, created_by TEXT DEFAULT '',
    signed_at TEXT DEFAULT '', sign_ip TEXT DEFAULT '', sign_ua TEXT DEFAULT '', digest TEXT DEFAULT '', seen_at TEXT DEFAULT '',
    note TEXT DEFAULT '', copy_of INTEGER);
CREATE TABLE IF NOT EXISTS agr_files (id INTEGER PRIMARY KEY, learner_id INTEGER, file TEXT, name TEXT, size INTEGER DEFAULT 0,
    note TEXT DEFAULT '', created_at TEXT, created_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS agr_edits (id INTEGER PRIMARY KEY, agr_id INTEGER, rev INTEGER, by TEXT DEFAULT '', at TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS agr_snaps (agr_id INTEGER, rev INTEGER, snap TEXT, PRIMARY KEY (agr_id, rev));
CREATE TABLE IF NOT EXISTS agr_acks (id INTEGER PRIMARY KEY, agr_id INTEGER, rev_from INTEGER, rev_to INTEGER, changes TEXT, by TEXT DEFAULT '',
    edited_at TEXT DEFAULT '', at TEXT, ip TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS i_agre_a ON agr_edits (agr_id, rev);
CREATE INDEX IF NOT EXISTS i_agrk_a ON agr_acks (agr_id);
CREATE INDEX IF NOT EXISTS i_agr_l ON agreements (learner_id);
CREATE INDEX IF NOT EXISTS i_agrf_l ON agr_files (learner_id);
"""


GIFT_HOURS = '1.5'      # 贈送課程每堂的時數，協議書上固定寫這個數字（使用者要求「贈課1.5小時要寫死」）


def init_db():
    with Tx() as c:
        c.executescript(SCHEMA)
        cols = {r[1] for r in c.execute('PRAGMA table_info(agreements)')}
        # 方案錄入（agreement_plan.py）：選的班別、另外填的起訖日、錄入結果 {lid, plan, cards, terms, dup, warn, at}
        for k, typ in (('plan_id', 'INTEGER'), ('plan_opt', "TEXT DEFAULT ''"), ('plan_rec', "TEXT DEFAULT ''"),
                       # AI學習系統：ai_opt 專員調整的開通細項（格式同 Student.access）、ai_rec 簽署後自動開通的結果
                       ('ai_opt', "TEXT DEFAULT ''"), ('ai_rec', "TEXT DEFAULT ''"),
                       # 刪除：移到「已刪除」（status 改成 void，所以其他地方都照作廢處理），old_status 是刪除前的狀態，復原時用
                       ('deleted_at', "TEXT DEFAULT ''"), ('deleted_by', "TEXT DEFAULT ''"), ('old_status', "TEXT DEFAULT ''"),
                       # 簽署後由工作人員修改過：最後修改的時間與人（學生簽的那一份另存成 copy_of 留底）
                       ('edited_at', "TEXT DEFAULT ''"), ('edited_by', "TEXT DEFAULT ''"),
                       # 紙本簽名：工作人員登記「紙本已簽」的時間與人；有值＝紙本，signed_at 是紙本上的簽名日期（只有日期）
                       ('paper_at', "TEXT DEFAULT ''"), ('paper_by', "TEXT DEFAULT ''")):
            if k not in cols:
                c.execute(f'ALTER TABLE agreements ADD COLUMN {k} {typ}')
        if 'agr_id' not in {r[1] for r in c.execute('PRAGMA table_info(agr_files)')}:      # 紙本簽好的檔案跟著協議書：agr_id 有值、learner_id 空白
            c.execute('ALTER TABLE agr_files ADD COLUMN agr_id INTEGER')
        if 'campus' not in {r[1] for r in c.execute('PRAGMA table_info(agr_templates)')}:      # 適用校區（簡稱）；空白＝沒有專用範本的校區都用
            c.execute("ALTER TABLE agr_templates ADD COLUMN campus TEXT DEFAULT ''")
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_seed_v1'").fetchone():
            with open(SEED, encoding='utf-8') as f:
                c.execute('INSERT INTO agr_templates (name, body, updated_at, updated_by) VALUES (?,?,?,?)',
                          (SEED_NAME, clean(_expand(f.read())), now_str(), '系統'))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_seed_v1', '1')")
        # 2026-12-24 使用者要求拿掉第一頁簽名列的「身分證字號」：已匯入的範本、尚未簽署的協議書一起改（已簽署的是當時的內容，不動）
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_no_id_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = _drop_id_field(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_no_id_v1', '1')")
        # 2026-12-26 使用者要求拿掉「關於補課事項」的兩行補課期間：同樣只改範本與尚未簽署的
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_no_makeup_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = _drop_makeup(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_no_makeup_v1', '1')")
        # 2026-12-26 使用者要求契約攜回審閱日、收受契約日直接帶入當天：尚未簽署、這兩格空白的補上建立那天
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_day_v1'").fetchone():
            for r in c.execute("SELECT * FROM agreements WHERE status='open'").fetchall():
                d, day = data_of(r), (r['created_at'] or '')[:10]
                new = {f['id']: day for f in fields_of(r['body']) if f['label'] in TODAY_LABELS and not d.get('v', {}).get(f['id'])}
                if new and cls.pdate(day):
                    d.setdefault('v', {}).update(new)
                    c.execute('UPDATE agreements SET data=?, rev=rev+1 WHERE id=?', (pack(d), r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_day_v1', '1')")
        # 2026-12-26 使用者要求補課期間放回開課日後面：範本與尚未簽署的補上空格
        todo, todo2, todo3 = [], [], []
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_trust_v1'").fetchone():
            todo3 = [r['id'] for r in c.execute("SELECT id FROM agreements WHERE status='open' AND plan_id IS NOT NULL").fetchall()]
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_trust_v1', '1')")
        # 2026-12-26 使用者要求請假那一點改寫，後面另加一點「請假 7天至30天／7天至90天」用勾的：範本與尚未簽署的一起改
        # （拿掉的「課程＿開課日＿～＿」原本填的值仍留在 data，只是不再顯示）
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_leave_clause_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = with_leave_clause(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_leave_clause_v1', '1')")
        # 2026-12-28 使用者要求課程科目內容下面加一列「雲端課」：範本與尚未簽署的一起加
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_cloud_row_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = with_cloud_row(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_cloud_row_v1', '1')")
        # 2026-12-26 使用者要求立約書人的「連絡電話要自動帶入」：較早建立的範本與協議書那一格還沒有和手機連動，補上；空白的帶入已填的手機
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_party_phone_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT * FROM {table} WHERE {where}').fetchall():
                    body = with_party_phone(r['body'])
                    if table == 'agreements':
                        d, fs = data_of(r), fields_of(body)
                        v = d.setdefault('v', {})
                        ph = next((v[f['id']] for f in fs if f['key'] == 'phone' and v.get(f['id'])), '')
                        new = {f['id']: ph for f in fs if f['key'] == 'phone' and ph and not v.get(f['id'])}
                        if new or body != r['body']:
                            v.update(new)
                            c.execute('UPDATE agreements SET body=?, data=?, rev=rev+1 WHERE id=?', (body, pack(d), r['id']))
                    elif body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_party_phone_v1', '1')")
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_makeup_back_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = clean(with_makeup(r['body']))
                    if body != clean(r['body']):
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
                        todo += [r['id']] if table == 'agreements' else []
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_makeup_back_v1', '1')")
        # 2026-12-26 使用者要求繳費方式「要加一個轉帳」：範本與尚未簽署的補上
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_transfer_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = with_transfer(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_transfer_v1', '1')")
        # 2026-12-26 使用者要求分期「可以選擇銀行或是 MOMO 分期（下拉式選單）」：範本與尚未簽署的改成一行下拉選單
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_instal_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = with_instal(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_instal_v1', '1')")
        # 2026-12-26 使用者要求課程表的模擬考試欄「模考拉掉，這邊要變成 AI學習系統的模考」：範本與尚未簽署的一起改
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_ai_mock_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = with_ai_mock(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_ai_mock_v1', '1')")
        # 2026-12-26 使用者要求「有兩個課程的情況要列兩個」：尚未簽署的雙修協議書，堂數制課程約定改成各語言一行
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_clause_v1'").fetchone():
            for r in c.execute("SELECT id, body FROM agreements WHERE status='open'").fetchall():
                langs = [g for g in ap.LANGS if f'data-label="{g}修業開始日"' in (r['body'] or '')]
                body = clean(with_lang_clause(r['body'], langs)) if langs else r['body']
                if body != r['body']:
                    c.execute('UPDATE agreements SET body=?, rev=rev+1 WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_clause_v1', '1')")
        # 2026-12-26 使用者要求補課期間「放在這裡」（堂數制課程約定那一條）：範本與尚未簽署的，開課日後面那一組連同日期搬過去
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_makeup_clause_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = clean(with_makeup(r['body']))
                    if body != clean(r['body']):
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_makeup_clause_v1', '1')")
        # 2026-12-26 使用者要求「繳費總金額」自動帶入、分期繳納「要帶入前面 KEY 過的」：設成同一項資料，尚未簽署、前面已填的補到後面空白的
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_same_v1'").fetchone():
            for table, where in (('agr_templates', '1=1'), ('agreements', "status='open'")):
                for r in c.execute(f'SELECT * FROM {table} WHERE {where}').fetchall():
                    body = with_total(r['body'])
                    if body == r['body']:
                        continue
                    if table == 'agr_templates':
                        c.execute('UPDATE agr_templates SET body=?, updated_at=? WHERE id=?', (body, now_str(), r['id']))
                        continue
                    d, fs = data_of(r), fields_of(body)
                    v = d.setdefault('v', {})
                    for k in set(SAME_KEYS.values()):
                        first = next((v[f['id']] for f in fs if f['key'] == k and v.get(f['id'])), '')
                        v.update({f['id']: first for f in fs if f['key'] == k and first and not v.get(f['id'])})
                    c.execute('UPDATE agreements SET body=?, data=?, rev=rev+1 WHERE id=?', (body, pack(d), r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_same_v1', '1')")
        # 2026-12-26 使用者要求立約書人那一行「聯絡電話自動帶入，其他不一定要填」：範本與尚未簽署的，身分證統一編號、地址改成非必填
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_party_opt_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = with_party_optional(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_party_opt_v1', '1')")
        # 2026-12-26 使用者要求「贈課1.5小時要寫死」：範本與尚未簽署的，贈送課程的小時數改成固定文字
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_gift_hours_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = with_gift_hours(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_gift_hours_v1', '1')")
        # 2026-12-26 使用者要求「這個拉掉」：贈送課程的「原課程結束後開啟(最晚需課程結束1個月內開啟)」拿掉，範本與尚未簽署的一起改
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_gift_after_v1'").fetchone():
            for r in c.execute('SELECT id, body FROM agr_templates').fetchall():
                body = without_gift_after(r['body'])
                if body != r['body']:
                    c.execute('UPDATE agr_templates SET body=?, updated_at=? WHERE id=?', (body, now_str(), r['id']))
            for r in c.execute("SELECT * FROM agreements WHERE status='open'").fetchall():
                body = without_gift_after(r['body'])
                if body != r['body']:
                    d = data_of(r)
                    for f in fields_of(r['body']):
                        if f['label'] == GIFT_AFTER:
                            d.get('v', {}).pop(f['id'], None)
                    c.execute('UPDATE agreements SET body=?, data=?, rev=rev+1 WHERE id=?', (body, pack(d), r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_gift_after_v1', '1')")
        # 2026-12-26 使用者要求「金額改月付金，然後下面自動帶入」：繳費方式的分期改填月付金，範本與尚未簽署的一起改
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_monthly_v1'").fetchone():
            for r in c.execute('SELECT id, body FROM agr_templates').fetchall():
                body = with_monthly(r['body'])
                if body != r['body']:
                    c.execute('UPDATE agr_templates SET body=?, updated_at=? WHERE id=?', (body, now_str(), r['id']))
            for r in c.execute("SELECT * FROM agreements WHERE status='open'").fetchall():
                body = with_monthly(r['body'])
                if body != r['body']:
                    d = data_of(r)
                    monthly_values(fields_of(body), d.setdefault('v', {}))
                    c.execute('UPDATE agreements SET body=?, data=?, rev=rev+1 WHERE id=?', (body, pack(d), r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_monthly_v1', '1')")
        # 2026-12-26 使用者要求「一堂幾小時都改成1.5小時」：課程表各課程的小時數改成固定文字，範本與尚未簽署的一起改
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_course_hours_v1'").fetchone():
            for r in c.execute('SELECT id, body FROM agr_templates').fetchall():
                body = with_course_hours(r['body'])
                if body != r['body']:
                    c.execute('UPDATE agr_templates SET body=?, updated_at=? WHERE id=?', (body, now_str(), r['id']))
            for r in c.execute("SELECT * FROM agreements WHERE status='open'").fetchall():
                body = with_course_hours(r['body'])
                if body != r['body']:
                    d, keep = data_of(r), {f['id'] for f in fields_of(body)}
                    d['v'] = {i: x for i, x in (d.get('v') or {}).items() if i in keep}
                    c.execute('UPDATE agreements SET body=?, data=?, rev=rev+1 WHERE id=?', (body, pack(d), r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_course_hours_v1', '1')")
        # 2026-12-26 使用者要求「資料保護那邊要移到下一行」：範本與尚未簽署的，甲方簽章後面的「.資料保護：」另起一行
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_privacy_line_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = with_privacy_line(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_privacy_line_v1', '1')")
        # 2026-12-26 使用者要求「改成每周幾堂課一堂課1.5小時」「如果有兩個課的話要分兩個」（6個月為1期的表）：範本與尚未簽署的一起改
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_lesson_periods_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT * FROM {table} WHERE {where}').fetchall():
                    body = with_lesson_hours(r['body'])
                    langs = [g for g in ap.LANGS if f'data-label="{g}修業開始日"' in body] if table == 'agreements' else []
                    if langs:
                        body = clean(with_lang_periods(body, langs))
                    if body == r['body']:
                        continue
                    c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
                    if langs and r['plan_id']:
                        todo2.append(r['id'])
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_lesson_periods_v1', '1')")
        # 2026-12-26 使用者要求雙修的補課期間「是要接在這個後面」（逾期恕無法辦理補課。）：尚未簽署的雙修協議書搬過去
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_makeup_after_v1'").fetchone():
            for r in c.execute("SELECT id, body FROM agreements WHERE status='open'").fetchall():
                body = with_makeup_after(r['body'])
                if body != r['body']:
                    c.execute('UPDATE agreements SET body=?, rev=rev+1 WHERE id=?', (clean(body), r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_makeup_after_v1', '1')")
        # 2026-12-26 使用者要求「權益書裡面要寫入 AI學習系統的部分，根據學員買的課程自動帶入科目」：範本與尚未簽署的加上這一段，
        # 已選班別的依班別勾好科目、帶入使用期間（已簽署的不動，也不會回頭自動開通）
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_ai_section_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT * FROM {table} WHERE {where}').fetchall():
                    body = with_ai_section(r['body'])
                    if body == r['body']:
                        continue
                    c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
                    p = c.execute('SELECT * FROM plans WHERE id=?', (r['plan_id'],)).fetchone() if table == 'agreements' and r['plan_id'] else None
                    if p:
                        fs, data = fields_of(body), data_of(r)
                        v = data.setdefault('v', {})
                        t = ap.terms(fs, v, _load(r['plan_opt']))
                        put = {ap.AI_LABEL + dict(ap.AI_EXAMS)[ex]: '1' for ex in ap.plan_exams(p)}
                        if put:
                            put.update({ap.AI_START: t['start'] or '', ap.AI_END: t['end'] or ''})
                            v.update({f['id']: put[f['label']] for f in fs if f['label'] in put})
                            c.execute('UPDATE agreements SET data=? WHERE id=?', (pack(data), r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_ai_section_v1', '1')")
        # 2026-12-26 使用者要求 AI學習系統那一段「要很詳細，每科的日期跟開到甚麼程度跟功能」：範本與尚未簽署的換成每科一列
        todo5 = []
        # 2026-12-26 使用者要求 AI學習系統那一段「每科的日期跟開到甚麼程度跟功能」「這邊用勾的」：範本與尚未簽署的換成每科一列、等級與功能用勾選
        if not c.execute("SELECT 1 FROM settings WHERE key='agr_ai_checks_v1'").fetchone():
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT * FROM {table} WHERE {where}').fetchall():
                    body = with_ai_section(r['body'])
                    if body == r['body']:
                        continue
                    c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
                    if table != 'agreements':
                        continue
                    try:
                        d, old_fs, fs = data_of(r), fields_of(r['body']), fields_of(body)
                        v = d.setdefault('v', {})
                        was = {f['label']: v.get(f['id']) or '' for f in old_fs}
                        for k in {f['id'] for f in old_fs} ^ {f['id'] for f in fs}:      # 拿掉的與新加的空格：不留舊內容
                            v.pop(k, None)
                        for f in fs:      # 最早的版本各科共用一組使用期間：帶到有勾的各科
                            n = next((n for _k, n in ap.AI_EXAMS if f['label'] in (ap.ai_start(n), ap.ai_end(n))), None)
                            if n and was.get(ap.AI_LABEL + n) and not v.get(f['id']):
                                v[f['id']] = was.get(ap.AI_START if f['label'] == ap.ai_start(n) else ap.AI_END, '')
                        c.execute('UPDATE agreements SET data=? WHERE id=?', (pack(d), r['id']))
                        todo5.append(r['id'])
                    except Exception:
                        log_err(r['id'])
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_ai_checks_v1', '1')")
    if not q1("SELECT 1 FROM settings WHERE key='agr_ai_cols_v2'"):      # 單字庫、背單字神器移到「開通程度」那一格、放在級數上面：只換位置，空格代號與已勾的內容不變
        with Tx() as c:
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT * FROM {table} WHERE {where}').fetchall():
                    body = with_ai_section(r['body']) if _AI_MARK in (r['body'] or '') else r['body']
                    if body != r['body'] and {f['id'] for f in fields_of(body)} == {f['id'] for f in fields_of(r['body'])}:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_ai_cols_v2', '1')")
    if not q1("SELECT 1 FROM settings WHERE key='agr_jlpt_words_v1'"):      # 日檢的單字庫、背單字神器分成兩格：範本與尚未簽署的
        with Tx() as c:
            for r in c.execute('SELECT id, body FROM agr_templates').fetchall():
                body = split_jlpt_words(r['body'], {})[0]
                if body != r['body']:
                    c.execute('UPDATE agr_templates SET body=?, updated_at=? WHERE id=?', (body, now_str(), r['id']))
            for r in c.execute("SELECT * FROM agreements WHERE status='open'").fetchall():
                d = data_of(r)
                body, d['v'] = split_jlpt_words(r['body'], d.get('v', {}))
                if body != r['body']:
                    c.execute('UPDATE agreements SET body=?, data=?, rev=rev+1 WHERE id=?', (body, pack(d), r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_jlpt_words_v1', '1')")
    for aid in todo:      # 已選班別的順便帶入系統算好的補課期間（只填空白的）
        try:
            _fill_makeup(aid)
        except Exception:
            log_err(aid)
    for aid in todo5:      # AI學習系統每科一列：等級、功能照會開通的內容勾好（交易外做，才不會和其他連線互相鎖住）
        try:
            _ai_refill(aid, reset=True)
        except Exception:
            log_err(aid)
    if not q1("SELECT 1 FROM settings WHERE key='agr_ai_span_v1'"):      # 2026-12-26 使用者要求「英文的開通期間要跟方案一樣」
        miss = False
        for r in q("SELECT id FROM agreements WHERE status='open' AND COALESCE(plan_id, 0)>0"):
            try:
                _ai_span(r['id'])
            except Exception:
                miss = True
                log_err(r['id'])
        if not miss:
            with Tx() as c:
                c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_ai_span_v1', '1')")
    if not q1("SELECT 1 FROM settings WHERE key='agr_term_lines_v1'"):      # 雙修：整份的修業期間那一行拿掉、期數寫在各課程那一行
        miss, ids = False, []
        with Tx() as c:
            for r in c.execute("SELECT * FROM agreements WHERE status='open'").fetchall():
                body = with_term_lines(r['body'])
                if body != r['body']:
                    have = {f['id'] for f in fields_of(body)}
                    d = data_of(r)
                    d['v'] = {k: x for k, x in d.get('v', {}).items() if k in have}
                    c.execute('UPDATE agreements SET body=?, data=?, rev=rev+1 WHERE id=?', (body, pack(d), r['id']))
                    ids.append(r['id'])
        for aid in ids:
            try:
                _fill_counts(aid)
            except Exception:
                miss = True
                log_err(aid)
        if not miss:
            with Tx() as c:
                c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_term_lines_v1', '1')")
    if not q1("SELECT 1 FROM settings WHERE key='agr_period_fill_v1'"):      # 建立後才填日期的：空白的各期課程期間、信託期間補上
        miss = False
        for r in q("SELECT id FROM agreements WHERE status='open'"):
            try:
                _fill_periods(r['id'])
            except Exception:
                miss = True
                log_err(r['id'])
        if not miss:
            with Tx() as c:
                c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_period_fill_v1', '1')")
    for aid in todo3:      # 已選班別、尚未簽署的：空白的信託期間帶入開課日起算一年
        try:
            _fill_makeup(aid, only='信託')
        except Exception:
            log_err(aid)
    for aid in todo2:      # 雙修的分期表剛拆成各語言一列：各期課程期間依各語言的修業期間重算（學費、時數不動）
        try:
            _fill_makeup(aid, only='期')
        except Exception:
            log_err(aid)
    if not q1("SELECT 1 FROM settings WHERE key='agr_makeup_months_v1'"):      # 2026-12-26 使用者要求補課期間「從課程結束後開始結算，自動帶入前面我填的月數」
        for r in q("SELECT id FROM agreements WHERE status='open'"):
            try:
                _fill_months(r['id'])
            except Exception:
                log_err(r['id'])
        with Tx() as c:
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_makeup_months_v1', '1')")
    for campus in (*LAST_SHEETS, *CITY_SHEETS):
        _add_campus_template(campus)
    # 2026-12-28 使用者更正「新竹總共有三張，台北的第一張加檔案裡的兩張」：已建立的新竹範本與尚未簽署的協議書拿掉台北的第二張
    if not q1("SELECT 1 FROM settings WHERE key='agr_hsinchu_3p_v1'"):
        with Tx() as c:
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", "campus='新竹'"), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = without_second_page(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_hsinchu_3p_v1', '1')")
    # 2027-01-02 使用者要求「把最右邊那些用不到的刪掉」：課程表的 AI學習系統模考四欄（開通科目在下面那張表）。
    # 各校區範本與尚未簽署的一起拿掉；已簽署的不動，已經填了線上口試堂數的那一份保留
    if not q1("SELECT 1 FROM settings WHERE key='agr_no_mock_cols_v1'"):
        with Tx() as c:
            for r in c.execute('SELECT id, body FROM agr_templates').fetchall():
                body = without_mock_cols(r['body'])
                if body != r['body']:
                    c.execute('UPDATE agr_templates SET body=?, updated_at=? WHERE id=?', (body, now_str(), r['id']))
            for r in c.execute("SELECT * FROM agreements WHERE status='open'").fetchall():
                try:
                    data = data_of(r)
                    v = data.get('v', {})
                    if any(f['label'] == ap.cnt(ap.SPEAK_ROW) and v.get(f['id']) for f in fields_of(r['body'])):
                        continue
                    body = without_mock_cols(r['body'])
                    if body == r['body']:
                        continue
                    have = {f['id'] for f in fields_of(body)}
                    data['v'] = {k: x for k, x in v.items() if k in have}
                    c.execute('UPDATE agreements SET body=?, data=?, rev=rev+1 WHERE id=?', (body, pack(data), r['id']))
                    edited(c, r['id'])
                except Exception:
                    log_err(r['id'])
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_no_mock_cols_v1', '1')")
    # 同一天逐欄對照「新增學號」：新竹版沒有轉帳的欄位（範本與尚未簽署的一起補上）
    if not q1("SELECT 1 FROM settings WHERE key='agr_hsinchu_transfer_v1'"):
        with Tx() as c:
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", '1=1'), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = with_transfer_hc(r['body'])
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
                        if table == 'agreements':
                            edited(c, r['id'])
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_hsinchu_transfer_v1', '1')")
    # 同一天修改館前範本時不小心刪掉的第一列課程（使用者同意補回）
    if not q1("SELECT 1 FROM settings WHERE key='agr_first_row_v1'"):
        with Tx() as c:
            for r in c.execute("SELECT id, body FROM agr_templates WHERE COALESCE(campus,'')=''").fetchall():
                body = with_first_row(r['body'])
                if body != r['body']:
                    c.execute('UPDATE agr_templates SET body=?, updated_at=? WHERE id=?', (body, now_str(), r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_first_row_v1', '1')")
    # 同一天使用者：上課證補辦費第一張 20 元、新竹那張 100 元，「以新竹為準」
    if not q1("SELECT 1 FROM settings WHERE key='agr_hsinchu_card_v1'"):
        with Tx() as c:
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", "campus='新竹'"), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    if '第三條修業開始日' in r['body'] and CARD_FEE in r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (r['body'].replace(CARD_FEE, LAST_SHEETS['新竹']['card']), r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_hsinchu_card_v1', '1')")
    # 同一天使用者選「加上這一句」：第一張和新竹條文不一致時以新竹為準
    if not q1("SELECT 1 FROM settings WHERE key='agr_hsinchu_prevail_v1'"):
        with Tx() as c:
            for table, rev, where in (('agr_templates', f", updated_at='{now_str()}'", "campus='新竹'"), ('agreements', ', rev=rev+1', "status='open'")):
                for r in c.execute(f'SELECT id, body FROM {table} WHERE {where}').fetchall():
                    body = with_prevail(r['body'], '新竹') if '第三條修業開始日' in r['body'] else r['body']
                    if body != r['body']:
                        c.execute(f'UPDATE {table} SET body=?{rev} WHERE id=?', (body, r['id']))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_hsinchu_prevail_v1', '1')")
    _add_ai_books()      # AI學習系統的課本冊數（放最後：上面各校區的範本都已建立）


def with_prevail(body, campus):
    """第一張簽名那一行上面加「和該校區條文不一致時以該校區為準」；已經有或找不到那一行就不動。"""
    line = LAST_SHEETS[campus].get('prevail', '')
    if not line or line in body:
        return body
    return re.sub(r'(?=<p[^>]*>確認以上資料無誤)', lambda m: f'<p class="li">{line}</p>\n', body, count=1)


def without_second_page(body):
    """四頁的新竹版（第一頁、台北的第二頁、新竹兩頁）→ 拿掉第二頁；不是這個樣子的不動。"""
    pages = re.split(r'(?=<div class="pg">)', (body or '').strip())
    if len(pages) and not pages[0].strip():
        pages = pages[1:]
    if len(pages) != 4 or '第三條修業開始日' not in pages[3] or '服務契約書2-2' not in pages[1]:
        return body
    return ''.join((pages[0], *pages[2:]))


def no_course_table(body):
    """內文沒有課程表與 AI學習系統開通表（新竹版）：堂數另外記在 plan_opt，AI學習系統依班別或專員在協議書頁選的科目開通，不印在協議書上。"""
    return not any(f['label'].startswith(ap.AI_LABEL) or ap.ROW.match(f['label']) for f in fields_of(body))


def campus_body(body, campus):
    """館前分校版的內文 → 該校區版：留前面 front 頁（分校名稱、上課地點換掉），後面接該校區自己的。回空字串＝內文不是一頁一塊，沒辦法換。"""
    x = LAST_SHEETS[campus]
    pages = re.split(r'(?=<div class="pg">)', (body or '').strip())
    pages = [p for p in pages if p.strip()]
    if len(pages) < 2 or not all(p.startswith('<div class="pg">') for p in pages):
        return ''
    front = ''.join(pages[:x['front']]).replace(HEAD_1, x['head']).replace(ADDR_1, x['addr']).replace(CARD_FEE, x.get('card', CARD_FEE))
    front = re.sub(r'(<span[^>]*data-key=")("[^>]*data-label="([^"]*)"[^>]*></span>)',
                   lambda m: m.group(1) + LAST_KEYS.get(m.group(3), '') + m.group(2), front)
    with open(os.path.join(os.path.dirname(SEED), x['file']), encoding='utf-8') as f:
        return clean(with_prevail(front, campus) + _expand(f.read()))


def city_body(body, campus):
    """館前分校版的內文 → 只有最後一頁的退費規定與乙方資料不同的校區版。任何一處找不到、或還留著台北的內容就回空字串，不做出一半的契約。"""
    x = CITY_SHEETS[campus]
    i = body.rfind('<div class="pg">')
    if i < 0 or HEAD_1 not in body or ADDR_1 not in body[:i]:
        return ''
    front, last = body[:i], body[i:]
    swaps = [(r'(<p>)臺北市(補習班退費規定說明</p>)', x['city']), (r'(及「)臺北市(短期補習班管理規則」第9條)', x['city'])]
    swaps += [(rf'(<p class="li">\({n}\))學生於[^<]*(</p>)', t) for n, t in zip('一二三四五', x['refund'])]
    swaps += [(rf'(<p>{n}：)[^<]*(</p>)', v) for n, v in zip(('聯絡電話', '核准立案名稱全名', '核准字號', '地址', '電子郵件'), x['info'])]
    for pat, new in swaps:
        last, n = re.subn(pat, lambda m: m.group(1) + new + m.group(2), last)
        if n != 1:
            return ''
    last = re.sub(r'\s*<span class="ver">[^<]*</span>', '', last)      # 版本日期是館前分校版的，三校的紙本沒有
    out = (front + last).replace(HEAD_1, x['head']).replace(ADDR_1, x['info'][3])
    return '' if re.search('館前|[臺台]北', out) else out


def _add_campus_template(campus):
    """第一次啟動時由目前的館前分校範本做出該校區的範本；之後在後台改，這裡不再動它。"""
    flag = f'agr_last:{campus}'
    if q1('SELECT 1 FROM settings WHERE key=?', (flag,)):
        return
    with Tx() as c:
        for t in c.execute("SELECT * FROM agr_templates WHERE active=1 AND COALESCE(campus,'')='' ORDER BY id").fetchall():
            body = '' if HEAD_1 not in t['body'] else city_body(t['body'], campus) if campus in CITY_SHEETS else campus_body(t['body'], campus)
            if body:
                c.execute('INSERT INTO agr_templates (name, body, campus, updated_at, updated_by) VALUES (?,?,?,?,?)',
                          ((LAST_SHEETS.get(campus) or CITY_SHEETS[campus])['name'], body, campus, now_str(), '系統'))
                c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')", (flag,))
                return
    import logging
    logging.getLogger(__name__).error('協議書：%s的專用範本沒有建立，館前分校範本的內文對不上', campus)


# ---------------------------------------------------------------------------
# 內文：清理、空格
# ---------------------------------------------------------------------------

TAGS = {'p', 'div', 'h1', 'h2', 'h3', 'b', 'strong', 'u', 'i', 'em', 'table', 'tbody', 'thead', 'tr', 'td', 'th', 'ul', 'ol', 'li', 'span'}
VOID = {'br', 'hr'}
CLASSES = {'pg', 'hd', 'bar', 'li', 'rt', 'sg', 'gap', 'ver', 'st', 'sm', 'wd', 'n', 'v'}
DROP = {'script', 'style', 'title', 'template', 'textarea', 'select', 'iframe', 'object', 'svg', 'math', 'noscript'}
WIDTHS = range(1, 41)


def _field_html(f):
    a = lambda v: htmllib.escape(str(v), quote=True)
    return (f'<span class="f" data-f="{a(f["id"])}" data-t="{a(f["t"])}" data-who="{a(f["who"])}" data-req="{a(f["req"])}" '
            f'data-key="{a(f["key"])}" data-w="{a(f["w"])}" data-label="{a(f["label"])}"></span>')


def _field(d):
    """整理一個空格的設定：不合規定的值換成預設。"""
    t = d.get('t') if d.get('t') in TYPES else 'text'
    w = int(d['w']) if str(d.get('w') or '').isdigit() and int(d['w']) in WIDTHS else 6
    return dict(id=d.get('id') or '', t=t, who='s' if t in ('sign', 'signdate') or d.get('who') == 's' else 'o',
                req=d.get('req') if d.get('req') in ('1', 'minor') else '',
                key=re.sub(r'[^a-z_]', '', d.get('key') or '')[:20], w=w, label=(d.get('label') or '').strip()[:40] or TYPES[t])


def _expand(src):
    """種子檔的 [[who:type:標籤:寬度:選項]] 換成空格。標籤不能有半形冒號。"""
    def one(m):
        p = (m.group(1).split(':') + [''] * 5)[:5]
        flags = [x for x in p[4].split(',') if x]
        return _field_html(_field(dict(who=p[0], t=p[1], label=p[2], w=p[3], req='1' if 'req' in flags else 'minor' if 'minor' in flags else '',
                                       key=next((x[4:] for x in flags if x.startswith('key=')), ''))))
    return re.sub(r'\[\[([^\]]+)\]\]', one, src)


class _Cleaner(HTMLParser):
    """只留允許的標籤與 class；空格補上不重複的代號；標籤一定成對。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.stack, self.ids, self.pending = [], [], set(), []
        self.skip = []      # 正在略過內容的標籤（script…、或空格裡面編輯畫面加的文字）

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag == self.skip[0]:
                self.skip.append(tag)
            return
        a = {k: v or '' for k, v in attrs}
        names = a.get('class', '').split()
        if tag == 'span' and 'f' in names:
            f = _field({k: a.get('data-' + k) for k in ('t', 'who', 'req', 'key', 'w', 'label')})
            fid = a.get('data-f', '')
            if re.fullmatch(r'f\d{1,6}', fid) and fid not in self.ids:
                f['id'] = fid
                self.ids.add(fid)
            self.out.append(f)
            self.skip.append('span')
        elif tag in DROP:
            self.skip.append(tag)
        elif tag in VOID:
            self.out.append(f'<{tag}>')
        elif tag in TAGS:
            extra = ''
            ok = [n for n in names if n in CLASSES]
            if ok:
                extra += f' class="{" ".join(ok)}"'
            if tag in ('td', 'th'):
                for k in ('colspan', 'rowspan'):
                    if a.get(k, '').isdigit() and 1 < int(a[k]) <= 40:
                        extra += f' {k}="{int(a[k])}"'
            self.out.append(f'<{tag}{extra}>')
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[0]:
                self.skip.pop()
            return
        if tag in self.stack:
            while True:
                t = self.stack.pop()
                self.out.append(f'</{t}>')
                if t == tag:
                    break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(htmllib.escape(data, quote=False))

    def result(self):
        self.close()
        while self.stack:
            self.out.append(f'</{self.stack.pop()}>')
        n, parts = max([int(i[1:]) for i in self.ids] or [0]), []
        for x in self.out:
            if isinstance(x, dict):
                if not x['id']:
                    n += 1
                    x['id'] = f'f{n}'
                x = _field_html(x)
            parts.append(x)
        return ''.join(parts)


def clean(body):
    p = _Cleaner()
    p.feed(body or '')
    return p.result()


_TABLE = re.compile(r'(<table[^>]*>)(.*?)(</table>)', re.S)
_TR = re.compile(r'(<tr[^>]*>)(.*?)(</tr>)', re.S)
_CELL = re.compile(r'<(t[hd])([^>]*)>(.*?)</\1>', re.S)


def without_blank_cols(body):
    """表格裡整欄都是空的（沒有文字、也沒有空格）就拿掉那一欄：在「修改內文」把一欄的內容刪光後，
    只會剩很窄的空欄（2027-01-02 使用者要求「最右邊那些用不到的刪掉」）。有內容的欄、合併儲存格都不動。"""
    def table(m):
        rows, busy, grid = list(_TR.finditer(m.group(2))), {}, []
        for y, r in enumerate(rows):
            x, line = 0, []
            for cell in _CELL.finditer(r.group(2)):
                while (y, x) in busy:
                    x += 1
                span = {k: int(n) for k, n in re.findall(r'(colspan|rowspan)="(\d+)"', cell.group(2))}
                w, h = max(1, span.get('colspan', 1)), max(1, span.get('rowspan', 1))
                busy.update({(y + j, x + i): 1 for j in range(h) for i in range(w)})
                text = htmllib.unescape(re.sub(r'<[^>]*>', '', cell.group(3))).replace('\u200b', '').strip()
                line.append((x, w, cell, not text and 'class="f"' not in cell.group(3) and w == h == 1))
                x += w
            grid.append(line)
        used = {x + i for line in grid for x, w, _, blank in line if not blank for i in range(w)}
        drop = {x for line in grid for x, _, _, blank in line if blank} - used
        if not drop:
            return m.group(0)
        it = iter(grid)
        return m.group(1) + _TR.sub(lambda r: r.group(1) + ''.join(c.group(0) for x, _, c, _b in next(it) if x not in drop) + r.group(3), m.group(2)) + m.group(3)
    return _TABLE.sub(table, body or '')


MOCK_HEAD = ['有此權限打勾', 'AI學習系統模考', '次數', '期限']


def without_mock_cols(body):
    """課程表最右邊的「AI學習系統模考」四欄拿掉（2027-01-02 使用者要求，不要加回去）；內容已經刪光、只剩窄空欄的也拿掉。"""
    def table(m):
        rows = [[x.group(3) for x in _CELL.finditer(r.group(2))] for r in _TR.finditer(m.group(2))]
        if not rows or rows[0][-4:] != MOCK_HEAD or any(len(r) < 5 for r in rows):
            return m.group(0)
        cut = lambda r: r.group(1) + ''.join(x.group(0) for x in list(_CELL.finditer(r.group(2)))[:-4]) + r.group(3)
        return m.group(1) + _TR.sub(cut, m.group(2)) + m.group(3)
    return without_blank_cols(_TABLE.sub(table, body or ''))


FIRST_ROW = ('<tr><td>[[o:check:會話課程 權限]]</td><td>會話課程</td><td>[[o:text:會話課程 程度:2:]]</td><td>一週[[o:text:會話課程 一週堂數:1:]]堂/共[[o:text:會話課程 共幾堂:2:]]堂</td><td>共[[o:text:會話課程 月數:2:]]個月</td>'
             '<td>[[o:check:日文N5 權限]]</td><td>N5</td><td>(1.5小時)/共[[o:text:日文N5 共幾堂:2:]]堂</td><td>共[[o:text:日文N5 月數:2:]]個月</td>'
             '<td>[[o:check:韓文1級 權限]]</td><td>1級</td><td>(1.5小時)/共[[o:text:韓文1級 共幾堂:2:]]堂</td><td>共[[o:text:韓文1級 月數:2:]]個月</td></tr>')


def with_first_row(body):
    """課程表少了「會話課程、日文 N5、韓文 1 級」那一列：補回標題列下面。三門都不在、而且是已拿掉模考欄的那張課程表才補。"""
    def table(m):
        rows = list(_TR.finditer(m.group(2)))
        if 'data-label="全方位課程 權限"' not in m.group(2) or len(rows) < 2 or len(_CELL.findall(rows[1].group(2))) != 13:
            return m.group(0)
        head = re.sub(r'rowspan="(\d+)"', lambda x: f'rowspan="{len(rows) + 1}"', rows[0].group(0), count=1)
        return m.group(1) + m.group(2).replace(rows[0].group(0), head + _expand(FIRST_ROW), 1) + m.group(3)
    if any(f'data-label="{k} 權限"' in (body or '') for k in ('會話課程', '日文N5', '韓文1級')):
        return body
    new = _TABLE.sub(table, body or '')
    return clean(new) if new != body else body


FIELD_RE = re.compile(r'<span class="f" data-f="([^"]*)" data-t="([^"]*)" data-who="([^"]*)" data-req="([^"]*)" '
                      r'data-key="([^"]*)" data-w="([^"]*)" data-label="([^"]*)"></span>')


def _of(m):
    g = [htmllib.unescape(x) for x in m.groups()]
    return dict(id=g[0], t=g[1], who=g[2], req=g[3], key=g[4], w=int(g[5]), label=g[6])


def _drop_id_field(body):
    """拿掉「身分證字號：＿＿」（只有第一頁簽名列；立約書人的「身分證統一編號」不動）。"""
    return re.sub(r'(?:\s|&nbsp;)*身分證字號[：:]\s*<span class="f"[^>]*data-label="身分證字號"[^>]*></span>', '', body or '')


LANG_P = re.compile(r'<p[^>]*>(?:(?!</p>).)*data-label="(?:英文|日文|韓文)修業開始日"(?:(?!</p>).)*</p>', re.S)


WHOLE_P = re.compile(r'<p[^>]*>(?:(?!</p>).)*data-label="修業開始日"(?:(?!</p>).)*</p>', re.S)
WHOLE = '<p>自中華民國[[o:date:修業開始日::key=start]]至[[o:date:修業結束日::key=end]]止(共分[[o:text:共分幾期:3:]]期)，開課日為[[o:date:開課日::key=start]]。</p>'
LANG_INTRO = '各語言課程之修業期間及開課日分別約定如下：<br>'


def with_term_lines(body):
    """雙修：整份的「自中華民國＿至＿止(共分＿期)，開課日為＿」那一行拿掉，期數寫在各課程那一行
    （2026-12-26 使用者要求「上面那個自民國幾年幾月那個就拉掉，但還是要 6 個月為一期算期數」）。空格代號與填好的內容不變。"""
    body = body or ''
    if not LANG_P.search(body):
        return body
    new = WHOLE_P.sub('', body, count=1)
    for g in ap.LANGS:
        if f'data-label="{g}共分幾期"' not in new:
            new = re.sub(r'(<span[^>]*data-label="' + g + r'修業結束日"[^>]*></span>)止，',
                         lambda m: m.group(1) + _expand(f'止(共分[[o:text:{g}共分幾期:3:]]期)，'), new, count=1)
    return new if new == body else clean(new)


def with_langs(body, names):
    """雙修：各語言分開寫期間、期數與開課日（2026-12-26 使用者要求），整份的那一行拿掉；names＝{語言: 課程名稱}，空的＝換回整份的一行。"""
    body = body or ''
    had = LANG_P.search(body)
    if names:
        lines = [f'{g}課程' + (f'（{htmllib.escape(re.sub(r"[][]", "", n))}）' if g not in n else '') + f'：自中華民國[[o:date:{g}修業開始日]]至[[o:date:{g}修業結束日]]止，開課日為[[o:date:{g}開課日]]' + '。'
                 for g, n in names.items()]
        add = _expand('<p>' + LANG_INTRO + '<br>'.join(lines) + '</p>')
        if WHOLE_P.search(body):
            body = WHOLE_P.sub(lambda m: m.group(0) + add, LANG_P.sub('', body), count=1)
        elif had:
            body = body[:had.start()] + add + LANG_P.sub('', body[had.end():])
    elif had and not WHOLE_P.search(body):      # 換回單一語言：放回整份的那一行
        body = body[:had.start()] + _expand(WHOLE) + LANG_P.sub('', body[had.end():])
    else:
        body = LANG_P.sub('', body)
    return clean(with_term_lines(with_lang_periods(with_makeup(with_lang_clause(body, list(names or {}))), list(names or {}))))


def _fill_counts(aid):
    """雙修：各課程那一行的「共分幾期」依各語言的修業期間帶入（空白的才帶）。交易外試算、再寫入。"""
    a = q1("SELECT * FROM agreements WHERE id=? AND status='open'", (aid,))
    p = a and a['plan_id'] and q1('SELECT * FROM plans WHERE id=?', (a['plan_id'],))
    if not p:
        return
    fs, v = fields_of(a['body']), data_of(a).get('v', {})
    t = ap.terms(fs, v, _load(a['plan_opt']))
    if not (t.get('langs') and t['start']):
        return
    new = ap.auto_labels(p, t)
    put = {f['id']: new[f['label']] for f in fs if f['label'].endswith('共分幾期') and new.get(f['label']) and not v.get(f['id'])}
    if put:
        with Tx() as c:
            a = c.execute("SELECT * FROM agreements WHERE id=? AND status='open'", (aid,)).fetchone()
            if a:
                d = data_of(a)
                d.setdefault('v', {}).update({k: x for k, x in put.items() if not d['v'].get(k)})
                c.execute('UPDATE agreements SET data=?, rev=rev+1 WHERE id=?', (pack(d), aid))


_PERIOD = re.compile(r'^(?:英文|日文|韓文)?(?:第\d期(?:開始日|結束日)|共分幾期)$')


def _fill_periods(aid):
    """尚未簽署的：空白的各期課程期間、共分幾期、信託期間依協議書上的日期帶入（建立後才填日期的以前不會帶）。
    第 1 期結束日還是修業結束日（早期留下的）、第 2 期又是系統算的：改成第 1 期真正的結束日。學費、時數不動。交易外試算、再寫入。"""
    a = q1("SELECT * FROM agreements WHERE id=? AND status='open'", (aid,))
    if not a:
        return
    p = (a['plan_id'] and q1('SELECT * FROM plans WHERE id=?', (a['plan_id'],))) or None
    fs, v = fields_of(a['body']), data_of(a).get('v', {})
    t = ap.terms(fs, v, _load(a['plan_opt']))
    if not t['start']:
        return
    new = ap.auto_labels(p, t)
    val = {f['label']: v.get(f['id']) or '' for f in fs}
    put = {f['id']: ('', new[f['label']]) for f in fs if (_PERIOD.match(f['label']) or f['label'] in (ap.TRUST_START, ap.TRUST_END)) and new.get(f['label']) and not v.get(f['id'])}
    for f in fs:
        m = re.match(r'^(英文|日文|韓文)?第1期結束日$', f['label'])
        g = m and (m.group(1) or '')
        last = m and ((t.get('langs', {}).get(g) or {}).get('end') if g else t['end'])
        if m and last and v.get(f['id']) == last != new.get(f['label']) and new.get(f['label']) and val.get(f'{g}第2期開始日') == new.get(f'{g}第2期開始日') != '':
            put[f['id']] = (last, new[f['label']])
    if put:
        with Tx() as c:
            a = c.execute("SELECT * FROM agreements WHERE id=? AND status='open'", (aid,)).fetchone()
            if a:
                d = data_of(a)
                d.setdefault('v', {}).update({k: x for k, (was, x) in put.items() if (d['v'].get(k) or '') == was})
                c.execute('UPDATE agreements SET data=?, rev=rev+1 WHERE id=?', (pack(d), aid))


_CLAUSE = re.compile(r'<p[^>]*>(?:(?!</p>).)*data-label="(?:英文|日文|韓文)?堂數制每週(?:時數|堂數)"(?:(?!</p>).)*</p>', re.S)
_CLAUSE_END = '如學員因自行缺課，排課系統顯示未扣課，以便學員安排補課，可於{}完成，逾期恕無法辦理補課。</p>'


def with_lang_clause(body, langs):
    """約定事項「堂數制課程約定」：雙修時每個語言各列一行（2026-12-26 使用者要求「有兩個課程的情況要列兩個」），單一語言是原本的一行。
    已經是要的樣子就不動（填好的內容才不會被清掉）；範本沒有這一條的不動。"""
    body = body or ''
    m = _CLAUSE.search(body)
    if not m:
        return body
    have = [g for g in ap.LANGS if f'data-label="{g}堂數制每週堂數"' in m.group(0)]
    if have == [g for g in ap.LANGS if g in langs]:
        return body
    no = re.match(r'<p[^>]*>\s*(\d+\.)?', m.group(0)).group(1) or ''
    if langs:
        rows = '<br>'.join(f'{g}課程：每週[[o:text:{g}堂數制每週堂數:3:]]堂課，一堂課{LESSON_HOURS}小時。' for g in ap.LANGS if g in langs)
        # 各課程的補課期限與日期接在「逾期恕無法辦理補課。」後面（2026-12-26 使用者要求「補課期間是要接在這個後面」）
        tail = ''.join(f'<br>{g}課程補課期限[[o:text:{g}補課期限（月）:3:]]個月。' for g in ap.LANGS if g in langs)
        new = f'<p class="li">{no}堂數制課程約定：<br>{rows}<br>' + _CLAUSE_END.format('各課程補課期限內').replace('</p>', tail + '</p>')
    else:
        new = (f'<p class="li">{no}堂數制課程約定：每週[[o:text:堂數制每週堂數:3:]]堂課，一堂課{LESSON_HOURS}小時。'
               + _CLAUSE_END.format('補課期限[[o:text:補課期限（月）:3:]]個月內'))
    return body[:m.start()] + _expand(new) + body[m.end():]


def with_makeup_after(body):
    """雙修的堂數制課程約定：各語言那一行後面的「，補課期限＿個月（＿至＿）」移到「逾期恕無法辦理補課。」後面，各課程一行。
    只換位置，空格代號與填好的內容不變；已經移過的、單一語言的不動。"""
    body = body or ''
    m = _CLAUSE.search(body)
    if not m:
        return body
    p, tail = m.group(0), ''
    for g in ap.LANGS:
        x = re.search('，補課期限(' + _SPAN.format(g + '補課期限（月）') + '個月(?:（' + _SPAN.format(g + '補課開始日') + '至' + _SPAN.format(g + '補課結束日') + '）)?)。', p)
        if x:
            p = p.replace(x.group(0), '。', 1)
            tail += f'<br>{g}課程補課期限{x.group(1)}。'
    if not tail or '逾期恕無法辦理補課。' not in p:
        return body
    return body[:m.start()] + p.replace('逾期恕無法辦理補課。', '逾期恕無法辦理補課。' + tail, 1) + body[m.end():]


LESSON_HOURS = '1.5'      # 堂數制課程約定固定寫「每週＿堂課，一堂課1.5小時」（2026-12-26 使用者要求「改成每周幾堂課一堂課1.5小時」）


def with_lesson_hours(body):
    """堂數制課程約定的「每週時數共＿小時共＿堂課」改成「每週＿堂課，一堂課1.5小時」（單一語言、雙修各語言那幾行都改）。"""
    return re.sub(r'每週時數共<span[^>]*data-label="(?:英文|日文|韓文)?堂數制每週時數"[^>]*></span>小時共(<span[^>]*data-label="(?:英文|日文|韓文)?堂數制每週堂數"[^>]*></span>)堂課',
                  lambda m: f'每週{m.group(1)}堂課，一堂課{LESSON_HOURS}小時', body or '')


_PTABLE = re.compile(r'(<table class="st sm"><tbody>)((?:(?!</table>).)*data-label="(?:英文|日文|韓文)?第1期學費"(?:(?!</table>).)*)(</tbody></table>)', re.S)
_PHEAD = '驅勢語言課程規劃<br>6個月為1期'


def _period_row(g):
    one = lambda i: f'第{i}期學費：[[o:text:{g}第{i}期學費:4:]]元，約定[[o:text:{g}第{i}期時數:3:]]時數；課程期間：[[o:date:{g}第{i}期開始日]]~[[o:date:{g}第{i}期結束日]]。'
    return (f'<tr><th class="n">{_PHEAD}<br>{g}課程</th><td>' + '<br>'.join(one(i) for i in (1, 2, 3)) + '</td><td>' + '<br>'.join(one(i) for i in (4, 5, 6)) + '</td></tr>')


def with_lang_periods(body, langs):
    """「6個月為1期」的表：雙修時每個語言各一列（2026-12-26 使用者要求「如果有兩個課的話要分兩個」），單一語言是原本的一列。
    已經是要的樣子就不動；原本那一列改給第一個語言用（空格代號不變，填好的學費、時數留著），換回單一語言時留第一列。"""
    body = body or ''
    m = _PTABLE.search(body)
    if not m:
        return body
    every = re.findall(r'<tr>.*?</tr>', m.group(2), re.S)
    rows, rest = [r for r in every if '期學費"' in r], [r for r in every if '期學費"' not in r]      # rest＝下面的「※若同時購買2期以上課程」說明列
    lang_of = lambda r: next((g for g in ap.LANGS if f'data-label="{g}第1期學費"' in r), '')
    have = {lang_of(r): r for r in rows}
    want = [g for g in ap.LANGS if g in langs] or ['']
    if list(have) == want:
        return body
    spare = [r for g, r in have.items() if g not in want]      # 用不到的列：第一列改給還沒有列的語言
    out = []
    for g in want:
        r = have.get(g)
        if r is None and spare:
            r, old = spare.pop(0), None
            old = lang_of(r)
            r = re.sub(r'data-label="' + old + r'(第\d期)', lambda x: f'data-label="{g}{x.group(1)}', r)
            r = re.sub(r'<th class="n">.*?</th>', f'<th class="n">{_PHEAD}' + (f'<br>{g}課程' if g else '') + '</th>', r, count=1, flags=re.S)
        out.append(r if r is not None else _expand(_period_row(g)))
    return body[:m.start()] + m.group(1) + ''.join(out + rest) + m.group(3) + body[m.end():]


def with_transfer(body):
    """繳費方式的刷卡後面加「轉帳，金額＿」；已經有的、找不到刷卡金額的不動。"""
    body = body or ''
    if 'data-label="轉帳金額"' in body:
        return body
    new, n = re.subn(r'<span[^>]*data-label="刷卡金額"[^>]*></span>', lambda m: m.group(0) + _expand('<br>[[o:check:轉帳]]轉帳，金額[[o:text:轉帳金額:6:]]'), body, count=1)
    return clean(new) if n else body


def with_transfer_hc(body):
    """新竹版契約的繳費方式只有現金、刷卡、銀行分期：刷卡後面加「轉帳，金額＿」，付款方式選轉帳時才有地方寫。"""
    body = body or ''
    if 'data-label="轉帳金額（契約）"' in body:
        return body
    new, n = re.subn(r'<span[^>]*data-label="刷卡金額（契約）"[^>]*></span>', lambda m: m.group(0) + _expand('　[[o:check:轉帳（契約）]]轉帳，金額[[o:text:轉帳金額（契約）:6:]]'), body, count=1)
    return clean(new) if n else body


CHOICES = {'分期方式': ('銀行分期', 'MOMO分期')}      # 這些名稱的文字空格在填寫時是下拉選單


def with_instal(body):
    """繳費方式的分期改成一行：勾選＋下拉選單（銀行分期／MOMO分期）＋期數＋金額。原本另外一行的 MOMO 分期拿掉；已經改過的不動。"""
    body = body or ''
    new, n = re.subn(r'(<span[^>]*data-label=")分期銀行("[^>]*></span>)銀行分期', r'\g<1>分期方式\g<2>', body, count=1)
    if not n:
        return body
    new = re.sub(r'<br\s*/?>\s*<span[^>]*data-label="MOMO分期"[^>]*></span>MOMO分期<span[^>]*data-label="MOMO分期期數"[^>]*></span>期，金額<span[^>]*data-label="MOMO分期金額"[^>]*></span>', '', new, count=1)
    return clean(new)


def with_monthly(body):
    """繳費方式的分期「期，金額＿」改成「期，月付金＿」，和下面分期繳納的月付金是同一項資料（空格代號不變）；已經改過的不動。"""
    def swap(m):
        span = m.group(1).replace('data-label="分期金額"', 'data-label="分期月付金"')
        return '期，月付金' + re.sub(r'data-key="[^"]*"', 'data-key="instalpay"', span)
    return re.sub(r'期，金額(<span[^>]*data-label="分期金額"[^>]*></span>)', swap, body or '', count=1)


def _money(s):
    try:
        return float(re.sub(r'[,，\s元]', '', str(s or '')))
    except ValueError:
        return 0


def monthly_values(fs, v):
    """「分期金額」改成月付金時，已填的總金額留在下面的總金額，上面換成月付金；算不出整數月付金的留空。
    原本就把月付金填在金額格的（乘上期數和完成註冊金額差不多，實際常有零頭）照留，總金額改成乘出來的。"""
    f = {x['label']: x['id'] for x in fs}
    top, pay, total, reg = (f.get(k) for k in ('分期月付金', '月付金', '分期總金額', '完成註冊金額'))
    old = v.get(top)
    if not old:
        if v.get(pay):
            v[top] = v[pay]
        return
    amt, n = _money(old), _money(v.get(f.get('分期期數')))
    if n > 1 and amt and 0.5 <= amt * n / (_money(v.get(reg)) or float('inf')) <= 1.2:
        if pay:
            v[pay] = old
        if total and v.get(total) in (None, '', old):
            v[total] = str(int(amt * n))
        return
    if total and not v.get(total):
        v[total] = old
    v[top] = v.get(pay) or (str(int(amt / n)) if n and amt % n == 0 else '')
    if pay and v[top]:
        v[pay] = v[top]


def with_ai_mock(body):
    """課程表「模擬考試」欄改成「AI學習系統模考」：多益、托福、雅思、日檢、韓檢模考（原本的韓檢高級、第一列自填改成日檢、韓檢），
    線上口試 20 分鐘與最後一列自填的保留。已經改過的、不是這張課程表的不動。"""
    body = body or ''
    if '<th>模擬考試</th>' not in body:
        return body
    new = body.replace('<th>模擬考試</th>', '<th>AI學習系統模考</th>', 1)
    new = new.replace('<td>韓檢高級</td>', '<td>日檢模考</td>', 1).replace('data-label="韓檢高級 ', 'data-label="日檢模考 ')
    new, n = re.subn(r'<td><span[^>]*data-label="模考其他1名稱"[^>]*></span></td>', '<td>韓檢模考</td>', new, count=1)
    if n:
        new = new.replace('data-label="模考其他1 ', 'data-label="韓檢模考 ')
    return clean(new)


# 同一項資料出現在兩處：填寫頁填其中一格，另一格自動帶入、可再改（agreement.js 依 data-key 同步）；分期總金額＝月付金×期數
SAME_KEYS = {'完成註冊金額': 'total', '繳費總金額': 'total', '分期月付金': 'instalpay', '分期總金額': 'instalamt', '分期期數': 'instaln', '分期幾期': 'instaln', '月付金': 'instalpay'}


def with_total(body):
    """SAME_KEYS 的空格補上 data-key（原本沒有設定的才補）。"""
    return re.sub(r'(<span[^>]*data-key=")("[^>]*data-label="([^"]*)"[^>]*></span>)',
                  lambda m: m.group(1) + SAME_KEYS[m.group(3)] + m.group(2) if m.group(3) in SAME_KEYS else m.group(0), body or '')


# 勾選框和後面的短文字不拆成兩行（「☐／N2」「模／擬考」；填寫、簽署、列印都一樣）
_NOWRAP = re.compile(r'(<input type="checkbox"[^>]*>|<span class="vc">[☑☐☒]</span>)([^<>\s　、，。；：（）()]{1,14})')


def _ai_span(aid):
    """雙修：AI學習系統各科的使用期間、分期表各語言那一列，還是整份的修業期間（改成每科一列以前共用一組日期）→ 換成那個語言自己的期間。
    自己改成別的日期的不動。交易外先試算、再寫入。"""
    a = q1("SELECT * FROM agreements WHERE id=? AND status='open'", (aid,))
    p = a and a['plan_id'] and q1('SELECT * FROM plans WHERE id=?', (a['plan_id'],))
    if not p:
        return
    fs, v = fields_of(a['body']), data_of(a).get('v', {})
    t = ap.terms(fs, v, _load(a['plan_opt']))
    if not (t.get('langs') and t['start'] and t['end']):
        return
    whole = dict(t, langs={g: dict(x, start=t['start'], end=t['end'], open='') for g, x in t['langs'].items()})
    old, new = ap.auto_labels(p, whole), ap.auto_labels(p, t)
    ok = lambda l: l.startswith(ap.AI_LABEL) or re.match(r'.+第\d期(開始|結束)日$', l)
    by = {f['label']: f['id'] for f in fs}
    put = {}
    for g in t['langs']:      # 分期表：那個語言整列都還是整份期間切出來的才換（改過其中一格就整列不動）
        row = [l for l in new if re.match(re.escape(g) + r'第\d期(開始|結束)日$', l) and l in by]
        if row and all((v.get(by[l]) or '') == old[l] for l in row):
            put.update({by[l]: new[l] for l in row if new[l] != old[l]})
    for k, n in ap.AI_EXAMS:
        row = [l for l in (ap.ai_start(n), ap.ai_end(n)) if l in by and l in new]
        if len(row) == 2 and v.get(by.get(ap.AI_LABEL + n)) and all((v.get(by[l]) or '') == old[l] for l in row):
            put.update({by[l]: new[l] for l in row if new[l] != old[l]})
    if put:
        with Tx() as c:
            a = c.execute("SELECT * FROM agreements WHERE id=? AND status='open'", (aid,)).fetchone()
            if a:
                d = data_of(a)
                d.setdefault('v', {}).update({k: x for k, x in put.items() if (d['v'].get(k) or '') == (v.get(k) or '')})
                c.execute('UPDATE agreements SET data=?, rev=rev+1 WHERE id=?', (pack(d), aid))


_AI_WORDS = ('單字庫', '背單字神器')      # 和等級放同一格（2026-12-26 使用者要求「單字庫跟背單字神器的選項移到左邊格子」）
_AI_FLAT = '<br>不分級'      # 新排法才有：單字庫、背單字神器在上，等級（或不分級）在下面一行（同一天使用者要求「這兩個要放在級數上面」）


def _ai_cells(k, n):
    box = lambda fs: '　'.join(f'[[o:check:{ap.ai_item(n, f)}]]{f}' for f in fs)
    lv = '　'.join(f'[[o:check:{ap.ai_item(n, ap.AI_LV_NAME[k](x))}]]{ap.AI_LV_NAME[k](x)}' for x in ap.AI_LEVELS.get(k, ())) or '不分級'
    names = [f for f, _fs in ap.AI_FEATS[k]]
    return box([f for f in names if f in _AI_WORDS]) + '<br>' + lv, box([f for f in names if f not in _AI_WORDS]) or '—'


AI_SECTION = ('<table class="st"><tbody><tr><th class="n">AI學習系統<br>開通科目</th><th class="n">使用期間</th><th class="n">開通程度</th><th class="n">開通功能</th></tr>'
              + ''.join(f'<tr><td>[[o:check:{ap.AI_LABEL}{n}]]{n}</td><td>[[o:date:{ap.ai_start(n)}]]~[[o:date:{ap.ai_end(n)}]]</td>'
                        + '<td>{}</td><td>{}</td></tr>'.format(*_ai_cells(k, n)) for k, n in ap.AI_EXAMS)
              + '<tr><td colspan="4">學員完成簽署後，依上列科目、期間與勾選的內容開通 AI學習系統。</td></tr></tbody></table>')
_AI_NEW = re.compile(r'<table class="st"><tbody><tr><th class="n">AI學習系統<br>開通科目</th>.*?</table>', re.S)
_AI_OLD = re.compile(r'<table class="st"><tbody><tr><th class="n">AI學習系統<br>使用權限</th>.*?</table>', re.S)
_AI_ROW = re.compile(r'<tr><td><span[^>]*data-t="check"[^>]*data-label="(' + re.escape(ap.AI_LABEL) + r'[^"]*)"[^>]*></span>[^<]*</td>.*?</tr>', re.S)
_AI_MARK = f'data-label="{ap.ai_item("多益", "單字庫")}"'


def with_ai_section(body):
    """課程表下面（約定事項前面）加「AI學習系統開通科目」：每科一列（勾選、使用期間、開通程度與功能都用勾的）。
    舊版（一排勾選＋一組使用期間、或程度功能用文字寫的）換成新版，名稱相同的空格代號不變；已經是新版的、找不到位置的不動。"""
    body = body or ''
    if _AI_MARK in body and _AI_FLAT in body:
        return body
    m = _AI_OLD.search(body) or _AI_NEW.search(body)
    if m:
        keep = {_of(x)['label']: x.group(0) for x in FIELD_RE.finditer(m.group(0))}
        new = re.sub(r'<span[^>]*data-label="([^"]*)"[^>]*></span>', lambda x: keep.get(x.group(1), x.group(0)), _expand(AI_SECTION))
        return clean(body[:m.start()] + new + body[m.end():])
    if f'data-label="{ap.AI_LABEL}多益"' in body:
        return body
    new, n = re.subn(r'<p>約定事項[:：]</p>', lambda m: _expand(AI_SECTION) + m.group(0), body, count=1)
    return clean(new) if n else body


def _ai_feats(k, n, labels):
    """協議書上那一科可勾的功能 {空格名稱: 功能代號}；已簽署的日檢還是舊名稱（單字庫與背單字神器合在一格）。"""
    old = {ap.ai_item(n, f): fx for f, fx in ap.AI_FEATS_OLD.get(k, ())}
    return old if any(l in labels for l in old) else {ap.ai_item(n, f): fx for f, fx in ap.AI_FEATS[k]}


def split_jlpt_words(body, v):
    """日檢「A 單字庫與背單字神器」拆成兩格、「B 模考」改名「模擬考」（2026-12-26 使用者要求「單字庫跟背單字神器要分開」）。
    原本有勾的兩格都勾；其他空格的代號與內容不變。回 (內文, 填的內容)。"""
    item = lambda f: f'data-label="{ap.ai_item("日檢", f)}"'
    if item('A 單字庫與背單字神器') not in (body or ''):
        return body, v
    new = body.replace(item('A 單字庫與背單字神器'), item('單字庫')).replace(item('B 模考'), item('模擬考')).replace('A 單字庫與背單字神器', '單字庫').replace('B 模考', '模擬考')
    new = clean(re.sub(r'(<span[^>]*' + re.escape(item('單字庫')) + r'[^>]*></span>單字庫)',
                       lambda m: m.group(1) + '　' + _expand(f'[[o:check:{ap.ai_item("日檢", "背單字神器")}]]背單字神器'), new, count=1))
    by = {f['label']: f['id'] for f in fields_of(new)}
    if v.get(by[ap.ai_item('日檢', '單字庫')]):
        v = {**v, by[ap.ai_item('日檢', '背單字神器')]: '1'}
    return new, v


def with_ai_books(body, v):
    """AI學習系統「開通程度」那一格，等級下面加一行「課本單字：☐第1冊…」（2027-01-02 使用者要求「課本單字部分在開通的時候也要可以勾選冊數，
    權益書也要更新」）。已經公開、協議書上還沒有的冊數才加；有勾的科目照勾選的等級先勾好。其他空格的代號與內容不變。回 (內文, 填的內容)。"""
    import textbook_books
    body = new = body or ''
    if _AI_MARK not in body:
        return body, v
    have, added = {f['label'] for f in fields_of(body)}, {}
    for k, n in ap.AI_EXAMS:
        todo = {l: i for l, i in ap.ai_books(k, textbook_books.published(k)).items() if l not in have}
        last = [l for l in ap.ai_books(k) if l in have]      # 之前已經有的冊數：接在最後一冊後面
        at = last[-1] if last else ap.ai_item(n, ap.AI_LV_NAME[k](ap.AI_LEVELS[k][-1])) if todo else ''
        if not todo or at not in have:
            continue
        mark = lambda l: l.split('｜課本', 1)[1]
        html = ('　' if last else '<br>課本單字：') + '　'.join(f'[[o:check:{l}]]{mark(l)}' for l in todo)
        new = re.sub(r'<span[^>]*data-label="' + re.escape(at) + r'"[^>]*></span>[^<]*', lambda m: m.group(0).rstrip() + _expand(html), new, count=1)
        added.update({l: (k, n, i) for l, i in todo.items()})
    if not added:
        return body, v
    new = clean(new)
    by = {f['label']: f['id'] for f in fields_of(new)}
    v = dict(v)
    for l, (k, n, i) in added.items():
        levels = [x for x in ap.AI_LEVELS[k] if v.get(by.get(ap.ai_item(n, ap.AI_LV_NAME[k](x))))]
        if l in by and v.get(by.get(ap.AI_LABEL + n)) and i in textbook_books.by_levels(k, levels):
            v[by[l]] = '1'
    return new, v


def _add_ai_books():
    """有新公開的課本冊數時（第一次是韓語 1～4 冊）：範本與尚未簽署的協議書補上勾選格子，已簽署的不動。"""
    import textbook_books
    now = json.dumps({k: textbook_books.published(k) for k in textbook_books.BOOKS})
    with Tx() as c:
        r = c.execute("SELECT value FROM settings WHERE key='agr_ai_books'").fetchone()
        if r and r['value'] == now:
            return
        for r in c.execute('SELECT id, body FROM agr_templates').fetchall():
            body = with_ai_books(r['body'], {})[0]
            if body != r['body']:
                c.execute('UPDATE agr_templates SET body=?, updated_at=? WHERE id=?', (body, now_str(), r['id']))
        for r in c.execute("SELECT * FROM agreements WHERE status='open'").fetchall():
            try:
                d = data_of(r)
                body, d['v'] = with_ai_books(r['body'], d.get('v', {}))
                if body != r['body']:
                    c.execute('UPDATE agreements SET body=?, data=?, rev=rev+1 WHERE id=?', (body, pack(d), r['id']))
                    edited(c, r['id'])
            except Exception:
                log_err(r['id'])
        c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_ai_books', ?)", (now,))


def _ai_refill(aid, reset=False):
    a = q1("SELECT * FROM agreements WHERE id=? AND status='open'", (aid,))
    if not a:
        return
    d = data_of(a)
    v = dict(d.get('v', {}))
    put = ai_fill(a, a['body'], v, reset)
    got = ai_checked(a['body'], v, _load(a['ai_opt']))      # 模考回數等先在交易外算好
    if put or (got is not None and got != _load(a['ai_opt'])):
        with Tx() as c:
            a = c.execute("SELECT * FROM agreements WHERE id=? AND status='open'", (aid,)).fetchone()
            d = data_of(a) if a else {}
            have = {f['id'] for f in fields_of(a['body'])} if a else set()
            d.setdefault('v', {}).update({k: x for k, x in put.items() if k in have})
            if a and put:
                c.execute('UPDATE agreements SET data=?, rev=rev+1 WHERE id=?', (pack(d), aid))
            if a and got is not None:
                c.execute('UPDATE agreements SET ai_opt=? WHERE id=?', (json.dumps(got, ensure_ascii=False), aid))


def _ai_default(a, k, lv):
    import accounts
    opt = _load(a['ai_opt'])
    return opt.get(k) if isinstance(opt.get(k), dict) and opt[k].get('features') else accounts.default_entry(k, lv.get(k))


def ai_fill(a, body, v, reset=False, was=None):
    """協議書上各科的等級、功能勾選與使用期間。剛勾選的科目（功能都還沒勾）或 reset：照專員調整過的細項、否則依班別預設勾好；
    已經勾過的照協議書上的不動（功能全部取消也不會勾回來；was 是存檔前的內容，用來分辨是不是剛勾的科目）；沒勾的科目那一列清空。
    有勾的科目使用期間空白時帶入修業期間；日檢、韓檢勾了單字庫或背單字神器卻一級都沒勾時，補上預設的等級（否則學生的單字庫是空的）。
    回 {空格代號: 新內容}（只有有變的）。"""
    fs = fields_of(body)
    by = {f['label']: f['id'] for f in fs}
    if ap.ai_item('多益', '單字庫') not in by:
        return {}
    lv = ap.plan_exams(q1('SELECT * FROM plans WHERE id=?', (a['plan_id'],))) if a['plan_id'] else {}
    t = ap.terms(fs, v, _load(a['plan_opt']))
    import textbook_books
    out = {}
    for k, n in ap.AI_EXAMS:
        on = bool(v.get(by.get(ap.AI_LABEL + n)))
        feats = _ai_feats(k, n, by)
        levels = {ap.ai_item(n, ap.AI_LV_NAME[k](x)): x for x in ap.AI_LEVELS.get(k, ())}
        books = ap.ai_books(k)
        put = {}
        if not on:
            put = {l: '' for l in (*feats, *levels, *books, ap.ai_start(n), ap.ai_end(n))}
        else:
            fresh = not was.get(by.get(ap.AI_LABEL + n)) if was is not None else not any(v.get(by.get(l)) for l in feats)
            if reset or fresh:
                e = _ai_default(a, k, lv) or {}
                has = e.get('features') or []
                put.update({l: '1' if all(f in has for f in fx) else '' for l, fx in feats.items()})
                put.update({l: '1' if not e.get('levels') or x in e['levels'] else '' for l, x in levels.items()})
                chosen = textbook_books.of_entry(k, dict(e, levels=e.get('levels') or ap.AI_LEVELS.get(k)))
                put.update({l: '1' if i in chosen else '' for l, i in books.items()})
            elif levels and not any(v.get(by.get(l)) for l in levels) and any(
                    v.get(by.get(l)) and set(fx) & {'learn', 'vocab_quiz'} for l, fx in feats.items()):
                import accounts
                e = accounts.default_entry(k, lv.get(k)) or {}
                put.update({l: '1' for l, x in levels.items() if not e.get('levels') or x in e['levels']})
            x = (t.get('langs') or {}).get(ap.AI_LANG[k]) or t
            put.update({l: d for l, d in ((ap.ai_start(n), x.get('open') or x['start']), (ap.ai_end(n), x['end'])) if d and not v.get(by.get(l))})
        out.update({by[l]: x for l, x in put.items() if l in by and (v.get(by[l]) or '') != x})
    v.update(out)
    return out


def _mock_rounds(k, feats, chosen):
    """逐回設定過的模考回數跟著協議書上勾的功能：取消的模考拿掉它的回數；新勾的模考（清單裡一回都沒有）補上全部回數，否則開了功能卻 0 回。"""
    import accounts
    exam = next((e for e in accounts._['exams'].EXAMS if e['key'] == k), None)
    tests = accounts._mock_tests(exam) if exam else []
    out = []
    for feat in dict.fromkeys(t[1] for t in tests):
        ids = [x for _l, f, _lv, xs in tests if f == feat for x in xs]
        if feat in feats:
            out += [x for x in ids if x in chosen] or ids
    return out


def ai_checked(body, v, opt=None):
    """協議書上勾的各科細項 → {考試: {features, levels, books?, mock_open?}}；舊版（沒有細項勾選）回 None。模考回數沿用專員調整過的。"""
    by = {f['label']: v.get(f['id']) for f in fields_of(body)}
    if ap.ai_item('多益', '單字庫') not in by:
        return None
    out = {}
    for k, n in ap.AI_EXAMS:
        if not by.get(ap.AI_LABEL + n):
            continue
        feats = [f for l, fx in _ai_feats(k, n, by).items() if by.get(l) for f in fx]
        e = dict(features=feats, levels=[x for x in ap.AI_LEVELS.get(k, ()) if by.get(ap.ai_item(n, ap.AI_LV_NAME[k](x)))])
        old = (opt or {}).get(k)
        books = ap.ai_books(k)
        if any(l in by for l in books):
            e['books'] = [i for l, i in books.items() if by.get(l)]
        elif isinstance(old, dict) and isinstance(old.get('books'), list):
            e['books'] = old['books']
        if isinstance(old, dict) and isinstance(old.get('mock_open'), list):
            e['mock_open'] = _mock_rounds(k, feats, old['mock_open'])
        if feats:
            out[k] = e
    return out


def with_cloud_row(body):
    """「課程科目內容／課程名稱」那一列下面加「雲端課」（2026-12-28 使用者要求「在這格的下面加入雲端課，這個雲端課是不可以拿去上實體的雲端課」）。
    已經有的、沒有這張表的（新竹版）不動。"""
    body = body or ''
    if f'data-label="{ap.CLOUD_CNT}"' in body:
        return body
    row = _expand(f'<tr><th class="n">雲端課</th><td colspan="3">共[[o:text:{ap.CLOUD_CNT}:3:]]堂（僅限觀看雲端課程，不可用於實體課程）</td></tr>')
    new = re.sub(r'<tr>(?:(?!</tr>).)*data-label="課程科目內容／課程名稱"(?:(?!</tr>).)*</tr>', lambda m: m.group(0) + row, body, count=1, flags=re.S)
    return clean(new) if new != body else body


def with_gift_hours(body):
    """贈送課程「(＿小時)」的空格換成固定的 1.5。"""
    return re.sub(r'<span[^>]*data-label="贈送課程小時"[^>]*></span>', GIFT_HOURS, body or '')


def with_course_hours(body):
    """課程表各課程「(＿小時)/共＿堂」的小時數換成固定的 1.5（一堂課都是 1.5 小時）。"""
    return re.sub(r'<span[^>]*data-label="[^"]+ 小時"[^>]*></span>(?=小時)', LESSON_HOURS, body or '')


GIFT_AFTER = '原課程結束後開啟'


def without_gift_after(body):
    """贈送課程的「☐原課程結束後開啟(最晚需課程結束1個月內開啟)」整句拿掉（2026-12-26 使用者要求「這個拉掉」，不要加回去）。"""
    return re.sub(r'[\s\u3000]*<span[^>]*data-label="' + GIFT_AFTER + r'"[^>]*></span>' + GIFT_AFTER + r'(?:[(（]最晚需課程結束1個月內開啟[)）])?', '', body or '')


def with_party_optional(body):
    """立約書人（甲方）的身分證統一編號、地址改成非必填；簽名與聯絡電話（帶入手機）仍必填。"""
    return re.sub(r'(<span[^>]*data-req=")1("[^>]*data-label="(?:身分證統一編號|地址)"[^>]*></span>)', r'\1\2', body or '')


def with_privacy_line(body):
    """「甲方簽章：＿.資料保護：…」的資料保護另起一行。"""
    new, n = re.subn(r'(<span[^>]*data-label="甲方簽章（停辦退費與資料保護）"[^>]*></span>)\s*[.．。]?\s*資料保護：', r'\1</p><p class="li">●資料保護：', body or '', count=1)
    return clean(new) if n else body


MK = '，補課期間：[[o:date:{0}補課開始日]]至[[o:date:{0}補課結束日]]'
_SPAN = r'<span[^>]*data-label="{}"[^>]*></span>'


def with_makeup(body):
    """補課期間的起訖日寫在約定事項「堂數制課程約定」的「補課期限＿個月內」後面（2026-12-26 使用者先要求放在開課日後面，
    看過後改成「放在這裡」）；雙修寫在各語言那一行。原本在開課日後面的那一組連同填好的日期搬過去；
    範本沒有那一條時才寫在開課日後面。已經在位置上的不動。"""
    body = body or ''
    langs = [g for g in ap.LANGS if f'data-label="{g}開課日"' in body]
    if langs:      # 雙修：整份的那一組不寫
        body = re.sub('，補課期間：' + _SPAN.format('補課開始日') + '至' + _SPAN.format('補課結束日'), '', body)
        body = re.sub('（' + _SPAN.format('補課開始日') + '至' + _SPAN.format('補課結束日') + '）', '', body)
    for g in langs or ['']:
        slot = re.search('(' + _SPAN.format(g + '補課期限（月）') + '個月內?)(?!（)', body)
        old = re.search('，補課期間：(' + _SPAN.format(g + '補課開始日') + ')至(' + _SPAN.format(g + '補課結束日') + ')', body)
        if slot and old:
            a, b = old.group(1), old.group(2)
            body = body.replace(old.group(0), '', 1)
            body = body.replace(slot.group(1), f'{slot.group(1)}（{a}至{b}）', 1)
        elif f'data-label="{g}補課開始日"' in body:
            continue
        elif slot:
            body = body.replace(slot.group(1), slot.group(1) + _expand(f'（[[o:date:{g}補課開始日]]至[[o:date:{g}補課結束日]]）'), 1)
        else:
            body = re.sub(_SPAN.format(g + '開課日'), lambda m: m.group(0) + _expand(MK.format(g)), body, count=1)
    return body


_RENUM = (('4.堂數制方案-英文課程', '3.'), ('6.本中心提供日韓文雲端課程', '4.'), ('7.若學員需指定補課教師', '5.'), ('8.依人事行政局公告', '6.'), ('9.如遇教師請假', '7.'))


def _drop_makeup(body):
    """拿掉「3.補課期間：＿～＿。」「5.補課期間：＿至＿。」兩行，後面的條款往前編號（兩行都拿掉了才重新編號）。"""
    new, n = re.subn(r'<p class="li">\d\.補課期間：(?:(?!</p>).)*data-label="(?:日韓文|英文)補課開始日"(?:(?!</p>).)*</p>\s*', '', body or '', flags=re.S)
    if n == 2:
        for a, b in _RENUM:
            new = new.replace('<p class="li">' + a, '<p class="li">' + b + a.split('.', 1)[1], 1)
    return new if n else body


def log_err(aid):
    import logging
    logging.getLogger(__name__).exception('協議書 %s 帶入補課期間失敗', aid)


def with_party_phone(body):
    """立約書人的「聯絡電話」和前面的手機是同一項資料（data-key=phone），填其中一格另一格自動帶入。"""
    return re.sub(r'(<span[^>]*data-key=")("[^>]*data-label="聯絡電話"[^>]*></span>)', r'\1phone\2', body or '')


LEAVE_TERMS = ('請假7天至30天', '請假7天至90天')


def with_leave_clause(body):
    """約定事項的請假服務拆成兩點（使用者給的文字）：前一點是在班期間與退費的算法，後一點勾選可請假的天數；
    原本的「課程＿開課日＿～＿」拿掉，後面各點往後編號。已經改過的、找不到這一點的不動。"""
    body = body or ''
    m = re.search(r'<p class="li">(\d+)\.補習班雖有提供請假服務[（(]時間制或密集班[）)]，(.*?)課程<span[^>]*data-label="約定課程名稱"[^>]*></span>.*?</p>', body, re.S)
    if not m:
        return body
    n = int(m.group(1))
    new = (f'<p class="li">{n}.補習班時間制或密集班提供請假制度，{m.group(2)}</p>\n<p class="li">{n + 1}.時間制或密集班在課程期間內請假　'
           + _expand('　'.join(f'[[o:check:{x}]]{x[2:]}' for x in LEAVE_TERMS)) + '。且課程到期之申請補課期間亦不得要求退費。</p>')
    rest, k = body[m.end():], n
    while True:      # 緊接著的各點依序往後一號，遇到下一個標題就停
        x = re.match(r'((?:\s*<p class="li">(?!\d+\.).*?</p>)*\s*<p class="li">)(\d+)\.(.*?</p>)', rest, re.S)
        if not x or int(x.group(2)) != k + 1:
            break
        new += f'{x.group(1)}{k + 2}.{x.group(3)}'
        rest, k = rest[x.end():], k + 1
    return clean(body[:m.start()] + new + rest)


def _fill_months(aid):
    """已填補課期限幾個月的：補課期間依月數帶入，只動空白或仍是照班別帶入的日期（自己改過的保留）。"""
    a = q1("SELECT * FROM agreements WHERE id=? AND status='open'", (aid,))
    if not a:
        return
    fs, v = fields_of(a['body']), data_of(a).get('v', {})
    t, months = ap.terms(fs, v, _load(a['plan_opt'])), ap.makeup_months(fs, v)
    if not months or not t['start']:
        return
    p = a['plan_id'] and q1('SELECT * FROM plans WHERE id=?', (a['plan_id'],))
    was, now = (ap.auto_labels(p, t) if p else {}), ap.auto_labels(p or None, t, months)
    new = {f['id']: now[f['label']] for f in fs if '補課' in f['label'] and f['t'] == 'date' and now.get(f['label']) and v.get(f['id']) in (None, '', was.get(f['label']))}
    if not any(v.get(k) != x for k, x in new.items()):
        return
    with Tx() as c:
        d = data_of(c.execute('SELECT * FROM agreements WHERE id=?', (aid,)).fetchone())
        d.setdefault('v', {}).update(new)
        c.execute("UPDATE agreements SET data=?, rev=rev+1 WHERE id=? AND status='open'", (pack(d), aid))


def _fill_makeup(aid, only=''):
    with Tx() as c:
        a = c.execute("SELECT * FROM agreements WHERE id=? AND status='open'", (aid,)).fetchone()
        p = a and a['plan_id'] and c.execute('SELECT * FROM plans WHERE id=?', (a['plan_id'],)).fetchone()
        if not p:
            return
        d, fs = data_of(a), fields_of(a['body'])
        v = d.setdefault('v', {})
        t = ap.terms(fs, v, _load(a['plan_opt']))
        if not t['start']:
            return
        put = ap.auto_labels(p, t, ap.makeup_months(fs, v))
        new = {f['id']: put[f['label']] for f in fs if put.get(f['label']) and not v.get(f['id'])}
        if only:      # 只重算各期課程期間（開始日、結束日），原本帶入的整份日期換成各語言的
            new = {f['id']: put[f['label']] for f in fs if f['label'] in put and only in f['label'] and f['t'] == 'date' and (v.get(f['id']) or '') != put[f['label']]
                   and (only != '信託' or not v.get(f['id']))}
        if new:
            v.update(new)
            c.execute('UPDATE agreements SET data=?, rev=rev+1 WHERE id=?', (pack(d), aid))


def fields_of(body):
    return [_of(m) for m in FIELD_RE.finditer(body or '')]


def roc(v):
    """2026-12-24 → 115年12月24日（契約用民國年）。"""
    d = cls.pdate(v)
    return f'{d.year - 1911}年{d.month}月{d.day}日' if d else ''


_P = r'<p[^>]*>(?:(?!</p>).)*</p>'
_LOAN = re.compile(r'<p[^>]*>(?:(?!</p>).)*data-label="分期繳納"(?:(?!</p>).)*</p>(?:\s*<p class="li">●(?:(?!</p>).)*</p>)*', re.S)


def no_instal(body, v):
    """沒有辦理分期：繳費方式的分期、收費手續的「分期繳納」都沒勾，而且勾了現金、刷卡、轉帳或一次全部繳納。"""
    fs = [f for f in fields_of(body) if f['t'] == 'check']
    on = lambda *ls: any(v.get(f['id']) for f in fs if f['label'].replace('（契約）', '') in ls)
    return not on('銀行分期', '分期繳納') and on('現金', '刷卡', '轉帳', '一次全部繳納')      # 繳費方式都還沒填時先不畫


def loan_box(body, crossed):
    """消費貸款那一段（分期繳納與後面的 ● 條款，到甲方簽章之前）包成一塊；沒有分期時畫叉
    （2026-12-26 使用者要求「如果前面沒有跟分期相關，那貸款相關的內容都自動畫叉叉」）。"""
    return _LOAN.sub(lambda m: f'<div class="loan{" xo" if crossed else ""}">{m.group(0)}</div>', body or '', count=1)


def no_leave(a, body, v):
    """約定事項「請假 7天至30天／7天至90天」要不要打叉：堂數制不用請假，兩格自動打叉、不能勾
    （2026-12-28 使用者要求「協議書如果是堂數制的學生這兩格都叉叉」）；時間制、密集班照舊由櫃台勾。"""
    fs = fields_of(body)
    if not any(f['label'] in LEAVE_TERMS for f in fs):
        return False
    p = a['plan_id'] and q1('SELECT * FROM plans WHERE id=?', (a['plan_id'],))
    return ap.by_lessons(fs, v, p or None, _load(a['plan_opt']))


def render_of(a, data, mode, mark=()):
    """一份協議書的畫面：尚未簽署的，畫叉的地方依現在填的內容。"""
    live = a['status'] == 'open'
    return render(a['body'], data, mode, live, live and no_leave(a, a['body'], data.get('v', {})), mark)


def render(body, data, mode, live=False, leave_x=False, mark=()):
    """內文換成畫面。mode：view 唯讀／列印、fill 工作人員填寫、sign 學生填寫。
    live＝尚未簽署：貸款那一段要不要畫叉依現在填的內容；已簽署的照簽署當時記下的（data['x']，以前簽的沒有記＝不畫）。
    leave_x＝請假天數那兩格打叉，已簽署的同樣看簽署當時記下的 data['lx']。
    mark＝要標出來的空格代號（學生簽到一半、櫃台剛更新的）。"""
    vals, signs = data.get('v', {}), data.get('s', {})
    body = loan_box(body, no_instal(body, vals) if live else bool(data.get('x')))
    leave_x = leave_x if live else bool(data.get('lx'))
    if mode != 'fill':      # 學生簽署、查看、列印：AI學習系統只列有勾的科目（都沒勾＝整張表照印）
        on = {f['label'] for f in fields_of(body) if f['t'] == 'check' and f['label'].startswith(ap.AI_LABEL) and vals.get(f['id'])}
        if on:
            body = _AI_ROW.sub(lambda m: m.group(0) if m.group(1) in on else '', body)
    e = lambda v: htmllib.escape(str(v), quote=True)

    def one(m):
        h = cell(m)
        return f'<mark class="chg">{h}</mark>' if m.group(1) in mark else h

    def cell(m):
        f = _of(m)
        t, v = f['t'], vals.get(f['id'], '')
        req = 'minor' if f['req'] and guardian(f) else e(f['req'])      # minor＝法定代理人那一欄，選填
        if t == 'sign':
            img = signs.get(f['id'])
            if mode == 'sign':
                return (f'<button type="button" class="fs{" done" if img else ""}" data-f="{e(f["id"])}" data-t="sign" data-req="{req}" '
                        f'data-label="{e(f["label"])}"><span>請在此簽名</span></button>')
            if img:
                return f'<span class="vs"><img src="{e(img)}" alt="{e(f["label"])}"></span>'
            if not live and data.get('kx') and guardian(f):
                return '<span class="vs empty">未簽</span>'
            if not live and data.get('paper'):
                return '<span class="vs empty">見紙本</span>'
            return f'<span class="vs empty">{"學生簽名處" if mode == "fill" else ""}</span>'
        if t == 'signdate':
            return f'<span class="vd">{e(roc(v))}</span>' if v else (
                '<span class="vd auto">簽署當天自動帶入</span>' if mode != 'view' else '<span class="vd blank">　　年　　月　　日</span>')
        edit = mode == 'fill' or (mode == 'sign' and f['who'] == 's')
        if not edit:
            if t == 'check':
                if leave_x and f['label'] in LEAVE_TERMS:
                    return '<span class="vc">☒</span>'
                return '<span class="vc">☑</span>' if v else '<span class="vc">☐</span>'
            if t == 'date':
                return f'<span class="vd">{e(roc(v))}</span>' if roc(v) else '<span class="vd blank">　　年　　月　　日</span>'
            if t == 'area':
                return f'<span class="va">{e(v)}</span>'
            return f'<span class="vt" style="min-width:{f["w"]}em">{e(v) or "&nbsp;"}</span>'
        at = (f'data-f="{e(f["id"])}" data-t="{t}" data-req="{req}" data-key="{e(f["key"])}" data-label="{e(f["label"])}" '
              f'aria-label="{e(f["label"])}" title="{e(f["label"])}" class="fi {f["who"]}{" need" if req else ""}{" kid" if req == "minor" else ""}"')
        if t == 'check':
            box = f'<input type="checkbox" {at}{" checked" if v else ""}>'
            if f['label'] in LEAVE_TERMS:      # 堂數制顯示打叉、不能勾；改了堂數後由 agreement.js 即時切換
                return f'<span class="lvx{" xo" if leave_x else ""}" title="堂數制無須請假，自動打叉"><span class="vc">☒</span>{box}</span>'
            return box
        if t == 'date':
            return f'<input type="date" {at} value="{e(v)}">'
        if t == 'area':
            return f'<textarea rows="2" maxlength="600" {at}>{e(v)}</textarea>'
        if f['label'] in CHOICES:      # 下拉選單；原本填的其他內容（例如銀行名稱）保留成一個選項
            opts = ('',) + CHOICES[f['label']] + ((v,) if v and v not in CHOICES[f['label']] else ())
            return f'<select {at}>' + ''.join(f'<option value="{e(o)}"{" selected" if o == v else ""}>{e(o) or "請選擇"}</option>' for o in opts) + '</select>'
        im = ' inputmode="tel"' if f['key'] == 'phone' or '電話' in f['label'] or '手機' in f['label'] else ''
        mark = '<i class="rq">必填</i>' if f['req'] == '1' and f['who'] == 's' and f['label'].replace('（甲方）', '') == '手機' else ''      # 2026-12-26 使用者要求手機必填要看得出來
        return f'<input type="text" maxlength="200" autocomplete="off"{im} {at} style="width:{max(f["w"], 2) + 1}em" value="{e(v)}">' + mark
    return Markup(_NOWRAP.sub(r'<span class="nw">\1\2</span>', FIELD_RE.sub(one, body or '')))


# ---------------------------------------------------------------------------
# 資料
# ---------------------------------------------------------------------------

def status_of(a):
    """畫面上的狀態文字：紙本簽名的寫「已簽署（紙本）」。"""
    return STATUS[a['status']] + ('（紙本）' if a['status'] == 'signed' and a['paper_at'] else '')


def paper_files(a):
    """這份協議書登記「紙本已簽」時上傳的檔案。"""
    return q('SELECT * FROM agr_files WHERE agr_id=? ORDER BY id', (a['id'],)) if a['paper_at'] else []


def data_of(a):
    try:
        return json.loads(staff_hr.dec(a['data'])) if a['data'] else {}
    except ValueError:
        return {}


def amount_of(a):
    """協議書上的完成註冊金額（新竹版是繳費總金額），沒填回空字串。"""
    v = data_of(a).get('v', {})
    vals = {f['label']: (v.get(f['id']) or '').strip() for f in fields_of(a['body']) if f['key'] == 'total' or f['label'] in ('完成註冊金額', '繳費總金額')}
    return cls.money(vals.get('完成註冊金額') or next((x for x in vals.values() if x), ''))


def pack(data):
    return staff_hr.enc(json.dumps(data, ensure_ascii=False))


def digits(v):
    """電話比對用：只看數字的最後 9 碼（0912…、+886912… 視為同一支）。"""
    d = re.sub(r'\D', '', v or '')
    return d[-9:] if len(d) >= 8 else ''


def norm(v):
    return re.sub(r'\s', '', unicodedata.normalize('NFKC', v or '')).lower()


def _same(a, l):
    """協議書與學員是不是同一人：姓名相同，而且電子郵件或手機相同。"""
    if not norm(a['name']) or norm(a['name']) != norm(l['name']):
        return False
    return bool((norm(a['email']) and norm(a['email']) == norm(l['email'])) or (digits(a['phone']) and digits(a['phone']) == digits(l['phone'])))


def link(c, a, lid, auto=True):
    c.execute('UPDATE agreements SET learner_id=? WHERE id=?', (lid, a['id']))
    log(c, lid, '協議書', ('自動帶入' if auto else '指定') + f"線上協議書「{a['title']}」（{STATUS[a['status']]}）", by='系統' if auto else None)


def _link(todo, learners_):
    """todo 裡的協議書歸給 learners_ 裡唯一符合的學員。"""
    done = 0
    for a in todo:
        hit = [l for l in learners_ if _same(a, l)]
        if len(hit) == 1:
            with Tx() as c:
                link(c, a, hit[0]['id'])
            record(a['id'])
            done += 1
    return done


def link_all():
    """尚未對應學員的協議書逐一比對（開後台協議書區、簽署完成時）。"""
    todo = q("SELECT * FROM agreements WHERE learner_id IS NULL AND status<>'void'")
    return _link(todo, q("SELECT id, name, email, phone FROM learners WHERE status<>'demo'")) if todo else 0


def link_for(l):
    """開學員頁或學生端個人資料時：這位學員有沒有還沒歸戶的協議書。先看有沒有符合的，再確認沒有第二位學員也符合。"""
    if not l or l['status'] == 'demo':
        return
    todo = [a for a in q("SELECT * FROM agreements WHERE learner_id IS NULL AND status<>'void'") if _same(a, l)]
    if todo:
        _link(todo, q("SELECT id, name, email, phone FROM learners WHERE status<>'demo'"))


# ---------------------------------------------------------------------------
# 方案、堂數、期間錄入學員資料（2026-12-24 使用者要求；內容怎麼讀、怎麼套用在 agreement_plan.py）
# ---------------------------------------------------------------------------

def _load(x):
    try:
        return json.loads(x) if x else {}
    except ValueError:
        return {}


def plan_state(a):
    """協議書頁的「方案」區塊：選的班別（沒選時看課程名稱是不是正好就是班別名稱）、協議書上寫的內容、錄入結果。"""
    fs, v = fields_of(a['body']), data_of(a).get('v', {})
    t = ap.terms(fs, v, _load(a['plan_opt']))
    p = q1('SELECT * FROM plans WHERE id=?', (a['plan_id'],)) if a['plan_id'] else ap.match_plan(ap.course_text(fs, v))
    return dict(plan=p, terms=t, written='修業開始日' in ' '.join(f['label'] for f in fs if f['label'][:2] in ap.LANGS), lines=ap.summary(t, p), problem=ap.problem(t), rec=_load(a['plan_rec']), course=ap.course_text(fs, v))


def record(aid, force=False, early=False):
    """已簽署、已歸入學員的協議書：把方案、堂數、期間錄入學員資料。一份只錄入一次，重簽只更新有改的項目。
    early＝還沒簽署就由工作人員先錄入（2026-12-28 使用者要求「學生還沒簽協議書也要可以扣課」）；之後簽署接續同一張方案卡，不會再加一次。
    回 (狀態, 說明)：ok 已錄入、dup 已有相同方案沒有重複加入、none 不需要或還不能錄入。"""
    lid = None
    with Tx() as c:
        a = c.execute('SELECT * FROM agreements WHERE id=?', (aid,)).fetchone()
        if not a or not (a['status'] == 'signed' or early and a['status'] == 'open') or not a['learner_id']:
            return 'none', ''
        lid = a['learner_id']
        st = plan_state(a)
        p, t, rec, by = st['plan'], st['terms'], st['rec'], admin.staff_name() or '協議書'
        _fill_learner(c, a, by)
        if not p or st['problem']:
            return 'none', st['problem'] or '尚未選擇班別'
        if rec and rec['lid'] == lid and not (force and rec.get('dup')):
            if rec['plan'] != p['id']:
                return 'none', '班別和先前錄入的不同，請至學員頁調整方案'
            if rec['terms'] == t or rec.get('dup'):
                return 'none', ''
            warn, ids, dup = ap.apply(c, lid, rec['cards'], t, by, old=rec['terms']), rec['cards'], False
        else:
            same = [] if force else ap.same_cards(c, lid, p['id'], t)
            dup = bool(same)
            if dup:
                ids, warn = [x['id'] for x in same], []
                log(c, lid, '協議書', f"學員已有方案「{p['name']}」，協議書未重複加入", by=by)
            else:
                ids, warn = ap.add(c, lid, p['id'], t, by)
                if (ai_checked(a['body'], data_of(a).get('v', {})) is not None or a['ai_opt']) and 'toeic' not in ai_want(a):
                    # 協議書上特別取消多益的，不要因為方案含多益又自動開通（classes.ai_auto_sweep）
                    c.executemany(f'UPDATE cards SET ai_auto=0, ai_end={cls.CARD_SHOWN} WHERE id=?', [(x,) for x in ids])
                c.execute("UPDATE learners SET class_note=? WHERE id=? AND COALESCE(class_note,'')=''", (p['name'], lid))
        c.execute('UPDATE agreements SET plan_id=?, plan_rec=? WHERE id=?',
                  (p['id'], json.dumps(dict(lid=lid, plan=p['id'], cards=ids, terms=t, dup=dup, warn=warn, at=now_str(), **(dict(early=1) if early or rec.get('early') and rec['lid'] == lid else {}),
                                                                       **(dict(made=rec['made']) if rec.get('made') == lid else {})), ensure_ascii=False), aid))
    if not dup:
        cls.sync_ai_application(lid)
    return ('dup', f"學員已有方案「{p['name']}」，未重複加入") if dup else ('ok', f"方案「{p['name']}」已依協議書錄入學員資料" + ('；' + '；'.join(warn) if warn else ''))


def ai_want(a):
    """協議書上勾的 AI學習系統科目 → 要開通的內容（格式同 Student.access）。
    細項用專員在協議書頁調整過的（ai_opt）；沒調整過的依班別預設：全部功能，日韓文依方案的級數。
    open_from：日韓文簽完當天就能用（等課期間多送），英文各科從約定開課日起（2026-12-29 使用者要求）；結束日都照協議書。"""
    import accounts
    import exams as _exams
    fs, v = fields_of(a['body']), data_of(a).get('v', {})
    by = {f['label']: (v.get(f['id']) or '').strip() for f in fs}
    opt = _load(a['ai_opt'])
    lv = ap.plan_exams(q1('SELECT * FROM plans WHERE id=?', (a['plan_id'],))) if a['plan_id'] else {}
    picked = ai_checked(a['body'], v, opt)      # 新版協議書：以協議書上勾的等級、功能為準
    out = {}
    t = ap.terms(fs, v, _load(a['plan_opt']))
    span = lambda k: (t.get('langs') or {}).get(ap.AI_LANG[k]) or t
    first = lambda k: iso_or(span(k).get('open') or span(k)['start'])
    if no_course_table(a['body']):      # 協議書沒有開通表：專員選過的照選的（全部不勾＝不開通），沒選過的依班別
        for k, _name in ap.AI_EXAMS:
            e = opt.get(k) if a['ai_opt'] else accounts.default_entry(k, lv[k]) if k in lv else None
            if e and e.get('features'):
                x = span(k)
                out[k] = dict(e, on=True, open_from=_exams.open_from_for(k, first(k), today()), course_start=iso_or(x['start']), course_end=iso_or(x['end']))
        return out
    for k, name in ap.AI_EXAMS:
        if not by.get(ap.AI_LABEL + name):
            continue
        e = picked.get(k) if picked is not None else opt.get(k) if isinstance(opt.get(k), dict) and opt[k].get('features') else accounts.default_entry(k, lv.get(k))
        if e:
            start = iso_or(by.get(ap.ai_start(name)) or by.get(ap.AI_START))
            out[k] = dict(e, on=True, open_from=_exams.open_from_for(k, start or first(k), today()), course_start=start, course_end=iso_or(by.get(ap.ai_end(name)) or by.get(ap.AI_END)))
    return out


def ai_names(want):
    """開通的科目名稱；還沒到約定開課日的註明哪天起可以用。"""
    t = today().isoformat()
    return '、'.join(n + (f"（{want[k]['open_from'].replace('-', '/')} 起可使用）" if want[k]['open_from'] > t else '') for k, n in ap.AI_EXAMS if k in want)


def iso_or(v):
    d = cls.pdate(v)
    return d.isoformat() if d else ''


def _ai_student(a, sure=False):
    """協議書對應哪一個 AI學習系統帳號。回 (學生或 None, 不能自動開通的原因)。
    只有確定是同一人才開：已和學員連結的帳號，或電子郵件相同，而且電話沒有不一致（sure＝專員已確認是同一人，不看電話）；
    停用、退回、示範帳號不自動開。"""
    Student, db = cls._['Student'], cls._['db']
    differ = lambda st: not sure and digits(st.phone) and digits(a['phone']) and digits(st.phone)[-9:] != digits(a['phone'])[-9:]
    PHONE = '已有對應的 AI學習系統帳號，但電話與協議書不一致，請確認是否為同一人'
    l = cls.learner(a['learner_id']) if a['learner_id'] else None
    if l and l['student_id']:
        st = db.session.get(Student, l['student_id'])
        if st:
            if st.status not in ('pending', 'active'):
                return None, f'{st.name} 的帳號目前是{_st_label(st)}，未自動開通'
            return (None, PHONE) if differ(st) else (st, '')
    email = (a['email'] or '').strip().lower()
    if not email:
        return None, '協議書沒有電子郵件，無法建立帳號'
    rows = Student.query.filter(db.func.lower(Student.email) == email, Student.status != 'rejected').order_by(Student.id).all()
    if not rows:
        # 協議書和註冊用了不同的電子郵件：姓名與手機都相同、本人已註冊的帳號只有一個時就是同一人，不另建一筆
        same = [x for x in Student.query.filter(Student.status.in_(('pending', 'active')), Student.password_hash.isnot(None))
                if x.password_hash and digits(a['phone']) and digits(x.phone) == digits(a['phone']) and norm(x.name) == norm(a['name'])]
        return (same[0] if len(same) == 1 else None), ''
    if len(rows) > 1:
        return None, '此電子郵件有多個帳號，請至學員審核開通確認'
    st = rows[0]
    if st.status not in ('pending', 'active'):
        return None, f'{st.name} 的帳號目前是{_st_label(st)}，未自動開通'
    if not sure and not digits(a['phone']) and norm(st.name) != norm(a['name']):      # 紙本簽署可能沒有電話：兄弟姊妹共用家長信箱時不能開到另一位的帳號
        return None, f'協議書沒有電話，且此電子郵件的帳號姓名是「{st.name}」，請確認是否為同一人'
    return (None, PHONE) if differ(st) else (st, '')


def _st_label(st):
    import accounts
    return accounts.account_label(st)


def ai_open(aid, force=False):
    """學生簽署完成後，依協議書勾的科目自動開通 AI學習系統（2026-12-26 使用者要求「合約書填完要自動開通」）。
    一份只自動做一次（同樣的內容不重複套用，專員之後在審核頁調整的不會被蓋回去）；只加不減；開通後列入管理者「待檢查」。
    學生還沒有帳號時先建立尚未設定密碼的帳號，本人用同一個電子郵件註冊或「忘記密碼」設定密碼後就能使用。回 (狀態, 說明)。"""
    import accounts
    import exams as _exams
    from datetime import datetime
    a = q1('SELECT * FROM agreements WHERE id=?', (aid,))
    if not a or a['status'] != 'signed' or a['copy_of']:
        return 'none', ''
    want = ai_want(a)
    rec = _load(a['ai_rec'])
    if not want and not rec.get('ok'):
        return _open_pending(a)
    if not want or (rec.get('ok') and rec.get('want') == _sig(want) and not force):
        return 'none', ''
    Student, db = cls._['Student'], cls._['db']
    st, why = _ai_student(a, sure=force)
    names = ai_names(want)
    by = admin.staff_name() or '學生簽署'
    if why:
        with Tx() as c:
            c.execute('UPDATE agreements SET ai_rec=? WHERE id=?', (json.dumps(dict(ok=False, why=why, phone='電話' in why, at=now_str()), ensure_ascii=False), aid))
        return 'wait', why
    keys = [k for k, x in cls.EXAM_OF_COURSE.items() if x in want]
    note = f"【協議書】{today().isoformat()} 簽署後自動開通：{names}"
    if not st:
        st = _new_student(a, keys)
    new, changed = accounts.merge_access(_exams.access_of(st) or {}, want)
    if changed or st.status == 'pending':
        st.access = json.dumps(new, ensure_ascii=False)
        st.courses = json.dumps(list(dict.fromkeys(accounts.courses_of(st) + keys)))
        st.status = 'active'
        st.approved_at = st.approved_at or datetime.utcnow()
        st.staff_ok_at, st.staff_ok_by = datetime.utcnow(), f'協議書自動開通（{by}）'
        st.check_state, st.checked_at, st.checked_by = 'todo', None, None
        st.staff_note = ((st.staff_note or '').rstrip() + '\n' + note).strip()[:2000]
    db.session.commit()
    with Tx() as c:
        c.execute('UPDATE agreements SET ai_rec=? WHERE id=?',
                  (json.dumps(dict(ok=True, sid=st.id, want=_sig(want), exams=list(want), changed=changed, at=now_str()), ensure_ascii=False), aid))
        if a['learner_id']:
            c.execute('UPDATE learners SET student_id=? WHERE id=? AND student_id IS NULL', (st.id, a['learner_id']))
            if changed:
                log(c, a['learner_id'], 'AI學習系統', f"依協議書「{a['title']}」自動開通：{names}", by=by)
    if changed:
        admin.log_action(f'協議書簽署後自動開通 AI學習系統：{names}', f'學生#{st.id}')
    return 'ok', (f'AI學習系統已依協議書開通：{names}' if changed else 'AI學習系統已有協議書上的開通內容')


def _open_pending(a):
    """協議書沒有勾 AI學習系統科目：學生已自行註冊、還在等校區設定的帳號，簽完一樣直接開通（2026-12-26 使用者說明
    「AI學習系統跟選課系統是同一個系統，不需要再另外開通」）；沒有開 AI 課程，所以不列入待檢查。"""
    st, why = _ai_student(a)
    if why or not st or st.status != 'pending' or not st.password_hash:
        return 'none', ''
    _activate(st)
    cls._['db'].session.commit()
    if a['learner_id']:
        with Tx() as c:
            c.execute('UPDATE learners SET student_id=? WHERE id=? AND student_id IS NULL', (st.id, a['learner_id']))
    admin.log_action('協議書簽署後自動開通選課系統', f'學生#{st.id}')
    return 'ok', '已依協議書開通選課系統'


def _activate(st):
    """簽完協議書、沒有 AI學習系統科目的帳號：直接開通，由呼叫的地方 commit。"""
    from datetime import datetime
    st.status, st.access = 'active', st.access or '{}'
    st.approved_at = st.approved_at or datetime.utcnow()
    st.staff_ok_at, st.staff_ok_by = datetime.utcnow(), '協議書自動開通（學生簽署）'
    st.staff_note = ((st.staff_note or '').rstrip() + f'\n【協議書】{today().isoformat()} 簽署後自動開通，協議書未勾選 AI學習系統科目').strip()[:2000]


def pending_notes(sts):
    """等待開通的學生有沒有協議書（後台首頁、審核名單、審核頁）：{學生 id: dict(aid, text, ok)}。
    ok＝簽完就會自動開通，不用再到審核頁設定。"""
    rows = q("SELECT id, name, email, phone, status, branch, ai_rec FROM agreements WHERE status IN ('open','signed') AND copy_of IS NULL ORDER BY (status='open') DESC, id DESC") if sts else []
    out = {}
    for st in sts:
        mine = [a for a in rows if norm(a['name']) == norm(st.name)]
        if not mine:
            continue
        a = next((a for a in mine if _same(a, dict(name=st.name, email=st.email, phone=st.phone))), mine[0])
        mail, tel = norm(a['email']) == norm(st.email), digits(a['phone']) == digits(st.phone)
        if a['status'] == 'signed':
            ok, text = False, '協議書已簽署，尚未自動開通：' + (_load(a['ai_rec']).get('why') or '請核對是否為同一人')
        elif (a['email'] and mail and (tel or not digits(a['phone']) or not digits(st.phone))) or (tel and digits(st.phone)):
            ok, text = True, '協議書待簽署，簽完自動開通'
        elif not a['email'] and not a['phone']:
            ok, text = True, '協議書待簽署，填寫與註冊相同的手機、電子郵件即自動開通'
        else:
            ok, text = False, '協議書待簽署，但' + ('手機' if mail else '電子郵件、手機') + '與註冊資料不同，請先核對'
        out[st.id] = dict(aid=a['id'], text=text, ok=ok)
    return out


def _new_student(a, courses):
    """依協議書建立學生帳號（待設定、沒有密碼），由呼叫的地方開通與 commit。"""
    from datetime import datetime
    Student, db = cls._['Student'], cls._['db']
    b = _basic(a)
    if b['student_no'] and Student.query.filter(Student.student_no == b['student_no'], Student.status != 'rejected').first():
        b['student_no'] = ''      # 學號已被別的帳號使用：先不填，由專員確認
    st = Student(token=secrets.token_urlsafe(24), name=a['name'], student_no=b['student_no'] or None, email=b['email'], phone=b['phone'] or None,
                 campus=cls.CAMPUS_OF_BRANCH.get(a['branch'], ''), courses=json.dumps(courses), status='pending', applied_at=datetime.utcnow(), staff_note='')
    db.session.add(st)
    return st


def account_for(a):
    """剛簽完的學生接下來怎麼登入（2026-12-26 使用者要求「按確認→直接註冊→直接開通」）。回 (狀態, 帳號)：
    set＝同一頁設定密碼就註冊完成（帳號 None＝設定時才建立）、has＝已有密碼，用原本的密碼登入、wait＝不能確定是同一人，由櫃台確認。
    已有密碼的帳號絕對不能從這裡改密碼；沒有密碼的也要電話或姓名和協議書相同，避免拿到連結的人填別人的信箱接手帳號。"""
    rec = _load(a['ai_rec'])
    if rec.get('why') and not rec.get('ok'):
        return 'wait', None
    st = cls._['db'].session.get(cls._['Student'], rec['sid']) if rec.get('sid') else None
    if not st:
        st, why = _ai_student(a)
        if why:
            return 'wait', None
    if not st:
        return 'set', None
    if st.status not in ('pending', 'active'):
        return 'wait', None
    if st.password_hash:
        return 'has', st
    tel = digits(st.phone)
    same = (tel and tel[-9:] == digits(a['phone'])[-9:]) or norm(st.name) == norm(a['name'])
    return ('set', st) if same else ('wait', None)


def _sig(want):
    import textbook_books
    same = lambda k, e: set(e.get('books') or []) == set(textbook_books.by_levels(k, e.get('levels')))
    # 開通日期是當天，不算內容有沒有變；課本冊數和級數相同時也不算（加冊數以前簽的沒有這一項，不能被當成有變而重新開通）
    want = {k: {x: y for x, y in e.items() if x != 'open_from' and not (x == 'books' and same(k, e))} for k, e in want.items()}
    return hashlib.sha256(json.dumps(want, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:16]


def ai_state(a):
    """協議書頁的「AI學習系統開通」區塊。"""
    import accounts
    want, rec = ai_want(a), _load(a['ai_rec'])
    off = no_course_table(a['body'])
    has = off or any(f['label'].startswith(ap.AI_LABEL) for f in fields_of(a['body']))
    st = cls._['db'].session.get(cls._['Student'], rec['sid']) if rec.get('sid') else None
    return dict(has=has, off=off, want=want, rec=rec, st=st, sections=accounts.access_sections(want) if has else [],
                names='、'.join(n for k, n in ap.AI_EXAMS if k in want),
                lines=[(n, _ai_line(k, want[k]), _ai_term(a, k, want[k])) for k, n in ap.AI_EXAMS if k in want])


def _ai_term(a, k, e):
    """協議書頁列的實際可使用期間。"""
    import exams as _exams
    begin = ((a['signed_at'] or '')[:10] or '簽署當天') if k in _exams.OPEN_WHILE_WAITING else e['course_start'] or e['open_from']
    return f"{begin} ～ {e['course_end'] or '未填（無使用期限）'}"


def _ai_line(k, e):
    import accounts
    import textbook_books
    feats = e.get('features') or []
    out = [n for _k, n, fs, _d in accounts.OPTIONS[k] if all(f in feats for f in fs)]
    if e.get('levels') and k in accounts.LEVEL_LABELS:
        out.append('等級 ' + '、'.join(accounts.LEVEL_LABELS[k](n) for n in e['levels']))
    if isinstance(e.get('books'), list) and {'learn', 'vocab_quiz'} & set(feats):
        out.append('課本單字 ' + ('、'.join(textbook_books.names(k, e['books'])) or '不開放'))
    if isinstance(e.get('mock_open'), list) and any(f.startswith('mock') or f == 'exam' for f in feats) and e['mock_open']:
        out.append(f"模考 {len(e['mock_open'])} 回")
    return '；'.join(out)


def _ai_action(a):
    """協議書頁儲存「AI學習系統開通」：待簽署時存專員調整的細項並把科目勾選同步到協議書；已簽署時重新嘗試開通。"""
    import accounts
    aid = a['id']
    back = redirect(url_for('cls.agreement', aid=aid) + '#ai')
    if request.form.get('action') == 'ai_open':
        got = ai_open(aid, force=True)
        flash(got[1] or '協議書沒有勾選 AI學習系統科目', 'ok' if got[0] == 'ok' else 'warn')
        return back
    access, errors = accounts._access_from_form(request.form)
    if errors:
        for e in errors:
            flash(e, 'warn')
        return back
    access = {k: {x: y for x, y in e.items() if x not in ('open_from', 'course_start', 'course_end')} for k, e in access.items() if e.get('on')}
    with Tx() as c:
        a = c.execute('SELECT * FROM agreements WHERE id=?', (aid,)).fetchone()
        if a['status'] != 'open':
            flash('協議書已簽署，開通細項請至學員審核開通頁調整', 'warn')
            return back
        fs, data = fields_of(a['body']), data_of(a)
        v = data.setdefault('v', {})
        names = dict(ap.AI_EXAMS)
        for f in fs:
            k = next((k for k, n in names.items() if f['label'] == ap.AI_LABEL + n), None)
            if k:
                v[f['id']] = '1' if k in access else ''
            k = next((k for k, n in ap.AI_MOCK_ROW.items() if f['label'] == n + ' 權限'), None)
            if k and (k in access or v.get(f['id'])):
                v[f['id']] = '1' if k in access and any(x.startswith('mock') or x == 'exam' for x in access[k]['features']) else ''
        ai_fill(dict(a, ai_opt=json.dumps(access, ensure_ascii=False)), a['body'], v, reset=True)
        c.execute('UPDATE agreements SET data=?, ai_opt=?, rev=rev+1 WHERE id=?', (pack(data), json.dumps(access, ensure_ascii=False), aid))
        edited(c, aid)
    admin.log_action('協議書：設定 AI學習系統開通內容', f"{a['name']}：{'、'.join(names[k] for k in access) or '不開通'}")
    flash('已儲存 AI學習系統開通內容，學生簽署後自動開通', 'ok')
    return back


def _fill_learner(c, a, by):
    """學員資料空白的欄位用協議書補上（已經有的不改）。"""
    l = c.execute('SELECT * FROM learners WHERE id=?', (a['learner_id'],)).fetchone()
    new = {k: x for k, x in _basic(a).items() if x and not (l[k] or '').strip()}
    if 'email' in new and c.execute('SELECT 1 FROM learners WHERE lower(email)=?', (new['email'],)).fetchone():
        del new['email']
    if new:
        c.execute(f"UPDATE learners SET {', '.join(k + '=?' for k in new)} WHERE id=?", (*new.values(), l['id']))
        names = dict(student_no='學號', email='電子郵件', phone='電話', branch='校區')
        log(c, l['id'], '資料', '依協議書補上：' + '、'.join(f'{names[k]} {x}' for k, x in new.items()), by=by)


def _follow_signed(old, a):
    """簽署前先建立的學員：學生簽署時更正了姓名、手機或電子郵件，學員資料（與還沒設定密碼的帳號）裡仍是櫃台原本填的那一項就跟著換，
    登入帳號才會是學生自己填的電子郵件。工作人員另外改過的、會和別人重複的不動。"""
    rec = _load(a['plan_rec'])
    if not rec.get('made') or rec['made'] != a['learner_id']:
        return
    tidy = dict(name=lambda x: (x or '').strip(), phone=lambda x: re.sub(r'\D', '', x or ''), email=lambda x: (x or '').strip().lower())
    diff = {k: (f(old[k]), f(a[k])) for k, f in tidy.items() if f(a[k]) and f(old[k]) != f(a[k])}
    if not diff:
        return
    with Tx() as c:
        l = c.execute('SELECT * FROM learners WHERE id=?', (a['learner_id'],)).fetchone()
        new = {k: y for k, (x, y) in diff.items() if tidy[k](l[k]) == x}
        if 'email' in new and c.execute('SELECT 1 FROM learners WHERE lower(email)=? AND id<>?', (new['email'], l['id'])).fetchone():
            del new['email']
        if not new:
            return
        c.execute(f"UPDATE learners SET {', '.join(k + '=?' for k in new)} WHERE id=?", (*new.values(), l['id']))
        log(c, l['id'], '資料', '依學生簽署時填寫的內容更新：' + '、'.join(f"{dict(name='姓名', phone='電話', email='電子郵件')[k]} {x}" for k, x in new.items()), by='學生')
    Student, db = cls._['Student'], cls._['db']
    st = db.session.get(Student, l['student_id']) if l['student_id'] else None
    if not st and diff.get('email', ('',))[0]:
        hit = Student.query.filter(db.func.lower(Student.email) == diff['email'][0], Student.status != 'rejected').all()
        st = hit[0] if len(hit) == 1 else None
    if st and st.status == 'pending' and not st.password_hash and norm(st.name) == norm(old['name']):
        for k, x in new.items():
            if k != 'email' or not Student.query.filter(db.func.lower(Student.email) == x, Student.status != 'rejected', Student.id != st.id).first():
                setattr(st, k, x)
        db.session.commit()


def _basic(a):
    v = data_of(a).get('v', {})
    no = next((v[f['id']].strip() for f in fields_of(a['body']) if f['key'] == 'student_no' and v.get(f['id'])), '')
    return dict(student_no=no[:40], email=(a['email'] or '').strip().lower(), phone=re.sub(r'\D', '', a['phone'] or ''), branch=a['branch'] or '')


def candidates(a):
    """可能是同一人的學員（姓名、電子郵件、手機其中一項相同）。"""
    return [x for x in q("SELECT * FROM learners WHERE status<>'demo'") if norm(x['name']) == norm(a['name'])
            or (a['email'] and norm(x['email']) == norm(a['email'])) or (digits(a['phone']) and digits(x['phone']) == digits(a['phone']))]


def make_learner(aid, early=False):
    """已簽署（early＝待簽署、工作人員先錄入）、還沒有學員資料：依協議書建立學員（姓名、手機、電子郵件都沒有相同的人才建立，避免重複）。回學員 id 或 None。"""
    a = q1("SELECT * FROM agreements WHERE id=? AND status=? AND learner_id IS NULL", (aid, 'open' if early else 'signed'))
    if not a or candidates(a):
        return None
    b = _basic(a)
    if b['student_no'] and q1('SELECT 1 FROM learners WHERE student_no=?', (b['student_no'],)):
        return None
    with Tx() as c:
        if c.execute('SELECT learner_id FROM agreements WHERE id=?', (aid,)).fetchone()[0]:
            return None
        lid = c.execute("INSERT INTO learners (student_no, name, email, phone, branch, status, created_at, created_by) VALUES (?,?,?,?,?,'active',?,?)",
                        (b['student_no'], a['name'], b['email'], b['phone'], b['branch'], now_str(), admin.staff_name() or '協議書')).lastrowid
        log(c, lid, '資料', '依協議書建立學員（尚未簽署，先錄入）' if early else '依已簽署的協議書建立學員', by=admin.staff_name() or '協議書')
        link(c, a, lid)
    record(aid, early=early)
    if early:
        with Tx() as c:      # 記下這位學員是由這份協議書建立的（簽署時更正的資料才跟著換）
            rec = _load(c.execute('SELECT plan_rec FROM agreements WHERE id=?', (aid,)).fetchone()[0])
            if rec:
                c.execute('UPDATE agreements SET plan_rec=? WHERE id=?', (json.dumps(dict(rec, made=lid), ensure_ascii=False), aid))
    return lid


def of_learner(l, student=False):
    """學員頁（student=False）與學生端用的清單：協議書、上傳的權益書。"""
    link_for(l)
    lid = l['id']
    return dict(items=q("SELECT * FROM agreements WHERE learner_id=?" + (" AND status<>'void'" if student else " AND copy_of IS NULL AND COALESCE(deleted_at,'')=''") + ' ORDER BY id DESC', (lid,)),
                files=q('SELECT * FROM agr_files WHERE learner_id=? ORDER BY id DESC', (lid,)), status=STATUS)


def of_learner_staff(l):
    """後台學員頁：協議書與檔案都可以查看；別校區的學員不能上傳、刪除檔案或建立協議書（locked）。"""
    return dict(of_learner(l), locked=not branch_ok(l['branch']))


def student_visible():
    """學生端看不看得到協議書（2026-12-24 使用者要求「要有開關」），預設顯示。只影響學生登入後的查看，簽署連結不受影響。"""
    r = q1("SELECT value FROM settings WHERE key='agr_student'")
    return not r or r['value'] != '0'


def notice_of(branch=''):
    """學員須知（2026-12-31 使用者要求「改成學員須知 內容用協議書第一張」）：協議書範本第一張的條文，依學員校區選範本，後台改範本就跟著變。
    逐字照範本，只拿掉頁首的「服務契約書」標題與簽名那一行；讀的是範本，不含任何學員填寫的資料。"""
    ts = q("SELECT * FROM agr_templates WHERE active=1 ORDER BY id")
    campus = cls.campus_of(branch) if branch else ''
    t = next((x for x in ts if campus and x['campus'] == campus), None) or next((x for x in ts if not x['campus']), None)
    pages = [p for p in re.split(r'(?=<div class="pg">)', clean(t['body'] if t else '')) if p.strip()]
    body = re.sub(r'^\s*<div class="pg">|</div>\s*$', '', pages[0]) if pages else ''
    body = re.sub(r'<div class="hd">.*?</div>', '', body, flags=re.S)
    keep = lambda m: '' if 'class="sg"' in m[0] or re.search(r'data-t="sign(date)?"', m[0]) else m[0]  # noqa: E731
    body = FIELD_RE.sub('＿＿＿', re.sub(r'<p\b.*?</p>', keep, body, flags=re.S))
    return Markup(body.strip())


def my_campuses(u=None):
    """這個帳號負責哪些校區。None＝全部；list＝只有這些校區。協議書：建立、修改、刪除限這些校區，查看不限（2026-12-30 使用者要求「所有工作人員都可以看到所有權益書」）；
    新增學號、訪客建檔、P+ 紀錄：看得到的也是這些校區。
    帳號設定過「學生校區」或申請時填了校區的照那個設定；管理者看全部。工作人員與唯讀人員的帳號沒有校區時，
    改看打卡區建檔的任職校區（含管理者另外勾的校區）；兩邊都沒有＝[]，協議書只能查看，畫面請他洽管理者設定。"""
    mine = u is None
    if mine and has_request_context() and 'agr_campuses' in g:
        return g.agr_campuses
    u = admin.current_user() if mine else u
    out = admin.student_campuses(u) if u else []
    if u and out is None and u.get('role') in ('staff', 'viewer') and not admin.is_owner(u) and not isinstance(u.get('student_campuses'), list):
        out = staff_hr.work_campuses(u['username'])
    if mine and has_request_context():
        g.agr_campuses = out
    return out


def branch_ok(branch):
    sc = my_campuses()
    return sc is None or cls.campus_of(branch) in sc


def new_count():
    """新收到（已簽署、工作人員還沒打開看過）的件數，只算自己負責的校區。"""
    return sum(1 for a in q("SELECT branch FROM agreements WHERE status='signed' AND COALESCE(seen_at,'')=''") if branch_ok(a['branch']))


def can_edit(a):
    """能不能修改、複製、刪除這份協議書：協議書或歸入的學員屬於自己負責的校區。唯讀人員另外由 staff_only 擋。"""
    if branch_ok(a['branch']):
        return True
    l = cls.learner(a['learner_id']) if a['learner_id'] else None
    return bool(l and branch_ok(l['branch']))


def get_or_404(aid, deleted=False):
    """查看、列印不限校區；會改資料的（POST）限自己負責的校區。"""
    a = q1('SELECT * FROM agreements WHERE id=?', (aid,))
    if not a or bool(a['deleted_at']) != deleted:
        abort(404)
    if request.method not in ('GET', 'HEAD') and not can_edit(a):
        abort(404)
    return a


def sign_url(a):
    import school_site
    # 尾巴的 n 跟著姓名變：LINE 會記住同一個網址的舊預覽，姓名改過或以前傳過的連結重新複製後才會顯示新的預覽
    return school_site.base_url() + url_for('agr.sign', token=a['token'], n=hashlib.sha256(a['name'].encode('utf-8')).hexdigest()[:4])


SHARE_NOTE = '只需簽名＋手機號碼 → 按確認 → 直接註冊 → 直接開通'      # 2026-12-26 使用者指定的字樣（連結預覽、複製連結的文字、簽署頁）


def guardian(f):
    """法定代理人那一欄的空格（簽名、關係、電話…）。"""
    return '法定代理人' in f['label'] or f['req'] == 'minor'


def must(f):
    """必填的空格。法定代理人的簽名與資料一律選填，不論學員年齡（2026-12-30 使用者要求「協議書法定代理人不用強制簽名」）。"""
    return f['req'] == '1' and not guardian(f)


def under18(fs, v):
    """依協議書上填的出生日期，今天是否未滿 18 歲（沒有這一格或沒填回 False）。"""
    d = next((x for x in (cls.pdate(v.get(f['id'])) for f in fs if f['t'] == 'date' and re.search('出生|生日', f['label'])) if x), None)
    return bool(d) and cls.add_months(d, 18 * 12) > today()


def guardian_signed(fs, data):
    return any(guardian(f) and f['t'] == 'sign' and data.get('s', {}).get(f['id']) for f in fs)


def missing(body, data):
    """學生還沒填的必填處（標籤清單）。"""
    v, s = data.get('v', {}), data.get('s', {})
    return [f['label'] for f in fields_of(body) if f['who'] == 's' and f['t'] != 'signdate' and
           must(f) and not (s if f['t'] == 'sign' else v).get(f['id'])]


def take_values(body, raw, whos):
    """前端送來的空格內容 → 只收這份協議書有的空格，依種類檢查。"""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for f in fields_of(body):
        if f['who'] not in whos or f['t'] in ('sign', 'signdate') or f['id'] not in raw:
            continue
        x = raw[f['id']]
        if f['t'] == 'check':
            out[f['id']] = '1' if x in (True, '1', 1) else ''
        elif f['t'] == 'date':
            d = cls.pdate(str(x or ''))
            out[f['id']] = d.isoformat() if d else ''
        else:
            out[f['id']] = str(x or '').strip()[:600 if f['t'] == 'area' else 200]
    return out


def good_sign(x):
    if not isinstance(x, str) or not x.startswith('data:image/png;base64,') or len(x) > MAX_SIGN:
        return False
    try:
        return base64.b64decode(x.split(',', 1)[1], validate=True).startswith(b'\x89PNG\r\n\x1a\n')
    except ValueError:
        return False


def _json():
    if (request.content_length or 0) > 6 * 1024 * 1024:
        abort(413)
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        abort(400)
    return d


def _nostore(html):
    from flask import make_response
    r = make_response(html)
    r.headers['Cache-Control'] = 'private, no-store'
    r.headers['Referrer-Policy'] = 'no-referrer'
    r.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return r


# ---------------------------------------------------------------------------
# 後台
# ---------------------------------------------------------------------------

@cls.bp.route('/admin/classes/agreements', methods=['GET', 'POST'])
@staff_only
def agreements():
    if request.method == 'POST':
        if request.form.get('action') in ('show', 'hide'):
            if not admin.is_admin():
                abort(403, description='僅管理者可變更學生端顯示設定')
            on = request.form['action'] == 'show'
            with Tx() as c:
                c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agr_student', ?)", ('1' if on else '0',))
            admin.log_action('協議書：學生端' + ('顯示' if on else '隱藏'))
            flash('學生端已顯示「協議書」，學生可查看與列印自己的權益書' if on else '學生端已隱藏「協議書」，後台與簽署連結不受影響', 'ok')
            return redirect(url_for('cls.agreements'))
        return _create()
    link_all()
    tab = request.args.get('tab') if request.args.get('tab') in ('open', 'new', 'signed', 'void', 'deleted', 'files') else ''
    kw = request.args.get('q', '').strip()[:50]
    rows = q('SELECT a.*, l.name AS lname, l.branch AS lbranch, l.student_no AS lno FROM agreements a LEFT JOIN learners l ON l.id=a.learner_id ORDER BY a.id DESC')
    mine = {a['id'] for a in rows if branch_ok(a['branch']) or (a['lbranch'] and branch_ok(a['lbranch']))}      # 可修改、刪除的；其他校區的只能查看
    # 篩選（2026-12-24 使用者要求「協議書要可以篩查」）：校區、範本、是否已歸入學員、日期（已簽署看簽署日，其他看建立日）；狀態件數跟著篩選結果
    files = q('SELECT f.*, l.name AS lname, l.branch, l.phone, l.email, l.student_no AS lno FROM agr_files f JOIN learners l ON l.id=f.learner_id ORDER BY f.id DESC')
    opts = dict(branch=sorted({a['branch'] for a in rows + files if a['branch']}), title=sorted({a['title'] for a in rows if a['title']}))
    f = {k: request.args.get(k, '').strip()[:100] for k in ('branch', 'title', 'link', 'd1', 'd2')}
    f['d1'], f['d2'] = (d.isoformat() if d else '' for d in (cls.pdate(f['d1']), cls.pdate(f['d2'])))
    day = lambda a: (a['signed_at'] or a['created_at'] or '')[:10]
    rows = [a for a in rows if (not f['branch'] or a['branch'] == f['branch']) and (not f['title'] or a['title'] == f['title'])
            and (f['link'] not in ('1', '0') or bool(a['learner_id']) == (f['link'] == '1'))
            and (not f['d1'] or day(a) >= f['d1']) and (not f['d2'] or day(a) <= f['d2'])]
    if kw:
        rows = [a for a in rows if norm(kw) in norm(a['name'] + a['email'] + a['title'] + (a['lname'] or '')) or (re.sub(r'\D', '', kw) and re.sub(r'\D', '', kw) in re.sub(r'\D', '', a['phone']))]
    # 學員頁上傳的權益書掃描檔：所有工作人員都能在這裡搜尋、打開，不用開放別校區的學員頁（2026-12-30 使用者要求「所有權益書」）
    files = [x for x in files if (not f['branch'] or x['branch'] == f['branch']) and (not f['d1'] or x['created_at'][:10] >= f['d1']) and (not f['d2'] or x['created_at'][:10] <= f['d2'])
             and (not kw or norm(kw) in norm(''.join(x[k] or '' for k in ('lname', 'lno', 'email', 'name', 'note'))) or (re.sub(r'\D', '', kw) and re.sub(r'\D', '', kw) in re.sub(r'\D', '', x['phone'] or '')))]
    gone = [a for a in rows if a['deleted_at']]
    rows = [a for a in rows if not a['deleted_at']]
    n = {s: sum(a['status'] == s for a in rows) for s in STATUS}
    n['deleted'], n['files'] = len(gone), len(files)
    is_new = lambda a: a['status'] == 'signed' and not a['seen_at'] and a['id'] in mine      # 新收到要處理的只算自己校區
    n['new'] = sum(map(is_new, rows))
    rows = files if tab == 'files' else gone if tab == 'deleted' else [a for a in rows if (is_new(a) if tab == 'new' else a['status'] == tab if tab else a['status'] != 'void')]
    keep = {k: v for k, v in dict(f, q=kw).items() if v}
    pre = cls.learner(request.args.get('learner', type=int) or 0)
    if pre and not branch_ok(pre['branch']):
        pre = None
    import student_numbers
    numbers = [] if pre else student_numbers.pickable()
    reg = next((r for r in numbers if r['id'] == request.args.get('reg', type=int)), None)
    return _nostore(render_template('classes/agreements.html', rows=rows[:300], mine=mine, is_new=is_new, learner_ok=lambda a: cls.learner_ok(dict(branch=a['lbranch'], student_no=a['lno'])), total=len(rows), n=n, tab=tab, kw=kw, f=f, opts=opts, keep=keep, status=STATUS, pre=pre, reg=reg, numbers=numbers, visible=student_visible(), can_switch=admin.is_admin(),
                                    templates=q('SELECT * FROM agr_templates WHERE active=1 ORDER BY id'), my_branch=next((b['name'] for b in cls.branches() if my_campuses() and branch_ok(b['name'])), ''), scope=my_campuses(),
                                    branches=[b for b in cls.branches() if branch_ok(b['name'])], campus_of=cls.campus_of))


def _create():
    fm = request.form
    t = q1('SELECT * FROM agr_templates WHERE id=? AND active=1', (fm.get('template', type=int),))
    lid = fm.get('learner', type=int)
    l = cls.learner(lid) if lid else None
    if l and not branch_ok(l['branch']):
        abort(404)
    import student_numbers
    rid = fm.get('reg', type=int)      # 「選擇學員」挑的學號：姓名、校區以學號那一筆為準，學號寫進協議書並記住是哪一份
    reg = next((r for r in student_numbers.pickable() if r['id'] == rid), None) if rid else None
    if not rid:      # 從學員頁建立、或自行填寫：同一個人新增學號時填過的資料也一樣帶入
        reg = student_numbers.find(l=l) if l else student_numbers.find(fm.get('name'), fm.get('branch', '').strip(), fm.get('phone'))
        if reg:
            flash(f"已帶入新增學號 {reg['no']} 時填寫的資料，請核對", 'ok')
    info = student_numbers.info_of(reg) if reg else {}      # 新增學號時填過的資料
    name, phone = reg['name'] if reg else fm.get('name', '').strip()[:50], fm.get('phone', '').strip()[:30] or info.get('phone', '')
    email, branch = fm.get('email', '').strip().lower()[:120] or info.get('email', ''), reg['branch'] if reg else fm.get('branch', '').strip()
    err = ('此學號已有協議書或已作廢，請重新選擇學員' if rid and not reg else '請選擇範本' if not t else '請填寫學生姓名' if not name else
           '請選擇校區' if branch not in {b['name'] for b in cls.branches()} or not branch_ok(branch) else
           f"「{t['name']}」僅適用於{t['campus']}校區，請重新選擇範本" if t['campus'] and t['campus'] != cls.campus_of(branch) else
           '電子郵件格式不正確' if email and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email) else '')
    if err:
        flash(err, 'warn')
        return redirect(url_for('cls.agreements', learner=lid or None, reg=rid))
    known = dict(name=name, phone=phone, email=email, student_no=reg['no'] if reg else l['student_no'] if l else '')
    cards = []
    if l:
        cards, more = learner_plan(l)
        if cards:
            known.update(course=cards[0]['plan_name'], start=cards[0]['start_date'], end=cards[0]['end_date'])
            if more:
                flash(f"學員有 {more + 1} 個方案，已帶入最近加入的「{cards[0]['plan_name']}」，請核對；要改用別的方案請在「方案・堂數・期間」選擇班別", 'warn')
    aid = new_agreement(t, branch, known, l, cards, reg)
    return redirect(url_for('cls.agreement', aid=aid))


def learner_plan(l):
    """從學員頁建立協議書時要帶入的方案 → (方案卡, 另外還有幾個方案)。雙修拆成兩張的算同一個方案；有好幾個時取最近加入、還沒有協議書的。"""
    groups = {}
    for x in cls.cards_of(l['id']):
        if x['state'] != 'expired':
            groups.setdefault((x['plan_id'] or f"c{x['id']}", x['created_at'] if x['plan_id'] else ''), []).append(x)
    done = {i for a in q("SELECT plan_rec FROM agreements WHERE learner_id=? AND status<>'void' AND COALESCE(deleted_at,'')=''", (l['id'],)) for i in _load(a['plan_rec']).get('cards', ())}
    best = sorted(groups.values(), key=lambda g: (not any(x['id'] in done for x in g), max(x['id'] for x in g)))
    return (best[-1], len(best) - 1) if best else ([], 0)


def learner_values(l, cards):
    """學員資料與方案卡 → (班別、期間、堂數（和新增學號時填的同一種格式）, 協議書的其他空格 {空格名稱: 內容})。"""
    put = {'專員簽名': (l['specialist'] or '').strip()}
    if not cards:
        return {}, put
    langs, pid, plan = ap.plan_langs().get(cards[0]['plan_id'], {}), cards[0]['plan_id'], {}
    lang = {}
    c = cls.conn()
    try:
        for x in cards:
            lang[x['id']] = ap.card_lang(c, x['id'])
    finally:
        c.close()
    whole = not langs or set(langs) <= set(lang.values())      # 雙修只剩其中一個語言時，請工作人員自己選班別
    if pid and whole and all(x['start_date'] for x in cards):
        plan['plan_id'] = str(pid)
        online = {s['id'] for s in q("SELECT id FROM subjects WHERE grp='雲端'")}
        for x in cards:
            k = f"_{lang[x['id']]}" if langs else ''
            if langs and lang[x['id']] not in langs:
                continue
            plan.update({f'start{k}': x['start_date'], f'end{k}': x['end_date'] or ''})
            extra = sum(s['quota'] or 0 for s in x['subjects'] if '發音' in s['name'])      # 贈送的發音課不列在課程表
            if x['groups'] and not x['unlimited']:
                n = sum(g['total'] - g['gift'] for g in x['groups'] if g['grp'] != '雲端')
                full = sum(s['quota'] or 0 for s in x['subjects'] if s['subject_id'] not in online)
                plan[f'lessons{k}'] = str((n if n - extra >= full else max(0, n - extra)) or '')      # 和 ap.with_sound 相反的換算
    gift, cloud = sum(x['gift'] for x in cards), sum(x['gift_cloud'] for x in cards)
    put.update({'贈送課程堂數': str(gift or ''), '雲端課堂數': str(cloud or ''),
                '贈送課程內容': '、'.join(f"{lang[x['id']]}課程" for x in cards if x['gift'] and lang[x['id']])})
    for x in cards:
        if x['makeup_end']:      # 工作人員單獨設定的補課期限
            put[f"{lang[x['id']] if langs else ''}補課結束日"] = x['makeup_end']
    return plan, {k: v for k, v in put.items() if v}


def new_agreement(t, branch, known, l=None, cards=(), reg=None):
    """依範本建立一份待簽署的協議書 → id。known＝帶入的資料（依空格的 data-key）；reg＝「新增學號」那一筆，連同填過的資料一起帶入；
    l、cards＝學員資料與要帶入的方案（learner_plan）。兩邊都有的以新增學號時填的為準。"""
    name, phone, email, lid = known['name'], known['phone'], known['email'], l['id'] if l else None
    data = {'v': {f['id']: known[f['key']] for f in fields_of(t['body']) if known.get(f['key'])}, 's': {}}
    data['v'].update({f['id']: today().isoformat() for f in fields_of(t['body']) if f['label'] in TODAY_LABELS})
    if reg:
        import student_numbers
        data['v'].update(student_numbers.values_for(fields_of(t['body']), reg))
    with Tx() as c:
        aid = c.execute('INSERT INTO agreements (token, title, body, branch, name, phone, email, learner_id, data, created_at, created_by, plan_id) '
                        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', (secrets.token_urlsafe(24), t['name'], t['body'], branch, name, phone, email, lid,
                                                          pack(data), now_str(), who(), None)).lastrowid
        if reg:
            c.execute('UPDATE student_numbers SET agr_id=? WHERE id=?', (aid, reg['id']))
        if l:
            log(c, lid, '協議書', f"建立線上協議書「{t['name']}」")
    admin.log_action('協議書：建立', f'{name}：{t["name"]}')
    plan, put = learner_values(l, cards) if l else ({}, {})
    if reg:
        plan = student_numbers.info_of(reg).get('plan') or plan
    if not plan.get('plan_id'):
        flash('尚未選擇班別，課程、期間、堂數與 AI學習系統沒有帶入，請在「方案・堂數・期間」選擇班別', 'warn')
    else:
        try:
            _plan_action(q1('SELECT * FROM agreements WHERE id=?', (aid,)), 'plan', plan)
        except Exception:
            log_err(aid)
            flash('班別未能帶入，請在「方案・堂數・期間」選擇班別', 'warn')
    try:
        with Tx() as c:
            if reg:
                student_numbers.finish(c, c.execute('SELECT * FROM agreements WHERE id=?', (aid,)).fetchone(), reg)
            if put:
                a = c.execute('SELECT * FROM agreements WHERE id=?', (aid,)).fetchone()
                d = data_of(a)
                was, fs = dict(d.get('v', {})), fields_of(a['body'])
                hit = {f['id']: put[f['label']] for f in fs if put.get(f['label']) and (f['label'].endswith('補課結束日') or not was.get(f['id']))}
                d['v'] = dict(was, **hit)
                c.execute('UPDATE agreements SET data=?, rev=rev+1 WHERE id=?', (pack(d), aid))
    except Exception:
        log_err(aid)
        flash('部分資料未能帶入，請核對協議書內容', 'warn')
    return aid


COPY_SKIP = ('收據編號',)      # 複製給另一位學員時不照抄的櫃台欄位（每人一張）


def _copy(a):
    """複製給另一位學員（2026-12-26 使用者：「有時候學員是兩個人一起來報名，他們的合約方案除了名字學號其他都一樣」）。
    照抄內文、櫃台填的內容（班別、期間、堂數、費用、AI學習系統…）；學生自己填的、簽名、收據編號不抄，姓名、學號、手機用新填的。
    新的一份是待簽署、有自己的連結，之後兩份各自獨立。"""
    fm = request.form
    name, no = fm.get('name', '').strip()[:50], fm.get('student_no', '').strip()[:30]
    phone, email = fm.get('phone', '').strip()[:30], fm.get('email', '').strip().lower()[:120]
    err = ('此協議書已作廢，不能複製' if a['status'] == 'void' else '請填寫下一位學生的姓名' if not name else
           '電子郵件格式不正確' if email and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email) else '')
    if err:
        flash(err, 'warn')
        return redirect(url_for('cls.agreement', aid=a['id']) + '#copy')
    old, known = data_of(a).get('v', {}), dict(name=name, student_no=no, phone=phone, email=email)
    v = {}
    for f in fields_of(a['body']):
        if f['key'] in known:
            if known[f['key']]:
                v[f['id']] = known[f['key']]
        elif f['who'] == 'o' and f['t'] not in ('sign', 'signdate') and f['label'] not in COPY_SKIP and old.get(f['id']):
            v[f['id']] = old[f['id']]
    body, v = with_ai_books(*split_jlpt_words(with_cloud_row(with_leave_clause(a['body'])), v))
    with Tx() as c:
        aid = c.execute('INSERT INTO agreements (token, title, body, branch, name, phone, email, data, created_at, created_by, plan_id, plan_opt, ai_opt) '
                        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', (secrets.token_urlsafe(24), a['title'], body, a['branch'], name, phone, email,
                                                            pack({'v': v, 's': {}}), now_str(), who(), a['plan_id'], a['plan_opt'] or '', a['ai_opt'] or '')).lastrowid
    admin.log_action('協議書：複製給另一位學員', f"{a['name']} → {name}：{a['title']}")
    same = name == a['name'] and ((phone and digits(phone) == digits(a['phone'])) or (email and email == (a['email'] or '').lower()))
    flash(f'已複製一份給 {name}，方案與櫃台欄位照原協議書，個人資料與簽名由 {name} 自己填寫；兩份之後各自獨立' + ('。姓名與聯絡方式和原協議書相同，請確認不是重複建立' if same else ''), 'warn' if same else 'ok')
    return redirect(url_for('cls.agreement', aid=aid))


def _keep_copy(c, a):
    """學生簽好的那一份原樣留底（作廢狀態、copy_of 指回這一份），再退回重簽。"""
    cols = [k for k in a.keys() if k not in ('id', 'token', 'status', 'copy_of')]
    return c.execute(f"INSERT INTO agreements ({','.join(cols)}, token, status, copy_of) VALUES ({','.join('?' * len(cols))}, ?, 'void', ?)",
                     [a[k] for k in cols] + [secrets.token_urlsafe(24), a['id']]).lastrowid


def _paper(a, act):
    """紙本已簽（2026-12-31 使用者：「有些專員會列印下來給家長簽名」）：填簽名日期、上傳簽好的照片或掃描檔，協議書變成「已簽署（紙本）」。
    沒有檔案不能完成；錄入學員、方案、AI學習系統開通和線上簽署同一套，已先錄入的接續同一張方案卡。登記後線上連結不能再簽。
    paper_add＝已登記的再補上漏掉的檔案。"""
    add = act == 'paper_add'
    back = redirect(url_for('cls.agreement', aid=a['id']))
    day = cls.pdate(request.form.get('day'))
    ups = [u for u in request.files.getlist('file') if u and u.filename]
    n = len(paper_files(a))
    err = ('協議書狀態已變更，請重新確認' if (a['status'] != 'signed' or not a['paper_at'] if add else a['status'] != 'open') else
           '請填寫紙本上的簽名日期' if not add and not day else '簽名日期不能晚於今天' if not add and day > today() else
           '請上傳簽好的照片或掃描檔' if not ups else f'一份協議書最多 {PAPER_MAX} 個檔案' if n + len(ups) > PAPER_MAX else '')
    got = []
    for u in ups if not err else ():
        name, raw, err = _read_upload(u, PAPER_EXT)
        if err:
            break
        got.append((name, raw))
    if err:      # 有一個檔案不能用就整個不登記，避免少一頁也變成已簽署
        flash(err, 'warn')
        return back
    saved = [(name, len(raw), _store(name, raw)) for name, raw in got]
    data = data_of(a)
    with Tx() as c:
        a = c.execute('SELECT * FROM agreements WHERE id=?', (a['id'],)).fetchone()
        ok = a['status'] == 'signed' and a['paper_at'] if add else a['status'] == 'open'
        if ok:
            c.executemany('INSERT INTO agr_files (agr_id, file, name, size, created_at, created_by) VALUES (?,?,?,?,?,?)',
                          [(a['id'], fn, name, size, now_str(), who()) for name, size, fn in saved])
            if not add:
                data = data_of(a)
                fs, v = fields_of(a['body']), data.setdefault('v', {})
                for f in fs:
                    if f['t'] == 'signdate':
                        v[f['id']] = day.isoformat()
                data['s'], data['paper'] = {}, 1
                _freeze(a, fs, data)
                key = lambda k: next((v[f['id']] for f in fs if f['key'] == k and f['who'] == 's' and v.get(f['id'])), '')
                c.execute("UPDATE agreements SET status='signed', data=?, minor=?, name=?, phone=?, signed_at=?, sign_ip='', sign_ua='', digest='', seen_at=?, paper_at=?, paper_by=?, rev=rev+1 WHERE id=?",
                          (pack(data), int(under18(fs, v)), (key('name') or a['name'])[:50], (key('phone') or a['phone'])[:30], day.isoformat(), now_str(), now_str(), who(), a['id']))
            if a['learner_id']:
                log(c, a['learner_id'], '協議書', f"「{a['title']}」" + (f'補上紙本檔案 {len(saved)} 個' if add else f'登記紙本已簽（簽名日期 {day.isoformat()}）'))
    if not ok:
        for _n, _s, fn in saved:
            _unlink(fn)
        flash('協議書狀態已變更，請重新確認', 'warn')
        return back
    admin.log_action('協議書：' + ('補上紙本檔案' if add else f'紙本已簽（簽名日期 {day.isoformat()}）'), f"{a['name']}：{a['title']}")
    if add:
        flash(f'已補上 {len(saved)} 個檔案', 'ok')
        return back
    _after_signed(a)
    flash('已登記為「已簽署（紙本）」，線上簽署連結不能再簽名', 'ok')
    a = q1('SELECT * FROM agreements WHERE id=?', (a['id'],))
    if not a['learner_id'] or not a['plan_rec']:
        flash('方案尚未錄入學員資料，請於下方確認' + ('「學員資訊」' if not a['learner_id'] else '「方案・堂數・期間」'), 'warn')
    return back


def _freeze(a, fs, data):
    """簽署當時記下來、之後不再變的：貸款那一段有沒有畫叉、堂數制的請假兩格打叉（之前勾過的不留）。"""
    v = data['v']
    data['x'] = int(no_instal(a['body'], v))
    if no_leave(a, a['body'], v):
        data['lx'] = 1
        for f in fs:
            if f['label'] in LEAVE_TERMS:
                v.pop(f['id'], None)


def _after_signed(a):
    """簽署完成之後（線上簽名、紙本已簽共用）：歸入或建立學員、錄入方案、依勾選的科目開通 AI學習系統。a＝簽署前的那一筆。"""
    link_all()
    try:
        _follow_signed(a, q1('SELECT * FROM agreements WHERE id=?', (a['id'],)))
    except Exception:      # 出錯不能影響簽署
        cls._['db'].session.rollback()
        log_err(a['id'])
    if a['learner_id']:
        record(a['id'])
    else:
        make_learner(a['id'])      # 沒有相同的學員時直接建立；已由 link_all 歸入的不會重複
    try:
        ai_open(a['id'])      # 依協議書勾的科目自動開通 AI學習系統；出錯不能影響簽署
    except Exception:
        cls._['db'].session.rollback()


@cls.bp.route('/admin/classes/agreements/<int:aid>', methods=['GET', 'POST'])
@staff_only
def agreement(aid):
    a = get_or_404(aid)
    if request.method == 'POST':
        act = request.form.get('action')
        if act in ('plan', 'record', 'record_new', 'make_learner', 'early', 'early_off'):
            return _plan_action(a, act)
        if act in ('ai', 'ai_open'):
            return _ai_action(a)
        if act == 'copy':
            return _copy(a)
        if act in ('paper', 'paper_add'):
            return _paper(a, act)
        if act == 'reopen' and a['paper_at'] and not admin.is_admin():
            abort(403, description='紙本已簽的協議書僅管理者可改回待簽署')
        l = cls.learner(a['learner_id']) if a['learner_id'] else None
        with Tx() as c:
            a = c.execute('SELECT * FROM agreements WHERE id=?', (aid,)).fetchone()
            if act == 'void' and a['status'] != 'void':
                c.execute("UPDATE agreements SET status='void' WHERE id=?", (aid,))
                msg = '已作廢，連結不能再使用'
            elif act == 'reopen' and a['status'] == 'signed':
                # 退回重簽：原本簽好的那一份留底（作廢、不能刪），同一個連結清空簽名後重新簽
                old = _keep_copy(c, a)
                c.execute('UPDATE agr_acks SET agr_id=? WHERE agr_id=?', (old, aid))      # 簽署過程的更新紀錄也跟著留底的那一份
                if a['paper_at']:      # 簽好的檔案跟著留底的那一份
                    c.execute('UPDATE agr_files SET agr_id=? WHERE agr_id=?', (old, aid))
                d = data_of(a)
                for f in fields_of(a['body']):
                    if f['t'] == 'signdate':
                        d.get('v', {}).pop(f['id'], None)
                d['s'] = {}
                d.pop('x', None)
                d.pop('lx', None)
                d.pop('kx', None)
                d.pop('paper', None)
                body = a['body']
                if not a['paper_at']:      # 加上課本冊數以前簽的：重簽時補上勾選格子（留底的那一份不動）
                    body, d['v'] = with_ai_books(body, d.get('v', {}))
                c.execute("UPDATE agreements SET status='open', body=?, data=?, rev=rev+1, signed_at='', sign_ip='', sign_ua='', digest='', seen_at='', edited_at='', edited_by='', paper_at='', paper_by='' WHERE id=?", (body, pack(d), aid))
                msg = '已改回待簽署，簽署連結恢復使用（原登記與檔案已留存於「已作廢」）' if a['paper_at'] else '已退回重簽，請將同一個連結再傳給學生（原簽署版本已留存於「已作廢」）'
            elif act == 'email' and a['status'] == 'open':      # 登入帳號：櫃台先填好，學生就只要簽名和填手機
                email = request.form.get('email', '').strip().lower()[:120]
                if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
                    flash('電子郵件格式不正確', 'warn')
                    return redirect(url_for('cls.agreement', aid=aid))
                c.execute('UPDATE agreements SET email=? WHERE id=?', (email, aid))
                msg, l = '已儲存學生的電子郵件', None
            elif act == 'link':
                l = c.execute('SELECT * FROM learners WHERE id=?', (request.form.get('learner', type=int),)).fetchone()
                if not l or not branch_ok(l['branch']):
                    abort(404)
                rec = _load(a['plan_rec'])
                if rec and rec['lid'] != l['id']:      # 之前錄到別的學員：這位重新錄入，原學員的方案由工作人員處理
                    c.execute("UPDATE agreements SET plan_rec='' WHERE id=?", (aid,))
                    if not rec.get('dup'):
                        flash('先前已錄入原學員的方案不會自動移除，請至原學員頁停用該方案', 'warn')
                link(c, a, l['id'], auto=False)
                msg, l = f"已歸入學員 {l['name']}", None
            elif act == 'unlink' and a['learner_id']:
                c.execute('UPDATE agreements SET learner_id=NULL WHERE id=?', (aid,))
                msg = '已解除與學員的對應'
            else:
                abort(400)
            if l:
                log(c, l['id'], '協議書', f"「{a['title']}」{msg}")
        admin.log_action('協議書：' + msg.split('，')[0], f"{a['name']}：{a['title']}")
        flash(msg, 'ok')
        if act == 'link':
            _flash_record(record(aid))
        return redirect(url_for('cls.agreement', aid=aid))
    editable = cls.can_write() and can_edit(a)      # 其他校區的協議書只能查看、列印
    if a['status'] == 'signed' and not a['seen_at'] and editable:
        with Tx() as c:
            c.execute('UPDATE agreements SET seen_at=? WHERE id=?', (now_str(), aid))
    data = data_of(a)
    want = request.args.get('mode')
    mode = 'view' if a['status'] != 'open' or not editable else 'edit' if want == 'edit' else 'fill'      # 已簽署的只能看（2026-12-26 使用者要求）
    l = cls.learner(a['learner_id']) if a['learner_id'] else None
    cand = [x for x in candidates(a) if branch_ok(x['branch'])][:8] if not l and a['status'] != 'void' else []      # 可能是同一人，由工作人員確認
    st = plan_state(a)
    st['cards'] = [x for x in cls.cards_of(l['id'], include_inactive=True) if x['id'] in st['rec'].get('cards', [])] if l and st['rec'].get('lid') == l['id'] else []
    import student_numbers
    r = q1('SELECT * FROM student_numbers WHERE agr_id=?', (aid,))
    line = student_numbers.line_of(r) if r and request.args.get('reg') else ''      # 剛從「新增學號」過來：最上面放可複製到 LINE 記事本的那一行
    # 新增時填過、協議書上沒有欄位可以寫的資料：後台看得到，不印在協議書上
    memo = [(k, x[:100]) for k, x in (('專員', r['specialist'] if r else l['specialist'] if l else ''), ('時數／堂數', r['hours'] if r else ''), ('備註', r['note'] if r else l['note'] if l else '')) if x]
    return _nostore(render_template('classes/agreement.html', a=a, unsigned_kid=bool(a['status'] == 'signed' and data.get('kx')), line=line, memo=memo, l=l, cand=cand, ro=not editable, other=not can_edit(a), l_ok=bool(l and cls.learner_ok(l)), mode=mode, status=STATUS, types=TYPES, link=sign_url(a), papers=paper_files(a), acks=acks_of(a), can_undo=admin.is_admin(), st=st, olds=q("SELECT id, signed_at FROM agreements WHERE copy_of=? AND COALESCE(deleted_at,'')='' ORDER BY id DESC", (aid,)),
                                    ai=ai_state(a), share=SHARE_NOTE, plans=q('SELECT * FROM plans WHERE active=1 ORDER BY name'), dual=ap.plan_langs(), groups=cls.SUBJECT_GROUP_ORDER, today=today(),
                                    doc=Markup(a['body']) if mode == 'edit' else render_of(a, data, mode)))


def _flash_record(got):
    if got[1]:
        flash(got[1], 'ok' if got[0] == 'ok' and '；' not in got[1] else 'warn')


def _plan_action(a, act, fm=None):
    """協議書頁的「方案」：待簽署時選班別並帶入協議書（plan）；已簽署時錄入學員資料（record）、確定另外加一張（record_new）、建立學員（make_learner）。
    fm＝新增學號時填的班別、期間、堂數（建立協議書時直接帶入）；沒給就是頁面送出的表單。"""
    quiet, fm = fm is not None, request.form if fm is None else fm
    aid = a['id']
    back = redirect(url_for('cls.agreement', aid=aid) + '#plan')
    if act == 'early':
        return _record_early(aid, back)
    if act == 'early_off':
        return _early_off(aid, back)
    if act == 'make_learner':
        if make_learner(aid):
            admin.log_action('協議書：建立學員', a['name'])
            flash('已依協議書建立學員資料', 'ok')
        else:
            flash('已有姓名、手機、電子郵件或學號相同的學員，請先確認是否為同一人', 'warn')
        return back
    if act == 'record_new':
        _flash_record(record(aid, force=True, early=a['status'] == 'open'))
        admin.log_action('協議書：錄入方案', a['name'])
        return back
    p = q1('SELECT * FROM plans WHERE id=? AND active=1', (int(fm.get('plan_id') or 0) if str(fm.get('plan_id') or '').isdecimal() else 0,))
    start, end = cls.pdate(fm.get('start')), cls.pdate(fm.get('end'))
    if not p:
        flash('請選擇班別', 'warn')
        return back
    names, langs = ap.plan_langs().get(p['id'], {}), {}
    if names and (act == 'plan' or any(fm.get(f'start_{g}') for g in names)):      # 雙修：各語言分開填
        for g in names:
            s, e = cls.pdate(fm.get(f'start_{g}')) or start, cls.pdate(fm.get(f'end_{g}'))
            if not s or (e and e < s):
                flash(f'請填寫{g}開始日' if not s else f'{g}結束日不能早於開始日', 'warn')
                return back
            langs[g] = (s, e or (end if not fm.get(f'start_{g}') else None) or cls.plan_end(s, p['months'], p['days']))
        start = min(s for s, _ in langs.values())
        end = max(e for _, e in langs.values()) if all(e for _, e in langs.values()) else None
    # 手動輸入的堂數（2026-12-26 使用者要求「堂數工作人員 KEY 在線上合約書要可以手動加入」）：雙修各語言分開填
    typed = {g: fm.get(k, '').strip() for g, k in ([(g, f'lessons_{g}') for g in names] if names else [(ap.plan_lang(p['id']), 'lessons')])}
    if any(x and not re.fullmatch(r'\d{1,4}', x) for x in typed.values()):
        flash('堂數請填寫數字', 'warn')
        return back
    typed = {g: int(x) for g, x in typed.items() if x}
    if act == 'plan' and not start or (start and end and end < start):
        flash('請填寫開始日' if not start else '結束日不能早於開始日', 'warn')
        return back
    with Tx() as c:
        a = c.execute('SELECT * FROM agreements WHERE id=?', (aid,)).fetchone()
        if act == 'plan' and a['status'] != 'open' or act == 'record' and a['status'] != 'signed':
            flash('協議書狀態已變更，請重新確認', 'warn')
            return back
        rec = _load(a['plan_rec'])
        if rec and rec['plan'] != p['id']:
            flash('方案已錄入學員資料，不能在此更換班別，請至學員頁調整', 'warn')
            return back
        opt = dict(start=start.isoformat() if start else '', end=end.isoformat() if end else '')
        now_ = ap.terms(fields_of(a['body']), data_of(a).get('v', {}), _load(a['plan_opt']))['lessons']
        if a['plan_id'] == p['id']:      # 和協議書上現在的堂數一樣＝沒有要改（各列改過的分配不動）
            typed = {g: n for g, n in typed.items() if now_.get(g) != n}
        labels_ = {f['label'] for f in fields_of(a['body'])}
        inrow = {ap.row_lang(k) for k in ap.rows_of(p) if ap.cnt(k) in labels_} if act == 'plan' else set()
        keep = {g: n for g, n in (_load(a['plan_opt']).get('lessons') or {}).items() if a['plan_id'] == p['id'] and g not in inrow}
        keep.update({g: n for g, n in typed.items() if g not in inrow})      # 協議書課程表沒有對應的列（或已簽署）：另外記著
        if keep:
            opt['lessons'] = keep
        if act == 'plan':
            data, old = data_of(a), None
            if a['plan_id']:
                old = c.execute('SELECT * FROM plans WHERE id=?', (a['plan_id'],)).fetchone()
            body = a['body']
            if names or LANG_P.search(body):
                if not (names and old and old['id'] == p['id'] and all(f'data-label="{g}修業開始日"' in body for g in names)):      # 同一個班別重新帶入時保留改過的文字
                    body = with_langs(body, names)
                elif with_lang_periods(body, list(names)) != body:      # 同一個班別重新帶入：只補上各語言的分期表
                    body = clean(with_lang_periods(body, list(names)))
            fs = fields_of(body)
            v, have = ap.fill(fs, data.get('v', {}), p, start, end, old, langs, {g: n for g, n in typed.items() if g in inrow}), {f['id'] for f in fs}
            data['v'] = {k: x for k, x in v.items() if k in have}
            c.execute('UPDATE agreements SET body=?, data=?, rev=rev+1 WHERE id=?', (body, pack(data), aid))
            edited(c, aid)
        if langs and not (act == 'plan' and LANG_P.search(body)):      # 協議書上沒有各語言的欄位（已簽署、或範本沒有修業期間）：另外記著
            opt['langs'] = {g: dict(start=s.isoformat(), end=e.isoformat() if e else '', open='') for g, (s, e) in langs.items()}
        c.execute('UPDATE agreements SET plan_id=?, plan_opt=? WHERE id=?', (p['id'], json.dumps(opt, ensure_ascii=False), aid))
        if act == 'plan' and a['plan_id'] != p['id']:      # 換成別的班別：舊班別勾的級數、功能不沿用（同班別重新帶入則保留）
            c.execute("UPDATE agreements SET ai_opt='' WHERE id=?", (aid,))
        if act == 'plan':
            import student_numbers
            student_numbers.fill_rows(c, c.execute('SELECT * FROM agreements WHERE id=?', (aid,)).fetchone())
    admin.log_action('協議書：選擇方案', f"{a['name']}：{p['name']}")
    if act == 'plan':
        try:
            _ai_refill(aid, reset=True)      # AI學習系統各科的等級、功能照新班別勾好
        except Exception:
            log_err(aid)
        if not quiet:
            flash('已將班別、期間與堂數帶入協議書，請核對下方內容，需要時可直接修改', 'ok')
        n = len(ap.periods(start, end or cls.plan_end(start, p['months'], p['days'])))
        if n > ap.PERIOD_MAX:
            flash(f'修業期間共 {n} 期，協議書的表格只有 {ap.PERIOD_MAX} 期，第 {ap.PERIOD_MAX + 1} 期起請另外註明', 'warn')
    else:
        _flash_record(record(aid) if a['learner_id'] else ('none', '已選擇班別，歸入學員後自動錄入'))
    return back


def _record_early(aid, back):
    """待簽署的協議書先錄入學員資料，馬上可以報到扣堂；協議書再修改後按同一顆按鈕更新，已扣的堂數保留。"""
    link_all()      # 已有唯一符合（姓名＋手機或電子郵件）的學員就歸入，不另外建立
    a = get_or_404(aid)
    st = plan_state(a)
    if a['status'] != 'open' or not st['plan'] or st['problem']:
        flash('協議書狀態已變更，請重新確認' if a['status'] != 'open' else st['problem'] or '請先選擇班別並帶入協議書', 'warn')
        return back
    if a['learner_id']:
        got = record(aid, early=True)
        _flash_record(got if got[1] else ('none', '學員資料與協議書相同，無須更新'))
    elif make_learner(aid, early=True):
        flash(f"已建立學員 {a['name']} 並錄入方案「{st['plan']['name']}」，可直接報到扣堂", 'ok')
        for w in _load(q1('SELECT plan_rec FROM agreements WHERE id=?', (aid,))['plan_rec']).get('warn') or []:
            flash(w, 'warn')
    else:
        flash('已有姓名、手機、電子郵件或學號相同的學員，請先於「學員資訊」確認並歸入，再錄入方案', 'warn')
        return back
    admin.log_action('協議書：簽署前先錄入方案', a['name'])
    return back


def _early_off(aid, back):
    """取消簽署前的錄入（例如要換班別）：還沒扣過堂的才可以，方案卡停用、協議書回到可以選班別的狀態。"""
    with Tx() as c:
        a = c.execute('SELECT * FROM agreements WHERE id=?', (aid,)).fetchone()
        rec = _load(a['plan_rec'])
        if a['status'] != 'open' or not rec:
            flash('協議書狀態已變更，請重新確認', 'warn')
            return back
        ids = [] if rec.get('dup') else rec['cards']
        qs = ','.join('?' * len(ids))
        if ids and (c.execute(f'SELECT 1 FROM attendance WHERE card_id IN ({qs}) AND cancelled_at IS NULL', ids).fetchone()
                    or c.execute(f'SELECT 1 FROM cloud_views WHERE card_id IN ({qs})', ids).fetchone()):
            flash('此方案已有扣課紀錄，不能取消錄入；請至學員頁調整方案', 'warn')
            return back
        if ids:
            c.execute(f'UPDATE cards SET active=0 WHERE id IN ({qs})', ids)
            log(c, rec['lid'], '方案', '取消簽署前的錄入，方案停用（尚未扣過堂）')
        c.execute("UPDATE agreements SET plan_rec='' WHERE id=?", (aid,))
    admin.log_action('協議書：取消簽署前的錄入', a['name'])
    flash('已取消錄入，可重新選擇班別', 'ok')
    return back


def _back_to_list():
    return redirect(url_for('cls.agreements', **{k: request.args[k] for k in ('tab', 'q', 'branch', 'title', 'link', 'd1', 'd2') if request.args.get(k)}) + '#list')


@cls.bp.route('/admin/classes/agreements/<int:aid>/delete', methods=['POST'])
@staff_only
def agreement_delete(aid):
    """刪除（2026-12-24 使用者要求）：移到「已刪除」，可以復原；退回重簽留底的舊版本一起移走。"""
    a = get_or_404(aid)
    with Tx() as c:
        c.execute("UPDATE agreements SET old_status=status, status='void', deleted_at=?, deleted_by=? WHERE (id=? OR copy_of=?) AND COALESCE(deleted_at,'')=''",
                  (now_str(), who(), aid, aid))
        if a['learner_id']:
            log(c, a['learner_id'], '協議書', f"刪除線上協議書「{a['title']}」")
    admin.log_action('協議書：刪除', f"{a['name']}：{a['title']}")
    flash(f"已刪除 {a['name']} 的協議書，簽署連結不能再使用；需要時可於「已刪除」復原", 'ok')
    rec = _load(a['plan_rec'])
    if rec and not rec.get('dup'):
        flash('先前已錄入學員資料的方案與堂數不會移除，如需移除請至學員頁調整', 'warn')
    return _back_to_list()


@cls.bp.route('/admin/classes/agreements/<int:aid>/restore', methods=['POST'])
@staff_only
def agreement_restore(aid):
    a = get_or_404(aid, deleted=True)
    with Tx() as c:
        # 留底版本只復原和這一份同時刪除的，之前單獨刪除的不動
        c.execute("UPDATE agreements SET status=old_status, old_status='', deleted_at='', deleted_by='' WHERE id=? OR (copy_of=? AND deleted_at=?)",
                  (aid, aid, a['deleted_at']))
        if a['learner_id']:
            log(c, a['learner_id'], '協議書', f"復原線上協議書「{a['title']}」")
    admin.log_action('協議書：復原', f"{a['name']}：{a['title']}")
    flash(f"已復原 {a['name']} 的協議書", 'ok')
    return _back_to_list()


@cls.bp.route('/admin/classes/agreements/<int:aid>/save', methods=['POST'])
@staff_only
def agreement_save(aid):
    """儲存櫃台填的空格（values）或這一份的內文（body）。
    只有尚未簽署的能改（2026-12-26 使用者要求「簽完名的就不可以改」）；已簽署的要更正時退回重簽，由學生重新簽名。"""
    a = get_or_404(aid)
    raw = _payload()
    with Tx() as c:
        a = c.execute('SELECT * FROM agreements WHERE id=?', (aid,)).fetchone()
        if a['status'] == 'void':
            return jsonify(ok=False, msg='這份協議書已作廢，不能修改'), 409
        if a['status'] != 'open':
            return jsonify(ok=False, msg='學生已簽署，協議書不能再修改；需要更正時請重新整理頁面，按「退回重簽」'), 409
        # 頁面開著時系統更新過這一份（或別人先存過）：只填空格的儲存照樣收下，不讓剛填的內容消失；
        # 這時送來的空白不蓋掉已經存好的內容。修改內文（整份 body）仍要重新整理，才不會把更新蓋回去
        stale = raw.get('rev') != a['rev']
        if stale and (isinstance(raw.get('body'), str) or not isinstance(raw.get('values'), dict)):
            return jsonify(ok=False, msg='內容已由其他人更新，請重新整理頁面後再修改'), 409
        body, data = a['body'], data_of(a)
        v = data.setdefault('v', {})
        was = dict(v)
        if stale and not raw.get('changed'):     # 新版頁面只送改過的空格（changed），清空也是使用者改的；舊頁面整份送來，空白不蓋掉已存的
            raw['values'] = {k: x for k, x in raw['values'].items() if x not in ('', None, False) or not was.get(k)}
        if isinstance(raw.get('body'), str):
            body = without_blank_cols(clean(raw['body']))
            err = body_error(body)
            if err:
                return jsonify(ok=False, msg=err), 400
        v.update(take_values(body, raw.get('values'), ('o', 's')))
        have = {f['id'] for f in fields_of(body)}
        data['v'] = {k: x for k, x in v.items() if k in have}
        moved = _follow_makeup(c, a, body, was, data['v'])
        try:      # 勾了或取消 AI學習系統科目：那一列的期間、程度、功能跟著帶入或清空
            moved.update(ai_fill(a, body, data['v'], was=was))
            got = ai_checked(body, data['v'], _load(a['ai_opt']))
            if got is not None and got != _load(a['ai_opt']):      # 專員調整的細項跟著協議書上勾的（同一份內容只有一個來源）
                c.execute('UPDATE agreements SET ai_opt=? WHERE id=?', (json.dumps(got, ensure_ascii=False), aid))
        except Exception:
            log_err(aid)
        c.execute('UPDATE agreements SET body=?, data=?, rev=rev+1 WHERE id=?', (body, pack(data), aid))
        edited(c, aid)
    admin.log_action('協議書：' + ('修改內文' if 'body' in raw else '填寫'), f"{a['name']}：{a['title']}")
    return jsonify(ok=True, rev=a['rev'] + 1, leave_x=no_leave(a, body, data['v']), **(dict(set=moved, msg='已儲存，補課期間與各期課程期間已依新的期間重新帶入，可再修改') if moved else {}))


def _follow_makeup(c, a, body, was, v):
    """改了修業期間或開課日、補課期間與各期課程期間還是系統帶入的那一組（沒有自己改過）：跟著重新計算。回 {空格代號: 新日期}。
    原本沒填日期、現在才填的也帶入（只帶空白的格子）；沒選班別的只帶信託期間與各期課程期間。"""
    p = (a['plan_id'] and c.execute('SELECT * FROM plans WHERE id=?', (a['plan_id'],)).fetchone()) or None
    fs, opt = fields_of(body), _load(a['plan_opt'])
    t0, t1 = ap.terms(fs, was, opt), ap.terms(fs, v, opt)
    same = lambda t: (t['start'], t['end'], t.get('open'), t.get('langs'))
    m0, m1 = ap.makeup_months(fs, was), ap.makeup_months(fs, v)
    if (same(t0) == same(t1) and m0 == m1) or not t1['start']:
        return {}
    try:
        old, new = (ap.auto_labels(p, t0, m0) if t0['start'] else {}), ap.auto_labels(p, t1, m1)
    except Exception:
        log_err(a['id'])
        return {}
    out = {f['id']: new[f['label']] for f in fs if f['label'] in new and (v.get(f['id']) or '') == (was.get(f['id']) or '') == old.get(f['label'], '') != new[f['label']]}
    # 剛改了補課期限的月數：補課期間依新的月數重算（原本自己填的日期也換掉，月數和日期才會一致；同一次一起改日期的不動）
    hit = {g + k for g in m1 if m1[g] != m0.get(g) for k in ('補課開始日', '補課結束日')}
    out.update({f['id']: new[f['label']] for f in fs if f['label'] in hit and f['label'] in new and (v.get(f['id']) or '') == (was.get(f['id']) or '') != new[f['label']]})
    if t1.get('langs') and t0['start']:      # 雙修改了某個語言的期間：整份的修業期間（最早開始日～最晚結束日）跟著更新
        out.update({f['id']: t1[f['key']] for f in fs if f['t'] == 'date' and f['key'] in ('start', 'end') and f['who'] == 'o'
                    and (v.get(f['id']) or '') == (was.get(f['id']) or '') == t0[f['key']] != t1[f['key']] and t1[f['key']]})
    v.update(out)
    return out


def _payload():
    """編輯畫面用一般表單送 JSON 字串（login_required 檢查 csrf 欄位）。"""
    if (request.content_length or 0) > 3 * 1024 * 1024:
        abort(413)
    try:
        d = json.loads(request.form.get('payload') or '')
    except ValueError:
        abort(400)
    if not isinstance(d, dict):
        abort(400)
    return d


def body_error(body):
    if len(body) > MAX_BODY:
        return '內文太長，請刪減後再儲存'
    if not re.sub(r'<[^>]+>|\s', '', body):
        return '內文不能是空白'
    if not any(f['t'] == 'sign' and f['req'] == '1' for f in fields_of(body)):
        return '內文至少要有一個必簽的學生簽名處'
    return ''


@cls.bp.route('/admin/classes/agreements/<int:aid>/print')
@staff_only
def agreement_print(aid):
    a = get_or_404(aid)
    admin.log_action('協議書：列印', f"{a['name']}：{a['title']}")
    return _print_page(a, url_for('cls.agreement', aid=aid))


def _print_page(a, back, orig=''):
    return _nostore(render_template('classes/agreement_print.html', a=a, back=back, orig=orig, status=STATUS, doc=render_of(a, data_of(a), 'view')))


def campus_names():
    return [cls.campus_of(b['name']) for b in cls.branches()]


@cls.bp.route('/admin/classes/agreements/template/<int:tid>', methods=['GET', 'POST'])
@staff_only
def agreement_template(tid):
    t = q1('SELECT * FROM agr_templates WHERE id=? AND active=1', (tid,))
    if not t:
        abort(404)
    if request.method == 'POST':
        act = request.form.get('action')
        if act == 'copy':
            with Tx() as c:
                tid = c.execute('INSERT INTO agr_templates (name, body, updated_at, updated_by) VALUES (?,?,?,?)',
                                ((t['name'] + '（複本）')[:80], t['body'], now_str(), who())).lastrowid
            admin.log_action('協議書範本：複製', t['name'])
            flash('已複製成新的範本，請修改名稱與內文', 'ok')
            return redirect(url_for('cls.agreement_template', tid=tid))
        if act == 'off':
            if not t['campus'] and not q1("SELECT 1 FROM agr_templates WHERE active=1 AND campus='' AND id<>?", (tid,)):
                flash('至少要保留一份不限校區的範本', 'warn')
                return redirect(url_for('cls.agreement_template', tid=tid))
            with Tx() as c:
                c.execute('UPDATE agr_templates SET active=0 WHERE id=?', (tid,))
            admin.log_action('協議書範本：停用', t['name'])
            flash('範本已停用，已建立的協議書不受影響', 'ok')
            return redirect(url_for('cls.agreements'))
        raw = _payload()
        body, name = without_blank_cols(clean(str(raw.get('body') or ''))), str(raw.get('name') or '').strip()[:80]
        campus = str(raw.get('campus', t['campus']) or '')
        err = body_error(body) or ('請填寫範本名稱' if not name else '請重新選擇適用校區' if campus and campus not in campus_names() else
                                   '至少要保留一份不限校區的範本' if campus and not t['campus'] and not q1("SELECT 1 FROM agr_templates WHERE active=1 AND campus='' AND id<>?", (tid,)) else '')
        if err:
            return jsonify(ok=False, msg=err), 400
        with Tx() as c:
            if raw.get('rev') != c.execute('SELECT updated_at FROM agr_templates WHERE id=?', (tid,)).fetchone()[0]:
                return jsonify(ok=False, msg='範本已由其他人更新，請重新整理頁面後再修改'), 409
            at = now_str() + '.' + secrets.token_hex(2)      # 同一分鐘內存兩次也分得出來
            c.execute('UPDATE agr_templates SET name=?, body=?, campus=?, updated_at=?, updated_by=? WHERE id=?', (name, body, campus, at, who(), tid))
        admin.log_action('協議書範本：修改', name)
        return jsonify(ok=True, rev=at)
    return render_template('classes/agreement_template.html', t=t, types=TYPES, doc=Markup(t['body']), campuses=campus_names())


# ---- 學員頁：上傳紙本權益書 ----

def file_dir():
    d = os.path.join(cls._['app'].instance_path, 'agreement_files')
    os.makedirs(d, exist_ok=True)
    return d


def _learner_or_404(lid):
    l = cls.learner(lid)
    if not l or not branch_ok(l['branch']):
        abort(404)
    return l


def _read_upload(u, exts):
    """檢查上傳的檔案。回 (檔名, 內容, 錯誤說明)。"""
    name = os.path.basename(u.filename.replace('\\', '/'))[:120]
    raw = u.read(FILE_MAX_MB * 1024 * 1024 + 1)
    if os.path.splitext(name)[1].lower() not in exts:
        return name, b'', f"「{name}」未上傳：僅接受 {'、'.join(e[1:] for e in exts)}"
    if not raw or len(raw) > FILE_MAX_MB * 1024 * 1024:
        return name, b'', f'「{name}」未上傳：檔案是空的或超過 {FILE_MAX_MB} MB'
    return name, raw, ''


def _store(name, raw):
    """加密存檔，回存檔檔名。"""
    fn = secrets.token_hex(12) + os.path.splitext(name)[1].lower() + '.enc'
    with open(os.path.join(file_dir(), fn), 'wb') as f:
        f.write(staff_hr.fernet().encrypt(raw))
    return fn


def _unlink(fn):
    try:
        os.remove(os.path.join(file_dir(), os.path.basename(fn)))
    except OSError:
        pass


@cls.bp.route('/admin/classes/learner/<int:lid>/agreement-file', methods=['POST'])
@staff_only
def agreement_upload(lid):
    _learner_or_404(lid)
    back = redirect(url_for('cls.learner_page', lid=lid) + '#agreements')
    fid = request.form.get('delete', type=int)
    if fid:
        f = q1('SELECT * FROM agr_files WHERE id=? AND learner_id=?', (fid, lid))
        if not f:
            abort(404)
        with Tx() as c:
            c.execute('DELETE FROM agr_files WHERE id=?', (fid,))
            log(c, lid, '協議書', f"刪除權益書檔案「{f['name']}」")
        _unlink(f['file'])
        admin.log_action('協議書：刪除權益書檔案', f"學員 {lid}：{f['name']}")
        flash('已刪除檔案', 'ok')
        return back
    ups = [u for u in request.files.getlist('file') if u and u.filename]
    if not ups:
        flash('請選擇要上傳的檔案', 'warn')
        return back
    ok = 0
    for u in ups[:20]:
        name, raw, err = _read_upload(u, FILE_EXT)
        if err:
            flash(err, 'warn')
            continue
        fn = _store(name, raw)
        with Tx() as c:
            c.execute('INSERT INTO agr_files (learner_id, file, name, size, note, created_at, created_by) VALUES (?,?,?,?,?,?,?)',
                      (lid, fn, name, len(raw), request.form.get('note', '').strip()[:100], now_str(), who()))
            log(c, lid, '協議書', f'上傳權益書「{name}」')
        ok += 1
    if ok:
        admin.log_action('協議書：上傳權益書', f'學員 {lid}：{ok} 份')
        flash(f'已上傳 {ok} 份權益書' + ('，學生登入後可在「個人資料 → 學員須知」查看' if student_visible() else '（學生端目前設為隱藏）'), 'ok')
    return back


MIME = {'.pdf': 'application/pdf', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp'}


def _send(f, dl):
    ext = os.path.splitext(f['name'])[1].lower()
    try:
        with open(os.path.join(file_dir(), os.path.basename(f['file'])), 'rb') as fh:
            raw = staff_hr.fernet().decrypt(fh.read())
    except Exception:
        abort(404)
    r = send_file(io.BytesIO(raw), mimetype=MIME.get(ext, 'application/octet-stream'), as_attachment=dl or ext not in MIME, download_name=f['name'])
    r.headers['Cache-Control'] = 'private, no-store'
    r.headers['X-Content-Type-Options'] = 'nosniff'
    return r


@cls.bp.route('/admin/classes/agreement-file/<int:fid>')
@staff_only
def agreement_file(fid):
    f = q1('SELECT * FROM agr_files WHERE id=?', (fid,))
    if not f:
        abort(404)
    # 查看、列印不限校區（2026-12-30 使用者要求）；上傳、刪除見 agreement_upload
    if request.args.get('print'):
        ext = os.path.splitext(f['name'])[1].lower()
        return _nostore(render_template('classes/agreement_file_print.html', f=f, kind='pdf' if ext == '.pdf' else 'img' if ext in MIME else 'other',
                                        src=url_for('cls.agreement_file', fid=fid), dl=url_for('cls.agreement_file', fid=fid, dl=1),
                                        back=url_for('cls.agreement', aid=f['agr_id']) if f['agr_id'] else url_for('cls.agreements', tab='files') + '#list' if request.args.get('list') else url_for('cls.learner_page', lid=f['learner_id']) + '#agreements'))
    if not request.args.get('dl'):
        admin.log_action('協議書：查看權益書檔案', (f"協議書 {f['agr_id']}" if f['agr_id'] else f"學員 {f['learner_id']}") + f"：{f['name']}")
    return _send(f, bool(request.args.get('dl')))


# ---------------------------------------------------------------------------
# 學生端（登入後，accounts.guard 檢查是不是本人）
# ---------------------------------------------------------------------------

def _mine(student_id):
    l = cls.learner_of_student(cls._student_or_404(student_id))
    if not l or not student_visible():
        abort(404)
    return l


@cls.bp.route('/classes/<int:student_id>/agreement/<int:aid>', endpoint='my_agreement_print')
def my_agreement(student_id, aid):
    """學生看自己簽好的協議書，可列印（endpoint 結尾 _print：不套手機 APP 外殼，A4 照原比例、可放大看）。"""
    l = _mine(student_id)
    a = q1("SELECT * FROM agreements WHERE id=? AND learner_id=? AND status='signed'", (aid, l['id']))
    if not a:
        abort(404)
    back, orig = url_for('cls.my_info', student_id=student_id, pane='agreements'), ''
    if a['paper_at']:      # 紙本簽名：看上傳的檔案，不是沒有簽名的電子版
        return redirect(back)
    if a['edited_at']:      # 櫃台在簽署後改過：學生也看得到自己當時簽的版本
        me = url_for('cls.my_agreement_print', student_id=student_id, aid=aid)
        if request.args.get('orig'):
            a, back = q1("SELECT * FROM agreements WHERE copy_of=? AND signed_at=? ORDER BY id DESC LIMIT 1", (aid, a['signed_at'])) or abort(404), me
        else:
            orig = me + '?orig=1'
    return _print_page(a, back, orig)


@cls.bp.route('/classes/<int:student_id>/agreement-file/<int:fid>')
def my_agreement_file(student_id, fid):
    l = _mine(student_id)
    f = q1("SELECT * FROM agr_files WHERE id=? AND (learner_id=? OR agr_id IN (SELECT id FROM agreements WHERE learner_id=? AND status='signed'))", (fid, l['id'], l['id']))
    if not f:
        abort(404)
    return _send(f, bool(request.args.get('dl')))


# ---------------------------------------------------------------------------
# 簽署連結（不用登入，連結本身的隨機代碼就是鑰匙）
# ---------------------------------------------------------------------------

@pub.route('/agreement/<token>', methods=['GET', 'POST'])
def sign(token):
    a = q1('SELECT * FROM agreements WHERE token=?', (token,))
    if not a or (a['status'] == 'void' and request.method == 'POST'):
        abort(404)
    if request.method == 'POST':
        return _submit(a)
    # 簽好之後連結不再顯示內容（有身分證字號、地址）：只有簽署當下的那個瀏覽器還能看、列印，其他人請登入學生帳號
    mine = a['id'] in (session.get('agr_done') or [])
    if a['status'] == 'signed' and mine and request.args.get('print'):
        return _print_page(a, url_for('agr.sign', token=token))
    return _sign_page(a, mine)


def _mask(email):
    """註冊用的是另一個電子郵件時提示是哪一個，只露出頭尾。"""
    who, _at, host = (email or '').partition('@')
    return f'{who[:2]}***@{host}'


def _sign_page(a, mine, error=''):
    import accounts
    data = data_of(a) if a['status'] == 'open' else {}
    acct, st = account_for(a) if a['status'] == 'signed' and mine else ('', None)
    base = a['rev']
    if a['status'] == 'open':      # 這個瀏覽器之前看過較早的版本：頁面打開後列出改動，請學生確認
        with Tx() as c:
            snap(c, a)
        base = _seen(a['id'], a['rev'])
        if base != a['rev'] and not changes_since(a, base)[0]:
            base = a['rev']
        _set_seen(a['id'], base)
    return _nostore(render_template('agreement_sign.html', a=a, base=base, mine=mine, visible=student_visible(), share=SHARE_NOTE, acct=acct, login=_mask(st.email) if st and norm(st.email) != norm(a['email']) else '', error=error,
                                    here=bool(st and accounts.current_student() is st), csrf=accounts._csrf() if acct == 'set' else '',
                                    names=ai_names(ai_want(a)) if acct else '',
                                    doc=render_of(a, data, 'sign') if a['status'] == 'open' else ''))


# ---------------------------------------------------------------------------
# 學生簽到一半，櫃台修改了內容（2026-12-31 使用者要求「學生簽協議書的過程中我們有改動，就再刷新一次，但簽過的不用重簽」）：
# 簽署頁每幾秒問一次 live，有新版就換掉內文，已簽的名與填寫的內容留在學生的瀏覽器、不用重來；
# 列出改了哪些，學生按「我已看過更新內容」（seen）才能送出，改前、改後、修改人與確認時間記在 agr_acks。
# ---------------------------------------------------------------------------

SETTLE = 4      # 櫃台停下幾秒後才換學生的畫面，不會打一個字就跳一次（送出時一律以最新的為準）
SNAP_KEEP = 40


def edited(c, aid):
    """記下這一版是誰、什麼時候改的。改了 agreements 的 body、data 並把 rev 加一之後呼叫。"""
    c.execute('INSERT INTO agr_edits (agr_id, rev, by, at, ts) SELECT id, rev, ?, ?, ? FROM agreements WHERE id=?', (who(), _sec(), time.time(), aid))


def _sec():
    return datetime.now(cls.TW).strftime('%Y-%m-%d %H:%M:%S')


def _snap_of(a):
    v = data_of(a).get('v', {})
    return dict(body=a['body'], v=v, x=int(bool(no_instal(a['body'], v))), lx=int(bool(no_leave(a, a['body'], v))))


def snap(c, a):
    """學生看到的這一版留一份，之後才比得出改了哪裡。"""
    if c.execute('SELECT 1 FROM agr_snaps WHERE agr_id=? AND rev=?', (a['id'], a['rev'])).fetchone():
        return
    c.execute('INSERT INTO agr_snaps (agr_id, rev, snap) VALUES (?,?,?)', (a['id'], a['rev'], pack(_snap_of(a))))
    c.execute('DELETE FROM agr_snaps WHERE agr_id=? AND rev NOT IN (SELECT rev FROM agr_snaps WHERE agr_id=? ORDER BY rev DESC LIMIT ?)', (a['id'], a['id'], SNAP_KEEP))


def _blocks(body):
    """內文拆成一段一段的文字（空格寫成＿），比對改了哪一段。"""
    s = FIELD_RE.sub('＿', body or '')
    out = [re.sub(r'\s+', ' ', htmllib.unescape(re.sub(r'<[^>]+>', ' ', x))).strip() for x in re.split(r'</(?:p|tr|h[1-3]|li|div)>|<br>', s)]
    return [x for x in out if re.sub(r'[＿\s]', '', x)]


def _trim(was, now):
    """很長的段落只留改到的地方前後幾個字。"""
    i = 0
    while i < min(len(was), len(now)) and was[i] == now[i]:
        i += 1
    j = 0
    while j < min(len(was), len(now)) - i and was[-1 - j] == now[-1 - j]:
        j += 1
    a, z = max(0, i - 14), max(0, j - 14)
    cut = lambda x: ('…' if a else '') + x[a:len(x) - z] + ('…' if z else '')
    return cut(was), cut(now)


def changes(old, new):
    """兩版之間改了什麼：[{label, was, now, f, own}]。f＝空格代號（畫面標出來用）、own＝學生自己可以填的空格。"""
    show = lambda f, v: ('勾選' if v else '未勾選') if f['t'] == 'check' else (roc(v) if f['t'] == 'date' else v) or '（空白）'
    fo, fn = ({f['id']: f for f in fields_of(x['body'])} for x in (old, new))
    out, had = [], set()

    def add(label, was, now, f=None):
        k = (label, was, now)
        if k in had:      # 同一項資料出現在好幾處只列一次，畫面上每一處都標
            row = next(r for r in out if (r['label'], r['was'], r['now']) == k)
            row['f'] += [f['id']] if f else []
            return
        had.add(k)
        out.append(dict(label=label, was=was, now=now, f=[f['id']] if f else [], own=int(bool(f) and f['who'] == 's')))

    for i, f in list(fn.items()) + [(i, f) for i, f in fo.items() if i not in fn]:
        if f['t'] == 'signdate':
            continue
        label = f['label'].replace('（契約）', '')
        if f['t'] == 'sign':
            if (i in fo) != (i in fn):
                add('簽名處', *(('（無）', label) if i in fn else (label, '（已移除）')), f if i in fn else None)
            continue
        a, b = old['v'].get(i) or '', new['v'].get(i) or ''
        if a != b:
            add(label, show(f, a), show(f, b), f)
    a, b = _blocks(old['body']), _blocks(new['body'])
    if a != b:
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if op == 'equal':
                continue
            pairs = zip(a[i1:i2], b[j1:j2]) if i2 - i1 == j2 - j1 else [('\n'.join(a[i1:i2]), '\n'.join(b[j1:j2]))]
            for x, y in pairs:
                x, y = _trim(x, y) if x and y else (x, y)
                add('內文', x or '（無）', y or '（已刪除）')
    use = ('適用', '不適用（畫叉）')
    if old['x'] != new['x']:
        add('分期（消費貸款）條款', use[old['x']], use[new['x']])
    if old['lx'] != new['lx']:
        add('請假天數選項', use[old['lx']], use[new['lx']])
    return out


def changes_since(a, rev):
    """（從 rev 到現在改了什麼, 修改人, 最後修改時間）。舊版本已經沒有留的，只請學生重新確認。"""
    if rev == a['rev']:
        return [], '', ''
    r = q1('SELECT snap FROM agr_snaps WHERE agr_id=? AND rev=?', (a['id'], rev))
    old = json.loads(staff_hr.dec(r['snap'])) if r else None
    got = changes(old, _snap_of(a)) if old else [dict(label='協議書內容', was='', now='已更新，請重新確認全文', f=[], own=0)]
    es = q('SELECT by, at FROM agr_edits WHERE agr_id=? AND rev>? AND rev<=? ORDER BY id', (a['id'], rev if old else 0, a['rev']))
    return got, '、'.join(dict.fromkeys(e['by'] for e in es)) or '系統', es[-1]['at'] if es else ''


def acks_of(a):
    """學生簽署過程中確認過的更新（後台協議書頁）。"""
    return [dict(r, changes=json.loads(staff_hr.dec(r['changes']))) for r in q('SELECT * FROM agr_acks WHERE agr_id=? ORDER BY id', (a['id'],))]


def _seen(aid, rev):
    """這個瀏覽器確認過的版本；沒有紀錄（第一次打開、不收 cookie）就是現在這一版。"""
    x = (session.get('agr_seen') or {}).get(str(aid))
    return x if isinstance(x, int) else rev


def _set_seen(aid, rev):
    if _seen(aid, None) != rev:
        old = {k: x for k, x in (session.get('agr_seen') or {}).items() if k != str(aid)}
        session['agr_seen'] = dict(list(old.items())[-19:], **{str(aid): rev})


@pub.route('/agreement/<token>/live')
def sign_live(token):
    """簽署頁問有沒有新版。rev＝學生確認過的版本、have＝畫面上的版本；now＝不等櫃台停下來（剛打開、送出被擋時）。"""
    a = q1('SELECT * FROM agreements WHERE token=?', (token,))
    if not a or a['status'] != 'open':
        return _nostore(jsonify(state='closed'))
    rev, have = request.args.get('rev', type=int) or 0, request.args.get('have', type=int)
    if have == a['rev']:
        return _nostore(jsonify(same=1))
    if not request.args.get('now'):
        e = q1('SELECT ts FROM agr_edits WHERE agr_id=? ORDER BY id DESC LIMIT 1', (a['id'],))
        if e and 0 <= time.time() - e['ts'] < SETTLE:
            return _nostore(jsonify(same=1))
    with Tx() as c:
        snap(c, a)
    got = changes_since(a, rev)[0]
    return _nostore(jsonify(rev=a['rev'], changes=got, doc=str(render_of(a, data_of(a), 'sign', {i for x in got for i in x['f']}))))


@pub.route('/agreement/<token>/seen', methods=['POST'])
def sign_seen(token):
    """學生按「我已看過更新內容」：留下改前、改後、修改人與確認時間。確認的那一版又被改了就請他再看一次。"""
    raw = _json()
    a = q1("SELECT * FROM agreements WHERE token=? AND status='open'", (token,))
    if not a:
        abort(404)
    if raw.get('rev') != a['rev']:
        return jsonify(ok=False, stale=True), 409
    old = min([x for x in (raw.get('from'), _seen(a['id'], a['rev'])) if isinstance(x, int)])
    got, by, at = changes_since(a, old)
    if got:
        with Tx() as c:
            c.execute('INSERT INTO agr_acks (agr_id, rev_from, rev_to, changes, by, edited_at, at, ip) VALUES (?,?,?,?,?,?,?,?)',
                      (a['id'], old, a['rev'], staff_hr.enc(json.dumps(got, ensure_ascii=False)), by, at, _sec(), admin.client_ip()))
    _set_seen(a['id'], a['rev'])
    return jsonify(ok=True)


@pub.route('/agreement/<token>/account', methods=['POST'])
def sign_account(token):
    """簽完協議書在同一頁設定密碼：註冊完成並直接登入，不用再填註冊表單。只有簽署當下的瀏覽器能用。"""
    import accounts
    from werkzeug.security import generate_password_hash
    a = q1("SELECT * FROM agreements WHERE token=? AND status='signed'", (token,))
    if not a or a['id'] not in (session.get('agr_done') or []):
        abort(404)
    accounts._check_csrf()
    acct, st = account_for(a)
    if acct != 'set':
        return redirect(url_for('agr.sign', token=token))      # 已設定過密碼（例如連按兩次）或要由櫃台確認：回簽署頁看說明
    pw = request.form.get('password') or ''
    if len(pw) < 6 or pw != (request.form.get('password2') or ''):
        return _sign_page(a, True, '密碼至少須 6 個字元' if len(pw) < 6 else '兩次輸入的密碼不一致')
    if not st:      # 沒有勾 AI學習系統科目的協議書：這時才建立帳號，只開通選課系統
        st = _new_student(a, (register_values(a['id']) or {}).get('courses') or [])
        _activate(st)
    elif st.status == 'pending':
        _activate(st)      # 櫃台購課時建立的帳號：簽完協議書、設定密碼就開通，不用再審核
    st.password_hash = generate_password_hash(pw)
    cls._['db'].session.commit()
    if a['learner_id']:
        with Tx() as c:
            c.execute('UPDATE learners SET student_id=? WHERE id=? AND student_id IS NULL', (st.id, a['learner_id']))
            log(c, a['learner_id'], 'AI學習系統', '學生簽署協議書後設定密碼，完成註冊', by='學生')
    session['student_id'], session['student_pw'] = st.id, accounts.pw_tag(st)
    session.permanent = True
    return redirect(accounts.home_url(st))


PHONE_OK = re.compile(r'^(09\d{8}|\+\d{8,15})$')      # 台灣手機 09 開頭 10 碼；國外號碼 + 開頭


def _submit(a):
    raw = _json()
    email, minor = str(raw.get('email') or '').strip().lower()[:120], bool(raw.get('minor'))
    if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
        return jsonify(ok=False, msg='請填寫正確的電子郵件'), 400
    if not raw.get('agree'):
        return jsonify(ok=False, msg='請先勾選同意以電子方式簽署'), 400
    signs = raw.get('signs') if isinstance(raw.get('signs'), dict) else {}
    with Tx() as c:
        a = c.execute('SELECT * FROM agreements WHERE id=?', (a['id'],)).fetchone()
        if a['status'] != 'open':
            return jsonify(ok=False, msg='這份協議書已經簽署完成，無須重複送出'), 409
        # 只收最新版；這個瀏覽器還沒確認過更新內容的也不收。新版頁面收到 stale 會自己換成最新內容、列出改動，簽名與填寫的內容都保留
        if raw.get('rev') != a['rev'] or (_seen(a['id'], a['rev']) != a['rev'] and changes_since(a, _seen(a['id'], a['rev']))[0]):
            return jsonify(ok=False, stale=True, msg='協議書內容剛更新，請重新整理頁面、確認更新內容後再送出'), 409
        data = data_of(a)
        v = data.setdefault('v', {})
        v.update(take_values(a['body'], raw.get('values'), ('s',)))
        fs = fields_of(a['body'])
        data['s'] = {f['id']: signs[f['id']] for f in fs if f['t'] == 'sign' and good_sign(signs.get(f['id']))}
        lack = missing(a['body'], data)
        if lack:
            return jsonify(ok=False, msg='尚有未完成的項目：' + '、'.join(lack[:5]) + ('…' if len(lack) > 5 else '')), 400
        tel = next((v[f['id']] for f in fs if f['label'].replace('（甲方）', '') == '手機' and f['who'] == 's' and v.get(f['id'])), '')
        if tel and not PHONE_OK.match(re.sub(r'[\s\-()（）]', '', tel)):
            return jsonify(ok=False, msg='手機號碼格式不正確，請填寫 09 開頭共 10 碼的號碼（國外號碼請以 + 開頭）'), 400
        for f in fs:
            if f['t'] == 'signdate':
                v[f['id']] = today().isoformat()
        minor = minor or under18(fs, v)
        data['kx'] = int(minor and not guardian_signed(fs, data))      # 未滿 18 歲、法定代理人沒有簽：查看與列印在那一格寫「未簽」
        key = lambda k: next((v[f['id']] for f in fs if f['key'] == k and f['who'] == 's' and v.get(f['id'])), '')
        _freeze(a, fs, data)
        blob = json.dumps(data, ensure_ascii=False, sort_keys=True)
        c.execute("UPDATE agreements SET status='signed', data=?, minor=?, name=?, phone=?, email=?, signed_at=?, sign_ip=?, sign_ua=?, digest=?, seen_at='' WHERE id=?",
                  (pack(data), int(minor), (key('name') or a['name'])[:50], (key('phone') or a['phone'])[:30], email, now_str(), admin.client_ip(),
                   (request.headers.get('User-Agent') or '')[:200], hashlib.sha256((a['body'] + blob).encode('utf-8')).hexdigest(), a['id']))
        c.execute('DELETE FROM agr_snaps WHERE agr_id=?', (a['id'],))      # 比對用的舊版本不再需要；學生確認過的改動留在 agr_acks
        if a['learner_id']:
            log(c, a['learner_id'], '協議書', f"學生已線上簽署「{a['title']}」", by='學生')
    session['agr_done'] = ((session.get('agr_done') or []) + [a['id']])[-20:]
    session['agr_seen'] = {k: x for k, x in (session.get('agr_seen') or {}).items() if k != str(a['id'])}
    _after_signed(a)
    return jsonify(ok=True)


COURSE_WORDS = (('ielts', r'IELTS|雅思'), ('toefl', r'TOEFL|托福|(?<![A-Z])TF(?![A-Z])'), ('toeic', r'TOEIC|多益|(?<![A-Z])TE(?![A-Z])'),
                ('japanese', r'日文|日語|日檢|JLPT|(?<![A-Z])JPN?(?![A-Z])'), ('korean', r'韓文|韓語|韓檢|TOPIK|(?<![A-Z])KRN?(?![A-Z])'))


def register_values(aid):
    """簽完協議書去註冊時先帶入填過的資料（2026-12-24 使用者要求）。只給簽署當下的那個瀏覽器，其他人回 None。"""
    a = q1("SELECT * FROM agreements WHERE id=? AND status='signed'", (aid,)) if aid in (session.get('agr_done') or []) else None
    if not a:
        return None
    v = data_of(a).get('v', {})
    fs = fields_of(a['body'])
    got = lambda k: [v[f['id']].strip() for f in fs if f['key'] == k and v.get(f['id'])]
    text = ' '.join(got('course')).upper()
    no = next(iter(got('student_no')), '')
    return dict(student_no=no, name=a['name'], email=a['email'], phone=a['phone'], campus=cls.campus_of(a['branch']),
                courses=[k for k, pat in COURSE_WORDS if re.search(pat, text)])


def register(app):
    """由 classes.register 在註冊藍圖之前呼叫（上面的後台、學生頁掛在 classes.bp）。"""
    init_db()
    app.register_blueprint(pub)
    app.jinja_env.globals['agr_of'] = of_learner
    app.jinja_env.globals['agr_of_staff'] = of_learner_staff
    app.jinja_env.globals['agr_campuses'] = my_campuses
    app.jinja_env.globals['agr_visible'] = student_visible
    app.jinja_env.globals['agr_notice'] = notice_of
    app.jinja_env.globals['agr_today'] = lambda: today().isoformat()
    app.jinja_env.globals['agr_status'] = status_of
    app.jinja_env.globals['agr_papers'] = paper_files
    app.jinja_env.filters['roc'] = roc
