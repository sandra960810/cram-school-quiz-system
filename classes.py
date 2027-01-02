"""排課選課扣課系統（2026-12 使用者要求「新的排課選課扣課系統」，取代補習班原本用的 BrainBox 舊系統）。

架構說明見 classes_seed/README.md。重點：
- 每位學員掛一張或多張「方案卡」；**一張卡的科目共用一個總堂數池**（2026-12-15 使用者要求「不管選甚麼課，有買相關課程，堂數都可以互補」，
  原本是每科各自的上限）：各科堂數加總＝總堂數，上卡上任一科都從池子扣；科目堂數空白＝不限、不扣池子
- 課程是每週固定時段，一門課可以同時開線上與多個校區（舊系統要建兩筆、報到兩次）
- 老師或櫃台在「今日點名」勾學生報到 → 從含這一科的方案卡總堂數池扣 1 或 2 堂；取消報到補回當初那張卡
- 停課通知（只登記、不動堂數）、停課延期（依學員在停課期間實際有課的天數延長方案結束日，可撤銷）、
  請假（學生申請暫停方案期限，管理者核准才延長）
- 資料在 instance/classes.db（獨立檔、不進 git；學員電話是個資，quiz.db 有進 git 所以不能放那裡）
- 後台網址 /admin/classes（工作人員帳號登入，唯讀人員只能看與登記出席），學生網址 /classes/<學生id>（accounts.guard 會檢查登入）
- 從舊系統搬來的科目、老師、方案（含每科堂數）、課表在 classes_seed/*.json，資料庫是空的時候自動匯入；
  學員資料與剩餘堂數之後用 CSV 匯入（後台「學員 › 匯入」）
"""
import csv
import io
import json
import os
import re
import sqlite3
import sys
import threading
import unicodedata
from datetime import date, datetime, timedelta, timezone
from functools import wraps

import secrets

from flask import (Blueprint, Response, abort, flash, g, has_request_context, jsonify, redirect, render_template, request, session, url_for)
from markupsafe import Markup, escape

import admin

bp = Blueprint('cls', __name__)
_ = {}
TW = timezone(timedelta(hours=8))
_lock = threading.Lock()
SEED_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'classes_seed')

WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日']
ONLINE = '線上'
SOURCES = {'staff': '櫃台', 'student': '學生自選', 'import': '匯入'}
LEARNER_FIELDS = (('student_no', '學號'), ('name', '姓名'), ('email', '電子郵件'), ('phone', '電話'), ('branch', '校區'),
                  ('specialist', '專員'), ('class_note', '報名班別'), ('note', '備註'))     # 修改資料時寫進異動紀錄的欄位名稱
LEARNER_STATUS = {'active': '在學', 'paused': '暫停', 'left': '結業／離開'}
# 雲端補課（2026-12-15 使用者要求：學生缺課要看雲端補課，以前要通知校方、工作人員手動移課很麻煩）：
# 學生在「我的課程」自己按「改看雲端補課」，系統當成那一堂已上（扣同一科的堂數）、附上錄影連結，工作人員不必處理。
# 可以補最近 MAKEUP_BACK 天沒上到的課，下課後才能補；不能預先改還沒上的課（2026-12-30 使用者要求「這個不用，如果沒上到再讓他們去補課區看」）。
# 2027-01-02 使用者要求刪掉學生主頁的「雲端補課」按鈕：學生端沒有入口，以下規則與以前的紀錄保留
MAKEUP_MODE = '雲端補課'
# 缺課（2026-12-16 使用者要求「剩餘總堂數＝總堂數－已上的堂數－缺課堂數，缺課可以補的堂數寫在旁邊」）：
# 工作人員在點名單把沒來的學員標「缺課」→ 照扣堂（記成 attendance 的 mode='缺課'）；學生之後雲端補課那一堂**另外再扣**
# （2026-12-30 使用者要求「再看一次就是要扣」；多記一筆 mode='雲端補課'、makeup_of 指到缺課那一筆，缺課紀錄不動），
# 工作人員事後補報到也不重複扣。和停課、國定假日（補課名單）是分開的邏輯。
ABSENT_MODE = '缺課'
# 同一堂可能有「缺課」和「雲端補課」兩筆：查這一堂的狀態時以缺課以外的那筆為準
ABSENT_LAST = " ORDER BY mode='缺課', id DESC LIMIT 1"
# 缺課那一筆（查詢裡叫 a）已經雲端補課
MADE_UP = 'EXISTS (SELECT 1 FROM attendance mu WHERE mu.makeup_of=a.id AND mu.cancelled_at IS NULL)'
MAKEUP_BACK = 14
LEAVE_LABELS = ('請假中', '即將請假', '已結束', '已取消', '未通過')     # 請假紀錄的篩選
LEAVE_STATUS = {'pending': '待審核', 'approved': '已核准', 'rejected': '未通過', 'cancelled': '已取消'}


# ---------------------------------------------------------------------------
# 時間
# ---------------------------------------------------------------------------

def today():
    return datetime.now(TW).date()


def now_str():
    return datetime.now(TW).strftime('%Y-%m-%d %H:%M')


def pdate(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def add_months(d, months):
    y, m = divmod(d.month - 1 + months, 12)
    y += d.year
    m += 1
    import calendar
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def plan_end(start, months, days):
    """方案結束日＝開始日＋有效期限（月或日）－1 天。"""
    if months:
        return add_months(start, months) - timedelta(days=1)
    if days:
        return start + timedelta(days=days - 1)
    return None


def mins(hhmm):
    try:
        h, m = str(hhmm).split(':')
        return int(h) * 60 + int(m)
    except ValueError:
        return 0


# ---------------------------------------------------------------------------
# 資料庫
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS branches (id INTEGER PRIMARY KEY, name TEXT UNIQUE, short TEXT, sort INTEGER DEFAULT 0, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS subjects (id INTEGER PRIMARY KEY, name TEXT UNIQUE, grp TEXT DEFAULT '', note TEXT DEFAULT '',
    sort INTEGER DEFAULT 0, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS teachers (id INTEGER PRIMARY KEY, name TEXT UNIQUE, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS plans (id INTEGER PRIMARY KEY, name TEXT UNIQUE, grp TEXT DEFAULT '', note TEXT DEFAULT '',
    months INTEGER DEFAULT 0, days INTEGER DEFAULT 0, cloud INTEGER, can_exam INTEGER DEFAULT 0, can_cloud INTEGER DEFAULT 0,
    can_leave INTEGER DEFAULT 0, active INTEGER DEFAULT 1, updated_at TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS plan_subjects (plan_id INTEGER, subject_id INTEGER, quota INTEGER, PRIMARY KEY (plan_id, subject_id));
CREATE TABLE IF NOT EXISTS courses (id INTEGER PRIMARY KEY, name TEXT, subject_id INTEGER, teacher_id INTEGER, weekday INTEGER,
    start TEXT, end TEXT, deduct INTEGER DEFAULT 1, level TEXT DEFAULT '', modes TEXT DEFAULT '[]', start_date TEXT, end_date TEXT,
    live_url TEXT DEFAULT '', meeting TEXT DEFAULT '', note TEXT DEFAULT '', tag TEXT DEFAULT '', capacity INTEGER DEFAULT 0,
    active INTEGER DEFAULT 1, updated_at TEXT DEFAULT '', replay_url TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS learners (id INTEGER PRIMARY KEY, student_no TEXT DEFAULT '', name TEXT, email TEXT DEFAULT '',
    phone TEXT DEFAULT '', branch TEXT DEFAULT '', specialist TEXT DEFAULT '', class_note TEXT DEFAULT '', note TEXT DEFAULT '',
    status TEXT DEFAULT 'active', student_id INTEGER, created_at TEXT, created_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS cards (id INTEGER PRIMARY KEY, learner_id INTEGER, plan_id INTEGER, plan_name TEXT, start_date TEXT,
    end_date TEXT, cloud INTEGER, can_leave INTEGER DEFAULT 0, active INTEGER DEFAULT 1, created_at TEXT, created_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS card_subjects (card_id INTEGER, subject_id INTEGER, quota INTEGER, used INTEGER DEFAULT 0,
    PRIMARY KEY (card_id, subject_id));
CREATE TABLE IF NOT EXISTS enrollments (id INTEGER PRIMARY KEY, learner_id INTEGER, course_id INTEGER, mode TEXT,
    source TEXT DEFAULT 'staff', created_at TEXT, created_by TEXT DEFAULT '', removed_at TEXT, removed_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS attendance (id INTEGER PRIMARY KEY, learner_id INTEGER, course_id INTEGER, day TEXT, mode TEXT,
    card_id INTEGER, subject_id INTEGER, deducted INTEGER DEFAULT 0, by TEXT DEFAULT '', at TEXT,
    cancelled_at TEXT, cancelled_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS suspensions (id INTEGER PRIMARY KEY, course_id INTEGER, day TEXT, reason TEXT DEFAULT '',
    by TEXT DEFAULT '', at TEXT, cancelled_at TEXT);
CREATE TABLE IF NOT EXISTS extensions (id INTEGER PRIMARY KEY, name TEXT, first_day TEXT, days INTEGER, by TEXT DEFAULT '',
    at TEXT, revoked_at TEXT, revoked_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS extension_items (ext_id INTEGER, card_id INTEGER, added INTEGER, before TEXT, after TEXT);
CREATE TABLE IF NOT EXISTS suspension_items (susp_id INTEGER, card_id INTEGER, added INTEGER, before TEXT, after TEXT);
CREATE TABLE IF NOT EXISTS owed_marks (learner_id INTEGER, course_id INTEGER, day TEXT, status TEXT, note TEXT DEFAULT '',
    by TEXT DEFAULT '', at TEXT, PRIMARY KEY (learner_id, course_id, day));
CREATE TABLE IF NOT EXISTS leaves (id INTEGER PRIMARY KEY, learner_id INTEGER, start TEXT, end TEXT, reason TEXT DEFAULT '',
    status TEXT DEFAULT 'pending', reply TEXT DEFAULT '', at TEXT, by TEXT DEFAULT '', added TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS logs (id INTEGER PRIMARY KEY, learner_id INTEGER, kind TEXT, text TEXT, by TEXT DEFAULT '', at TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS card_group_pools (card_id INTEGER, grp TEXT, total INTEGER, PRIMARY KEY (card_id, grp));
CREATE TABLE IF NOT EXISTS session_notes (course_id INTEGER, day TEXT, text TEXT DEFAULT '', by TEXT DEFAULT '', at TEXT,
    PRIMARY KEY (course_id, day));
CREATE TABLE IF NOT EXISTS online_rooms (id INTEGER PRIMARY KEY, name TEXT UNIQUE, url TEXT DEFAULT '', meeting TEXT DEFAULT '',
    note TEXT DEFAULT '', sort INTEGER DEFAULT 0, active INTEGER DEFAULT 1, updated_at TEXT, updated_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS cloud_videos (id INTEGER PRIMARY KEY, subject_id INTEGER, ep INTEGER, title TEXT, note TEXT DEFAULT '',
    kind TEXT, url TEXT DEFAULT '', file TEXT DEFAULT '', size INTEGER DEFAULT 0, active INTEGER DEFAULT 1, created_at TEXT, created_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS cloud_series (id INTEGER PRIMARY KEY, subject_id INTEGER, title TEXT, teacher TEXT DEFAULT '', level TEXT DEFAULT '',
    category TEXT DEFAULT '', cover TEXT DEFAULT '', note TEXT DEFAULT '', sort INTEGER DEFAULT 0, active INTEGER DEFAULT 1, created_at TEXT, created_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS cloud_handouts (id INTEGER PRIMARY KEY, video_id INTEGER, file TEXT, name TEXT, size INTEGER DEFAULT 0,
    created_at TEXT, created_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS cloud_views (id INTEGER PRIMARY KEY, learner_id INTEGER, video_id INTEGER, card_id INTEGER, subject_id INTEGER,
    counted INTEGER DEFAULT 0, at TEXT, UNIQUE (learner_id, video_id));
CREATE TABLE IF NOT EXISTS course_units (id INTEGER PRIMARY KEY, course_id INTEGER, sort INTEGER DEFAULT 0, title TEXT, note TEXT DEFAULT '',
    video_url TEXT DEFAULT '', file TEXT DEFAULT '', file_name TEXT DEFAULT '', size INTEGER DEFAULT 0, active INTEGER DEFAULT 1,
    created_at TEXT, created_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS legacy_learners (id INTEGER PRIMARY KEY, origin TEXT DEFAULT '', student_no TEXT DEFAULT '', name TEXT,
    phone TEXT DEFAULT '', email TEXT DEFAULT '', branch TEXT DEFAULT '', plan TEXT DEFAULT '', lessons_left INTEGER DEFAULT 0,
    expire TEXT DEFAULT '', note TEXT DEFAULT '', active INTEGER DEFAULT 1, created_at TEXT, created_by TEXT DEFAULT '', updated_at TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS legacy_charges (id INTEGER PRIMARY KEY, legacy_id INTEGER, course_id INTEGER, day TEXT, amount INTEGER DEFAULT 1,
    kind TEXT DEFAULT 'charge', note TEXT DEFAULT '', before INTEGER, after INTEGER, by TEXT DEFAULT '', at TEXT,
    cancelled_at TEXT, cancelled_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS import_records (id INTEGER PRIMARY KEY, learner_id INTEGER, card_id INTEGER, origin TEXT DEFAULT '',
    legacy_no TEXT DEFAULT '', bought TEXT DEFAULT '', left_text TEXT DEFAULT '', left_total INTEGER, raw TEXT DEFAULT '{}',
    at TEXT, by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS old_logs (id INTEGER PRIMARY KEY, learner_id INTEGER, origin TEXT DEFAULT '', source TEXT DEFAULT '', old_id TEXT,
    cat TEXT DEFAULT 'data', kind TEXT DEFAULT '', text TEXT DEFAULT '', detail TEXT DEFAULT '{}', by TEXT DEFAULT '', at TEXT,
    imported_at TEXT, UNIQUE (origin, source, old_id));
CREATE TABLE IF NOT EXISTS old_extends (id INTEGER PRIMARY KEY, learner_id INTEGER, card_id INTEGER, old_id TEXT, kind TEXT DEFAULT 'auto',
    stop_date TEXT DEFAULT '', reason TEXT DEFAULT '', days INTEGER, before TEXT DEFAULT '', after TEXT DEFAULT '', by TEXT DEFAULT '', at TEXT DEFAULT '',
    status TEXT DEFAULT 'pending', note TEXT DEFAULT '', done_by TEXT DEFAULT '', done_at TEXT, imported_at TEXT, UNIQUE (card_id, old_id));
CREATE TABLE IF NOT EXISTS sign_sheets (course_id INTEGER, day TEXT, items TEXT DEFAULT '[]', updated_at TEXT, updated_by TEXT DEFAULT '',
    PRIMARY KEY (course_id, day));
CREATE TABLE IF NOT EXISTS handout_takes (learner_id INTEGER, course_id INTEGER, day TEXT, files TEXT DEFAULT '',
    at TEXT, last_at TEXT, waived_at TEXT, waived_by TEXT DEFAULT '', PRIMARY KEY (learner_id, course_id, day));
CREATE INDEX IF NOT EXISTS i_htake ON handout_takes (day);
CREATE INDEX IF NOT EXISTS i_legacy_c ON legacy_charges (course_id, day);
CREATE INDEX IF NOT EXISTS i_att ON attendance (course_id, day);
CREATE INDEX IF NOT EXISTS i_att_l ON attendance (learner_id);
CREATE INDEX IF NOT EXISTS i_enr ON enrollments (course_id);
CREATE INDEX IF NOT EXISTS i_enr_l ON enrollments (learner_id);
CREATE INDEX IF NOT EXISTS i_log ON logs (learner_id);
CREATE INDEX IF NOT EXISTS i_old_log ON old_logs (learner_id);
CREATE INDEX IF NOT EXISTS i_old_ext ON old_extends (learner_id);
"""


MOVED_BY = '系統（舊系統搬移）'      # tools/import_brainbox.py 建立的資料
# 方案顯示給學生看的結束日（空字串＝不限期）：舊系統因停課自動延長、還沒判斷的天數不算（和 cards_of 的 show_end 相同）
CARD_SHOWN = ("(CASE WHEN cards.end_date IS NULL THEN '' ELSE date(cards.end_date, '-' || (SELECT COALESCE(SUM(x.days), 0) FROM old_extends x "
              "WHERE x.card_id=cards.id AND x.kind='auto' AND x.status='pending') || ' days') END)")


def db_path():
    return os.path.join(_['app'].instance_path, 'classes.db')


def conn():
    c = sqlite3.connect(db_path(), timeout=10)
    c.row_factory = sqlite3.Row
    c.create_function('makeup_level', 4, makeup_level, deterministic=True)
    c.create_function('makeup_until', 5, _sql_makeup, deterministic=True)
    c.create_function('by_time', 2, _sql_by_time, deterministic=True)
    return c


def init_db():
    os.makedirs(_['app'].instance_path, exist_ok=True)
    with _lock:
        c = conn()
        c.executescript(SCHEMA)
        cols = {r[1] for r in c.execute('PRAGMA table_info(courses)')}
        if 'replay_url' not in cols:
            c.execute("ALTER TABLE courses ADD COLUMN replay_url TEXT DEFAULT ''")
        if 'rooms' not in cols:
            # 各上課方式的教室：{"台北": "A 教室", "線上": "Zoom 1 號會議室"}（2026-12-15 列印課表要標哪間上課、哪個線上會議室）
            c.execute("ALTER TABLE courses ADD COLUMN rooms TEXT DEFAULT '{}'")
        if 'book' not in cols:
            # 月課表（2026-12-16 使用者要求重新整理每月印的實體課表）：教材、每期堂數
            c.execute("ALTER TABLE courses ADD COLUMN book TEXT DEFAULT ''")
            c.execute('ALTER TABLE courses ADD COLUMN term_len INTEGER DEFAULT 0')
        if 'rec' not in cols:
            # 線上課要不要錄影（2026-12-28 使用者要求錄影簽名表「只有指定的課程，但大部分都要」）：預設要錄，不用錄的再取消
            c.execute('ALTER TABLE courses ADD COLUMN rec INTEGER DEFAULT 1')
        if 'pool' not in {r[1] for r in c.execute('PRAGMA table_info(cards)')}:
            # 總堂數池：空白＝各科堂數加總；工作人員調整總剩餘堂數時才寫入
            c.execute('ALTER TABLE cards ADD COLUMN pool INTEGER')
        # 請假最多幾天（2026-12-16 使用者要求「工作人員要可以設定學生請假期限的長度」）：方案設定預設值，學員的每張方案可個別調整
        if 'day' not in {r[1] for r in c.execute('PRAGMA table_info(course_units)')}:
            # 講義依上課日期上傳（2026-12-16 使用者要求「老師上傳講義要自己依照日期上傳」）；舊的單元沒有日期＝每堂都適用
            c.execute("ALTER TABLE course_units ADD COLUMN day TEXT DEFAULT ''")
        if 'from_note' not in {r[1] for r in c.execute('PRAGMA table_info(course_units)')}:
            # 1＝老師在「上傳講義」傳的，名稱跟著月課表填的單元（2026-12-30 使用者要求「依照我們key的單元」）
            c.execute('ALTER TABLE course_units ADD COLUMN from_note INTEGER DEFAULT 0')
        cols = {r[1] for r in c.execute('PRAGMA table_info(cards)')}
        # 刪除方案（2026-12-29 使用者要求「方案要可以刪」）：不是真的刪，記下誰、何時刪的，同時 active=0（報到、選課、學生端都不再使用），
        # deleted_was 是刪除前的使用中／停用狀態，復原時還原
        if 'deleted_at' not in cols:
            c.execute('ALTER TABLE cards ADD COLUMN deleted_at TEXT')
            c.execute("ALTER TABLE cards ADD COLUMN deleted_by TEXT DEFAULT ''")
            c.execute('ALTER TABLE cards ADD COLUMN deleted_was INTEGER')
        # 多益方案自動開通 AI學習系統（見 ai_auto_sweep）：ai_auto 空白＝尚未處理、1＝已自動開通、0＝不自動（這項功能上線前的方案、
        # 非多益方案、由工作人員自己設定的）、2＝使用者同意批次開通、等待處理（tools/open_toeic.py）；ai_end＝上次對過的結束日，方案延長時用來判斷使用期限要不要跟著改
        if 'ai_auto' not in cols:
            c.execute('ALTER TABLE cards ADD COLUMN ai_auto INTEGER')
            c.execute('ALTER TABLE cards ADD COLUMN ai_end TEXT')
            c.execute(f'UPDATE cards SET ai_auto=0, ai_end={CARD_SHOWN}')
        # 每張方案可單獨設定補課期限與備註（2026-12-17 使用者要求「學生每個方案要可以單獨設定、單編輯該方案期限等」）
        if 'makeup_end' not in cols:
            c.execute('ALTER TABLE cards ADD COLUMN makeup_end TEXT')
        if 'note' not in cols:
            c.execute("ALTER TABLE cards ADD COLUMN note TEXT DEFAULT ''")
        # 舊系統搬來的方案先不算補課期間（2026-12-26 使用者要求「移過來的資料只先顯示課程起訖日，補課期間先不算」）：
        # makeup_off=1＝畫面只顯示起訖日、不顯示自動算的補課期間；結束日已過的仍可照常報到扣堂（使用者選的，直接停用會有 54 位學員不能上課）。
        # 工作人員單獨填的補課期限照樣顯示。之後要恢復顯示，把這一欄改回 0 就好
        if 'ok_days' not in {r[1] for r in c.execute('PRAGMA table_info(old_extends)')}:      # 同意延期時只同意其中幾天（空白＝全部）
            c.execute('ALTER TABLE old_extends ADD COLUMN ok_days INTEGER')
        if 'part' not in {r[1] for r in c.execute('PRAGMA table_info(attendance)')}:      # 1＝一次 2 堂的課當天只上 1 堂（照扣堂，不計入停課補課的出席次數）
            c.execute('ALTER TABLE attendance ADD COLUMN part INTEGER DEFAULT 0')
        if 'ok_n' not in {r[1] for r in c.execute('PRAGMA table_info(old_extends)')}:      # 算時間的方案：延長期間可上幾堂（空白＝沒有設定）
            c.execute('ALTER TABLE old_extends ADD COLUMN ok_n INTEGER')
        if 'makeup_off' not in cols:
            c.execute('ALTER TABLE cards ADD COLUMN makeup_off INTEGER DEFAULT 0')
            c.execute('UPDATE cards SET makeup_off=1 WHERE created_by=?', (MOVED_BY,))
        # 算時間的方案停課補課（見 stop_lessons_of）：stop_from＝原本可以不限堂數上課到哪一天，之後到結束日為止共可上 stop_n 堂
        if 'stop_from' not in cols:
            c.execute('ALTER TABLE cards ADD COLUMN stop_from TEXT')
            c.execute('ALTER TABLE cards ADD COLUMN stop_n INTEGER DEFAULT 0')
        # 贈課（2026-12-17 使用者要求「有些學生有贈課，依每個學生狀況不同；有時候送雲端課程，那些只能上雲端課」）：
        # gift＝一般贈課（加進該語言的堂數池，實體、線上、雲端都能用；gift_grp 記哪個語言，單一語言方案留空）；
        # gift_cloud＝贈送雲端課，只有看雲端課程時能用（gift_cloud_used 已用）
        for col, typ in (('gift', 'INTEGER DEFAULT 0'), ('gift_grp', "TEXT DEFAULT ''"),
                         ('gift_cloud', 'INTEGER DEFAULT 0'), ('gift_cloud_used', 'INTEGER DEFAULT 0')):
            if col not in cols:
                c.execute(f'ALTER TABLE cards ADD COLUMN {col} {typ}')
        if 'items' not in {r[1] for r in c.execute('PRAGMA table_info(leaves)')}:
            # 核准請假時每張方案各延長幾天（JSON [[方案卡id, 天數]]），取消請假時照這個扣回；以前核准的沒有記
            c.execute("ALTER TABLE leaves ADD COLUMN items TEXT DEFAULT ''")
        for tb in ('plans', 'cards'):
            if 'leave_max' not in {r[1] for r in c.execute(f'PRAGMA table_info({tb})')}:
                c.execute(f'ALTER TABLE {tb} ADD COLUMN leave_max INTEGER')
            if 'week_max' not in {r[1] for r in c.execute(f'PRAGMA table_info({tb})')}:
                # 不限堂數、時間制的方案一週最多上幾堂（空白＝不限制，見 week_left）
                c.execute(f'ALTER TABLE {tb} ADD COLUMN week_max INTEGER')
        if 'lent' not in {r[1] for r in c.execute('PRAGMA table_info(card_subjects)')}:
            # 學員所有方案共用堂數：某科從「沒有這一科的方案」扣堂時，在那張卡記一筆 lent=1（quota 0，只記已上幾堂）
            c.execute('ALTER TABLE card_subjects ADD COLUMN lent INTEGER DEFAULT 0')
        if 'hfile' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_videos)')}:
            # 雲端課程每一回的講義（2026-12-15 使用者要求「雲端課程會有該雲端課程的講義」）
            for col in ("hfile TEXT DEFAULT ''", "hname TEXT DEFAULT ''", "hsize INTEGER DEFAULT 0"):
                c.execute('ALTER TABLE cloud_videos ADD COLUMN ' + col)
        if not c.execute("SELECT 1 FROM settings WHERE key='cloud_handouts_v1'").fetchone():
            # 一個單元可以放多份講義（2026-12-23 使用者要求「講義一次要可以上傳很多個」）：
            # 原本存在 cloud_videos.hfile 的那一份搬到 cloud_handouts，hfile／hname／hsize 之後不再使用
            c.execute("INSERT INTO cloud_handouts (video_id, file, name, size, created_at, created_by) "
                      "SELECT id, hfile, hname, hsize, created_at, created_by FROM cloud_videos WHERE COALESCE(hfile,'')<>''")
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('cloud_handouts_v1', '1')")
        if 'fname' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_videos)')}:
            # 雲端課程影片的原始檔名（2026-12-16 使用者要求「依照檔名篩選」：上傳時依檔名判斷科目與第幾回，學生與後台都能用檔名搜尋）
            c.execute("ALTER TABLE cloud_videos ADD COLUMN fname TEXT DEFAULT ''")
        if 'series_id' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_videos)')}:
            # 雲端課程分「課程」（2026-12-17 使用者給舊系統畫面：一門課一張封面卡片，點進去左邊播放、右邊單元清單）
            c.execute('ALTER TABLE cloud_videos ADD COLUMN series_id INTEGER')
        if 'teacher' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_videos)')}:
            # 每個單元的老師（2026-12-17 使用者要求「新增雲端影片要多一欄老師」；空白＝課程的老師）
            c.execute("ALTER TABLE cloud_videos ADD COLUMN teacher TEXT DEFAULT ''")
        if 'n' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_views)')}:
            # 這次扣了幾堂（日文、韓文一個單元扣 2 堂，2026-12-21 使用者要求）；以前的紀錄都是 1 堂
            c.execute('ALTER TABLE cloud_views ADD COLUMN n INTEGER DEFAULT 1')
        if 'until' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_views)')}:
            # 扣堂後只能看 48 小時（2026-12-23 使用者要求），until＝看到什麼時候（空白＝沒扣堂，不限）；
            # 上線前已扣過堂的，從上線這一刻起再給 48 小時
            c.execute("ALTER TABLE cloud_views ADD COLUMN until TEXT DEFAULT ''")
            c.execute('UPDATE cloud_views SET until=? WHERE counted>0', (cloud_until(),))
        if 'how' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_views)')}:
            # 這次扣了哪些方案、各幾堂（2026-12-29：雲端額度不夠時雲端與扣堂制各扣一部分）；以前的紀錄空白
            c.execute("ALTER TABLE cloud_views ADD COLUMN how TEXT DEFAULT ''")
        if 't0' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_videos)')}:
            # 只播影片的一段（秒，0＝不限；2026-12-23 使用者反映 YouTube 剪輯剪不到 5 分 23 秒）
            for col in ('t0', 't1'):
                c.execute(f'ALTER TABLE cloud_videos ADD COLUMN {col} INTEGER DEFAULT 0')
        if 'draft' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_videos)')}:
            # 1＝新增後尚未上架（先剪輯再上架），同時 active=0，學生看不到
            c.execute('ALTER TABLE cloud_videos ADD COLUMN draft INTEGER DEFAULT 0')
        if 'cuts' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_videos)')}:
            # 剪輯頁剪掉的中間段落（JSON，影片秒數 [[起, 訖], …]，學生播放時自動跳過；2026-12-23 使用者要求後台做剪輯工具）
            c.execute("ALTER TABLE cloud_videos ADD COLUMN cuts TEXT DEFAULT ''")
        if 'pull' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_videos)')}:
            # 雲端硬碟影片存入系統（2026-12-24）：pull＝「ing:暫存檔名」存入中、「err:原因」失敗、空白＝沒有；src＝原本的硬碟連結
            c.execute("ALTER TABLE cloud_videos ADD COLUMN pull TEXT DEFAULT ''")
            c.execute("ALTER TABLE cloud_videos ADD COLUMN src TEXT DEFAULT ''")
        for r in c.execute('SELECT DISTINCT subject_id FROM cloud_videos WHERE series_id IS NULL AND subject_id IS NOT NULL').fetchall():
            # 以前上架、還沒分課程的影片：每個科目自動建一門同名的課程
            c.execute('UPDATE cloud_videos SET series_id=? WHERE series_id IS NULL AND subject_id=?', (default_series(c, r[0]), r[0]))
        if 'playlist' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_series)')}:
            # 課程記住匯入的 YouTube 播放清單（2026-12-29 使用者反映清單建立後再加影片，網站沒有出現）：之後自動同步新影片
            for col in ("playlist TEXT DEFAULT ''", "pl_checked_at TEXT DEFAULT ''", "pl_error TEXT DEFAULT ''", "pl_note TEXT DEFAULT ''"):
                c.execute('ALTER TABLE cloud_series ADD COLUMN ' + col)
            for r in c.execute('SELECT id FROM cloud_series').fetchall():
                # 只看清單匯入的單支影片（watch?v=…&list=…）；整個清單放在同一個單元的不算
                ids = [youtube_list_id(x[0]) for x in c.execute("SELECT url FROM cloud_videos WHERE series_id=? AND kind='link'", (r[0],))
                       if youtube_id(x[0])]
                ids = [x for x in ids if x]
                if ids:
                    c.execute('UPDATE cloud_series SET playlist=? WHERE id=?', (max(set(ids), key=ids.count), r[0]))
        if not c.execute("SELECT 1 FROM settings WHERE key='cloud_autosort_v1'").fetchone():
            # 改成預設自動排序時（2026-12-21），已上架的課程一次依標題排好
            for r in c.execute('SELECT DISTINCT series_id FROM cloud_videos WHERE series_id IS NOT NULL').fetchall():
                sort_series(c, r[0])
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('cloud_autosort_v1', '1')")
        if 'manual' not in {r[1] for r in c.execute('PRAGMA table_info(cloud_series)')}:
            # 1＝工作人員手動排過單元順序（2026-12-30 使用者要求直接用手動拖），之後新增、修改單元都不再依標題重排
            c.execute('ALTER TABLE cloud_series ADD COLUMN manual INTEGER DEFAULT 0')
            for r in c.execute('SELECT id FROM cloud_series').fetchall():
                mark_manual(c, r[0])
        if 'origin' not in {r[1] for r in c.execute('PRAGMA table_info(learners)')}:
            # 學員資料來自哪個舊系統（兩個舊系統並存，2026-12-15 使用者要求整合；同一位學員兩邊都有時記成「A＋B」）
            c.execute("ALTER TABLE learners ADD COLUMN origin TEXT DEFAULT ''")
        if 'extra_branches' not in {r[1] for r in c.execute('PRAGMA table_info(learners)')}:
            # 轉區時另外開放可選課的校區（JSON 陣列，例如 ["台北站前校"]；2026-12-21 使用者要求「轉區台北再幫他開台北加當區加線上課」）
            c.execute("ALTER TABLE learners ADD COLUMN extra_branches TEXT DEFAULT '[]'")
        if 'gift_n' not in {r[1] for r in c.execute('PRAGMA table_info(attendance)')}:
            # 這次扣的堂數裡有幾堂是贈課（2026-12-21 使用者決定「先扣付費堂、贈課最後用」，每次扣堂分開記）
            c.execute('ALTER TABLE attendance ADD COLUMN gift_n INTEGER DEFAULT 0')
        if 'handout' not in {r[1] for r in c.execute('PRAGMA table_info(attendance)')}:
            # 1＝沒有報到但拿了講義，工作人員在「講義盤點」核對後視同扣課（2027-01-02 使用者要求），同時 mode='缺課'
            c.execute('ALTER TABLE attendance ADD COLUMN handout INTEGER DEFAULT 0')
        if 'absent_at' not in {r[1] for r in c.execute('PRAGMA table_info(attendance)')}:
            # 缺課（2026-12-16 使用者要求）：缺課照扣堂、記成 mode='缺課'；之後雲端補課或補報到時改 mode，absent_at 留著當紀錄
            c.execute('ALTER TABLE attendance ADD COLUMN absent_at TEXT')
        if 'makeup_of' not in {r[1] for r in c.execute('PRAGMA table_info(attendance)')}:
            # 已記缺課的那一堂再雲端補課：另外一筆、另外扣堂，指到缺課那一筆（以前是改同一筆的 mode、不再扣，舊紀錄照舊）
            c.execute('ALTER TABLE attendance ADD COLUMN makeup_of INTEGER')
        if not c.execute('SELECT 1 FROM subjects LIMIT 1').fetchone():
            seed(c)
        add_speaking_plan(c)
        c.commit()
        c.close()


def _load_seed(name):
    try:
        with open(os.path.join(SEED_DIR, name), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def seed(c):
    """資料庫是空的：匯入從舊系統搬來的校區、科目、老師、方案、課表（classes_seed/*.json）。"""
    for i, (name, short) in enumerate(_load_seed('branches.json') or []):
        c.execute('INSERT OR IGNORE INTO branches (name, short, sort) VALUES (?,?,?)', (name, short, i))
    for i, s in enumerate(_load_seed('subjects.json') or []):
        c.execute('INSERT OR IGNORE INTO subjects (name, grp, sort, active) VALUES (?,?,?,?)',
                  (s['name'], s.get('grp', ''), i, 1 if s.get('active', True) else 0))
    sid = {r['name']: r['id'] for r in c.execute('SELECT id, name FROM subjects')}
    for t in _load_seed('teachers.json') or []:
        c.execute('INSERT OR IGNORE INTO teachers (name) VALUES (?)', (t,))
    tid = {r['name']: r['id'] for r in c.execute('SELECT id, name FROM teachers')}
    for p in _load_seed('plans.json') or []:
        cur = c.execute('INSERT OR IGNORE INTO plans (name, grp, note, months, days, cloud, can_exam, can_cloud, can_leave, active, updated_at) '
                        'VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                        (p['name'], p.get('grp', ''), p.get('note', ''), p.get('months', 0), p.get('days', 0), p.get('cloud'),
                         int(p.get('can_exam', 0)), int(p.get('can_cloud', 0)), int(p.get('can_leave', 0)),
                         1 if p.get('active', True) else 0, now_str()))
        if cur.rowcount:
            for s in p.get('subjects', []):
                if s[0] in sid:
                    c.execute('INSERT OR IGNORE INTO plan_subjects VALUES (?,?,?)', (cur.lastrowid, sid[s[0]], s[1]))
    for co in _load_seed('courses.json') or []:
        if co.get('subject') not in sid:
            continue
        c.execute('INSERT INTO courses (name, subject_id, teacher_id, weekday, start, end, deduct, level, modes, start_date, end_date, '
                  'note, tag, active, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                  (co['name'], sid[co['subject']], tid.get(co.get('teacher')), co['weekday'], co['start'], co['end'],
                   co.get('deduct', 1), co.get('level', ''), json.dumps(co.get('modes', []), ensure_ascii=False),
                   co.get('start_date') or None, co.get('end_date') or None, co.get('note', ''), co.get('tag', ''), 1, now_str()))


# 雅思口說線上一對一（2026-12-26 使用者要求「方案這邊單獨加一個口說線上一對一20分鐘」「要加上雅思兩個字」）：自成一個分類與科目，不歸在英文，
# 否則英文多益方案會互選到一對一、買一對一的人也能去上全部英文課（english_ids）。
SPEAKING_GRP = '雅思口說線上一對一'
SPEAKING_PLAN = '雅思口說線上一對一 20 分鐘'
SPEAKING_OLD = ('口說線上一對一', '口說線上一對一 20 分鐘')    # 加上「雅思」之前的名稱


def add_speaking_plan(c):
    """已上線的資料庫不會再匯入種子檔，所以啟動時補建一次；之後在後台改名、停用都不會再被加回來。
    堂數先放 1 堂（一次 20 分鐘）、不設期限，由工作人員在方案頁調整。"""
    done = {r['key'] for r in c.execute("SELECT key FROM settings WHERE key IN ('speaking_1on1_v1', 'speaking_1on1_v2')")}
    if 'speaking_1on1_v2' in done:
        return
    c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('speaking_1on1_v2', '1')")
    if 'speaking_1on1_v1' in done:
        # 已用舊名稱建立過：只改名（工作人員自己改過名的不動），已加給學員的方案卡一起改
        old_grp, old_plan = SPEAKING_OLD
        c.execute('UPDATE OR IGNORE subjects SET name=? WHERE name=?', (SPEAKING_GRP, old_grp))
        c.execute('UPDATE subjects SET grp=? WHERE grp=?', (SPEAKING_GRP, old_grp))
        c.execute('UPDATE OR IGNORE plans SET name=? WHERE name=?', (SPEAKING_PLAN, old_plan))
        c.execute("UPDATE plans SET grp=?, note=REPLACE(note, '線上一對一口說，', '雅思口說線上一對一，') WHERE grp=?", (SPEAKING_GRP, old_grp))
        c.execute('UPDATE cards SET plan_name=? WHERE plan_name=?', (SPEAKING_PLAN, old_plan))
        return
    n = c.execute('SELECT COALESCE(MAX(sort),0)+1 n FROM subjects WHERE sort<999').fetchone()['n']
    c.execute('INSERT OR IGNORE INTO subjects (name, grp, sort, active) VALUES (?,?,?,1)', (SPEAKING_GRP, SPEAKING_GRP, n))
    sid = c.execute('SELECT id FROM subjects WHERE name=?', (SPEAKING_GRP,)).fetchone()['id']
    cur = c.execute('INSERT OR IGNORE INTO plans (name, grp, note, months, days, active, updated_at) VALUES (?,?,?,0,0,1,?)',
                    (SPEAKING_PLAN, SPEAKING_GRP, '雅思口說線上一對一，每堂 20 分鐘', now_str()))
    if cur.rowcount:
        c.execute('INSERT INTO plan_subjects VALUES (?,?,1)', (cur.lastrowid, sid))
    c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('speaking_1on1_v1', '1')")


def q(sql, args=()):
    c = conn()
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


class Tx:
    """寫入用：with Tx() as c: … 結束時 commit。"""
    def __enter__(self):
        _lock.acquire()
        self.c = conn()
        return self.c

    def __exit__(self, et, ev, tb):
        try:
            if et is None:
                self.c.commit()
            else:
                self.c.rollback()
            self.c.close()
        finally:
            _lock.release()


def who():
    return admin.staff_name() or '學生'


def line():
    """LINE 通知（line_notify.py）；它要用到這個模組，所以用到時才載入。"""
    import line_notify
    return line_notify


def log(c, learner_id, kind, text, by=None):
    c.execute('INSERT INTO logs (learner_id, kind, text, by, at) VALUES (?,?,?,?,?)', (learner_id, kind, text, by or who(), now_str()))


# 學員頁「異動紀錄」的分類（2026-12-24 使用者要求「跟舊系統一樣要分類」）：前七類照舊系統的名稱與順序，
# 後兩類是舊系統沒有的紀錄。(代號, 名稱, 含哪些 logs.kind)；新增 kind 時要加進來，沒列到的歸「資料異動」。
LOG_CATS = [('charge', '扣堂', ('扣堂', '缺課', '雲端課程')),
            ('quota', '堂數調整', ('堂數調整',)),
            ('plan', '方案', ('方案',)),
            ('makeup', '補課', ()),                    # 雲端補課記在「扣堂」，由內容判斷（log_cat）
            ('data', '資料異動', ('資料',)),
            ('status', '狀態變更', ('狀態', 'AI學習系統')),
            ('course', '課程異動', ('選課',)),
            ('stop', '停課・請假', ('停課紀錄', '停課延期', '請假')),
            ('file', '協議書・講義', ('協議書', '講義下載'))]
LOG_CAT_OF = {k: key for key, _n, kinds in LOG_CATS for k in kinds}


def log_cat(kind, text):
    """一筆異動紀錄屬於哪一類（LOG_CATS 的代號）。"""
    if kind == '扣堂' and MAKEUP_MODE in text:
        return 'makeup'
    if kind == '資料' and text.startswith('由學員審核開通'):
        return 'status'
    return LOG_CAT_OF.get(kind, 'data')


def add_old_logs(c, lid, origin, source, rows):
    """寫入舊系統的紀錄（2026-12-23 使用者要求搬移時「全部搬，所有資料」）。只供查閱：不影響堂數、方案與出席。
    rows：dict(old_id, cat, kind, text, by, at, detail)；cat 是 LOG_CATS 的代號，不認得的歸「資料異動」。
    同一筆（來源＋種類＋舊編號）重複匯入只更新，不會多出一筆。回傳處理筆數。"""
    cats, n = {key for key, _n, _k in LOG_CATS}, 0
    for r in rows:
        cat = r.get('cat') if r.get('cat') in cats else 'data'
        vals = (lid, cat, r.get('kind') or '', r.get('text') or '', json.dumps(r.get('detail') or {}, ensure_ascii=False),
                r.get('by') or '', r.get('at') or '', now_str())
        c.execute('INSERT INTO old_logs (learner_id, cat, kind, text, detail, by, at, imported_at, origin, source, old_id) VALUES (?,?,?,?,?,?,?,?,?,?,?) '
                  'ON CONFLICT (origin, source, old_id) DO UPDATE SET learner_id=excluded.learner_id, cat=excluded.cat, kind=excluded.kind, '
                  'text=excluded.text, detail=excluded.detail, by=excluded.by, at=excluded.at, imported_at=excluded.imported_at',
                  vals + (origin, source, str(r['old_id'])))
        n += 1
    return n


_NO_DEDUCT = re.compile(r'(不限堂數)[，、,\s]*不扣(?:總)?堂(?:數池|數)?')
_FREE_DEDUCT = re.compile(r'，扣 \d+ 堂(?:（扣[^）]*）)?（(不限堂數)，累計(，[^）]*)?）')


def log_show(text):
    """以前的紀錄顯示時省略不限堂數的「不扣堂」「扣 N 堂」（2026-12-30 使用者要求「不扣堂拿掉」），資料庫裡的內容不改。"""
    if not isinstance(text, str):
        return text
    return _FREE_DEDUCT.sub(lambda m: '，' + m[1] + (f'（{m[2][1:]}）' if m[2] else ''), _NO_DEDUCT.sub(r'\1', text))


def learner_logs(lid):
    """學員的異動紀錄（新的在前，含舊系統搬來的紀錄）與各類筆數。回 (rows, [(代號, 名稱, 筆數)])。"""
    names = {key: name for key, name, _k in LOG_CATS}
    rows = []
    for g in q('SELECT * FROM logs WHERE learner_id=? ORDER BY id DESC', (lid,)):
        cat = log_cat(g['kind'], g['text'] or '')
        rows.append(dict(g, text=log_show(g['text']), cat=cat, cat_name=names[cat], old='', detail={}))
    old = q('SELECT * FROM old_logs WHERE learner_id=? ORDER BY at DESC, id DESC', (lid,))
    if old:
        for g in old:
            rows.append(dict(g, text=log_show(g['text']), cat_name=names.get(g['cat'], names['data']), old=g['origin'] or '舊系統',
                             detail={k: log_show(v) for k, v in json.loads(g['detail'] or '{}').items()}))
        rows.sort(key=lambda r: (r['at'] or '')[:16], reverse=True)     # 穩定排序：同一分鐘內維持原本的先後
    return rows, [(key, name, sum(r['cat'] == key for r in rows)) for key, name, _k in LOG_CATS]


# ---------------------------------------------------------------------------
# 讀取：基本資料
# ---------------------------------------------------------------------------

def branches(active_only=True):
    return q('SELECT * FROM branches' + (' WHERE active=1' if active_only else '') + ' ORDER BY sort, id')


def subjects(active_only=False):
    return q('SELECT * FROM subjects' + (' WHERE active=1' if active_only else '') + ' ORDER BY sort, name')


def subject_map():
    return {r['id']: r for r in subjects()}


def teachers(active_only=False):
    return q('SELECT * FROM teachers' + (' WHERE active=1' if active_only else '') + ' ORDER BY name')


def online_rooms(include_off=False):
    """固定的線上教室（Zoom 會議室）。2026-12-16 使用者要求「線上課教室固定這幾個」：課程的線上會議室選這裡的名稱，
    上課連結與會議號碼一律讀教室設定（改一次，所有用這間教室的課同步）。"""
    return q('SELECT * FROM online_rooms' + ('' if include_off else ' WHERE active=1') + ' ORDER BY sort, id')


def room_map():
    """教室名稱 → 教室設定（同一個請求內只查一次）。"""
    if has_request_context():
        m = getattr(g, '_cls_rooms', None)
        if m is None:
            m = g._cls_rooms = {r['name']: dict(r) for r in online_rooms()}
        return m
    return {r['name']: dict(r) for r in online_rooms()}


CAMPUS_TONES = 6


def campus_tone(name):
    """校區顏色編號（2026-12-16 使用者要求「印出來每個校區顏色要不一樣」）：照校區排序 1～6，線上是 'on'。
    顏色是 theme.css 的 --campus-1～6、--campus-on，畫面與列印的課表、月課表共用。"""
    if name == ONLINE:
        return 'on'
    if has_request_context():
        names = getattr(g, '_cls_bnames', None)
        if names is None:
            names = g._cls_bnames = [b['name'] for b in branches(active_only=False)]
    else:
        names = [b['name'] for b in branches(active_only=False)]
    return (names.index(name) % CAMPUS_TONES) + 1 if name in names else 0


def campus_short(name):
    """「台北站前校」→「台北站前」，課表上的校區標籤用。"""
    return ONLINE if name == ONLINE else (name or '').removesuffix('校')


bp.add_app_template_global(campus_tone)      # 匯入的巨集（_m.html）也用得到
bp.add_app_template_global(campus_short)


def progress_lines(text):
    """進度裡有「/」就在那裡換行（2026-12-29 使用者要求「整個課表進度只要有/就要自動換排」）：
    「Unit 7-2/15-4」顯示成「Unit 7-2」「15-4」兩行，「/」不顯示。只管顯示，存的文字不變；月課表畫面的輸入格用 month.html 的 show()，規則相同。"""
    return [p.strip() for p in re.split(r'[/／]', text or '') if p.strip()] or ([text] if text else [])


@bp.app_template_filter('progress')
def progress_html(text):
    """每一段一行；一段裡面「7-2」這種號碼不從「-」斷開。"""
    def seg(p):
        if len(p.encode('big5', 'replace')) <= 10:      # 短的整段不斷行
            return Markup('<span style="white-space:nowrap">{}</span>').format(p) if '-' in p else escape(p)
        return Markup('').join(Markup('<span style="white-space:nowrap">{}</span>').format(t) if '-' in t and len(t) <= 14 else escape(t)
                               for t in re.split(r'([^\s,，、]*-[^\s,，、]*[,，、]?)', p) if t)
    return Markup('<br>').join(seg(p) for p in progress_lines(text))


def course_row(r, smap=None, tmap=None):
    """課程 row → dict，加上科目、老師名稱、上課方式。"""
    d = dict(r)
    d['modes'] = json.loads(r['modes'] or '[]')
    smap = smap or subject_map()
    tmap = tmap or {t['id']: t for t in teachers()}
    d['subject'] = smap[r['subject_id']]['name'] if r['subject_id'] in smap else '—'
    d['teacher'] = tmap[r['teacher_id']]['name'] if r['teacher_id'] in tmap else '—'
    d['wd'] = WEEKDAYS[r['weekday']] if r['weekday'] is not None else ''
    d['online'] = ONLINE in d['modes']
    d['places'] = [m for m in d['modes'] if m != ONLINE]
    try:
        rooms = json.loads(d.get('rooms') or '{}')
    except ValueError:
        rooms = {}
    d['rooms'] = {k: v for k, v in (rooms if isinstance(rooms, dict) else {}).items() if k in d['modes'] and v}
    # 線上會議室是固定教室時，上課連結與會議號碼讀教室設定；課程自己填的留作備用（沒有對應的教室時才用）
    d['own_live_url'], d['own_meeting'] = d.get('live_url') or '', d.get('meeting') or ''
    zr = room_map().get(d['rooms'].get(ONLINE, '')) if d['online'] else None
    d['zoom_room'] = zr
    if zr:
        d['live_url'] = zr['url'] or d['own_live_url']
        d['meeting'] = zr['meeting'] or d['own_meeting']
    t = today()
    sd, ed = pdate(r['start_date']), pdate(r['end_date'])
    d['state'] = ('off' if not r['active'] else 'ended' if ed and ed < t else 'soon' if sd and sd > t else 'on')
    return d


STATE_NAMES = {'on': '進行中', 'soon': '未開課', 'ended': '已結束', 'off': '已停用'}


def all_courses(include_off=False):
    smap, tmap = subject_map(), {t['id']: t for t in teachers()}
    rows = q('SELECT * FROM courses' + ('' if include_off else ' WHERE active=1') + ' ORDER BY weekday, start, name')
    return [course_row(r, smap, tmap) for r in rows]


def course(cid):
    r = q1('SELECT * FROM courses WHERE id=?', (cid,))
    return course_row(r) if r else None


def runs_on(co, day):
    """這門課這一天有沒有上（星期、開課日、結束日、停用）。"""
    sd, ed = pdate(co['start_date']), pdate(co['end_date'])
    return (co['active'] and co['weekday'] == day.weekday() and (not sd or sd <= day) and (not ed or ed >= day))


def suspended(course_id, day):
    return q1('SELECT * FROM suspensions WHERE course_id=? AND day=? AND cancelled_at IS NULL', (course_id, day.isoformat()))


def day_stop(course_id, day):
    """學生端用：這門課那天停不停課，單一課程停課與全校停課（跨年、國定假日）都算；沒停課回 None。"""
    sus = suspended(course_id, day)
    if sus:
        return sus
    name = closures(day, day).get(day)
    return None if name is None else dict(reason=name or '全校停課', course_id=course_id, day=day.isoformat())


# 補課期間（2026-12-16 使用者要求「學員買的課程是一年期間，可以補課的期間就是半年，以此類推；方案時間結束後畫面自動顯示補課期間」）：
# 方案結束日之後再給「方案期間的一半」當補課期間，期間內照樣可以報到扣堂、雲端補課、看雲端課程、選課；不能再請假延長。
MAKEUP_RATIO = 0.5
# 日韓文方案不照期間的一半，改看買了幾個級數（2026-12-24 使用者要求「兩個級數或以下補課期間 3 個月，三個級數以上 6 個月」）：
# N5 初級一、初級二算同一級；發音課是贈送的，不算級數。
MAKEUP_JPKR_FEW, MAKEUP_JPKR_MANY = 3, 6    # 個月
MAKEUP_JPKR_LEVELS = 3                      # 幾個級數以上算「多」
# 英文堂數制方案：補課期間和上課期間一樣長、從開課日起算（2026-12-24 使用者要求「上課期間 6 個月，補課期間就是 6 個月，以此類推」），
# 所以開課日起兩倍的上課期間內都能上；英文不限堂數的方案照舊是期間的一半。
# 英文 192 堂以上補課期間統一一年（同一天使用者補充），不看上課期間多長。
MAKEUP_EN_BIG, MAKEUP_EN_BIG_MONTHS = 192, 12


# 時間制方案：雙語密集班（2026-12-24 使用者要求「雙語密集班的學生不是走堂數是走時間的，不上課的話就需要請假，
# 最短請 7 天、課程結束補 7 天給他，最長請 90 天」）。依方案名稱判斷，拆成日文、韓文各一張的卡也算。
# 報到只留出席紀錄、不受堂數限制；一律可以請假，核准後結束日往後延請假天數。
TIMED_LEAVE_MIN, TIMED_LEAVE_MAX = 7, 90


def is_timed(plan_name):
    """這張方案是不是時間制（只看期間、不看堂數）。"""
    return '雙語密集' in (plan_name or '')


def makeup_level(name, grp, quota=None, plan_name=''):
    """科目在補課期間規則裡算什麼：日韓文級數回「日文5」「韓文1」這種代號；英文（含雅思、托福）限堂數的回「英文堂」、不限堂數的回「英文」；
    其他（發音、雲端）回 None。方案名稱寫「堂數制」的一律算堂數制。"""
    if (grp or '') == '英文':
        return '英文堂' if (quota is not None and not is_timed(plan_name)) or '堂數制' in (plan_name or '') else '英文'
    lv = subject_level(dict(name=name, grp=grp))
    return f'{lv[0]}{lv[1] // 10}' if lv and lv[1] else None


def makeup_months(levels):
    """方案含的級數代號（makeup_level，逗號分隔）→ 日韓文補課期間幾個月；不是日韓文方案回 None。日文、韓文都有時看級數較多的那個語言。"""
    keys = {x for x in (levels or '').split(',') if x[:2] in ('日文', '韓文')}
    if not keys:
        return None
    n = max(sum(k.startswith(g) for k in keys) for g in ('日文', '韓文'))
    return MAKEUP_JPKR_MANY if n >= MAKEUP_JPKR_LEVELS else MAKEUP_JPKR_FEW


def same_again(sd, ed):
    """上課期間之後再給一樣長的時間，從開課日起算：剛好幾個月的照月份算（1/1～6/30 → 12/31），其他照天數。"""
    n = (ed.year - sd.year) * 12 + ed.month - sd.month
    for m in (n, n + 1):
        if m > 0 and plan_end(sd, m, 0) == ed:
            return plan_end(sd, 2 * m, 0)
        if m > 0 and add_months(sd, m) == ed:    # 手動填成同一日（9/1～隔年 3/1）也算整月
            return add_months(sd, 2 * m)
    return ed + timedelta(days=max(0, (ed - sd).days + 1))


def makeup_until(start, end, levels=None, gift=False, en_total=0):
    """方案卡自動算的補課期間最後一天（date）；沒有結束日回 None。levels＝方案含的級數代號，gift＝贈課方案（不是買的，照期間的一半）。
    en_total＝購買的英文堂數。日韓文看級數、英文堂數制和上課期間一樣長（192 堂以上統一一年）、其他是期間的一半；還沒拆開的合併方案取最晚的那天。"""
    sd, ed = pdate(start), pdate(end)
    if not ed:
        return None
    half = ed + timedelta(days=int(max(0, (ed - sd).days) * MAKEUP_RATIO) if sd else 0)
    if gift:
        return half
    keys, out = (levels or '').split(','), []
    months = makeup_months(levels)
    if months is not None:
        out.append(add_months(ed, months))
    if '英文堂' in keys and sd:
        out.append(add_months(ed, MAKEUP_EN_BIG_MONTHS) if (en_total or 0) >= MAKEUP_EN_BIG else same_again(sd, ed))
    elif '英文' in keys:
        out.append(half)
    return max(out) if out else half


def _sql_makeup(start, end, levels, gift, en_total):
    d = makeup_until(start, end, levels, bool(gift), en_total)
    return d.isoformat() if d else None


# SQL：方案含的級數代號、自動算的補課期限、方案卡最後可用的日期（工作人員單獨設定的補課期限優先；沒有結束日＝不限，回 NULL）
CARD_LEVELS = ('(SELECT group_concat(DISTINCT makeup_level(mks.name, mks.grp, mkc.quota, cards.plan_name)) FROM card_subjects mkc JOIN subjects mks ON mks.id=mkc.subject_id '
               'WHERE mkc.card_id=cards.id AND COALESCE(mkc.lent,0)=0)')
# 購買的英文堂數：方案卡各科加總與原方案加總取大的（舊系統匯入的卡可能只記剩餘堂數）
CARD_EN_TOTAL = ('MAX(' + ', '.join(f"COALESCE((SELECT SUM(mt.quota) FROM {tb} mt JOIN subjects mts ON mts.id=mt.subject_id "
                                   f"WHERE mt.{key} AND mts.grp='英文'), 0)"
                                   for tb, key in (('card_subjects', 'card_id=cards.id AND COALESCE(mt.lent,0)=0'), ('plan_subjects', 'plan_id=cards.plan_id'))) + ')')
CARD_MAKEUP = ("makeup_until(cards.start_date, cards.end_date, " + CARD_LEVELS + ", "
               "cards.plan_name LIKE '贈課%' OR EXISTS (SELECT 1 FROM plans mkp WHERE mkp.id=cards.plan_id AND mkp.grp='贈課'), " + CARD_EN_TOTAL + ')')
# 算時間的方案（雙語密集班、多益雅思托福不限堂數）結束後不另外給補課期間，只有停課影響的才延長、並限制堂數
# （2026-12-24 使用者要求「算時間的方案，被國定假日或老師請假影響的學生，補課那段時間用補堂數的方法，期間延一個禮拜、可以上兩堂課」）
TIMED_NO_MAKEUP = True


def _sql_by_time(plan_name, quotas):
    """方案是不是算時間的（quotas＝各科堂數，不限的寫 -，逗號分隔）。"""
    return int(is_timed(plan_name) or exam_unlimited(plan_name, [('', None if x == '-' else 0) for x in (quotas or '').split(',') if x]))


CARD_BY_TIME = ("by_time(cards.plan_name, (SELECT group_concat(COALESCE(btc.quota,'-')) FROM card_subjects btc "
                "WHERE btc.card_id=cards.id AND COALESCE(btc.lent,0)=0))")
if TIMED_NO_MAKEUP:
    CARD_MAKEUP = f'CASE WHEN {CARD_BY_TIME}=1 THEN cards.end_date ELSE {CARD_MAKEUP} END'
CARD_UNTIL = 'COALESCE(cards.makeup_end, ' + CARD_MAKEUP + ')'


# 停課影響紀錄的處理狀態（2026-12-21 使用者要求「國定假日、老師請假造成的，學生端只顯示紀錄、日期不變；
# 後台每個學生被影響的上課日都要有紀錄，等方案快到期再由工作人員手動判斷延期多久」）
OWED_STATUS = {'owed': '待處理', 'done': '已補課', 'extended': '已延期', 'waived': '不需延期'}
OWED_BACK, OWED_AHEAD = 1100, 60
STOP_DUE_DAYS = 30      # 方案結束日前幾天起列入停課影響紀錄的待處理（清單、首頁待辦、學員頁都用這個數字，要調整改這裡）
# 後台停課影響紀錄只算「那門課那個月出席三次以上」的學員（2026-12-21 使用者要求「該堂課要一個月出席三次或以上才會算在給補課的紀錄裡面」）：
# 停課那天所在的月份（整個月，含停課日之後），這門課實際出席（不含缺課、已取消）的次數。學生端的停課補課照常全部顯示。
STOP_MIN_MONTHLY = 3
# 2026-12-30 使用者要求「本月的停課補課 看上兩個月的出席超過50% 就補給他」「沒有的話看之後或本月」：當月還沒過完、停課又少上一次，出席次數不夠判斷，
# 所以這個月份起的停課，同一門課前兩個月合計出席超過一半（剛好一半不算）就列入，前兩個月沒有出席紀錄的看當月與下個月（stop_rate.py）；不再看當月次數。更早的停課照舊看當月滿 STOP_MIN_MONTHLY 次。
STOP_RATE_FROM = '2026-12'
# 扣堂數的方案停課一次補一週（2026-12-24 使用者要求「扣堂數的學生通常一週固定某一天上課，所以遇到該課程被停就補一個禮拜，英文的學生也是；
# 後台列出來並計算好延到什麼時候，方案結束前再讓工作人員決定要放多少補課期間，然後再更新」）：只算建議天數，不會自動改方案期限。
# 同一張方案同一週停好幾堂只算一週（多一週就能把那幾堂都補上）；終身班等沒有結束日的方案不算，由工作人員自行判斷。
STOP_WEEK_DAYS = 7
# 算時間的方案：停課一週同樣延 7 天，但延長的那段時間改成算堂數：停掉的課一次扣幾堂就補幾堂，好幾門課相加
# （2026-12-30 使用者要求「英文是扣一堂 所以是建議扣一堂」，取代原本固定每週 2 堂）
def stop_lessons_of(co):
    return co['deduct'] or 1




def week_of(day):
    """那一天所在的週（週一的日期），停課補課天數以週計算。"""
    d = pdate(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def owed_sessions(lid=None, status=None, back=OWED_BACK, ahead=OWED_AHEAD):
    """待補課名單（2026-12-16 使用者要求「中間有國定假日或停課就需要補課，要特別標出來讓當天課程有停到課的學生補給他們課，
    學生那跟我們這都要顯示」）：單一課程停課（suspensions）與全校停課（extensions）那天，當時有選這門課的學員各一筆。
    名單即時算出，工作人員標的「已補課／不需補課」存在 owed_marks。回 [dict(learner_id, course, day, reason, kind, status, note…)]。"""
    t = today()
    d0, d1 = t - timedelta(days=back), t + timedelta(days=ahead)
    stops = {}
    for r in q('SELECT course_id, day, reason FROM suspensions WHERE cancelled_at IS NULL AND day>=? AND day<=?', (d0.isoformat(), d1.isoformat())):
        stops[(r['course_id'], r['day'])] = (r['reason'] or '停課', '單一課程停課')
    closed = closures(d0, d1)
    cos = {co['id']: co for co in all_courses(include_off=True)}
    if closed:
        for co in cos.values():
            for d, name in closed.items():
                if runs_on(co, d):
                    stops.setdefault((co['id'], d.isoformat()), (name or '全校停課', '全校停課'))
    if not stops:
        return []
    sql = 'SELECT learner_id, course_id, created_at, created_by, removed_at FROM enrollments'
    args = ()
    if lid:
        sql += ' WHERE learner_id=?'
        args = (lid,)
    ens = {}
    for e in q(sql, args):
        ens.setdefault(e['course_id'], []).append(e)
    marks = {(m['learner_id'], m['course_id'], m['day']): m for m in
             q('SELECT * FROM owed_marks' + (' WHERE learner_id=?' if lid else ''), args)}
    # 2026-12-16 使用者要求拿掉後台「補課名單」：停課紀錄照樣保留，有報到（含雲端補課）那一堂就算已補課，其餘都是可補課
    took = {(a['learner_id'], a['course_id'], a['day']) for a in
            q('SELECT learner_id, course_id, day FROM attendance WHERE cancelled_at IS NULL AND day>=?' + (' AND learner_id=?' if lid else ''),
              ((d0.isoformat(),) + args))}
    monthly = {}
    # 一次 2 堂的課只上 1 堂（點名單標「只上 1 堂」）不算出席（2026-12-30 使用者要求「兩堂的課只來一堂的話不算」）
    for a in q("SELECT learner_id, course_id, substr(day,1,7) AS ym, COUNT(DISTINCT day) AS n FROM attendance "
               "WHERE cancelled_at IS NULL AND COALESCE(part,0)=0 AND mode<>? AND day>=?" + (' AND learner_id=?' if lid else '') +
               ' GROUP BY learner_id, course_id, ym', ((ABSENT_MODE, d0.isoformat()) + args)):
        monthly[(a['learner_id'], a['course_id'], a['ym'])] = a['n']
    rater = None
    if any(day[:7] >= STOP_RATE_FROM for _c, day in stops):
        import stop_rate
        rater = stop_rate.Rater(sys.modules[__name__], STOP_RATE_FROM, stops, list(cos.values()), ens, lid)
    out = []
    for (cid, day), (reason, kind) in stops.items():
        co = cos.get(cid)
        if not co:
            continue
        seen = set()
        for e in ens.get(cid, []):
            if e['learner_id'] in seen or (e['created_at'] or '')[:10] > day or (e['removed_at'] and e['removed_at'][:10] <= day):
                continue
            seen.add(e['learner_id'])
            m = marks.get((e['learner_id'], cid, day))
            st = 'done' if (e['learner_id'], cid, day) in took else (m['status'] if m else 'owed')
            if status and st != status:
                continue
            mn = monthly.get((e['learner_id'], cid, day[:7]), 0)
            prev = rater.rate(e['learner_id'], co, day) if day[:7] >= STOP_RATE_FROM else None
            out.append(dict(learner_id=e['learner_id'], course=co, day=day, reason=reason, kind=kind, status=st,
                            month_n=mn, prev=prev, counted=prev['ok'] if prev else mn >= STOP_MIN_MONTHLY,
                            status_label=OWED_STATUS.get(st, st), note=m['note'] if m else '', by=m['by'] if m else '', at=(m['at'] or '')[:10] if m else '',
                            future=day > t.isoformat()))
    out.sort(key=lambda x: (x['day'], x['course']['start'], x['learner_id']))
    return out


def set_owed(c, lid, course_id, day, status, note=''):
    if status == 'owed':
        c.execute('DELETE FROM owed_marks WHERE learner_id=? AND course_id=? AND day=?', (lid, course_id, day))
    else:
        c.execute('INSERT OR REPLACE INTO owed_marks (learner_id, course_id, day, status, note, by, at) VALUES (?,?,?,?,?,?,?)',
                  (lid, course_id, day, status, note[:200], who(), now_str()))


# ---------------------------------------------------------------------------
# 學員與方案卡
# ---------------------------------------------------------------------------

def learner(lid):
    return q1('SELECT * FROM learners WHERE id=?', (lid,))


def learner_of_student(student):
    """AI學習系統的學生 → 排課系統的學員：先看已連結的，再用電子郵件、學號對。第一次對到就記下來。"""
    if not student:
        return None
    r = q1('SELECT * FROM learners WHERE student_id=?', (student.id,))
    if r:
        return r
    email = (student.email or '').strip().lower()
    no = (student.student_no or '').strip()
    r = None
    if email:
        r = q1('SELECT * FROM learners WHERE lower(email)=? AND student_id IS NULL', (email,))
    if not r and no:
        r = q1('SELECT * FROM learners WHERE student_no=? AND student_id IS NULL', (no,))
    if r:
        with Tx() as c:
            c.execute('UPDATE learners SET student_id=? WHERE id=?', (student.id, r['id']))
        r = learner(r['id'])
    elif getattr(student, 'status', '') == 'demo':
        r = make_demo_learner(student)
    return r


DEMO_PLAN = 'TE全方位12M不限'
# 測試學員（2026-12-15 使用者要求「先放幾個學生當測試帳號」）：後台「老師・校區・系統開放」一鍵建立／刪除。
# 和真實學員一樣會出現在學員列表、點名單（可以試點名扣堂、選課、請假），沒有電子郵件所以不會送 AI學習系統開通申請；
# 用 created_by＝TEST_BY 辨認，刪除時連同方案卡、選課、報到、紀錄一起刪掉。
TEST_BY = '測試資料'
TEST_NAMES = ['測試學員A', '測試學員B', '測試學員C', '測試學員D', '測試學員E']


def test_learner_ids(c):
    return [r['id'] for r in c.execute('SELECT id FROM learners WHERE created_by=?', (TEST_BY,))]


def make_test_learners(c):
    """建立 5 位測試學員：各配一個不同分類、有限堂數的方案（從一個月前開始），各選 2～3 門方案內的課，線上與實體交錯。回建立人數。"""
    if test_learner_ids(c):
        return 0
    brs = [r['name'] for r in c.execute('SELECT name FROM branches WHERE active=1 ORDER BY sort, id')] or ['台北站前校']
    plans, seen = [], set()
    for p in c.execute('SELECT * FROM plans WHERE active=1 ORDER BY grp, name').fetchall():
        subs = c.execute('SELECT * FROM plan_subjects WHERE plan_id=?', (p['id'],)).fetchall()
        if not subs or not any(x['quota'] for x in subs):
            continue
        if p['grp'] not in seen:
            seen.add(p['grp'])
            plans.insert(len(seen) - 1, p)
        else:
            plans.append(p)
    if not plans:
        return 0
    start = today() - timedelta(days=30)
    t = today().isoformat()
    courses_all = c.execute('SELECT * FROM courses WHERE active=1 AND (end_date IS NULL OR end_date>=?) ORDER BY weekday, start',
                            (t,)).fetchall()
    n = 0
    for i, name in enumerate(TEST_NAMES):
        lid = c.execute("INSERT INTO learners (student_no, name, phone, branch, status, note, created_at, created_by) VALUES (?,?,?,?,?,?,?,?)",
                        (f'TEST{i + 1:02d}', name, '', brs[i % len(brs)], 'active', '測試學員，可在「老師・校區・系統開放」一鍵刪除',
                         now_str(), TEST_BY)).lastrowid
        p = plans[i % len(plans)]
        cid = give_plan(c, lid, p['id'], start, by=TEST_BY)
        end = c.execute('SELECT end_date FROM cards WHERE id=?', (cid,)).fetchone()['end_date']
        if end and end < (today() + timedelta(days=90)).isoformat():   # 短期方案也要能試用：至少到三個月後
            c.execute('UPDATE cards SET end_date=? WHERE id=?', ((today() + timedelta(days=90)).isoformat(), cid))
        subs = {r['subject_id'] for r in c.execute('SELECT subject_id FROM plan_subjects WHERE plan_id=?', (p['id'],))}
        days, picked = set(), 0
        for co in courses_all:
            if picked >= 3:
                break
            if co['subject_id'] not in subs or co['weekday'] in days or (co['start_date'] and co['start_date'] > t):
                continue
            modes = json.loads(co['modes'] or '[]')
            if not modes:
                continue
            want = ONLINE if i % 2 else brs[i % len(brs)]
            enroll(c, lid, co['id'], want if want in modes else modes[0], 'staff', by=TEST_BY)
            days.add(co['weekday'])
            picked += 1
        c.execute('UPDATE enrollments SET created_at=? WHERE learner_id=?', (start.isoformat() + ' 10:00', lid))
        n += 1
    return n


def remove_test_learners(c):
    """刪除全部測試學員與他們的方案卡、選課、報到、請假、紀錄。回刪除人數。"""
    ids = test_learner_ids(c)
    for lid in ids:
        cards = [r['id'] for r in c.execute('SELECT id FROM cards WHERE learner_id=?', (lid,))]
        for cid in cards:
            c.execute('DELETE FROM card_subjects WHERE card_id=?', (cid,))
            c.execute('DELETE FROM card_group_pools WHERE card_id=?', (cid,))
            c.execute('DELETE FROM extension_items WHERE card_id=?', (cid,))
        for tbl in ('cards', 'enrollments', 'attendance', 'leaves', 'logs', 'old_logs', 'old_extends', 'cloud_views'):
            c.execute(f'DELETE FROM {tbl} WHERE learner_id=?', (lid,))
        c.execute('DELETE FROM learners WHERE id=?', (lid,))
    return len(ids)



def make_demo_learner(student):
    """示範帳號（給主管的分享連結）第一次打開「我的課程」時建一位示範學員：不限堂數的方案、選三門英文課，
    讓沒有真實學員資料也看得到完整畫面。狀態是 demo，不會出現在學員列表與點名單。"""
    with Tx() as c:
        if c.execute('SELECT 1 FROM learners WHERE student_id=?', (student.id,)).fetchone():
            return c.execute('SELECT * FROM learners WHERE student_id=?', (student.id,)).fetchone()
        lid = c.execute("INSERT INTO learners (name, branch, status, student_id, note, created_at, created_by) VALUES (?,?,?,?,?,?,?)",
                        ('測試帳號', '台北站前校', 'demo', student.id, '示範帳號用，不是真實學員', now_str(), '系統')).lastrowid
        p = c.execute('SELECT id FROM plans WHERE name=?', (DEMO_PLAN,)).fetchone() or c.execute('SELECT id FROM plans WHERE active=1 LIMIT 1').fetchone()
        if p:
            give_plan(c, lid, p['id'], today().replace(day=1), by='系統')
            subs = [r['subject_id'] for r in c.execute('SELECT subject_id FROM plan_subjects WHERE plan_id=?', (p['id'],))]
            picked, days = 0, set()
            for co in c.execute('SELECT * FROM courses WHERE active=1 AND (end_date IS NULL OR end_date>=?) ORDER BY start_date DESC',
                                (today().isoformat(),)).fetchall():
                if co['subject_id'] in subs and co['weekday'] not in days and (not co['start_date'] or co['start_date'] <= today().isoformat()):
                    modes = json.loads(co['modes'] or '[]')
                    enroll(c, lid, co['id'], ONLINE if ONLINE in modes else modes[0], 'student', by='系統')
                    days.add(co['weekday'])
                    picked += 1
                    if picked >= 3:
                        break
    return learner(lid)


def cards_of(lid, include_inactive=False, deleted=False):
    """學員的方案卡（新的在前），每張附上各科配額與剩餘。已刪除的一律不列；deleted=True 只列已刪除的（學員頁的「已刪除的方案」）。"""
    smap = subject_map()
    out = []
    t = today()
    auto = old_ext_days(lid)
    leaves = leave_history(lid)
    for r in q('SELECT cards.*, ' + CARD_UNTIL + ' AS until, ' + CARD_MAKEUP + ' AS makeup_auto, ' + CARD_LEVELS + ' AS levels FROM cards WHERE learner_id=?'
               + (' AND deleted_at IS NOT NULL' if deleted else ' AND deleted_at IS NULL' + ('' if include_inactive else ' AND active=1'))
               + ' ORDER BY start_date DESC, id DESC', (lid,)):
        d = dict(r)
        subs = []
        d['makeup_todo'] = bool(r['active'] and r['makeup_off'] and not r['makeup_end'] and r['end_date'] and r['makeup_auto'] > r['end_date']
                                and r['makeup_auto'] >= t.isoformat())      # 提醒工作人員設定補課日期
        d['timed'] = is_timed(r['plan_name'])
        rows = [dict(x) for x in q('SELECT * FROM card_subjects WHERE card_id=?', (r['id'],))]
        if d['timed']:      # 時間制：每一科都當成不限堂數，只累計已上堂數
            for x in rows:
                x['quota'] = None
        for s in rows:
            name = smap[s['subject_id']]['name'] if s['subject_id'] in smap else '?'
            left = None if s['quota'] is None else s['quota'] - s['used']
            subs.append(dict(subject_id=s['subject_id'], name=name, quota=s['quota'], used=s['used'], left=left, lent=bool(s['lent']),
                             sort=smap[s['subject_id']]['sort'] if s['subject_id'] in smap else 999))
        subs.sort(key=lambda x: (x['sort'], x['name']))
        d['subjects'] = [x for x in subs if not x['lent']]
        d['lent'] = [x for x in subs if x['lent'] and x['used']]
        d['leave_always'], d['leave_min'], d['leave_default'] = leave_rule(r['plan_name'], [(x['name'], x['quota']) for x in d['subjects']], card_days(r))
        d['by_time'] = bool(d['leave_always'] and (d['timed'] or exam_unlimited(r['plan_name'], [(x['name'], x['quota']) for x in d['subjects']])))      # 算時間的方案：停課補課規則不同（和 CARD_BY_TIME 同一套）
        d['stop_left'] = None      # 停課補課剩幾堂（None＝沒有停課延長）
        d['leave_ok'] = bool(d['leave_always'] or r['can_leave'])
        d['leave_cap'] = max(d['leave_min'], r['leave_max'] or d['leave_default'])      # 工作人員單獨設定的上限優先
        d['leave_used'], d['leave_wait'] = leave_days_used(r, leaves)
        # 時間制、不限堂數：上限是整張方案合計，剩幾天＝上限－已核准－待審核；堂數制（工作人員登記）的上限照舊是一次幾天
        d['leave_left'] = max(0, d['leave_cap'] - d['leave_used'] - d['leave_wait']) if d['leave_always'] else d['leave_cap']
        sd, ed = pdate(r['start_date']), pdate(r['end_date'])
        mu = pdate(r['until']) if ed else None
        d['makeup_until'] = mu.isoformat() if mu else None
        d['hide_makeup'] = bool(r['makeup_off'] and not r['makeup_end'])      # 舊系統搬來的方案先不顯示補課期間
        d['state'] = ('off' if not r['active'] else 'soon' if sd and sd > t else 'on' if not ed or ed >= t
                      else 'makeup' if mu and mu >= t else 'expired')
        d['days_left'] = (ed - t).days if ed else None
        d['auto_days'] = auto.get(r['id'], 0) if ed else 0      # 舊系統因停課自動延長、尚未判斷的天數
        d['show_end'] = (ed - timedelta(days=d['auto_days'])).isoformat() if ed else None      # 學生端顯示的結束日
        d['makeup_left'] = (mu - t).days if mu and d['state'] == 'makeup' else None
        c = conn()
        try:
            d['groups'] = group_pools(c, r, rows)
            if r['stop_from']:
                d['stop_left'] = (r['stop_n'] or 0) - stop_used(c, r)
        finally:
            c.close()
        total = sum(g['total'] for g in d['groups']) if d['groups'] else None
        used = sum(g['used'] for g in d['groups'])
        d['total_quota'] = total or 0
        d['total_used'] = used
        d['total_left'] = max(0, total - used) if total is not None else 0
        d['has_pool'] = total is not None
        c = conn()
        try:
            d['absent'], d['absent_owed'] = absence_numbers(c, r['id'])
        finally:
            c.close()
        # 不限堂數的科目另外累計（已上、缺課），不混進總堂數的算式
        free = {x['subject_id']: x['used'] or 0 for x in rows if x['quota'] is None}
        d['free_used'] = sum(free.values())
        d['free_absent'] = sum(a['deducted'] or 0 for a in q('SELECT subject_id, deducted FROM attendance WHERE card_id=? AND absent_at IS NOT NULL '
                                                             'AND cancelled_at IS NULL', (r['id'],)) if a['subject_id'] in free)
        d['pool_absent'] = d['absent'] - d['free_absent']
        d['attended'] = used - d['pool_absent']
        d['can_makeup'] = d['absent_owed'] if d['state'] in ('on', 'makeup') else 0
        d['gift'] = sum(g['gift'] for g in d['groups'])
        d['gift_used'] = sum(g['gift_used'] for g in d['groups'])
        d['gift_left'] = sum(g['gift_left'] for g in d['groups'])
        d['paid_left'] = sum(g['paid_left'] for g in d['groups'])
        d['gift_cloud'] = r['gift_cloud'] or 0
        d['gift_cloud_used'] = r['gift_cloud_used'] or 0
        d['gift_cloud_left'] = max(0, d['gift_cloud'] - d['gift_cloud_used'])
        d['unlimited'] = any(s['quota'] is None for s in d['subjects'])
        d['week_max'] = r['week_max'] if d['unlimited'] else None      # 每週最多上幾堂（只對不限堂數的科目有作用）
        if d['week_max']:
            c = conn()
            try:
                d['week_used'] = week_used(c, r['id'], t)
            finally:
                c.close()
        d['unlimited_names'] = [s['name'] for s in d['subjects'] if s['quota'] is None]
        out.append(d)
    return out


def card_left_text(cd):
    """方案還剩什麼（刪除確認、異動紀錄用）：「剩餘 6 堂、贈送雲端課剩 26 堂」。"""
    out = []
    if cd['has_pool']:
        out += [f"{g['grp'] + ' ' if len(cd['groups']) > 1 else ''}剩餘 {max(0, g['left'])} 堂" for g in cd['groups']]
    if cd['unlimited']:
        out.append('不限堂數')
    if cd['gift_cloud']:
        out.append(f"贈送雲端課剩 {cd['gift_cloud_left']} 堂")
    return '、'.join(out) or '沒有堂數'


def delete_info(cd, cards, mine):
    """刪除這張方案前要讓工作人員知道的事：剩餘堂數、已扣課的紀錄筆數、刪除後沒有方案可扣的選課。"""
    def subs(x):
        ids = {s['subject_id'] for s in x['subjects']}
        return ids | extra_ids(x['plan_name'], ids, None)
    rest = set()
    for x in cards:
        if x['id'] != cd['id'] and x['state'] in ('on', 'soon', 'makeup'):
            rest |= subs(x)
    lost = subs(cd) - rest if cd['state'] in ('on', 'soon', 'makeup') else set()
    return dict(left=card_left_text(cd),
                used=q1('SELECT COUNT(*) n FROM attendance WHERE card_id=? AND cancelled_at IS NULL', (cd['id'],))['n'],
                views=q1('SELECT COUNT(*) n FROM cloud_views WHERE card_id=?', (cd['id'],))['n'],
                courses=[co['name'] for co in mine if co['subject_id'] in lost])


def delete_card(c, lid, card_id, reason=''):
    """刪除學員的一張方案（可復原）。堂數、上課紀錄、選課都原樣保留。回方案名稱，已刪除過的回空字串。"""
    cd = next((x for x in cards_of(lid, include_inactive=True) if x['id'] == card_id), None)
    if not cd or not c.execute('UPDATE cards SET deleted_was=active, active=0, deleted_at=?, deleted_by=? WHERE id=? AND learner_id=? AND deleted_at IS NULL',
                               (now_str(), who(), card_id, lid)).rowcount:
        return ''
    log(c, lid, '方案', f"刪除方案「{cd['plan_name']}」（{cd['start_date']}～{cd['end_date'] or '不限'}，{card_left_text(cd)}）" + (f'（原因：{reason}）' if reason else ''))
    return cd['plan_name']


def restore_card(c, lid, card_id, reason=''):
    """復原已刪除的方案，回到刪除前的使用中／停用狀態。回方案名稱，沒有刪除的回空字串。"""
    r = c.execute('SELECT * FROM cards WHERE id=? AND learner_id=? AND deleted_at IS NOT NULL', (card_id, lid)).fetchone()
    if not r:
        return ''
    c.execute("UPDATE cards SET active=COALESCE(deleted_was,1), deleted_at=NULL, deleted_by='', deleted_was=NULL WHERE id=?", (card_id,))
    log(c, lid, '方案', f"復原已刪除的方案「{r['plan_name']}」（{r['deleted_by']} 於 {r['deleted_at']} 刪除）")
    return r['plan_name']


# 舊系統（BrainBox）自動延長的期限（2026-12-28 使用者要求「學生端顯示的期限全部用回最一開始買課程設定的那個，然後有被影響到的紀錄
# 都在停課影響那邊列出來，方便之後判斷延期」）：old_extends 一筆＝舊系統的一次期限調整。
# cards.end_date 維持延長後的日期（報到、選課照它），學生端顯示的是扣掉「停課自動延長、待處理」天數的日期。
OLD_EXT_KINDS = {'auto': '停課自動延長', 'stop': '停課・人工延長', 'leave': '請假延長', 'manual': '其他人工調整'}
OLD_EXT_JUDGE = ('auto', 'stop')      # 可以判斷延期的；請假、其他人工調整只列出來，不改
OLD_EXT_MAX = 60      # 一筆最多同意幾天、幾堂（避免打錯）
OLD_EXT_STATUS = {'pending': '待處理', 'extended': '同意延期', 'waived': '不延期'}


def old_ext_days(lid):
    """{方案卡 id: 停課自動延長、還沒判斷的天數}"""
    return {r['card_id']: r['n'] for r in q("SELECT card_id, SUM(days) AS n FROM old_extends WHERE learner_id=? AND kind='auto' AND status='pending' GROUP BY card_id", (lid,))}


def student_cards(lid):
    """學生看得到的方案卡：期限顯示停課自動延長以前的日期。只換顯示，能不能報到、選課、請假照實際的結束日（real_state）。"""
    out = cards_of(lid)
    for d in out:
        d['real_state'] = d['state']
        if d['auto_days']:
            d['end_date'] = d['show_end']
            d['days_left'] = (pdate(d['show_end']) - today()).days
            if d['makeup_until'] and not d['makeup_end']:      # 自動算的補課期限也不能露出延長後的日期
                d['makeup_until'] = (pdate(d['makeup_until']) - timedelta(days=d['auto_days'])).isoformat()
            if d['state'] == 'on' and d['days_left'] < 0:      # 顯示的期限已過、實際還能上課：標「仍可上課」
                d['state'], d['hide_makeup'] = 'makeup', True
    return out


def old_ext_label(r):
    if r['status'] != 'extended' or (r['ok_days'] is None and r['ok_n'] is None):
        return OLD_EXT_STATUS[r['status']]
    n = r['days'] if r['ok_days'] is None else r['ok_days']
    return '同意 ' + '、'.join(([f'{n} 天'] if n or not r['ok_n'] else []) + ([f"{r['ok_n']} 堂"] if r['ok_n'] is not None else []))


def old_ext_weeks(row, aff):
    """要補課的週：停課那幾天裡，有任一門課當月出席滿 STOP_MIN_MONTHLY 次的那幾天各在哪一週（{週一的日期}）。
    None＝查不到課（或紀錄沒有日期、只有其他語言的課），由工作人員判斷。"""
    if not aff['courses']:
        return None
    return {week_of(x['day']) for x in aff['courses'] if x['month_n'] >= STOP_MIN_MONTHLY}


def old_ext_when(row, aff):
    """停課日期的寫法：10/24～10/26；不是今年的加年份。紀錄沒有停課日的寫舊系統調整的日期。"""
    ds = [date.fromisoformat(d) for d in aff['days']] or [pdate(row['stop_date'] or (row['at'] or '')[:10])]
    if not ds[0]:
        return ''
    f = lambda d: (f'{d.year}/' if d.year != today().year else '') + f'{d.month}/{d.day}'
    return f(ds[0]) + (f'～{f(ds[-1])}' if len(ds) > 1 else '')


def old_ext_affected(rows):
    """停課造成的延長（auto、stop）各加上 aff：推算那幾天受影響的是哪些課（2026-12-30 使用者要求「這種的要顯示哪堂課」）。只供顯示。"""
    rows = [dict(r) for r in rows]
    judge = [r for r in rows if r['kind'] in OLD_EXT_JUDGE]
    if judge:
        import old_ext_courses
        c = conn()
        try:
            f = old_ext_courses.Finder(c, [r['learner_id'] for r in judge])
            for r in judge:
                r['aff'] = f.row(c, r)
                r['weeks'] = old_ext_weeks(r, r['aff'])
                r['when'] = old_ext_when(r, r['aff'])
        finally:
            c.close()
    return rows


def old_ext_plan(judge, by_time):
    """一張方案的停課延長各筆建議補多少（2026-12-30 使用者要求「補課是補堂數加天數」，和新系統停課同一套）：
    每停課一週延 STOP_WEEK_DAYS 天，算時間的方案那段期間可上幾堂＝符合的每門課一次扣幾堂相加；堂數制停課沒有扣堂，堂數本來就還在。
    同一週停好幾天，天數只補一次（日期早的那筆算，已同意過的優先）；堂數依停掉的課算，同一堂課不重複。
    keep＝天數已由同一週的另一筆補過、這筆只補堂數。"""
    given, had = set(), set()
    units = lambda r: {(x['id'] or x['name'], x['day']): x['deduct'] for x in r['aff']['courses'] if x['month_n'] >= STOP_MIN_MONTHLY}
    for r in judge:
        if r['status'] == 'extended':
            given |= r['weeks'] or set()
            had |= set(units(r))
    for r in sorted(judge, key=lambda x: (x['stop_date'] or x['at'] or '', x['id'])):
        r['same_week'] = False
        if r['weeks'] is None:
            r['suggest'], n, les = None, 1, r['aff']['unit']
        else:
            new = r['weeks'] - given if r['status'] == 'pending' else r['weeks']
            r['same_week'] = bool(r['weeks'] and not new)
            given |= new
            n = len(new)
            r['suggest'] = n * STOP_WEEK_DAYS
            les = sum(v for k, v in units(r).items() if r['status'] != 'pending' or k not in had)
            had |= set(units(r))
        r['suggest_n'] = les if by_time else None
        r['keep'] = bool(by_time and r['same_week'] and les)
        # ＋－一開始的數字：待處理的照建議（查不到課的先帶一週），處理過的照當時的判斷
        r['step'], r['step_n'] = n * STOP_WEEK_DAYS, r['suggest_n']
        if r['status'] == 'waived':
            r['step'], r['step_n'] = 0, 0 if by_time else None
        elif r['status'] == 'extended':
            r['step'] = r['days'] if r['ok_days'] is None else r['ok_days']
            r['step_n'] = (r['ok_n'] or 0) if by_time else None


def old_ext_groups(lid, cards):
    """學員頁：舊系統的期限調整依方案分組。judge＝停課造成、可以判斷延期的；others＝請假與其他人工調整。"""
    rows = q('SELECT * FROM old_extends WHERE learner_id=? ORDER BY stop_date DESC, at DESC, id DESC', (lid,))
    rows = old_ext_affected(rows)
    out = []
    for cd in cards:
        mine = [dict(r, kind_name=OLD_EXT_KINDS[r['kind']], label=old_ext_label(r), cut=old_ext_cut(r['status'], r['days'], r['ok_days'])) for r in rows if r['card_id'] == cd['id']]
        if mine:
            judge = [r for r in mine if r['kind'] in OLD_EXT_JUDGE]
            old_ext_plan(judge, cd['by_time'])
            out.append(dict(card=cd, judge=judge, others=[r for r in mine if r['kind'] not in OLD_EXT_JUDGE],
                            pending=sum(1 for r in judge if r['status'] == 'pending')))
    return out


def old_ext_cut(status, days, ok_days=None):
    """這一筆判斷後從方案結束日扣回幾天：不延期＝全部，同意的天數和舊系統不同＝差幾天（負的＝再往後延），其他＝0。"""
    return days if status == 'waived' else days - ok_days if status == 'extended' and ok_days is not None else 0


def old_ext_pick(row, status, value=None, lessons=None, timed=False, keep=False):
    """工作人員按下的判斷 → (status, ok_days, ok_n)。天數、堂數都可以用＋－調整（2026-12-30 使用者要求）：
    天數調到 0 就是不延期，和舊系統延的天數一樣、沒有填就是 ok_days 空白。ok_n＝延長期間可上幾堂，只有算時間的方案有。
    keep＝同一週的天數已由另一筆補過：0 天但有堂數時算同意（只補堂數）。"""
    num = lambda v: min(int(v), OLD_EXT_MAX) if str(v or '').strip().isdigit() else None
    n = num(value)
    if status != 'extended' or row['days'] < 1:
        return status, None, None
    if n == 0:
        return ('extended', 0, num(lessons)) if keep and timed and num(lessons) else ('waived', None, None)
    return status, None if n is None or n == row['days'] else n, num(lessons) if timed else None


def old_ext_set(c, row, status, note='', ok_days=None, ok_n=None):
    """把一筆停課延長標成 pending／extended／waived，方案結束日跟著同意的天數調整，改回來時還原。原天數 days 不改。
    算時間的方案（ok_n 有值）：同意的那幾天算停課補課期間（stop_from 之後），只能上補的堂數，和 stop_extend 同一個做法。回天數的變動。"""
    delta = old_ext_cut(row['status'], row['days'], row['ok_days']) - old_ext_cut(status, row['days'], ok_days)
    # 這一筆占補課期間幾天、幾堂（沒有設定堂數的不算）
    part = lambda st, d, n: (row['days'] if d is None else d, n) if st == 'extended' and n is not None else (0, 0)
    (d0, n0), (d1, n1) = part(row['status'], row['ok_days'], row['ok_n']), part(status, ok_days, ok_n)
    card = c.execute('SELECT end_date, stop_from, stop_n FROM cards WHERE id=?', (row['card_id'],)).fetchone()
    if delta:
        shift_card_end(c, row['card_id'], delta)
    if card['end_date'] and (d0, n0) != (d1, n1):
        gap = (pdate(card['end_date']) - pdate(card['stop_from'])).days if card['stop_from'] else 0
        gap = max(0, gap + d1 - d0)
        end = pdate(c.execute('SELECT end_date FROM cards WHERE id=?', (row['card_id'],)).fetchone()['end_date'])
        c.execute('UPDATE cards SET stop_from=?, stop_n=? WHERE id=?', ((end - timedelta(days=gap)).isoformat() if gap else None,
                                                                      max(0, (card['stop_n'] or 0) + n1 - n0), row['card_id']))
    done = status != 'pending'
    c.execute('UPDATE old_extends SET status=?, ok_days=?, ok_n=?, note=?, done_by=?, done_at=? WHERE id=?',
              (status, ok_days, ok_n, note, who() if done else '', now_str() if done else None, row['id']))
    return delta


def old_ext_settle(c, card_id):
    """工作人員直接指定了方案結束日：待處理的停課延長視為已判斷，學生端就顯示指定的那個日期。"""
    c.execute("UPDATE old_extends SET status='extended', note='已直接修改方案結束日', done_by=?, done_at=? WHERE card_id=? AND kind='auto' AND status='pending'",
              (who(), now_str(), card_id))


# 清單依狀態分區（2026-12-31 使用者要求「每種狀態都分開列出來」），照這個順序列
OLD_EXT_SECS = [('over', '學生端期限已過，仍可上課'), ('soon', f'{STOP_DUE_DAYS} 天內到期'), ('later', '尚未到期'), ('zero', '剩餘 0 堂'),
                ('ended', '方案已結束或停用'), ('extended', '已同意延期'), ('waived', '不延期')]


def used_up_cards(ids):
    """這些方案卡裡堂數已經用完的 id：每一科都有限堂數、各語言（含贈課）都剩 0 堂，也沒有剩餘的贈送雲端課。
    不限堂數、時間制的沒有剩餘堂數可看，不算用完。"""
    out = set()
    c = conn()
    try:
        for cid in ids:
            card = c.execute('SELECT * FROM cards WHERE id=?', (cid,)).fetchone()
            subs = c.execute('SELECT * FROM card_subjects WHERE card_id=?', (cid,)).fetchall()
            if any(x['quota'] is None and not x['lent'] for x in subs) or (card['gift_cloud'] or 0) > (card['gift_cloud_used'] or 0):
                continue
            pools = group_pools(c, card, subs)
            if pools and all(g['left'] <= 0 for g in pools):
                out.add(cid)
    finally:
        c.close()
    return out


def old_ext_list(kind='auto', status='pending', s='', branch=''):
    """「停課影響紀錄 → 舊系統延長」清單：一張方案一列，快到期的在前、已停用或已過期的在後。
    sec＝這張方案屬於哪一種狀態（OLD_EXT_SECS，一張只屬於一種）。"""
    t = today()
    auto = {r['card_id']: r['n'] for r in q("SELECT card_id, SUM(days) AS n FROM old_extends WHERE kind='auto' AND status='pending' GROUP BY card_id")}
    by = {}
    for r in q('SELECT x.*, cards.plan_name, cards.end_date, cards.active, ' + CARD_UNTIL + ' AS until, l.name, l.student_no, l.branch, l.status AS lstatus '
               'FROM old_extends x JOIN cards ON cards.id=x.card_id JOIN learners l ON l.id=x.learner_id '
               "WHERE x.kind=? AND cards.deleted_at IS NULL AND l.status<>'demo' AND (l.name LIKE ? OR l.student_no LIKE ?) ORDER BY x.stop_date, x.id", (kind, f'%{s}%', f'%{s}%')):
        if (branch and r['branch'] != branch) or (kind in OLD_EXT_JUDGE and status and r['status'] != status) or not learner_ok(dict(r, id=r['learner_id'])):
            continue
        by.setdefault(r['card_id'], []).append(r)
    gone = used_up_cards(by) if kind in OLD_EXT_JUDGE else ()
    out = []
    for cid, rows in by.items():
        r, ed = rows[0], pdate(rows[0]['end_date'])
        show = ed - timedelta(days=auto.get(cid, 0)) if ed else None
        live = bool(r['active'] and (not ed or r['until'] >= t.isoformat()))
        left = (show - t).days if show else None
        st = {x['status'] for x in rows}
        sec = (('extended' if 'extended' in st else 'waived') if 'pending' not in st else 'ended' if not live else 'zero' if cid in gone
               else 'later' if left is None or left > STOP_DUE_DAYS else 'soon' if left >= 0 else 'over')
        out.append(dict(lid=r['learner_id'], name=r['name'], student_no=r['student_no'], branch=r['branch'], plan=r['plan_name'], live=live, left=left, sec=sec,
                        show_end=show.isoformat() if show else '', end_date=r['end_date'] or '', days=sum(x['days'] for x in rows), rows=rows,
                        pending=any(x['status'] == 'pending' for x in rows),
                        due=bool(live and left is not None and left <= STOP_DUE_DAYS and any(x['status'] == 'pending' for x in rows))))
    out.sort(key=lambda x: (not x['live'], x['left'] if x['left'] is not None else 99999, x['name']))
    return out


def _grp_map(c):
    return {r['id']: (r['grp'] or '') for r in c.execute('SELECT id, grp FROM subjects')}


def group_pools(c, card, subs=None):
    """方案卡依語言分開的堂數池（2026-12-16 使用者要求合併方案如「TE全方位192堂+JPN5-N3」英文、日文分開算）：
    同一張方案裡同一語言（科目分類：英文、日文、韓文、雲端）的科目共用該語言的堂數，不同語言不互相借用。
    回 [{grp, total, used, left}]（只列有限堂數的語言）。只有一種語言時工作人員調整過的總堂數存在 cards.pool，
    多種語言時各語言的調整存在 card_group_pools。"""
    if is_timed(card['plan_name']):
        return []      # 時間制（雙語密集班）沒有堂數池
    if subs is None:
        subs = c.execute('SELECT * FROM card_subjects WHERE card_id=?', (card['id'],)).fetchall()
    gmap = _grp_map(c)
    groups = {}
    for x in subs:
        if x['quota'] is None:
            continue
        g = groups.setdefault(gmap.get(x['subject_id'], ''), dict(quota=0, used=0))
        g['quota'] += x['quota'] or 0
        g['used'] += x['used'] or 0
    if not groups:
        return []
    over = {}
    if len(groups) == 1:
        pool = card['pool'] if 'pool' in card.keys() else None
        if pool is not None:
            over[next(iter(groups))] = pool
    else:
        over = {r['grp']: r['total'] for r in c.execute('SELECT grp, total FROM card_group_pools WHERE card_id=?', (card['id'],))}
    order = {'英文': 0, '日文': 1, '韓文': 2, '雲端': 9}
    gkey = gift_group(card, groups)
    gift = (card['gift'] or 0) if 'gift' in card.keys() else 0
    out = []
    for grp, g in sorted(groups.items(), key=lambda kv: (order.get(kv[0], 5), kv[0])):
        total = over[grp] if over.get(grp) is not None else g['quota']
        gf = gift if grp == gkey else 0
        # 先扣付費堂、贈課最後用（2026-12-21 使用者決定）：已上的堂數先算在付費堂，超過付費堂數的部分才算用掉贈課
        paid = max(0, total)
        gift_used = min(gf, max(0, g['used'] - paid))
        out.append(dict(grp=grp or '其他', key=grp, total=total + gf, used=g['used'], left=total + gf - g['used'], gift=gf,
                        paid=paid, paid_used=min(g['used'], paid), paid_left=max(0, paid - g['used']),
                        gift_used=gift_used, gift_left=gf - gift_used))
    return out


def gift_group(card, groups):
    """一般贈課加在哪個語言的堂數池：gift_grp 有指定且方案有那個語言就用它，否則用第一個語言（英文、日文、韓文的順序）。"""
    keys = list(groups)
    if not keys:
        return None
    want = card['gift_grp'] if 'gift_grp' in card.keys() else ''
    if want in keys:
        return want
    order = {'英文': 0, '日文': 1, '韓文': 2, '雲端': 9}
    return sorted(keys, key=lambda k: (order.get(k, 5), k))[0]


def set_group_total(c, card, grp, total):
    """工作人員調整某語言（或單一語言方案的整張卡）的總堂數。"""
    gs = group_pools(c, card)
    gf = next((g['gift'] for g in gs if g['key'] == grp), 0) if len(gs) > 1 else sum(g['gift'] for g in gs)
    total -= gf   # 存的是不含贈課的堂數，贈課另外加
    if len(gs) <= 1:
        c.execute('UPDATE cards SET pool=? WHERE id=?', (total, card['id']))
    else:
        c.execute('INSERT OR REPLACE INTO card_group_pools (card_id, grp, total) VALUES (?,?,?)', (card['id'], grp, total))


def pool_numbers(card, subs, c=None):
    """方案卡的總堂數：回 (總堂數, 已用)＝各語言堂數池加總。總堂數 None＝這張卡沒有限堂數的科目（全部不限）。"""
    own = c is None
    c = c or conn()
    try:
        gs = group_pools(c, card, subs)
    finally:
        if own:
            c.close()
    if not gs:
        return None, 0
    return sum(g['total'] for g in gs), sum(g['used'] for g in gs)


def pool_left(c, card_id, subject_id=None):
    """某張方案卡剩幾堂（None＝不限）。給 subject_id 時看那一科所屬語言的堂數池（合併方案英文、日文分開算）。"""
    card = c.execute('SELECT * FROM cards WHERE id=?', (card_id,)).fetchone()
    gs = group_pools(c, card)
    if not gs:
        return None
    if subject_id is not None:
        grp = _grp_map(c).get(subject_id, '')
        g = next((x for x in gs if x['key'] == grp), None)
        if g is not None:
            return g['left']
        if len(gs) == 1:
            return gs[0]['left']
        return 0
    return sum(g['left'] for g in gs)


def subject_level(sub):
    """日文、韓文科目的級數順序（2026-12-16 使用者要求「日韓文買高級數的課可以選低級數的課」）。
    回 (語言, 順序) 或 None；順序越大越高級：發音 0；日文 N5 初級一 11、初級二 12、N4 進階一 21、進階二 22、N3 30、N2 40、N1 50；韓文 n 級 n×10。"""
    if not sub:
        return None
    name, grp = sub['name'] or '', sub['grp'] or ''
    if grp == '日文' or name.startswith('日語'):
        if '發音' in name:
            return ('日文', 0)
        m = re.search(r'N([1-5])', name)
        if m:
            return ('日文', (6 - int(m.group(1))) * 10 + (2 if '二' in name else 1 if '一' in name else 0))
    if grp == '韓文' or name.startswith('韓'):
        if '發音' in name:
            return ('韓文', 0)
        m = re.search(r'([1-6])\s*級', name)
        if m:
            return ('韓文', int(m.group(1)) * 10)
    return None


def lower_level_ids(subject_ids, smap=None):
    """方案含的日韓文科目 → 同一語言中級數更低、方案沒有列的科目（買高級數可以上低級數的課）。"""
    smap = smap or subject_map()
    top = {}
    for sid in subject_ids:
        lv = subject_level(smap.get(sid))
        if lv:
            top[lv[0]] = max(top.get(lv[0], -1), lv[1])
    out = set()
    for sid, sub in smap.items():
        lv = subject_level(sub)
        if lv and sid not in subject_ids and lv[0] in top and lv[1] < top[lv[0]]:
            out.add(sid)
    return out


def is_exam_english(sub):
    """雅思、托福這兩種英文科目：要方案本身有列才能上，不在英文互選範圍。"""
    return bool(sub) and bool(re.search(r'IELTS|TOEFL|雅思|托福', sub['name'] or '', re.I))


# 方案名稱：雅思／托福保證班這類不算英文多益方案；名稱同時有 TE、多益的（例如「TE全方位192堂+IELTS一期」）仍然算
_EXAM_PLAN = re.compile(r'IELTS|TOEFL|雅思|托福|(?<![A-Z])TF(?![A-Z])', re.I)
_TOEIC_PLAN = re.compile(r'TOEIC|多益|(?<![A-Z])TE(?![A-Z])', re.I)


def english_ids(plan_name, subject_ids, smap=None):
    """英文多益方案可以互選的其他英文科目（2026-12-24 使用者要求「買英文多益方案的學生，除了雅思托福，英文相關課程都可以互選」）：
    方案有一般英文科目、又不是雅思／托福方案時，回全部英文科目中方案沒有列的（不含雅思、托福）。"""
    smap = smap or subject_map()
    general = {sid for sid, sub in smap.items() if (sub['grp'] or '') == '英文' and not is_exam_english(sub)}
    if not general & set(subject_ids):
        return set()
    name = plan_name or ''
    if _EXAM_PLAN.search(name) and not _TOEIC_PLAN.search(name):
        return set()
    return general - set(subject_ids)


def extra_ids(plan_name, subject_ids, smap=None):
    """方案沒有列、但也可以上的科目：日韓文往下的級數（不能往上選）＋英文多益方案互選的英文科目。"""
    smap = smap or subject_map()
    return lower_level_ids(subject_ids, smap) | english_ids(plan_name, subject_ids, smap)


def covering_quota(c, card_id, subject_id, smap=None):
    """某張卡沒有列這一科、但用「買了更高級數」或「英文多益方案互選」涵蓋時，回 (True, 涵蓋科目的 quota)；沒涵蓋回 (False, None)。"""
    smap = smap or subject_map()
    if (smap[subject_id]['grp'] if subject_id in smap else '') == '英文':
        rows = c.execute('SELECT subject_id, quota FROM card_subjects WHERE card_id=? AND COALESCE(lent,0)=0', (card_id,)).fetchall()
        name = c.execute('SELECT plan_name FROM cards WHERE id=?', (card_id,)).fetchone()['plan_name']
        if subject_id not in english_ids(name, {r['subject_id'] for r in rows}, smap):
            return False, None
        qs = [r['quota'] for r in rows if (smap[r['subject_id']]['grp'] if r['subject_id'] in smap else '') == '英文'
              and not is_exam_english(smap[r['subject_id']])]
        # 方案的英文科目全部不限才算不限；有限堂數的就從英文堂數扣
        return True, next((x for x in qs if x is not None), None)
    lv = subject_level(smap.get(subject_id))
    if not lv:
        return False, None
    best = None
    for r in c.execute('SELECT subject_id, quota FROM card_subjects WHERE card_id=? AND COALESCE(lent,0)=0', (card_id,)):
        o = subject_level(smap.get(r['subject_id']))
        if o and o[0] == lv[0] and o[1] > lv[1] and (best is None or o[1] > best[0]):
            best = (o[1], r['quota'])
    return (True, best[1]) if best else (False, None)


def stop_used(c, card):
    """算時間的方案在停課延長期間（stop_from 之後）已經上了幾堂（含缺課）。"""
    return c.execute('SELECT COALESCE(SUM(deducted),0) n FROM attendance WHERE card_id=? AND day>? AND cancelled_at IS NULL',
                     (card['id'], card['stop_from'])).fetchone()['n']


def stop_left(c, card_id, day):
    """這一天是不是在停課延長期間：是就回還可以上幾堂，不是回 None（照舊不限堂數）。"""
    card = c.execute('SELECT id, stop_from, stop_n FROM cards WHERE id=?', (card_id,)).fetchone()
    if not card or not card['stop_from'] or day.isoformat() <= card['stop_from']:
        return None
    return max(0, (card['stop_n'] or 0) - stop_used(c, card))


def week_used(c, card_id, day):
    """這張方案在 day 那一週（週一～週日）不限堂數的科目已經上了幾堂（含缺課，不含取消的；有限堂數的科目不算）。"""
    mon = day - timedelta(days=day.weekday())
    timed = is_timed(c.execute('SELECT plan_name FROM cards WHERE id=?', (card_id,)).fetchone()['plan_name'])
    return c.execute('SELECT COALESCE(SUM(a.deducted),0) n FROM attendance a WHERE a.card_id=? AND a.day BETWEEN ? AND ? AND a.cancelled_at IS NULL '
                     'AND a.makeup_of IS NULL'      # 缺課那一堂已算在該週，補看不再占每週堂數
                     + ('' if timed else ' AND NOT EXISTS (SELECT 1 FROM card_subjects cs WHERE cs.card_id=a.card_id AND cs.subject_id=a.subject_id '
                                         'AND cs.quota IS NOT NULL AND COALESCE(cs.lent,0)=0)'),
                     (card_id, mon.isoformat(), (mon + timedelta(days=6)).isoformat())).fetchone()['n']


def week_left(c, card_id, day):
    """不限堂數、時間制的方案，day 那一週還可以上幾堂；沒有設定每週堂數回 None
    （2026-12-28 使用者要求「不限堂數或時間制的 員工可以設定一個禮拜上幾堂」）。"""
    r = c.execute('SELECT week_max FROM cards WHERE id=?', (card_id,)).fetchone()
    return max(0, r['week_max'] - week_used(c, card_id, day)) if r and r['week_max'] else None


def deduct_note(c, card_id, day, subject_id, sid, n, gift_n, free):
    """報到、缺課的學員紀錄怎麼寫扣堂（在寫入出席之後呼叫）。不限堂數只寫「不限堂數」，不寫扣幾堂；
    停課延長期間能上的堂數是固定的，照常寫扣幾堂、剩幾堂。"""
    left = stop_left(c, card_id, day) if free else None
    wk = week_left(c, card_id, day) if free else None
    week = '' if wk is None else f'該週還可上 {wk} 堂'
    if free and left is None:
        return '，不限堂數' + (f'（{week}）' if week else '')
    return (f'，扣 {n} 堂' + ('（' + level_note(c, subject_id, sid) + '）' if sid != subject_id else '')
            + (f'（停課補課，剩 {left} 堂' + (f'，{week}' if week else '') + '）' if free else gift_note(n, gift_n)))


def begins_on(lid, subject_id, day=None):
    """已簽約、方案還沒開始（等課中）的學員：這一科的方案從哪天開始；已經開始或沒有這一科的方案回 None。
    簽完約就能先選課（2026-12-29 使用者要求），開始日以前的課不能算他的。"""
    d = (day or today()).isoformat()
    cards, smap = {}, None
    for r in q('SELECT cards.id, cards.plan_name, cards.start_date, cs.subject_id FROM cards JOIN card_subjects cs ON cs.card_id=cards.id '
               'WHERE COALESCE(cs.lent,0)=0 AND cards.learner_id=? AND cards.active=1 AND (cards.end_date IS NULL OR ' + CARD_UNTIL + '>=?)', (lid, d)):
        cards.setdefault((r['id'], r['plan_name'], r['start_date'] or ''), set()).add(r['subject_id'])
    starts = [s for (_id, name, s), ids in cards.items() if subject_id in ids or subject_id in extra_ids(name, ids, smap)]
    return pdate(min(starts)) if starts and min(starts) > d else None


# 日文、韓文的扣堂級數順序（2026-12-29 使用者要求「買韓文 123 級的學生，1 級快上完還想回去上，優先扣 2 級，也就是級數比較低的課程」）：
# 上某一級的課先扣同一級，同級用完才扣更高的級數、從最接近的開始（1 → 2 → 3）；只能往下上課，低級數的堂數不能上高級數的課。
# 同一張方案裡的各級、分開買的各張方案都照這個順序；報到、缺課、雲端補課、雲端課程共用。
LEVEL_LAST = 999      # 各級都用完但方案總堂數還有（贈課、工作人員加過堂數、舊紀錄）：排最後，記在原本那一級


def level_options(c, card_id, subject_id, smap=None):
    """這張方案卡可以拿來上 subject_id 的級數，由近到遠：[(級數, 科目id, 該級剩幾堂或 None＝不限)]。不是日韓文、或沒有同級以上的科目回 []。"""
    smap = smap or subject_map()
    lv = subject_level(smap.get(subject_id))
    if not lv:
        return []
    timed = is_timed(c.execute('SELECT plan_name FROM cards WHERE id=?', (card_id,)).fetchone()['plan_name'])
    out = []
    for r in c.execute('SELECT subject_id, quota, used FROM card_subjects WHERE card_id=? AND COALESCE(lent,0)=0', (card_id,)):
        o = subject_level(smap.get(r['subject_id']))
        if o and o[0] == lv[0] and o[1] >= lv[1]:
            out.append((o[1], r['subject_id'], None if timed or r['quota'] is None else r['quota'] - (r['used'] or 0)))
    return sorted(out, key=lambda x: (x[0], x[1] != subject_id))


def level_pick(c, card_id, subject_id, need, smap=None):
    """這張方案卡現在上 subject_id 會扣哪一級：(順序, 科目id, 不限?)；堂數不夠回 None。"""
    opts = level_options(c, card_id, subject_id, smap)
    pool = pool_left(c, card_id, opts[0][1]) if opts else None
    for order, sid, left in opts:
        if left is None:
            return order, sid, True
        if left >= (need or 0) and pool is not None and pool >= (need or 0):
            return order, sid, False
    if opts and pool is not None and pool >= (need or 0):
        return LEVEL_LAST + opts[0][0], opts[0][1], False
    return None


def charge_subject(c, card_id, subject_id, need):
    """實際要記在方案的哪一科：日韓文照級數順序，其他科目就是課程那一科。"""
    x = level_pick(c, card_id, subject_id, need)
    return x[1] if x else subject_id


def level_note(c, subject_id, charged):
    """扣的不是課程那一級時，寫出扣的是哪一級。"""
    if not charged or charged == subject_id:
        return ''
    r = c.execute('SELECT name FROM subjects WHERE id=?', (charged,)).fetchone()
    return f"扣{r['name']}的堂數" if r else ''


def usable_card(c, lid, subject_id, day, need, weekly=True):
    """報到要扣哪一張卡。同一張方案卡的科目共用該方案的總堂數，**不同方案不互相借用**
    （2026-12-16 使用者更正「方案不能共用堂數」，取代 12-15 的跨方案共用）：
    ①要有一張當天有效的方案含這一科；該科在那張方案不限堂數 → 不會被堂數擋下（報到照樣記已上堂數，見 charge）。
    ②只扣含這一科的方案（先到期的先）；那些方案的堂數都不夠時擋下。日韓文先扣同級、再扣最接近的較高級數（level_pick），同一級才比到期日。回 (card_id, 不限?) 或 (None, 原因)。
    ③不限堂數的方案有設定每週堂數時，那一週上滿就擋下；weekly=False 不看每週堂數（看雲端課程）。"""
    d = day.isoformat()
    rows = c.execute('SELECT cards.id, cards.plan_name, cards.end_date, cs.quota FROM cards JOIN card_subjects cs ON cs.card_id=cards.id '
                     'WHERE cards.learner_id=? AND cards.active=1 AND cs.subject_id=? AND COALESCE(cs.lent,0)=0 AND cards.start_date<=? '
                     'AND (cards.end_date IS NULL OR ' + CARD_UNTIL + '>=?) ORDER BY cards.end_date IS NULL, cards.end_date',
                     (lid, subject_id, d, d)).fetchall()
    rows = [dict(r) for r in rows]
    smap = subject_map()
    level = subject_level(smap.get(subject_id))
    if not rows or level or (smap[subject_id]['grp'] if subject_id in smap else '') == '英文':
        # 日韓文：方案有更高級數的科目，也可以上低級數的課，從那張方案扣；英文多益方案：英文科目互選
        for r in c.execute('SELECT id, plan_name, end_date FROM cards WHERE learner_id=? AND active=1 AND start_date<=? '
                           'AND (end_date IS NULL OR ' + CARD_UNTIL + '>=?) ORDER BY end_date IS NULL, end_date', (lid, d, d)).fetchall():
            ok, quota = covering_quota(c, r['id'], subject_id, smap)
            if ok and not any(x['id'] == r['id'] for x in rows):
                rows.append(dict(id=r['id'], plan_name=r['plan_name'], end_date=r['end_date'], quota=quota))
    if not rows:
        first = begins_on(lid, subject_id, day)
        return None, f'方案 {first.month}/{first.day} 才開始' if first else '沒有含這一科的有效方案'
    full = ''
    if level:
        picks = {r['id']: level_pick(c, r['id'], subject_id, need, smap) for r in rows}
        rows = [r for r in rows if picks[r['id']]]
        rows.sort(key=lambda r: (picks[r['id']][0], not picks[r['id']][2], r['end_date'] is None, r['end_date'] or ''))
        for r in rows:
            r['quota'] = None if picks[r['id']][2] else 0
    for r in rows:
        if r['quota'] is None or is_timed(r['plan_name']):
            left = stop_left(c, r['id'], day)      # 停課延長期間只能上補課的堂數
            wk = week_left(c, r['id'], day) if weekly else None
            if left is not None and left < (need or 0):
                full = '停課補課堂數不足'
            elif wk is not None and wk < (need or 0):
                full = f"已達每週 {c.execute('SELECT week_max FROM cards WHERE id=?', (r['id'],)).fetchone()['week_max']} 堂上限"
            else:
                return r['id'], True
        elif level:
            return r['id'], False
    if level:
        return None, full or '堂數不足'
    cid = pool_card(c, lid, day, need, [r['id'] for r in rows], subject_id)
    return (cid, False) if cid else (None, full or '堂數不足')


def pool_card(c, lid, day, need, prefer=(), subject_id=None):
    """prefer（含該科目的方案卡）裡第一張（該科所屬語言的）堂數還夠 need 堂的。不會改扣學員的其他方案。沒有回 None。"""
    for cid in prefer:
        left = pool_left(c, cid, subject_id)
        if left is not None and left >= need:
            return cid
    return None


def gift_part(c, card_id, subject_id, n):
    """這次要扣的 n 堂裡有幾堂會用到贈課（先扣付費堂，付費堂不夠才用贈課）。"""
    card = c.execute('SELECT * FROM cards WHERE id=?', (card_id,)).fetchone()
    gs = group_pools(c, card) if card else []
    grp = _grp_map(c).get(subject_id, '')
    g = next((x for x in gs if x['key'] == grp), gs[0] if len(gs) == 1 else None)
    if not g or not g['gift']:
        return 0
    return min(n, max(0, n - g['paid_left']), g['gift_left'])


def _lent_as(c, card_id, subject_id, unlimited):
    """方案外科目（lent）的紀錄跟著方案現在是不限或限堂數：改變時把以前的已上堂數移出／移入總堂數，剩餘堂數不變。"""
    r = c.execute('SELECT * FROM card_subjects WHERE card_id=? AND subject_id=? AND lent=1', (card_id, subject_id)).fetchone()
    if not r or (r['quota'] is None) == unlimited:
        return
    grp = _grp_map(c).get(subject_id, '')
    pool = lambda: next((g for g in group_pools(c, c.execute('SELECT * FROM cards WHERE id=?', (card_id,)).fetchone()) if g['key'] == grp), None)
    before = pool()
    c.execute('UPDATE card_subjects SET quota=? WHERE card_id=? AND subject_id=?', (None if unlimited else 0, card_id, subject_id))
    if before and pool():
        card = c.execute('SELECT * FROM cards WHERE id=?', (card_id,)).fetchone()
        set_group_total(c, card, grp, before['total'] + (-1 if unlimited else 1) * (r['used'] or 0))


def charge(c, card_id, subject_id, n, unlimited=False):
    """從某張方案卡扣 n 堂、記在某一科；那張卡沒有這一科（扣的是共用的總堂數）時記成 lent。
    unlimited＝不限堂數的科目：只累計已上堂數，不動總堂數與贈課（2026-12-24 使用者要求不限堂數也要有出席紀錄、可以扣堂）。
    回這次扣掉的贈課堂數（先扣付費堂、贈課最後用）。"""
    _lent_as(c, card_id, subject_id, unlimited)
    gift_n = 0 if unlimited else gift_part(c, card_id, subject_id, n)
    if c.execute('SELECT 1 FROM card_subjects WHERE card_id=? AND subject_id=?', (card_id, subject_id)).fetchone():
        c.execute('UPDATE card_subjects SET used=used+? WHERE card_id=? AND subject_id=?', (n, card_id, subject_id))
    else:
        c.execute('INSERT INTO card_subjects (card_id, subject_id, quota, used, lent) VALUES (?,?,?,?,1)',
                  (card_id, subject_id, None if unlimited else 0, n))
    return gift_n


def subject_ids_of_learner(lid, day=None):
    """學員目前（某天）有效方案卡涵蓋的科目（日韓文含比方案級數低的科目，英文多益方案含其他英文科目）。"""
    day = (day or today()).isoformat()
    by_card = {}
    for r in q('SELECT cards.id, cards.plan_name, cs.subject_id FROM cards JOIN card_subjects cs ON cs.card_id=cards.id '
               'WHERE COALESCE(cs.lent,0)=0 AND cards.learner_id=? AND cards.active=1 AND (cards.end_date IS NULL OR ' + CARD_UNTIL + '>=?)',
               (lid, day)):
        by_card.setdefault((r['id'], r['plan_name']), set()).add(r['subject_id'])
    smap = subject_map()
    out = set()
    for (_cid, name), ids in by_card.items():
        out |= ids | extra_ids(name, ids, smap)
    return out


def enrolled(lid):
    """學員目前選的課（含上課方式）。"""
    smap, tmap = subject_map(), {t['id']: t for t in teachers()}
    out = []
    for e in q('SELECT e.id AS eid, e.mode, e.source, e.created_at AS since, c.* FROM enrollments e JOIN courses c ON c.id=e.course_id '
               'WHERE e.learner_id=? AND e.removed_at IS NULL ORDER BY c.weekday, c.start', (lid,)):
        d = course_row(e, smap, tmap)
        d.update(eid=e['eid'], mode=e['mode'], source=e['source'], since=e['since'])
        out.append(d)
    return out


def class_size(course_id):
    return q1("SELECT COUNT(*) n FROM enrollments e JOIN learners l ON l.id=e.learner_id WHERE e.course_id=? AND e.removed_at IS NULL "
              "AND l.status<>'demo'", (course_id,))['n']


def roster(course_id):
    """某門課的選課學員。"""
    return q('SELECT e.id AS eid, e.mode, e.source, e.created_at AS since, l.* FROM enrollments e JOIN learners l ON l.id=e.learner_id '
             "WHERE e.course_id=? AND e.removed_at IS NULL AND l.status<>'demo' ORDER BY l.name", (course_id,))


def enroll(c, lid, course_id, mode, source='staff', by=None):
    if c.execute('SELECT 1 FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (lid, course_id)).fetchone():
        c.execute('UPDATE enrollments SET mode=? WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (mode, lid, course_id))
        return False
    c.execute('INSERT INTO enrollments (learner_id, course_id, mode, source, created_at, created_by) VALUES (?,?,?,?,?,?)',
              (lid, course_id, mode, source, now_str(), by or who()))
    return True


def unenroll(c, lid, course_id):
    c.execute('UPDATE enrollments SET removed_at=?, removed_by=? WHERE learner_id=? AND course_id=? AND removed_at IS NULL',
              (now_str(), who(), lid, course_id))


def end_by_length(start, n, unit):
    """期間（n 週／個月／天）換成結束日；n 空白回 None。"""
    if not start or not n or n < 1:
        return None
    if unit == 'w':
        return start + timedelta(days=n * 7 - 1)
    if unit == 'd':
        return start + timedelta(days=n - 1)
    return add_months(start, n) - timedelta(days=1)


def plan_dates_from_form(fm):
    """讀選班別表單（_m.html 的 plan_picker）：結束日有填照填，否則照期間算，都空白就依班別設定（回 None）。"""
    start = pdate(fm.get('start')) or today()
    end = pdate(fm.get('end'))
    if not end:
        try:
            n = int(fm.get('len') or 0)
        except ValueError:
            n = 0
        end = end_by_length(start, min(n, 520), fm.get('unit', 'w'))
    if end and end < start:
        end = None
    return start, end


LEAVE_MAX_DEFAULT = 120     # 方案沒設定時，一次請假最多幾天


def leave_max_of(raw):
    """表單的「請假最多幾天」：1～365 的整數，空白或不正確回 None（＝預設 LEAVE_MAX_DEFAULT）。"""
    raw = str(raw or '').strip()
    return min(int(raw), 365) if raw.isdigit() and int(raw) >= 1 else None


def week_max_of(raw):
    """表單的「每週最多上幾堂」：1～50 的整數，空白、0 或不正確回 None（＝不限制）。"""
    raw = str(raw or '').strip()
    return min(int(raw), 50) if raw.isdigit() and int(raw) >= 1 else None


# 多益、雅思、托福不限堂數的方案也是走時間（2026-12-24 使用者要求「三個月不限堂數請假 7-30 天，6 個月 12 個月是 7-90 天」）
EXAM_LEAVE_SHORT = 30       # 3 個月方案合計最多幾天；較長的方案同時間制 90 天
EXAM_SHORT_DAYS = 135       # 上課期間不到 4 個半月算「3 個月方案」（2M、3M），以上算 6／12 個月


def exam_unlimited(plan_name, subs):
    """是不是多益、雅思、托福不限堂數的方案（名稱含 TE、IELTS、TF…，科目全部不限）。subs＝[(科目名稱, quota)]。
    「TE/JP雙修」拆成英文、日文兩張時名稱都有 TE，兩張一起算；三修、限堂數的不算。"""
    name = plan_name or ''
    return bool(_EXAM_PLAN.search(name) or _TOEIC_PLAN.search(name)) and bool(subs) and all(quota is None for _n, quota in subs)


def no_deduct(plan_name, subs):
    """非扣堂制方案：科目全部不限堂數（2026-12-28 使用者要求「非扣堂制方案的學生需要請假」）。贈課方案不算。subs＝[(科目名稱, quota)]。
    只看實際堂數、不看名稱：有些方案名稱寫「堂數制」、科目卻全部不限堂數，學員因此沒辦法請假（同一天使用者反映）。"""
    return bool(subs) and all(quota is None for _n, quota in subs) and not (plan_name or '').startswith('贈課')


def leave_rule(plan_name, subs, days):
    """方案的請假規則：回 (一律可請假?, 一次最少幾天, 最多幾天)。days＝上課期間天數（不含請假延長的，None＝不限期）。
    一律可請假的（時間制、不限堂數），最多幾天是整張方案所有請假合計（2026-12-30 使用者要求「最低請7天總共可以請90天」）；堂數制是一次最多幾天。"""
    if is_timed(plan_name):
        return True, TIMED_LEAVE_MIN, TIMED_LEAVE_MAX
    if days and (exam_unlimited(plan_name, subs) or no_deduct(plan_name, subs)):      # 不限期的（終身班）沒有結束日可以延，照舊
        return True, TIMED_LEAVE_MIN, EXAM_LEAVE_SHORT if days < EXAM_SHORT_DAYS else TIMED_LEAVE_MAX
    return False, 1, LEAVE_MAX_DEFAULT


def card_days(card):
    """方案卡原本的上課期間天數：扣掉已核准請假延長的天數，3 個月方案請過假之後仍算 3 個月。不限期回 None。"""
    s, e = pdate(card['start_date']), pdate(card['stop_from'] or card['end_date'])      # 停課延長的天數也不算
    if not s or not e:
        return None
    off = sum((pdate(x['end']) - pdate(x['start'])).days + 1 for x in
              q("SELECT start, end FROM leaves WHERE learner_id=? AND status='approved' AND added LIKE ?",
                (card['learner_id'], f"%{card['plan_name']} %")))
    return (e - s).days + 1 - off


def leave_history(lid):
    """學員會占用請假天數的紀錄（已核准、待審核），加上舊系統請假延長的天數：給 leave_days_used 用。"""
    return dict(rows=q("SELECT * FROM leaves WHERE learner_id=? AND status IN ('pending','approved')", (lid,)),
                old={r['card_id']: r['n'] for r in q("SELECT card_id, SUM(days) AS n FROM old_extends WHERE learner_id=? AND kind='leave' GROUP BY card_id", (lid,))})


def leave_days_used(card, hist, skip=None):
    """這張方案已請幾天假，回 (已核准, 待審核)。取消、未通過的不算；skip＝不算哪一筆（正在核准的那筆）。
    已核准的照當時實際延長的天數（leaves.items）；以前核准的沒有記 items，看 added 寫的方案名稱與前後日期。"""
    used, wait = max(0, hist['old'].get(card['id']) or 0), 0
    for lv in hist['rows']:
        if lv['id'] == skip:
            continue
        if lv['status'] == 'pending':
            if card['active'] and card['end_date'] and (card['start_date'] or '') <= lv['end'] and card['end_date'] >= lv['start']:      # 和 approve_leave 延長的方案同一個條件
                wait += (pdate(lv['end']) - pdate(lv['start'])).days + 1
        elif lv['items']:
            used += sum(n for i, n in json.loads(lv['items']) if i == card['id'])
        elif (card['start_date'] or '') <= lv['start'] <= (card['end_date'] or '9999'):
            for x in (lv['added'] or '').split('；'):
                m = re.match(r'(.*) (\d{4}-\d\d-\d\d)→(\d{4}-\d\d-\d\d)$', x)
                if m and m.group(1) == card['plan_name']:
                    used += (pdate(m.group(3)) - pdate(m.group(2))).days
                    break
    return used, wait


def leave_open(cards, student=False):
    """現在可以請假的方案：使用中、可請假；有時間制、不限堂數的方案時只看那些。student＝學生自己申請，只看那些。"""
    ok = [c for c in cards if c['leave_ok'] and c['state'] == 'on']
    return [c for c in ok if c['leave_always']] or ([] if student else ok)


def leave_range(cards, student=False):
    """student＝學生自己申請：只看時間制、不限堂數的方案（2026-12-30 使用者要求「只有時間制跟不限堂數的學生有這個」），
    堂數制方案就算勾了「開放請假」，也只能由工作人員登記。
    學員請假最少（一次）、最多（時間制與不限堂數是合計，見 leave_rule）幾天：看使用中、可請假的方案；有非扣堂制的方案（雙語密集班、不限堂數）時以它為準。
    都沒開放回 (0, 0)。還剩幾天看每張方案的 leave_left。"""
    ok = leave_open(cards, student)
    return (min(c['leave_min'] for c in ok), max(c['leave_cap'] for c in ok)) if ok else (0, 0)


def leave_error(lid, s, e, student=False):
    """請假日期能不能登記，學生申請與工作人員代登記共用；可以就回空字串。"""
    ok = leave_open(cards_of(lid), student)
    mn, mx = leave_range(ok, student)
    if not mx:
        return '方案未開放請假'
    if not s or not e or e < s:
        return '請假日期不正確'
    n = (e - s).days + 1
    if n > mx:
        return f'請假最多 {mx} 天'
    if n < mn:
        return f'一次請假最少 {mn} 天'
    if q1("SELECT 1 FROM leaves WHERE learner_id=? AND status IN ('pending','approved') AND start<=? AND end>=?", (lid, e.isoformat(), s.isoformat())):
        return '這段日期已申請過請假，請選擇其他日期'      # 日期重疊會重複延長
    left = max(c['leave_left'] for c in ok)
    if n > left:      # 時間制、不限堂數：所有請假合計不能超過上限
        return leave_short(left, mn, mx) or f'剩餘可請假 {left} 天，請縮短請假日期（合計最多 {mx} 天）'
    return ''


def leave_short(left, mn, mx):
    """剩餘天數已經不夠請一次假時的說明；還可以請就回空字串。"""
    return '' if left >= mn else f'請假天數已用完（合計最多 {mx} 天）' if not left else f'剩餘可請假 {left} 天，不足一次最少 {mn} 天'


def leave_grant(cards, lv, hist):
    """核准這筆請假時每張方案會延幾天：{方案卡 id: 天數}，各自最多延到剩餘可請假天數。"""
    days = (pdate(lv['end']) - pdate(lv['start'])).days + 1
    return {x['id']: min(days, max(0, x['leave_cap'] - sum(leave_days_used(x, hist, lv['id']))) if x['leave_always'] else x['leave_cap']) for x in cards}


def leave_cards(lid, start):
    """從 start 開始請假時會延長的方案：可請假、使用中、start 在方案期間內。回 cards_of 的資料。"""
    return [x for x in cards_of(lid) if x['leave_ok'] and x['end_date'] and (x['start_date'] or '') <= start <= x['end_date']]


def approve_leave(c, lv, reply='', verb='核准請假', student=False):
    """核准一筆請假（student＝學生自己申請的，只延長時間制、不限堂數的方案）：可請假的方案各自往後延，並記下每張延了幾天（取消時照數扣回）。回延長說明的清單。"""
    days = (pdate(lv['end']) - pdate(lv['start'])).days + 1
    added, items = [], []
    ok = [x for x in cards_of(lv['learner_id']) if x['leave_ok']]
    if student:      # 以前堂數制學生已送出、還沒審核的申請照舊處理
        ok = [x for x in ok if x['leave_always']] or ok
    grant = leave_grant(ok, lv, leave_history(lv['learner_id']))
    for card in c.execute('SELECT * FROM cards WHERE learner_id=? AND active=1 AND end_date>=? AND COALESCE(start_date,\'\')<=?', (lv['learner_id'], lv['start'], lv['end'])).fetchall():
        n = grant.get(card['id'])     # 同時有不同上限的方案時，各自最多延到自己剩餘的天數
        if not n:
            continue
        before, after = shift_card_end(c, card['id'], n)
        added.append(f"{card['plan_name']} {before}→{after}")
        items.append([card['id'], n])
    c.execute("UPDATE leaves SET status='approved', reply=?, by=?, added=?, items=? WHERE id=?",
              (reply, who(), '；'.join(added), json.dumps(items), lv['id']))
    log(c, lv['learner_id'], '請假', f"{verb} {lv['start']}～{lv['end']}（{days} 天）" + (f"：{'；'.join(added)}" if added else '，無可延長的方案'))
    return added


def cancel_leave(c, lv, reason=''):
    """取消已核准的請假：把當初延長的天數扣回。回扣回說明的清單。"""
    back = []
    for card_id, n in json.loads(lv['items'] or '[]'):
        card = c.execute('SELECT plan_name FROM cards WHERE id=? AND learner_id=?', (card_id, lv['learner_id'])).fetchone()
        before, after = shift_card_end(c, card_id, -n) if card else (None, None)
        if before:
            back.append(f"{card['plan_name']} {before}→{after}")
    c.execute("UPDATE leaves SET status='cancelled', reply=?, by=? WHERE id=?", (reason, who(), lv['id']))
    log(c, lv['learner_id'], '請假', f"取消請假 {lv['start']}～{lv['end']}" + (f'（{reason}）' if reason else '') + (f"：{'；'.join(back)}" if back else ''))
    return back


def leave_people(branch_check=None):
    """請假專區可以代為登記的學員：使用中、期間內、可請假的方案（非扣堂制一律可以，扣堂制要另外開放）。
    回 [dict(id, name, no, branch, phone, plans, min, max, left, short)]，天數規則和 leave_range、leave_error 相同。"""
    t = today().isoformat()
    smap = subject_map()
    subs, hist = {}, {}
    for x in q('SELECT card_id, subject_id, quota FROM card_subjects WHERE COALESCE(lent,0)=0'):
        subs.setdefault(x['card_id'], []).append((smap[x['subject_id']]['name'] if x['subject_id'] in smap else '?', x['quota']))
    out = {}
    for r in q("SELECT cards.*, l.name, l.student_no, l.branch, l.phone FROM cards JOIN learners l ON l.id=cards.learner_id WHERE cards.active=1 "
               "AND l.status='active' AND COALESCE(cards.start_date,'')<=? AND cards.end_date>=? ORDER BY l.name, l.id, cards.end_date", (t, t)):
        if branch_check and not branch_check(r):
            continue
        ss = subs.get(r['id'], [])
        if not r['can_leave'] and not leave_rule(r['plan_name'], ss, 1)[0]:
            continue
        always, mn, cap = leave_rule(r['plan_name'], ss, card_days(r))
        p = out.setdefault(r['learner_id'], dict(id=r['learner_id'], name=r['name'], no=r['student_no'] or '', branch=r['branch'] or '',
                                                 phone=r['phone'] or '', plans=[], rules=[]))
        cap = max(mn, r['leave_max'] or cap)
        if r['learner_id'] not in hist:
            hist[r['learner_id']] = leave_history(r['learner_id'])
        left = max(0, cap - sum(leave_days_used(r, hist[r['learner_id']]))) if always else cap
        p['plans'].append(f"{r['plan_name']}（至 {r['end_date']}" + (f"，剩餘可請假 {left} 天" if always else '') + '）')
        p['rules'].append((always, mn, cap, left))
    for p in out.values():
        rules = p.pop('rules')
        rules = [x for x in rules if x[0]] or rules
        p['min'], p['max'], p['left'] = min(x[1] for x in rules), max(x[2] for x in rules), max(x[3] for x in rules)
        p['short'] = leave_short(p['left'], p['min'], p['max'])
    return list(out.values())


def pending_leave_count():
    return sum(1 for r in q("SELECT l.branch, l.student_no FROM leaves lv JOIN learners l ON l.id=lv.learner_id WHERE lv.status='pending'") if learner_ok(r))


def leave_view(r):
    """請假紀錄一筆的顯示資料：天數、目前狀態（即將請假／請假中／已結束）、能不能取消。"""
    t = today().isoformat()
    d = dict(r, days=(pdate(r['end']) - pdate(r['start'])).days + 1, can_cancel=r['status'] == 'approved' and bool(r['items']))
    d['label'] = (LEAVE_STATUS[r['status']] if r['status'] != 'approved' else '即將請假' if r['start'] > t else '已結束' if r['end'] < t else '請假中')
    d['tone'] = {'即將請假': 'warn', '待審核': 'warn', '請假中': 'ok'}.get(d['label'], '')
    return d


def give_plan(c, lid, plan_id, start, end=None, quotas=None, by=None, gift=0, gift_cloud=0):
    """幫學員加一張方案卡：各科配額照方案，quotas（科目id→堂數，None＝不限）可以覆寫；gift 一般贈課、gift_cloud 贈送雲端課堂數。"""
    p = c.execute('SELECT * FROM plans WHERE id=?', (plan_id,)).fetchone()
    if not p:
        return None
    end = end or plan_end(start, p['months'], p['days'])
    cur = c.execute('INSERT INTO cards (learner_id, plan_id, plan_name, start_date, end_date, cloud, can_leave, leave_max, week_max, created_at, created_by) '
                    'VALUES (?,?,?,?,?,?,?,?,?,?,?)', (lid, plan_id, p['name'], start.isoformat(), end.isoformat() if end else None,
                                                     p['cloud'], p['can_leave'], p['leave_max'], p['week_max'], now_str(), by or who()))
    cid = cur.lastrowid
    for s in c.execute('SELECT * FROM plan_subjects WHERE plan_id=?', (plan_id,)).fetchall():
        quota = s['quota']
        if quotas and s['subject_id'] in quotas:
            quota = quotas[s['subject_id']]
        c.execute('INSERT INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,?,?,0)', (cid, s['subject_id'], quota))
    gift, gift_cloud = max(0, int(gift or 0)), max(0, int(gift_cloud or 0))
    if gift or gift_cloud:
        c.execute('UPDATE cards SET gift=?, gift_cloud=? WHERE id=?', (gift, gift_cloud, cid))
    extra = '、'.join(x for x in ((f'贈課 {gift} 堂' if gift else ''), (f'贈送雲端課 {gift_cloud} 堂' if gift_cloud else '')) if x)
    log(c, lid, '方案', f"新增方案「{p['name']}」（{start.isoformat()} ～ {end.isoformat() if end else '不限'}）" + (f'，{extra}' if extra else ''), by=by)
    split_card(c, cid, by=by)   # 合併方案（英文＋日文等）自動拆成各語言一張
    if has_request_context():
        g.ai_dirty = True       # 這次請求結束時檢查要不要自動開通多益（_ai_auto_after）
    return cid


SPLIT_GROUPS = ('英文', '日文', '韓文')
_NAME_HINTS = (('日文', re.compile(r'JPN|JP|日|N[1-5]', re.I)), ('韓文', re.compile(r'KOR|KR|TOPIK|韓', re.I)))


def _split_names(name, keys):
    """合併方案名稱（例如「TE全方位192堂+JPN5-N3」）依「+」拆成各語言的名稱；對不上時用「原名稱（語言）」。"""
    parts = [x.strip() for x in re.split(r'[+＋]', name or '') if x.strip()]
    out = {}
    if len(parts) == len(keys):
        for part in parts:
            g = next((k for k, rx in _NAME_HINTS if rx.search(part)), '英文')
            if g in keys and g not in out:
                out[g] = part
    if len(out) != len(keys):
        out = {k: f'{name}（{k}）' for k in keys}
    return out


def split_card(c, card_id, by=None):
    """把一張含多種語言的合併方案（例如英文＋日文）拆成每個語言一張方案（2026-12-17 使用者要求「這個方案是兩個方案，要分開，
    每個方案都要可以單獨編輯」）。第一個語言留在原方案卡，其他語言各開一張新卡：期間、補課期限、請假設定照抄，
    該語言的科目、已上堂數、調整過的剩餘堂數、一般贈課、報到與雲端觀看紀錄都搬過去；「雲端」分類的科目與贈送雲端課留在原卡。
    回新卡的 id 清單（不需要拆時回 []）。"""
    card = c.execute('SELECT * FROM cards WHERE id=?', (card_id,)).fetchone()
    if not card:
        return []
    gmap = _grp_map(c)
    rows = c.execute('SELECT * FROM card_subjects WHERE card_id=?', (card_id,)).fetchall()
    order = {'英文': 0, '日文': 1, '韓文': 2}
    keys = sorted({gmap.get(r['subject_id'], '') for r in rows} & set(SPLIT_GROUPS), key=lambda k: order[k])
    if len(keys) < 2:
        return []
    names = _split_names(card['plan_name'], keys)
    pools = {r['grp']: r['total'] for r in c.execute('SELECT grp, total FROM card_group_pools WHERE card_id=?', (card_id,))}
    ggrp = gift_group(card, {k: 1 for k in keys})
    sus_subj = {r['id']: r['subject_id'] for r in c.execute('SELECT s.id, co.subject_id FROM suspensions s JOIN courses co ON co.id=s.course_id')}
    new_ids = []
    for k in keys[1:]:
        subs = [r['subject_id'] for r in rows if gmap.get(r['subject_id'], '') == k]
        nid = c.execute('INSERT INTO cards (learner_id, plan_id, plan_name, start_date, end_date, cloud, can_leave, leave_max, active, '
                        'created_at, created_by, makeup_end, note, pool, gift, gift_grp) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (card['learner_id'], card['plan_id'], names[k], card['start_date'], card['end_date'], card['cloud'], card['can_leave'],
                         card['leave_max'], card['active'], card['created_at'], card['created_by'], card['makeup_end'], card['note'] or '',
                         pools.get(k), (card['gift'] or 0) if ggrp == k else 0, '')).lastrowid
        marks = ','.join('?' * len(subs))
        c.execute('UPDATE cards SET stop_from=?, stop_n=?, makeup_off=?, week_max=?, ai_auto=?, ai_end=? WHERE id=?',
                  (card['stop_from'], card['stop_n'], card['makeup_off'] or 0, card['week_max'], card['ai_auto'], card['ai_end'], nid))
        c.execute(f'UPDATE card_subjects SET card_id=? WHERE card_id=? AND subject_id IN ({marks})', (nid, card_id, *subs))
        c.execute(f'UPDATE attendance SET card_id=? WHERE card_id=? AND subject_id IN ({marks})', (nid, card_id, *subs))
        c.execute(f'UPDATE cloud_views SET card_id=? WHERE card_id=? AND subject_id IN ({marks})', (nid, card_id, *subs))
        for it in c.execute('SELECT rowid, * FROM suspension_items WHERE card_id=?', (card_id,)).fetchall():
            if sus_subj.get(it['susp_id']) in subs:
                c.execute('UPDATE suspension_items SET card_id=? WHERE rowid=?', (nid, it['rowid']))
        for it in c.execute('SELECT * FROM extension_items WHERE card_id=?', (card_id,)).fetchall():
            c.execute('INSERT INTO extension_items VALUES (?,?,?,?,?)', (it['ext_id'], nid, it['added'], it['before'], it['after']))
        c.execute('INSERT INTO old_extends (learner_id, card_id, old_id, kind, stop_date, reason, days, before, after, by, at, status, note, done_by, done_at, imported_at, ok_days, ok_n) '
                  'SELECT learner_id, ?, old_id, kind, stop_date, reason, days, before, after, by, at, status, note, done_by, done_at, imported_at, ok_days, ok_n '
                  'FROM old_extends WHERE card_id=?', (nid, card_id))
        for lv in c.execute("SELECT id, items FROM leaves WHERE learner_id=? AND items<>''", (card['learner_id'],)).fetchall():      # 請過的天數兩張都算，取消時也都扣回
            it = json.loads(lv['items'])
            more = [[nid, n] for i, n in it if i == card_id]
            if more:
                c.execute('UPDATE leaves SET items=? WHERE id=?', (json.dumps(it + more), lv['id']))
        new_ids.append(nid)
    c.execute('UPDATE cards SET plan_name=?, pool=?, gift=?, gift_grp=? WHERE id=?',
              (names[keys[0]], pools.get(keys[0]), (card['gift'] or 0) if ggrp == keys[0] else 0, '', card_id))
    c.execute('DELETE FROM card_group_pools WHERE card_id=?', (card_id,))
    log(c, card['learner_id'], '方案', f"合併方案「{card['plan_name']}」拆成 " + '、'.join(f'「{names[k]}」' for k in keys) + ' 分開計算', by=by)
    return new_ids


def gift_from_form(fm):
    """表單的贈課堂數（空白＝0，限 0～999）。回 (一般贈課, 贈送雲端課)。"""
    def num(k):
        v = (fm.get(k) or '').strip()
        return min(int(v), 999) if v.isdigit() else 0
    return num('gift'), num('gift_cloud')



# ---------------------------------------------------------------------------
# 和 AI學習系統合成一套（2026-12-15 使用者要求「學生註冊選課系統後要自動向 AI學習系統提出開通申請，依照購課狀態開通，
# AI學習系統跟選課系統要寫在一起變成一個系統」）
# - 學生帳號只有一個（Student），用電子郵件和排課系統的學員對上
# - 櫃台幫學員加方案（或匯入）時：學員還沒有 AI學習系統帳號 → 自動建立一筆開通申請（待校區設定，還沒有密碼，
#   學生之後用同一個信箱、櫃台登記的電話註冊即接手）；已有帳號 → 把購課加進報名課程，審核頁會提醒未開通的考試
# - 審核頁依購課預先勾好要開的考試、帶入方案的開始與結束日（accounts.purchase_hook）
# ---------------------------------------------------------------------------

# 方案的科目 → AI學習系統的報名課程（accounts.COURSES 的 key）。英文綜合科目（Conversation、TE…）算多益全方位
EXAM_OF_COURSE = {'toeic': 'toeic', 'ielts': 'ielts', 'toefl': 'toefl', 'korean': 'topik', 'japanese': 'jlpt'}


def course_key_of_subject(name, grp):
    n = (name or '').upper()
    if 'IELTS' in n:
        return 'ielts'
    if 'TOEFL' in n:
        return 'toefl'
    if grp == '日文':
        return 'japanese'
    if grp == '韓文':
        return 'korean'
    if grp == '英文':
        return 'toeic'
    return None


def purchases_of_learner(lid):
    """學員目前有效（含尚未開始）的方案卡 → 對應的報名課程與期限。"""
    smap = subject_map()
    out = []
    t = today().isoformat()
    for card in q('SELECT * FROM cards WHERE learner_id=? AND active=1 AND (end_date IS NULL OR end_date>=?)', (lid, t)):
        keys = []
        for cs in q('SELECT subject_id, quota FROM card_subjects WHERE card_id=? AND COALESCE(lent,0)=0', (card['id'],)):
            sub = smap.get(cs['subject_id'])
            if not sub:
                continue
            k = course_key_of_subject(sub['name'], sub['grp'])
            if k and k not in keys:
                keys.append(k)
        for k in keys:
            out.append(dict(course=k, exam=EXAM_OF_COURSE[k], plan=card['plan_name'], start=card['start_date'],
                            end=card['end_date'] or '', learner_id=lid, moved=card['created_by'] == MOVED_BY))
    return out


def is_moved(l):
    """舊系統搬過來的學員（學員資料或任一張方案是搬移程式建立的）。"""
    return bool(l) and (l['created_by'] == MOVED_BY
                        or q1('SELECT 1 FROM cards WHERE learner_id=? AND created_by=?', (l['id'], MOVED_BY)) is not None)


def moved_student(student):
    """accounts.cls_review_hook 的 moved：這個帳號是不是舊系統搬過來的學員。
    2026-12-28 使用者要求：舊系統搬過來的學生沒有 AI學習系統權限，工作人員沒有特別打開就是沒有。"""
    return is_moved(learner_of_student(student))


def rebind_ok(student, by_mail=False):
    """accounts.open_moved：重新綁定的學生是不是舊系統搬過來的本人（2026-12-30 使用者要求「只需要重新綁定的話就跳過審核步驟」）。
    從學員資料登記的信箱收信設定密碼＝本人；自己填表註冊的，姓名、手機都要和學員資料相同，信箱有登記的也要相同
    （比的是學員資料，不是帳號：註冊時帳號的姓名、電話已換成學生填的）。結業／離開的照舊由工作人員開通。"""
    from agreements import digits, norm
    l = learner_of_student(student)
    if not is_moved(l) or l['status'] == 'left':
        return False
    mail = norm(l['email'])
    if mail and mail != norm(student.email):
        return False
    if by_mail and mail:
        return True
    return bool(norm(l['name'])) and norm(l['name']) == norm(student.name) and bool(digits(l['phone'])) and digits(l['phone']) == digits(student.phone)


def purchases_for_student_open(student):
    return purchases_for_student(student) if (is_open() or staff_open()) else []   # 後台開放給工作人員時審核頁也依購課預先勾選


def purchases_for_student(student):
    """accounts.purchase_hook：AI學習系統的學生 → 購課紀錄。"""
    l = learner_of_student(student)
    return purchases_of_learner(l['id']) if l and l['status'] != 'demo' else []


CAMPUS_OF_BRANCH = {'台北站前校': '台北', '桃園站前校': '桃園', '桃園南崁校': '南崁', '中壢站前校': '中壢', '新竹站前校': '新竹'}


def campus_of(branch):
    """校區全名或簡稱都轉成簡稱（台北站前校、台北 → 台北）。"""
    branch = (branch or '').strip()
    return CAMPUS_OF_BRANCH.get(branch) or next((v for v in CAMPUS_OF_BRANCH.values() if v and branch.startswith(v)), branch)


LEARNERS_PER_PAGE = 100      # 學員列表一頁幾位


def branch_ok(branch):
    """校區工作人員只看得到自己校區的學員（2026-12-15 使用者要求，和 AI學習系統審核開通同一套設定）。"""
    return admin.campus_ok(campus_of(branch))


def my_branches():
    """校區下拉選單：只列這個帳號可看的校區。"""
    return [b for b in branches() if branch_ok(b['name'])]


def learner_ok(l):
    """這位學員目前登入的人看不看得到（l 要有 branch、student_no）：自己校區的，或以前內湖校的（學號 B 開頭，每個校區都看得到）。"""
    return branch_ok(l['branch']) or admin.is_neihu(l['student_no'])


# 審核開通以選課系統為主（2026-12-17 使用者說明「選課系統跟 AI學習系統現在是同一個系統，以選課系統作為主要功能，
# 審核開通是開通選課系統，AI學習系統的開通是作為細項進行設定」）：審核頁（accounts.student_review）最上面是選課系統：
# 對應的學員與方案，還沒有方案時直接在審核頁選班別加入（沒有學員就依申請資料建立並連結）；AI學習系統的考試與功能是下面的細項，
# 依方案預先勾好。accounts.cls_review_hook 是這裡的接點。
BRANCH_OF_CAMPUS = {v: k for k, v in CAMPUS_OF_BRANCH.items()}


def approval_panel(student):
    """審核頁的「選課系統」區塊資料；看不到排課選課（尚未開放）或示範帳號回 None。"""
    if not student or getattr(student, 'status', '') == 'demo' or not can_see():
        return None
    l = learner_of_student(student)
    cards = [x for x in cards_of(l['id']) if x['state'] != 'expired'] if l else []
    fee = with_pay(l['id'], cards) if l else []
    return dict(learner=l, cards=cards, fee=fee, alike=[] if l else [dict(x, ok=learner_ok(x), taken=not _spare_account(x['student_id'], student)) for x in alike_learners(student)], plans=q('SELECT * FROM plans WHERE active=1 ORDER BY grp, name'), today=today())


def alike_learners(student):
    """沒有學員資料的帳號：可能是同一人的學員（同名，或手機末 9 碼相同），由工作人員確認後再連結，不自動合併。"""
    from agreements import digits, norm
    name, tel = norm(student.name), digits(student.phone)
    return [r for r in q("SELECT id, name, student_no, email, phone, branch, status, student_id FROM learners WHERE status<>'demo' ORDER BY id")
            if (name and norm(r['name']) == name) or (tel and digits(r['phone']) == tel)]


def _spare_account(sid, student):
    """學員目前連結的帳號能不能換成 student：沒有連結、或連結的是補習班建立而本人從來沒用過的帳號（待設定、沒有密碼）。
    2026-12-30：舊系統資料搬來時依舊信箱另建了空帳號，學員連到那一筆，本人在用的帳號反而沒連上。"""
    if not sid or sid == student.id:
        return True
    old = _['db'].session.get(_['Student'], sid)
    return not old or (old.status in ('pending', 'rejected') and not old.password_hash)


def _new_learner_of(c, student, plan='', by=None, why='由學員審核開通建立學員（AI學習系統帳號同一人）'):
    """依帳號的資料建立學員並連結，回學員編號。"""
    lid = c.execute('INSERT INTO learners (student_no, name, email, phone, branch, class_note, status, student_id, created_at, created_by) '
                    'VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (student.student_no or '', student.name or '', (student.email or '').strip().lower(), re.sub(r'\D', '', student.phone or ''),
                     BRANCH_OF_CAMPUS.get(student.campus or '', student.campus or ''), plan, 'active', student.id,
                     now_str(), by or who())).lastrowid
    log(c, lid, '資料', why, by=by)
    return lid


def add_learner_of(student, force=False, by=None):
    """替已開通、沒有學員資料的帳號補建學員（不加方案）。回 (學員編號, 錯誤)。
    force=False（按「開通」時自動建立）：有相似的學員就不建立，請工作人員到審核頁確認是不是同一人。"""
    if not can_see() or student.status == 'demo':
        return None, ''
    with _sync_lock:       # 連按兩次不會建立兩位
        l = learner_of_student(student)
        if l:
            return l['id'], ''
        email = (student.email or '').strip().lower()
        if email and q1('SELECT 1 FROM learners WHERE lower(email)=?', (email,)):
            return None, '此電子郵件已有其他學員使用，請至學員列表確認'
        if not force and alike_learners(student):
            return None, '有姓名或手機相同的學員，請在「選課系統開通」確認是否為同一人'
        with Tx() as c:
            lid = _new_learner_of(c, student, by=by, why='依學生帳號建立學員資料（尚未加入方案）')
    admin.log_action('排課系統：依學生帳號建立學員', f'學員 {lid}（學生#{student.id}）')
    return lid, ''


def link_learner_of(student, lid):
    """工作人員確認是同一人：把帳號連結到既有的學員，回 (學員編號, 錯誤)。兩邊的資料、方案、學習紀錄都不改；
    學員原本連到沒人用過的空帳號時換成這個帳號，空帳號標成已退回（不刪除），才不會同一人留兩個帳號。"""
    with _sync_lock:
        r = learner(lid) if lid else None
        if not can_see() or student.status == 'demo' or not r or not learner_ok(r) or lid not in [x['id'] for x in alike_learners(student)]:
            return None, '找不到這位學員'
        if learner_of_student(student):
            return None, '此帳號已有學員資料'
        if not _spare_account(r['student_id'], student):
            return None, '這位學員已連結其他使用中的帳號'
        old = _['db'].session.get(_['Student'], r['student_id']) if r['student_id'] else None
        with Tx() as c:
            c.execute('UPDATE learners SET student_id=? WHERE id=?', (student.id, lid))
            log(c, lid, 'AI學習系統', f'連結學生帳號（{student.email or "未填電子郵件"}）' + (f'，取代尚未使用的帳號（{old.email}）' if old else ''))
        if old and old.status == 'pending':
            old.status = 'rejected'
            old.staff_note = ((old.staff_note or '').rstrip() + f'\n同一人已使用另一個帳號（學生#{student.id}），此帳號未使用過').strip()[:2000]
            _['db'].session.commit()
            admin.log_action('重複的空帳號改為已退回', f'學生#{old.id}')
    admin.log_action('排課系統：學員連結學生帳號', f'學員 {lid}（學生#{student.id}）')
    return lid, ''


def accounts_without_learner():
    """已開通、但沒有學員資料的學生帳號（只看得到自己校區的）。學員列表原本只讀 learners，這些帳號能登入卻查不到
    （2026-12-30 使用者反映）。信箱或學號對得上、只是還沒連結的不算，學員列表已經有那一位。"""
    rows = q('SELECT student_id, lower(trim(COALESCE(email,\'\'))) AS email, trim(COALESCE(student_no,\'\')) AS no FROM learners')
    ids = {r['student_id'] for r in rows if r['student_id']}
    mails = {r['email'] for r in rows if r['email'] and not r['student_id']}
    nos = {r['no'] for r in rows if r['no'] and not r['student_id']}
    Student = _['Student']
    return [st for st in Student.query.filter(Student.status == 'active').order_by(Student.id.desc())
            if st.id not in ids and (st.email or '').strip().lower() not in mails and (st.student_no or '').strip() not in nos
            and admin.student_ok(st.campus, st.student_no)]


def approval_apply(student, form, by=None):
    """審核頁選了班別：加入方案（還沒有學員時依申請資料建立學員並連結帳號）。回 (訊息, 錯誤清單)，沒選班別回 ('', [])。"""
    try:
        pid = int(form.get('plan_id') or 0)
    except ValueError:
        pid = 0
    if not pid or not can_see():
        return '', []
    p = q1('SELECT * FROM plans WHERE id=? AND active=1', (pid,))
    if not p:
        return '', ['找不到選擇的班別，請重新選擇']
    l = learner_of_student(student)
    email = (student.email or '').strip().lower()
    if not l and email:
        other = q1('SELECT id FROM learners WHERE lower(email)=?', (email,))
        if other:
            return '', [f'此電子郵件已有其他排課選課學員使用（學員編號 {other["id"]}），請至學員列表確認後再加入方案']
    start, end = plan_dates_from_form(form)
    gift, gift_cloud = gift_from_form(form)
    with Tx() as c:
        if l:
            lid = l['id']
        else:
            lid = _new_learner_of(c, student, p['name'], by)
        cid = give_plan(c, lid, pid, start, end, by=by, gift=gift, gift_cloud=gift_cloud)
        # 審核頁由工作人員自己勾 AI學習系統的內容（已依方案預先勾好），不另外自動開通
        c.execute(f'UPDATE cards SET ai_auto=0, ai_end={CARD_SHOWN} WHERE learner_id=? AND id>=?', (lid, cid))
    admin.log_action('排課系統：審核開通加入方案', f'學員 {lid}：{p["name"]}')
    return f'已開通選課系統方案「{p["name"]}」' + ('' if l else '（已建立學員）'), []


_sync_lock = threading.Lock()


def sync_ai_application(lid, by=None):
    """學員有購課時，自動向 AI學習系統送出開通申請（或把新的購課加進報名課程）。回傳說明文字（沒有動作回 ''）。
    一次只處理一位：查信箱與建立帳號之間不能有別的請求插進來，否則同一人會建立好幾筆
    （2026-12-26 「全部開放」處理一兩分鐘，被連按 5 次，多出 222 筆重複申請）。"""
    with _sync_lock:
        return _sync_ai_application(lid, by)


def _sync_ai_application(lid, by=None):
    import accounts
    if not is_open():
        return ''
    l = learner(lid)
    if not l or l['status'] == 'demo' or not (l['email'] or '').strip():
        return ''
    bought = purchases_of_learner(lid)
    keys = list(dict.fromkeys(p['course'] for p in bought))
    fresh = {p['course'] for p in bought if not p.get('moved')}      # 舊系統搬來的方案不提醒開通 AI學習系統
    if not keys:
        return ''
    Student, db = _['Student'], _['db']
    st = db.session.get(Student, l['student_id']) if l['student_id'] else None
    if not st:
        st = (Student.query.filter(db.func.lower(Student.email) == l['email'].strip().lower(), Student.status != 'rejected')
              .order_by(Student.id).first())
    names = '、'.join(accounts.COURSE_BY_KEY[k]['name'] for k in keys)
    auto = bool(auto_toeic_cards(lid))      # 多益接著由 ai_auto_sweep 自動開通，不用請校區設定
    if not st:
        st = Student(token=secrets.token_urlsafe(24), name=l['name'], student_no=l['student_no'] or None,
                     email=l['email'].strip().lower(), phone=re.sub(r'\D', '', l['phone'] or '') or None,
                     campus=CAMPUS_OF_BRANCH.get(l['branch'], ''), courses=json.dumps(keys), status='pending',
                     applied_at=datetime.utcnow(), staff_note=f'由排課選課系統依購課自動送出開通申請（{names}）')
        db.session.add(st)
        db.session.commit()
        msg = f'已建立 AI學習系統帳號（{names}）' if auto else f'已自動送出 AI學習系統開通申請（{names}），待校區設定開通'
    else:
        cur = accounts.courses_of(st)
        new = [k for k in keys if k not in cur]
        if not new:
            msg = ''
        else:
            st.courses = json.dumps(cur + new)
            add = '、'.join(accounts.COURSE_BY_KEY[k]['name'] for k in new)
            ask = [k for k in new if not (auto and k == 'toeic')]
            remind = st.status == 'active' and any(k in fresh for k in ask)
            if remind:
                asked = '、'.join(accounts.COURSE_BY_KEY[k]['name'] for k in ask)
                st.staff_note = ((st.staff_note or '').rstrip() + f'\n【選課系統】新增購課：{asked}，請至審核頁開通').strip()[:2000]
            db.session.commit()
            msg = f'AI學習系統的報名課程已加入：{add}' + ('，請至審核頁開通' if remind else '')
    with Tx() as c:
        c.execute('UPDATE learners SET student_id=? WHERE id=? AND student_id IS NULL', (st.id, lid))
        if msg:
            log(c, lid, 'AI學習系統', msg, by=by)
    return msg


def open_ai_account(lid, email):
    """學員頁「AI學習系統」按鈕：替還沒有帳號的學員建立（或連結同信箱的）帳號，回 (帳號編號, 錯誤)。
    不看有沒有購課：舊系統搬來的學員由工作人員在這裡自己開（2026-12-30 使用者要求）；開哪些科目在審核頁勾選。"""
    import accounts
    email = (email or '').strip().lower()[:120]
    if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
        return None, '電子郵件格式不正確'
    if q1('SELECT 1 FROM learners WHERE lower(email)=? AND id<>?', (email, lid)):
        return None, '這個電子郵件已有其他學員使用'
    Student, db = _['Student'], _['db']
    with _sync_lock:
        l = learner(lid)
        if l['student_id'] and db.session.get(Student, l['student_id']):
            return l['student_id'], ''        # 連按兩次，或別人剛建立
        st = (Student.query.filter(db.func.lower(Student.email) == email, Student.status != 'rejected').order_by(Student.id).first())
        if st and (st.status == 'demo' or q1('SELECT 1 FROM learners WHERE student_id=? AND id<>?', (st.id, lid))):
            return None, '這個電子郵件的帳號已連結其他學員，請確認後再試'
        if st and not admin.student_ok(st.campus, st.student_no):
            return None, '這個電子郵件已有其他校區的帳號，請洽管理者'
        msg = f'連結同一個電子郵件的帳號（{email}）'
        if not st:
            keys = list(dict.fromkeys(p['course'] for p in purchases_of_learner(lid)))
            st = Student(token=secrets.token_urlsafe(24), name=l['name'], student_no=l['student_no'] or None, email=email,
                         phone=re.sub(r'\D', '', l['phone'] or '') or None, campus=campus_of(l['branch']), courses=json.dumps(keys),
                         status='pending', applied_at=datetime.utcnow(), staff_note='由學員頁建立 AI學習系統帳號')
            db.session.add(st)
            db.session.commit()
            msg = f'建立帳號（{email}）'
        with Tx() as c:
            c.execute('UPDATE learners SET student_id=?, email=? WHERE id=?', (st.id, email, lid))
            if (l['email'] or '').strip().lower() != email:
                log(c, lid, '資料', '修改學員資料（電子郵件）')
            log(c, lid, 'AI學習系統', msg)
    admin.log_action('排課系統：學員頁開通 AI學習系統', f'學員 {lid}：{msg}')
    return st.id, ''


# ---------------------------------------------------------------------------
# 多益方案自動開通 AI學習系統（2026-12-30 使用者要求「有多益的學員自動開單字庫 模考開10回 沒有背單字神器」）
# - 新加入的多益方案（任何入口：學員頁、新增學員、匯入、協議書）自動開通，不用等校區設定；開通內容見 accounts.default_entry('toeic')
# - 只加不減：已經開的功能、回數、期限不會變少；每張方案只自動開一次，工作人員之後的調整不會被蓋回去
# - 使用期限＝方案結束日，方案延長（請假、停課、編輯）時一起改；工作人員另外改過期限的不動
# - 這項功能上線前的方案、舊系統搬來的方案不自動開（tools/open_toeic.py 統計，使用者同意後才批次開）
# ---------------------------------------------------------------------------
AI_AUTO_BY = '多益方案自動開通（系統）'


def is_toeic_card(card, smap=None):
    """是不是多益方案：有一般英文科目，而且不是雅思、托福專班（和 english_ids 同一套判斷）。"""
    smap = smap or subject_map()
    name = card['plan_name'] or ''
    if _EXAM_PLAN.search(name) and not _TOEIC_PLAN.search(name):
        return False
    subs = [smap.get(r['subject_id']) for r in q('SELECT subject_id FROM card_subjects WHERE card_id=? AND COALESCE(lent,0)=0', (card['id'],))]
    return any(s and (s['grp'] or '') == '英文' and not is_exam_english(s) for s in subs)


def auto_toeic_cards(lid):
    """這位學員還沒處理、要自動開通的多益方案。"""
    return [x for x in q(f'SELECT cards.*, {CARD_SHOWN} AS shown FROM cards WHERE learner_id=? AND (ai_auto=2 OR (ai_auto IS NULL AND created_by IS NOT ?)) '
                         'AND active=1 AND deleted_at IS NULL AND (end_date IS NULL OR end_date>=?)', (lid, MOVED_BY, today().isoformat())) if is_toeic_card(x)]


def _phone_differs(a, b):
    from agreements import digits
    a, b = digits(a), digits(b)
    return bool(a and b) and a[-9:] != b[-9:]


def _auto_open(lid):
    """替一位學員自動開通多益。回說明文字（沒有開通回 ''）。學員沒有電子郵件時先不處理，補上後會再開。"""
    import accounts
    import exams as _exams
    keep = {x['id'] for x in auto_toeic_cards(lid)}
    rest = [r['id'] for r in q('SELECT id FROM cards WHERE learner_id=? AND (ai_auto IS NULL OR ai_auto=2)', (lid,)) if r['id'] not in keep]
    if rest:
        with Tx() as c:      # 其他方案不用自動開，標記好之後就不再檢查
            c.executemany(f'UPDATE cards SET ai_auto=0, ai_end={CARD_SHOWN} WHERE id=?', [(x,) for x in rest])
    l = learner(lid)
    if not keep or not l or not (l['student_id'] or (l['email'] or '').strip()):
        return ''
    sync_ai_application(lid, by='系統')
    Student, db = _['Student'], _['db']
    with _sync_lock:
        cards = auto_toeic_cards(lid)      # 同時有兩個請求時，後到的不重複處理
        l = learner(lid)
        st = db.session.get(Student, l['student_id']) if l['student_id'] else None
        if not cards or not st or st.status == 'demo':
            return ''
        why, changed, done = '', False, ''
        if st.status not in ('pending', 'active'):
            why = f'帳號目前是{accounts.account_label(st)}'
        elif st.password_hash and _phone_differs(st.phone, l['phone']):
            why = '帳號的電話與學員資料不一致，請至學員審核開通確認是否為同一人'
        if not why:
            start = min(x['start_date'] for x in cards)
            end = '' if any(not x['shown'] for x in cards) else max(x['shown'] for x in cards)
            want = dict(accounts.default_entry('toeic'), open_from=_exams.open_from_for('toeic', start, today()), course_start=start, course_end=end)
            access, changed = accounts.merge_access(_exams.access_of(st) or {}, dict(toeic=want))
            was = st.status
            if changed or was == 'pending':
                now, e = datetime.utcnow(), access['toeic']
                rounds = f'模考 {accounts.TOEIC_ROUNDS} 回'
                done = (f"多益（單字庫、{rounds}）" + (f"，{e['open_from'].replace('-', '/')} 起可使用" if (e.get('open_from') or '') > today().isoformat() else '')
                        + (f"，使用至 {e['course_end'].replace('-', '/')}" if e.get('course_end') else ''))
                st.access = json.dumps(access, ensure_ascii=False)
                st.courses = json.dumps(list(dict.fromkeys(accounts.courses_of(st) + ['toeic'])))
                st.status, st.approved_at, st.cls_ok_at = 'active', st.approved_at or now, st.cls_ok_at or now
                st.staff_ok_at, st.staff_ok_by = now, AI_AUTO_BY
                if was == 'pending' or st.check_state not in ('fix', 'moved'):
                    st.check_state = 'todo'
                note = f'【多益方案】{today().isoformat()} 自動開通：{done}'
                on = {k for k, v in access.items() if isinstance(v, dict) and v.get('on')}
                rest = [e_['name'] for e_ in _exams.EXAMS if e_['key'] in accounts.auto_open_exams(st) - on] if was == 'pending' else []
                if rest:      # 還有其他科目要由校區設定（日韓文的級數等）：列入「待校區修正」，才不會因為已開通而漏掉
                    st.check_state = 'fix'
                    note += f"；{'、'.join(rest)}請校區設定"
                st.checked_at = st.checked_by = None
                if st.check_state == 'todo' and all(x['ai_auto'] == 2 for x in cards):      # 使用者同意的批次開通：內容固定，不用管理者逐筆檢查
                    st.check_state, st.checked_at, st.checked_by = 'ok', now, '批次開通'
                st.staff_note = ((st.staff_note or '').rstrip() + '\n' + note).strip()[:2000]
                db.session.commit()
        with Tx() as c:
            for x in cards:
                c.execute(f'UPDATE cards SET ai_auto=?, ai_end={CARD_SHOWN} WHERE id=?', (0 if why else 1, x['id']))
            if why or done:
                log(c, lid, 'AI學習系統', f'多益未自動開通：{why}' if why else f'已自動開通：{done}', by='系統')
    if done:
        admin.log_action('多益方案自動開通 AI學習系統', f'學生#{st.id}')
    return f'AI學習系統已自動開通：{done}' if done else f'AI學習系統的多益未自動開通：{why}' if why else ''


def _auto_follow(lid):
    """方案的結束日改了：多益的使用期限原本就是方案結束日的，跟著改；工作人員另外設定過期限的只延長、不縮短。"""
    import exams as _exams
    smap = subject_map()
    Student, db = _['Student'], _['db']
    with _sync_lock:
        cards = [x for x in q(f'SELECT cards.*, {CARD_SHOWN} AS shown FROM cards WHERE learner_id=? AND ai_auto IN (0, 1) AND active=1 AND deleted_at IS NULL', (lid,)) if is_toeic_card(x, smap)]
        moved = [x for x in cards if (x['ai_end'] or '') != x['shown']]
        l = learner(lid)
        st = db.session.get(Student, l['student_id']) if moved and l['student_id'] else None
        acc = _exams.access_of(st) if st else None
        e = (acc or {}).get('toeic')
        done = ''
        if isinstance(e, dict) and e.get('on') and e.get('course_end'):
            last = lambda k: '' if any(not x[k] for x in cards) else max(x[k] for x in cards)  # noqa: E731
            old, new = last('ai_end'), last('shown')
            if e['course_end'] != new and (e['course_end'] == old or (old and e['course_end'] > old and (not new or new > e['course_end']))):
                done = f"多益使用期限隨方案調整：{e['course_end'].replace('-', '/')} → {new.replace('-', '/') or '不限'}"
                acc['toeic'] = dict(e, course_end=new)
                st.access = json.dumps(acc, ensure_ascii=False)
                db.session.commit()
        with Tx() as c:
            c.execute(f'UPDATE cards SET ai_end={CARD_SHOWN} WHERE learner_id=? AND ai_auto IN (0, 1)', (lid,))
            if done:
                log(c, lid, 'AI學習系統', done, by='系統')
    return done


def ai_auto_sweep():
    """處理還沒自動開通的多益方案、以及結束日改過的方案。回每位學員的說明文字。"""
    if not is_open():
        return []
    out = [_auto_open(r['learner_id']) for r in q("SELECT DISTINCT c.learner_id FROM cards c JOIN learners l ON l.id=c.learner_id "
                                                   "WHERE (c.ai_auto IS NULL OR c.ai_auto=2) AND c.active=1 AND l.status<>'demo'")]
    out += [_auto_follow(r['learner_id']) for r in q('SELECT DISTINCT learner_id FROM cards WHERE ai_auto IN (0, 1) AND active=1 '
                                                      f"AND COALESCE(ai_end, '')<>{CARD_SHOWN}")]
    return [x for x in out if x]


def _ai_auto_after(resp):
    """每次送出資料後檢查一次：方案從哪個入口加入、從哪裡延長，都不會漏掉。出錯不影響原本的操作，下次再處理。"""
    if resp.status_code >= 400 or not (g.get('ai_dirty') or (request.method == 'POST' and request.blueprint in ('cls', 'agr', 'admin', 'accounts'))):
        return resp
    try:
        done = ai_auto_sweep()
        if done and admin.current_user() and resp.status_code in (302, 303):
            for x in done[:3]:
                flash(x, 'ok')
    except Exception:
        _['db'].session.rollback()
        _['app'].logger.exception('多益自動開通失敗')
    return resp


def ai_account(l):
    """學員頁的「AI學習系統」按鈕：連結的帳號、狀態標籤（label、tone）、滑鼠提示（tip）、還沒開通的購課。"""
    import accounts
    import exams as _exams
    if not l or not l['student_id']:
        return None
    st = _['db'].session.get(_['Student'], l['student_id'])
    if not st:
        return None
    acc = _exams.access_of(st) or {}
    opened = {k for k, v in acc.items() if isinstance(v, dict) and v.get('on')}
    missing = sorted({accounts.COURSE_BY_KEY[p['course']]['name'] for p in purchases_of_learner(l['id'])
                      if p['exam'] not in opened and not p.get('moved')})
    status = accounts.account_label(st)
    auto = (st.staff_ok_by or '') == AI_AUTO_BY
    states = {_exams.entry_state(acc[k]) for k in opened}
    if st.status != 'active':
        label, tone = status, 'warn'
    elif missing:
        label, tone = '有購課未開通', 'warn'
    elif not opened:
        label, tone = '未開通', ''
    elif 'open' in states or (auto and 'not_yet' in states):
        label, tone = '已自動開通' if auto else '已開通', 'ok'
    else:
        label, tone = ('尚未開始', '') if 'not_yet' in states else ('已到期', '')
    tip = [f'帳號：{st.email or "未填電子郵件"}（{status}）']
    if opened:
        t = today().isoformat()
        tip.append('開通科目：' + '、'.join(e['name'] + (f"（{acc[e['key']]['open_from'].replace('-', '/')} 起可使用）" if (acc[e['key']].get('open_from') or '') > t else '')
                                        for e in _exams.EXAMS if e['key'] in opened))
    elif is_moved(l):
        tip.append('AI學習系統未開通（舊系統搬過來）')
    if missing:
        tip.append('購課尚未開通：' + '、'.join(missing))
    if not st.password_hash:
        tip.append('學生尚未設定密碼')
    return dict(st=st, status=status, missing=missing, label=label, tone=tone, tip='\n'.join(tip))

# ---------------------------------------------------------------------------
# 報到與扣堂
# ---------------------------------------------------------------------------

def sessions_on(day, branch=''):
    """某天有上的課（含停課標記、已報到人數、選課人數）。branch：只看某校區（線上另外算一個）。"""
    out = []
    for co in all_courses():
        if not runs_on(co, day):
            continue
        if branch and branch not in co['modes']:
            continue
        co['suspended'] = bool(suspended(co['id'], day))
        co['checked'] = q1('SELECT COUNT(*) n FROM attendance WHERE course_id=? AND day=? AND cancelled_at IS NULL AND mode<>\'缺課\'',
                           (co['id'], day.isoformat()))['n']
        co['size'] = class_size(co['id'])
        co['by_mode'] = mode_counts(co, day) if len(co['modes']) > 1 else []
        co['units'] = course_units(co['id'], day=day)
        co['last'] = last_class(co['id'], day) if co['units'] else None
        out.append(co)
    return out


def mode_counts(co, day):
    """線上與實體同時上課的課程：依學員選的上課方式分組，各組已報到／選課人數。
    回 [(上課方式, 已報到, 選課人數)]，照課程設定的方式排，選課資料裡有但課程已拿掉的方式排最後。"""
    size = {r['mode']: r['n'] for r in q('SELECT e.mode, COUNT(*) n FROM enrollments e JOIN learners l ON l.id=e.learner_id '
                                         "WHERE e.course_id=? AND e.removed_at IS NULL AND l.status<>'demo' GROUP BY e.mode", (co['id'],))}
    done = {r['mode']: r['n'] for r in q('SELECT e.mode, COUNT(*) n FROM attendance a JOIN enrollments e ON e.learner_id=a.learner_id '
                                         'AND e.course_id=a.course_id AND e.removed_at IS NULL '
                                         'WHERE a.course_id=? AND a.day=? AND a.cancelled_at IS NULL AND a.mode<>\'缺課\' GROUP BY e.mode', (co['id'], day.isoformat()))}
    order = list(co['modes']) + sorted(m for m in size if m not in co['modes'])
    return [(m, done.get(m, 0), size.get(m, 0)) for m in order if m in co['modes'] or size.get(m)]


def roll(co, day):
    """點名單：每位選課學員這一天的狀態與剩餘堂數。"""
    rows = []
    for r in roster(co['id']):
        att = q1('SELECT * FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND cancelled_at IS NULL' + ABSENT_LAST,
                 (r['id'], co['id'], day.isoformat()))
        c = conn()
        try:
            card_id, info = usable_card(c, r['id'], co['subject_id'], day, co['deduct'])
        finally:
            c.close()
        left = None
        wk = None
        plan = level = ''
        if card_id:
            c = conn()
            try:
                level = level_note(c, co['subject_id'], charge_subject(c, card_id, co['subject_id'], co['deduct'])) if co['deduct'] else ''
                left = stop_left(c, card_id, day) if info is True else pool_left(c, card_id, co['subject_id'])
                wk = week_left(c, card_id, day) if info is True else None
            finally:
                c.close()
            plan = q1('SELECT plan_name FROM cards WHERE id=?', (card_id,))['plan_name']
        att = mark_free([att])[0] if att else None
        absent = att if att and att['mode'] == ABSENT_MODE else None
        if absent:
            att = None
        rows.append(dict(learner=r, mode=r['mode'], att=att, absent=absent, ok=bool(card_id) or bool(absent), unlimited=info is True and left is None,
                         left=left, week=wk, plan=plan, level=level, problem='' if card_id else info))
    return rows


def mark_free(rows):
    """出席紀錄加上 free：這一筆算在不限堂數（時間制）的科目，畫面不寫「扣 N 堂」（2026-12-30 使用者要求「不限堂數不扣堂 不扣堂拿掉」）。
    只影響顯示，已上堂數照樣累計；停課補課期間只能上固定堂數，照常寫出。"""
    cards, out = {}, []
    for a in rows:
        a = dict(a)
        cid = a.get('card_id')
        if cid and cid not in cards:
            card = q1('SELECT plan_name, stop_from FROM cards WHERE id=?', (cid,))
            cards[cid] = card and (is_timed(card['plan_name']), card['stop_from'],
                                   {x['subject_id'] for x in q('SELECT subject_id FROM card_subjects WHERE card_id=? AND quota IS NULL', (cid,))})
        k = cards.get(cid)
        a['free'] = bool(k and (k[0] or a['subject_id'] in k[2]) and not (k[1] and a['day'] > k[1]))
        out.append(a)
    return out


def walkins(co, day):
    """臨時報到：這一天報到了、但沒有選這門課的學員（名單上找不到人時由工作人員搜尋後報到）。"""
    return mark_free(q("SELECT a.*, l.name, l.student_no, l.branch, l.origin FROM attendance a JOIN learners l ON l.id=a.learner_id "
             "WHERE a.course_id=? AND a.day=? AND a.cancelled_at IS NULL AND NOT EXISTS (SELECT 1 FROM enrollments e "
             "WHERE e.learner_id=a.learner_id AND e.course_id=a.course_id AND e.removed_at IS NULL) ORDER BY l.name",
             (co['id'], day.isoformat())))


def mine(by):
    """這筆出席是不是目前登入的人登記的（by 是 who() 寫的「名字（帳號）」，改過名字也認得帳號）。"""
    u = admin.current_user()
    return bool(u and (by or '').endswith(f"（{u['username']}）"))


def locked(by):
    """唯讀人員只能更正自己登記的出席，別人登記的不能取消或改。"""
    return admin.is_readonly() and not mine(by)


OTHERS_MSG = '此筆由其他人員登記，唯讀帳號僅可更正本人登記的出席'


def others_absent(c, lid, course_id, day):
    """唯讀人員要報到的這一堂，是不是已由別人標缺課（改成報到＝更正別人的紀錄）。"""
    a = c.execute('SELECT mode, by FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND cancelled_at IS NULL' + ABSENT_LAST,
                  (lid, course_id, day.isoformat())).fetchone()
    return bool(a and a['mode'] == ABSENT_MODE and locked(a['by']))


def check_in(c, lid, co, day, mode, enrolled=None):
    """報到一位學員：找卡、扣堂、寫紀錄。回 (成功?, 訊息)。
    這一堂已標缺課（已扣堂）時：工作人員改成報到＝更正紀錄，不再扣；學生雲端補課＝另外再扣一次、多一筆紀錄。"""
    a = c.execute('SELECT * FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND cancelled_at IS NULL' + ABSENT_LAST,
                  (lid, co['id'], day.isoformat())).fetchone()
    again = a['id'] if a and a['mode'] == ABSENT_MODE and mode == MAKEUP_MODE else None
    if a and a['mode'] == ABSENT_MODE and mode not in (ABSENT_MODE, MAKEUP_MODE):
        c.execute('UPDATE attendance SET mode=?, by=?, at=? WHERE id=?', (mode, who(), now_str(), a['id']))
        log(c, lid, '扣堂', f"{day.isoformat()}「{co['name']}」缺課改為報到（{mode}），"
                         f"缺課時已扣堂，不再扣")
        return True, ''
    if a and not again:
        return False, '已標缺課' if a['mode'] == ABSENT_MODE else '已報到'
    card_id, info = usable_card(c, lid, co['subject_id'], day, co['deduct'], weekly=not again)
    if not card_id:
        return False, info
    deducted = co['deduct'] or 0     # 不限堂數也照扣（累計已上堂數），只是不會用完
    sid = charge_subject(c, card_id, co['subject_id'], deducted) if deducted else co['subject_id']
    gift_n = charge(c, card_id, sid, deducted, info is True) if deducted else 0
    aid = c.execute('INSERT INTO attendance (learner_id, course_id, day, mode, card_id, subject_id, deducted, gift_n, by, at, makeup_of) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                    (lid, co['id'], day.isoformat(), mode, card_id, sid, deducted, gift_n, who(), now_str(), again)).lastrowid
    line().on_charge(c, aid)
    note = f'，原選{enrolled}、本堂改{mode}' if enrolled and enrolled != mode else '（缺課後補看）' if again else ''
    log(c, lid, '扣堂', f"{day.isoformat()}「{co['name']}」（{mode}）報到" + note
        + (deduct_note(c, card_id, day, co['subject_id'], sid, deducted, gift_n, info is True) if deducted else '，本課程不扣堂'))
    return True, ''


def gift_note(n, gift_n):
    """學員紀錄標出這次扣的是付費堂還是贈課。"""
    if not gift_n:
        return ''
    return '（贈課）' if gift_n >= n else f'（付費 {n - gift_n} 堂、贈課 {gift_n} 堂）'


def on_leave(c, lid, day):
    """學員這一天有沒有已核准的請假。"""
    d = day.isoformat()
    return bool(c.execute("SELECT 1 FROM leaves WHERE learner_id=? AND status='approved' AND start<=? AND end>=?", (lid, d, d)).fetchone())


def mark_absent(c, lid, co, day, handout=False):
    """把沒來的學員標缺課：照扣堂（和報到同一套找卡規則），之後可以雲端補課。回 (成功?, 訊息)。
    handout：沒報到但拿了講義，視同扣課（講義盤點用），扣法相同，紀錄寫明原因。"""
    if c.execute('SELECT 1 FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND cancelled_at IS NULL',
                 (lid, co['id'], day.isoformat())).fetchone():
        return False, '已報到或已標缺課'
    if day > today():
        return False, '課程尚未上課'
    if on_leave(c, lid, day):
        return False, '當天已核准請假'
    card_id, info = usable_card(c, lid, co['subject_id'], day, co['deduct'])
    if not card_id:
        return False, info
    deducted = co['deduct'] or 0     # 不限堂數也照扣（累計已上堂數），只是不會用完
    sid = charge_subject(c, card_id, co['subject_id'], deducted) if deducted else co['subject_id']
    gift_n = charge(c, card_id, sid, deducted, info is True) if deducted else 0
    aid = c.execute('INSERT INTO attendance (learner_id, course_id, day, mode, card_id, subject_id, deducted, gift_n, by, at, absent_at, handout) '
                    'VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                    (lid, co['id'], day.isoformat(), ABSENT_MODE, card_id, sid, deducted, gift_n, who(), now_str(), now_str(), int(handout))).lastrowid
    line().on_charge(c, aid)
    log(c, lid, '缺課', f"{day.isoformat()}「{co['name']}」{'未報到但已拿講義，視同扣課' if handout else '缺課'}"
        + (deduct_note(c, card_id, day, co['subject_id'], sid, deducted, gift_n, info is True) if deducted else '，本課程不扣堂'))
    return True, ''


def absence_numbers(c, card_id):
    """方案卡的缺課：(缺課堂數, 尚未補課的堂數)。缺課堂數含之後已補課的；尚未補課的＝還能補的。"""
    r = c.execute('SELECT COALESCE(SUM(a.deducted),0) n, COALESCE(SUM(CASE WHEN a.mode=? AND NOT ' + MADE_UP + ' THEN a.deducted ELSE 0 END),0) owed FROM attendance a '
                  'WHERE a.card_id=? AND a.absent_at IS NOT NULL AND a.cancelled_at IS NULL', (ABSENT_MODE, card_id)).fetchone()
    return r['n'], r['owed']


def cancel_check_in(c, att_id):
    """取消報到：補回當初扣的那張卡。卡已停用或已不含這一科時不補，請工作人員手動調整。"""
    a = c.execute('SELECT * FROM attendance WHERE id=? AND cancelled_at IS NULL', (att_id,)).fetchone()
    if not a:
        return False, '找不到這筆報到紀錄'
    msg = ''
    if a['deducted']:
        cs = c.execute('SELECT 1 FROM card_subjects cs JOIN cards ON cards.id=cs.card_id WHERE cs.card_id=? AND cs.subject_id=? AND cards.active=1',
                       (a['card_id'], a['subject_id'])).fetchone()
        if cs:
            c.execute('UPDATE card_subjects SET used=MAX(0, used-?) WHERE card_id=? AND subject_id=?', (a['deducted'], a['card_id'], a['subject_id']))
            msg = f"，補回 {a['deducted']} 堂"
        else:
            msg = '，原方案已停用或已不含這一科，未自動補回，請至學員頁手動調整'
    c.execute('UPDATE attendance SET cancelled_at=?, cancelled_by=? WHERE id=?', (now_str(), who(), att_id))
    c.execute('UPDATE attendance SET makeup_of=NULL WHERE makeup_of=?', (att_id,))     # 缺課取消了，補看那一筆就是一般的雲端補課
    co = c.execute('SELECT name FROM courses WHERE id=?', (a['course_id'],)).fetchone()
    log(c, a['learner_id'], '扣堂', f"取消 {a['day']}「{co['name'] if co else ''}」的{a['mode'] if a['mode'] in (ABSENT_MODE, MAKEUP_MODE) else '報到'}{msg}")
    line().on_charge_cancelled(c, att_id)
    return True, msg


def history(lid, limit=200):
    return mark_free(q('SELECT a.*, ' + MADE_UP + ' AS made_up, c.name AS course_name, c.replay_url, s.name AS subject_name FROM attendance a LEFT JOIN courses c ON c.id=a.course_id '
             'LEFT JOIN subjects s ON s.id=a.subject_id WHERE a.learner_id=? ORDER BY a.day DESC, a.id DESC LIMIT ?', (lid, limit)))


# ---------------------------------------------------------------------------
# 停課延期、請假
# ---------------------------------------------------------------------------

def extension_plan(c, first, days):
    """停課延期試算：每張在停課第一天有效的卡，延長「停課期間內，學員選的課裡有這張卡的科目、且那天有上課」的天數。"""
    last = first + timedelta(days=days - 1)
    out = []
    for card in c.execute('SELECT * FROM cards WHERE active=1 AND start_date<=? AND (end_date IS NULL OR end_date>=?)',
                          (last.isoformat(), first.isoformat())).fetchall():
        if not card['end_date']:
            continue
        subs = {r['subject_id'] for r in c.execute('SELECT subject_id FROM card_subjects WHERE card_id=? AND COALESCE(lent,0)=0', (card['id'],))}
        subs |= extra_ids(card['plan_name'], subs)
        wds = {r['weekday'] for r in c.execute('SELECT c.weekday, c.subject_id FROM enrollments e JOIN courses c ON c.id=e.course_id '
                                               'WHERE e.learner_id=? AND e.removed_at IS NULL', (card['learner_id'],)).fetchall()
               if r['subject_id'] in subs}
        end = pdate(card['end_date'])
        n = sum(1 for i in range(days) if (first + timedelta(days=i)).weekday() in wds and first + timedelta(days=i) <= end)
        if n:
            out.append(dict(card=card, added=n, before=card['end_date'], after=(end + timedelta(days=n)).isoformat()))
    return out


def shift_card_end(c, card_id, delta_days, same_makeup=False):
    """方案結束日往後（或往前）移，單獨設定過的補課期限跟著移同樣天數。
    same_makeup＝自動算的補課期限也只移同樣天數（停課補課用）：英文堂數制的補課期間和上課期間一樣長，
    結束日延 7 天時自動算的會多出 14 天，差太多就把補課期限固定成「原本的＋延長天數」。"""
    card = c.execute('SELECT cards.*, ' + CARD_UNTIL + ' AS until FROM cards WHERE id=?', (card_id,)).fetchone()
    if not card or not card['end_date']:
        return None, None
    new = (pdate(card['end_date']) + timedelta(days=delta_days)).isoformat()
    c.execute('UPDATE cards SET end_date=? WHERE id=?', (new, card_id))
    until = pdate(card['until']) + timedelta(days=delta_days)
    if card['makeup_end']:
        c.execute('UPDATE cards SET makeup_end=? WHERE id=?', (until.isoformat(), card_id))
    elif same_makeup:
        auto = c.execute('SELECT ' + CARD_UNTIL + ' AS until FROM cards WHERE id=?', (card_id,)).fetchone()['until']
        if abs((pdate(auto) - until).days) > 3:      # 3 天內是月底天數不同造成的，照自動算的
            c.execute('UPDATE cards SET makeup_end=? WHERE id=?', (until.isoformat(), card_id))
    if card['stop_from'] and not same_makeup and today().isoformat() <= card['stop_from']:
        # 還沒進入停課延長期間就請假：請假延長的是可以不限堂數上課的時間，停課補課那段跟著往後
        c.execute('UPDATE cards SET stop_from=? WHERE id=?', ((pdate(card['stop_from']) + timedelta(days=delta_days)).isoformat(), card_id))
    return card['end_date'], new


def give_stop_lessons(c, card, n):
    """算時間的方案停課延期後，延長的那段時間共可上幾堂（多次延期會累加）。card＝延期前的方案卡。"""
    c.execute('UPDATE cards SET stop_from=?, stop_n=? WHERE id=?', (card['stop_from'] or card['end_date'], (card['stop_n'] or 0) + n, card['id']))


# 停課不再自動延長方案期限（2026-12-21 使用者要求「因為國定假日跟老師請假造成的，學生端只要顯示紀錄，日期不要做變化」）：
# 停課只留紀錄（owed_sessions 即時算出），方案快到期時由工作人員在學員頁「停課影響紀錄」手動延期（stop_extend）。
# 以前（2026-12-16～12-21）自動延長的天數記在 suspension_items／extension_items，取消停課時照樣扣回；
# 要全部還原成原本方案日期用 tools/revert_auto_extend.py。
SUSPEND_EXTEND_DAYS = 7     # 只用於舊紀錄說明；新的停課不自動延長，建議天數見 STOP_WEEK_DAYS


def checked_in_count(course_id, day):
    """某門課某一天尚未取消的報到（含缺課）人數；補登過去日期的停課前要先取消。"""
    r = q('SELECT COUNT(DISTINCT learner_id) AS n FROM attendance WHERE course_id=? AND day=? AND cancelled_at IS NULL',
          (course_id, day.isoformat()))
    return r[0]['n'] if r else 0


def suspend_course(c, co, day, reason=''):
    """登記某門課某一天停課（只留紀錄，不延長方案期限）。回 (停課 id, 受影響學員人數)，並在每位學員紀錄寫一筆。"""
    sid = c.execute('INSERT INTO suspensions (course_id, day, reason, by, at) VALUES (?,?,?,?,?)',
                    (co['id'], day.isoformat(), reason, who(), now_str())).lastrowid
    ds = day.isoformat()
    lids = sorted({e['learner_id'] for e in c.execute(
        'SELECT learner_id FROM enrollments WHERE course_id=? AND substr(created_at,1,10)<=? AND (removed_at IS NULL OR substr(removed_at,1,10)>?)',
        (co['id'], ds, ds)).fetchall()})
    for lid in lids:
        log(c, lid, '停課紀錄', f"{ds}「{co['name']}」停課{('（' + reason + '）') if reason else ''}，已記錄，方案期限不變（到期前由工作人員判斷延期）")
    line().on_stop(c, sid)
    return sid, len(lids)


def unsuspend(c, sid):
    """取消停課；以前自動延長過方案期限的（suspension_items）一併扣回。"""
    s = c.execute('SELECT s.*, co.name AS course_name FROM suspensions s LEFT JOIN courses co ON co.id=s.course_id '
                  'WHERE s.id=? AND s.cancelled_at IS NULL', (sid,)).fetchone()
    if not s:
        return False
    c.execute('UPDATE suspensions SET cancelled_at=? WHERE id=?', (now_str(), sid))
    for it in c.execute('SELECT * FROM suspension_items WHERE susp_id=?', (sid,)).fetchall():
        before, after = shift_card_end(c, it['card_id'], -it['added'])
        card = c.execute('SELECT learner_id, plan_name FROM cards WHERE id=?', (it['card_id'],)).fetchone()
        if card:
            log(c, card['learner_id'], '停課延期', f"取消 {s['day']}「{s['course_name']}」停課，方案「{card['plan_name']}」扣回 {it['added']} 天（{before} → {after}）")
    c.execute('DELETE FROM suspension_items WHERE susp_id=?', (sid,))
    line().on_stop(c, sid, back=True)
    return True


def _card_for_record(cards, subject_id, day):
    """停課那一天這門課的科目由哪張方案負責：含該科目（或較低程度）、那天在期間內（含補課期間）的有效方案，先到期的。"""
    ok = [cd for cd in cards if cd['active'] and subject_id in cd['_subs'] and (not cd['start_date'] or cd['start_date'] <= day)
          and (not cd['makeup_until'] or cd['makeup_until'] >= day)]
    ok.sort(key=lambda cd: (cd['end_date'] or '9999'))
    return ok[0] if ok else None


def stop_records(lid, rows=None):
    """學員的停課影響紀錄（後台學員頁），依方案分組。回 [dict(card, rows, skipped, pending, due)]，card 為 None＝找不到對應方案。
    rows＝列入紀錄的（counted：STOP_RATE_FROM 起看出席率超過一半，更早的看當月這門課出席 STOP_MIN_MONTHLY 次以上），skipped＝出席未滿、不列入的（收在「未列入」）。
    due＝還有待處理的紀錄、方案結束日在 STOP_DUE_DAYS 天內（或剛過期），而且照建議延長後的日期還沒過去，該請工作人員判斷延期多久。
    suggest_n＝算時間的方案在延長期間可上幾堂（停掉的每門課一次扣幾堂相加，stop_lessons_of）。suggest＝建議延長幾天（待處理的每一週補 STOP_WEEK_DAYS 天，已延期過的那一週不重複算），
    suggest_end／suggest_until＝照建議延長後的結束日與補課期限。
    rows＝已經算好的這位學員的 owed_sessions（列總表時一次算完再分給每位，不要逐位重算）。"""
    if rows is None:
        rows = owed_sessions(lid)
    if not rows:
        return []
    cards = cards_of(lid, include_inactive=True)
    smap = subject_map()
    for cd in cards:
        ids = {s['subject_id'] for s in cd['subjects']}
        cd['_subs'] = ids | extra_ids(cd['plan_name'], ids, smap)
    t = today()
    groups = {}
    for r in rows:
        cd = _card_for_record(cards, r['course']['subject_id'], r['day'])
        g = groups.setdefault(cd['id'] if cd else 0, dict(card=cd, rows=[], skipped=[]))
        r['key'] = f"{r['course']['id']}|{r['day']}"
        # 不符合列入條件（counted）的不列入（已手動處理過的照樣列出）。即將停課的也一樣，出席滿了才自動列入
        # （2026-12-30 使用者要求「一個月有出席三次的課才在補課範圍」，原本未來的停課一律先列著）
        (g['rows'] if r['counted'] or r['status'] in ('extended', 'waived') else g['skipped']).append(r)
    out = []
    for g in groups.values():
        if not g['rows'] and not g['skipped']:
            continue
        g['rows'].sort(key=lambda x: x['day'], reverse=True)
        g['skipped'].sort(key=lambda x: x['day'], reverse=True)
        g['pending'] = [r for r in g['rows'] if r['status'] == 'owed' and not r['future']]
        cd = g['card']
        ed = pdate(cd['end_date']) if cd else None
        g['days_left'] = (ed - t).days if ed else None
        g['by_time'] = bool(ed and cd['by_time'])
        g['by_week'] = bool(ed and (cd['has_pool'] or cd['by_time']))
        given = {week_of(r['day']) for r in g['rows'] if r['status'] == 'extended'}
        for r in g['rows']:
            r['week'] = week_of(r['day']) if g['by_week'] and week_of(r['day']) not in given else ''
            r['lessons'] = stop_lessons_of(r['course']) if g['by_time'] and r['status'] != 'extended' else 0
        g['weeks'] = len({r['week'] for r in g['pending'] if r['week']})
        g['suggest'] = STOP_WEEK_DAYS * g['weeks']
        g['suggest_n'] = sum(r['lessons'] for r in g['pending'])
        g['suggest_end'] = (ed + timedelta(days=g['suggest'])).isoformat() if g['suggest'] else ''
        g['suggest_until'] = (pdate(cd['makeup_until']) + timedelta(days=g['suggest'])).isoformat() if g['suggest'] else ''
        if cd and cd['hide_makeup']:
            g['suggest_until'] = g['suggest_end']      # 先不顯示補課期間
        # 過期已久：照建議延長後仍是過去的日期（天數一律從原結束日起算）。這種和離到期還有一段時間的都不列入待處理，
        # 紀錄留在學員頁（2026-12-31 使用者要求「建議延後日期也還是過去的話就不出現」「剩即將到期的 還有一段時間也不出現」）
        g['past'] = bool(ed and ed + timedelta(days=g['suggest']) < t)
        g['due'] = bool(g['pending'] and ed and (ed - t).days <= STOP_DUE_DAYS and not g['past'])
        out.append(g)
    out.sort(key=lambda g: (not g['due'], g['card'] is None, (g['card'] or {}).get('end_date') or '9999'))
    return out


def near_due_ids():
    """有方案快到期（STOP_DUE_DAYS 天內，含已過期）的學員編號：先用這個篩，沒有的不用往下算。"""
    return {r['learner_id'] for r in q('SELECT DISTINCT learner_id FROM cards WHERE deleted_at IS NULL AND end_date IS NOT NULL AND end_date<=?',
                                       ((today() + timedelta(days=STOP_DUE_DAYS)).isoformat(),))}


def stop_due_list(branch_check=None, due_only=False):
    """所有學員裡，方案快到期（STOP_DUE_DAYS 天內）還有停課影響紀錄待處理的：後台首頁待辦的件數（停課影響紀錄頁用 stop_events）。
    due_only＝只要快到期的（後台首頁只用到這個件數），沒有快到期方案的學員不往下算，首頁才不會等很久。"""
    by_lid = {}
    near = near_due_ids() if due_only else None
    for r in owed_sessions():       # 全部學員只算一次：逐位重算時這一頁與後台首頁要等十幾秒
        by_lid.setdefault(r['learner_id'], []).append(r)
    out = []
    for lid in sorted(by_lid):
        # 只有當月出席滿次數（counted）、還沒處理、已經停過課的才可能列入，其他學員不用往下算
        if not any(r['counted'] and r['status'] == 'owed' and not r['future'] for r in by_lid[lid]):
            continue
        if due_only and lid not in near:
            continue
        l = learner(lid)
        if not l or l['status'] == 'demo' or (branch_check and not branch_check(l)):
            continue
        for g in stop_records(lid, by_lid[lid]):
            if g['pending'] and (g['due'] or not due_only):
                out.append(dict(l=l, card=g['card'], pending=len(g['pending']), days_left=g['days_left'], due=g['due'],
                                suggest=g['suggest'], suggest_n=g['suggest_n'], suggest_end=g['suggest_end'], suggest_until=g['suggest_until']))
    out.sort(key=lambda x: (not x['due'], x['days_left'] if x['days_left'] is not None else 99999, x['l']['name']))
    return out


def stop_events(branch_check=None, s=''):
    """停課影響紀錄（2026-12-31 使用者要求「列出事件 展開看被影響的學員」）：一次停課一筆，裡面是受影響的學員。回 (待處理的事件, 已處理的事件)。
    單一課程停課＝一門課一天一筆；全校停課＝同一個名稱、日期連續的算同一筆（幾門課都停也只有一筆）。
    待處理只列該判斷的方案（stop_records 的 due：快到期、建議日期還沒過去），其他的等進入期限內自動出現；已處理＝工作人員延長過或標為不延長的。
    只算 branch_check 看得到的學員，人數也是。s＝姓名、學號。事件是 dict(first, last, kind, reason, course, place, people, n)，一位學員的一張方案一筆。"""
    by_lid = {}
    for r in owed_sessions():       # 全部學員只算一次，不要逐位重算
        by_lid.setdefault(r['learner_id'], []).append(r)
    ls = {l['id']: l for l in q("SELECT * FROM learners WHERE status<>'demo'")}
    t = today()
    near = near_due_ids()
    span, prev = {}, None           # 全校停課的日期 → 那一筆的第一天
    for d, name in sorted(closures(t - timedelta(days=OWED_BACK), t + timedelta(days=OWED_AHEAD)).items()):
        span[d.isoformat()] = span[prev[0].isoformat()] if prev and prev[1] == name and d - prev[0] == timedelta(days=1) else d.isoformat()
        prev = (d, name)
    last = {f: d for d, f in sorted(span.items())}
    todo, done = {}, {}
    for lid, mine in by_lid.items():
        l = ls.get(lid)
        if not l or (branch_check and not branch_check(l)) or (s and s.lower() not in f"{l['name']} {l['student_no'] or ''}".lower()):
            continue
        # 沒有快到期方案、也沒有處理過的學員不用往下算
        if not any(r['status'] in ('extended', 'waived') or (lid in near and r['counted'] and r['status'] == 'owed') for r in mine):
            continue
        for g in stop_records(lid, mine):
            for r in g['rows']:
                if r['status'] in ('extended', 'waived'):
                    evs = done
                elif g['due'] and r['status'] == 'owed' and not r['future']:
                    evs = todo
                else:
                    continue
                whole = r['kind'] == '全校停課'
                first = span.get(r['day'], r['day']) if whole else r['day']
                e = evs.setdefault((first, 0 if whole else r['course']['id']), dict(
                    first=first, last=last.get(first, first) if whole else first, kind=r['kind'], reason=r['reason'], course=None if whole else r['course'],
                    place='' if whole else '、'.join(campus_short(m) for m in r['course']['modes']), people={}))
                e['people'].setdefault((lid, g['card']['id'] if g['card'] else 0), dict(l=l, g=g, rows=[]))['rows'].append(r)
    out = []
    for evs in (todo, done):
        for e in evs.values():
            for x in e['people'].values():
                x['rows'].sort(key=lambda r: (r['day'], r['course']['start']))
            e['people'] = sorted(e['people'].values(), key=lambda x: (x['g']['days_left'] if x['g']['days_left'] is not None else 99999, x['l']['name']))
            e['n'] = len({x['l']['id'] for x in e['people']})
        out.append(sorted(evs.values(), key=lambda e: (e['first'], (e['course'] or {}).get('start') or ''), reverse=True))
    return tuple(out)


def makeup_options(lid):
    """學員可以改成雲端補課的場次：選了的課、最近 MAKEUP_BACK 天、已經下課、沒停課、還沒報到。
    每筆是課程 dict 加上 day、absent（櫃台已記缺課）。還沒上的課不能先改。"""
    t = today()
    now_m = datetime.now(TW).hour * 60 + datetime.now(TW).minute
    done = {(a['course_id'], a['day']) for a in q('SELECT course_id, day FROM attendance WHERE learner_id=? AND cancelled_at IS NULL AND day>=? '
                                                   'AND mode<>?', (lid, (t - timedelta(days=MAKEUP_BACK)).isoformat(), ABSENT_MODE))}
    missed = []
    # 標了缺課的那一堂：方案（含補課期間）還有效就可以雲端補課（另外扣堂），不受 MAKEUP_BACK 天限制
    smap, tmap = subject_map(), {x['id']: x for x in teachers()}
    for a in q('SELECT a.day, a.card_id, co.* FROM attendance a JOIN courses co ON co.id=a.course_id JOIN cards ON cards.id=a.card_id '
               'WHERE a.learner_id=? AND a.mode=? AND a.cancelled_at IS NULL AND NOT ' + MADE_UP + ' AND a.day<? AND cards.active=1 '
               'AND (cards.end_date IS NULL OR ' + CARD_UNTIL + '>=?)', (lid, ABSENT_MODE, (t - timedelta(days=MAKEUP_BACK)).isoformat(), t.isoformat())):
        missed.append(dict(course_row(a, smap, tmap), day=pdate(a['day']), absent=True))
    for co in enrolled(lid):
        since = pdate(co['since'])
        for i in range(-MAKEUP_BACK, 1):
            d = t + timedelta(days=i)
            if d.weekday() != co['weekday'] or not runs_on(co, d) or (since and d < since):
                continue
            if (co['id'], d.isoformat()) in done or day_stop(co['id'], d):
                continue
            if d == t and now_m < mins(co['end']):
                continue      # 當天的課下課後才能補
            item = dict(co, day=d)
            item['absent'] = bool(q1('SELECT 1 FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND mode=? AND cancelled_at IS NULL',
                                     (lid, co['id'], d.isoformat(), ABSENT_MODE)))
            missed.append(item)
    for x in missed:
        x['hint'] = charge_hint(lid, x['subject_id'], x['day'], x['deduct'], weekly=not x.get('absent'))[0] if x['deduct'] else ''
        x['free'] = charge_free(lid, x['subject_id'], x['day'], x['deduct'])
    missed.sort(key=lambda x: (x['day'], x['start']), reverse=True)
    return missed


def charge_hint(lid, subject_id, day, need, weekly=True):
    """學生確認前顯示會扣哪裡：「韓文初級班(2級)」堂數；不能扣時回原因。回 (說明, 能不能扣)。"""
    c = conn()
    try:
        card_id, info = usable_card(c, lid, subject_id, day, need, weekly=weekly)
        if not card_id:
            return info, False
        return level_note(c, subject_id, charge_subject(c, card_id, subject_id, need)), True
    finally:
        c.close()


def charge_free(lid, subject_id, day, need):
    """這一天上這一科是不是算在不限堂數的方案：是的話學生端不寫扣幾堂。停課補課期間只能上固定堂數，不算。"""
    c = conn()
    try:
        card_id, info = usable_card(c, lid, subject_id, day, need, weekly=False)
        return bool(card_id) and info is True and stop_left(c, card_id, day) is None
    finally:
        c.close()


# ---------------------------------------------------------------------------
# 權限
# ---------------------------------------------------------------------------

# 開放開關（2026-12-15 使用者要求「加一個開關把它關起來，等確認後再打開」）：
# 關著時只有擁有者看得到後台排課選課（可以先試用、檢查），其他工作人員看不到入口、進網址會導回後台首頁；
# 學生端（我的課程、選課、雲端補課、手機分頁列）全部不顯示，也不會自動向 AI學習系統送出開通申請、審核頁不列購課。
# 擁有者在「科目・老師・校區」頁最上面按「開放」才打開，打開時把已有購課的學員一次補送開通申請。

def is_open():
    try:
        r = q1("SELECT value FROM settings WHERE key='open'")
    except sqlite3.Error:
        return False
    return bool(r and r['value'] == '1')


def staff_open():
    """只開放後台給工作人員（2026-12-16 使用者要求「現在這些後台的部分要讓工作人員看了」）：學生端仍關閉。"""
    try:
        r = q1("SELECT value FROM settings WHERE key='staff_open'")
    except sqlite3.Error:
        return False
    return bool(r and r['value'] == '1')


def beta_emails():
    """學生端搶先試用的學生帳號（電子郵件，小寫）。系統尚未全部開放時，這些學生登入後就看得到我的課程、選課、雲端課程
    （2026-12-21 使用者反映同事登入她的學生帳號只看得到 AI學習系統）。"""
    try:
        r = q1("SELECT value FROM settings WHERE key='beta_students'")
        v = json.loads(r['value']) if r and r['value'] else []
    except (sqlite3.Error, ValueError):
        return []
    return [str(x).strip().lower() for x in v if str(x).strip()]


def set_beta_emails(emails):
    v = sorted({e.strip().lower() for e in emails if e and e.strip()})
    with Tx() as c:
        c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('beta_students', ?)", (json.dumps(v),))
    return v


def is_beta_student():
    """目前登入的學生在搶先試用名單裡（只看學生登入，不含預覽）。"""
    try:
        import accounts
        st = accounts.current_student()
    except Exception:
        return False
    em = (getattr(st, 'email', '') or '').strip().lower() if st else ''
    return bool(em) and em in beta_emails()


def can_see():
    """目前登入的人看不看得到排課選課：全部開放後所有工作人員與學生；只開放後台時所有工作人員（學生看不到）；
    關著時只有擁有者（後台與預覽學生畫面）。搶先試用名單裡的學生，學生端照樣看得到（後台仍要工作人員登入）。"""
    return is_open() or admin.is_owner() or (staff_open() and bool(admin.current_user())) or is_beta_student()


def set_staff_open(on):
    with Tx() as c:
        c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('staff_open', ?)", ('1' if on else '0',))


def set_open(on):
    with Tx() as c:
        was = c.execute("SELECT 1 FROM settings WHERE key='open' AND value='1'").fetchone()
        c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('open', ?)", ('1' if on else '0',))
    if on and was:      # 已經開放（按鈕被連按）：第一次按的那個請求正在補送，不用再跑一次
        return 0
    sent = 0
    if on:
        for r in q("SELECT DISTINCT learner_id FROM cards"):
            if sync_ai_application(r['learner_id']):
                sent += 1
    return sent


@bp.before_request
def _gate():
    if can_see():
        return None
    if request.path.startswith('/admin/'):
        if not admin.current_user():
            return None      # 交給 login_required 導去登入
        flash('排課選課系統尚未開放。', 'warn')
        return redirect(url_for('admin.home'))
    abort(404)


def staff_only(view):
    """工作人員登入（唯讀人員可以看、不能送出；admin.login_required 已經擋 POST 與 csrf）。"""
    return admin.login_required(view)


def can_write():
    return admin.staff_can_write()


# ---------------------------------------------------------------------------
# 後台：今日點名
# ---------------------------------------------------------------------------

def _day_arg():
    d = pdate(request.values.get('day'))
    return d or today()


ROLL_PERIODS = {'am': ('上午', 0, 12 * 60), 'pm': ('下午', 12 * 60, 18 * 60), 'eve': ('晚上', 18 * 60, 24 * 60)}
ROLL_STATUS = {'todo': '尚未全部報到', 'none': '尚無人報到', 'done': '已全部報到', 'sus': '停課'}


def filter_sessions(sess, kw='', teacher='', subject='', period='', status=''):
    """課程報到頁的搜尋與篩選（照舊系統）：關鍵字比對課名、老師、科目；老師、科目、時段、報到狀態。"""
    kw = (kw or '').strip().lower()
    out = []
    for s in sess:
        if kw and not all(w in f"{s['name']} {s['teacher']} {s['subject']}".lower() for w in kw.split()):
            continue
        if teacher and str(s['teacher_id']) != teacher:
            continue
        if subject and str(s['subject_id']) != subject:
            continue
        if period in ROLL_PERIODS:
            _, lo, hi = ROLL_PERIODS[period]
            if not lo <= mins(s['start']) < hi:
                continue
        if status == 'sus' and not s['suspended']:
            continue
        if status in ('todo', 'none', 'done') and s['suspended']:
            continue
        if status == 'todo' and not s['checked'] < s['size']:
            continue
        if status == 'none' and (s['checked'] or not s['size']):
            continue
        if status == 'done' and not (s['size'] and s['checked'] >= s['size']):
            continue
        out.append(s)
    return out


@bp.route('/admin/classes')
@staff_only
def home():
    day = _day_arg()
    a = request.args
    branch = a.get('branch', '')
    f = dict(q=a.get('q', '').strip()[:40], teacher=a.get('teacher', ''), subject=a.get('subject', ''),
             period=a.get('period', ''), status=a.get('status', ''))
    every = sessions_on(day, branch)
    sess = filter_sessions(every, f['q'], f['teacher'], f['subject'], f['period'], f['status'])
    # 下拉選單只列這一天（此校區）有課的老師、科目
    t_opts = sorted({(s['teacher_id'], s['teacher']) for s in every if s['teacher_id']}, key=lambda x: x[1])
    s_opts = sorted({(s['subject_id'], s['subject']) for s in every if s['subject_id']}, key=lambda x: x[1])
    now_m = datetime.now(TW).hour * 60 + datetime.now(TW).minute if day == today() else None
    pending_leaves = pending_leave_count()
    return render_template('classes/home.html', day=day, branch=branch, sessions=sess, now_m=now_m, mins=mins,
                           branches=branches(), pending_leaves=pending_leaves, today=today(), timedelta=timedelta,
                           f=f, keep={k: v for k, v in f.items() if v}, filtering=any(f.values()), all_n=len(every), t_opts=t_opts, s_opts=s_opts,
                           periods=ROLL_PERIODS, statuses=ROLL_STATUS,
                           totals=dict(n=len(sess), checked=sum(s['checked'] for s in sess), size=sum(s['size'] for s in sess)))


@bp.route('/admin/classes/roll/<int:course_id>', methods=['GET', 'POST'])
@staff_only
def roll_call(course_id):
    co = course(course_id)
    if not co:
        abort(404)
    day = _day_arg()
    if request.method == 'POST':
        act = request.form.get('action')
        if act == 'checkin':
            ok, bad = 0, []
            with Tx() as c:
                for lid in request.form.getlist('lid'):
                    try:
                        lid = int(lid)
                    except ValueError:
                        continue
                    e = c.execute('SELECT mode FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (lid, course_id)).fetchone()
                    if not e:
                        continue
                    # 同時開線上與實體的課：當天可以改用別的方式上（例如原選台北、今天改線上），照當天的方式記
                    mode = request.form.get(f'mode_{lid}') or e['mode']
                    if mode not in co['modes'] and mode != e['mode']:
                        mode = e['mode']
                    good, why = ((False, OTHERS_MSG) if others_absent(c, lid, course_id, day)
                                 else check_in(c, lid, co, day, mode, enrolled=e['mode']))
                    if good:
                        ok += 1
                    else:
                        name = c.execute('SELECT name FROM learners WHERE id=?', (lid,)).fetchone()
                        bad.append(f"{name['name'] if name else lid}：{why}")
            admin.log_action('排課系統：報到', f"{co['name']} {day} {ok} 位")
            flash(f'已報到 {ok} 位' + (f"；未報到：{'、'.join(bad)}" if bad else ''), 'warn' if bad else 'ok')
        elif act == 'absent':
            # 沒來的學員標缺課：照扣堂，之後可以雲端補課（2026-12-16 使用者要求）
            ok, bad = 0, []
            with Tx() as c:
                for lid in request.form.getlist('lid'):
                    try:
                        lid = int(lid)
                    except ValueError:
                        continue
                    if not c.execute('SELECT 1 FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (lid, course_id)).fetchone():
                        continue
                    good, why = mark_absent(c, lid, co, day)
                    if good:
                        ok += 1
                    else:
                        name = c.execute('SELECT name FROM learners WHERE id=?', (lid,)).fetchone()
                        bad.append(f"{name['name'] if name else lid}：{why}")
            admin.log_action('排課系統：標記缺課', f"{co['name']} {day} {ok} 位")
            flash(f'已標記缺課 {ok} 位（已扣堂）' + (f"；未標記：{'、'.join(bad)}" if bad else ''), 'warn' if bad else 'ok')
        elif act == 'walkin':
            # 名單上找不到人：搜尋任何一位學員直接報到（從他自己的方案扣堂），可勾選同時加入這門課
            if admin.is_readonly() and request.form.get('walk_enroll'):
                abort(403, description=admin.READONLY_MESSAGE)      # 加入課程是修改選課，不是登記出席
            lid = request.form.get('walk_lid', type=int)
            mode = request.form.get('walk_mode', '')
            if mode not in co['modes']:
                mode = co['modes'][0] if co['modes'] else '線上'
            with Tx() as c:
                ln = c.execute("SELECT * FROM learners WHERE id=? AND status<>'demo'", (lid or 0,)).fetchone()
                if not ln:
                    flash('請先搜尋並選擇學員', 'warn')
                else:
                    enrolled = c.execute('SELECT mode FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL',
                                         (lid, course_id)).fetchone()
                    if request.form.get('walk_enroll') and not enrolled:
                        enroll(c, lid, course_id, mode, source='staff', by=who())
                        log(c, lid, '選課', f"點名時加入「{co['name']}」（{mode}）")
                    good, why = ((False, OTHERS_MSG) if others_absent(c, lid, course_id, day)
                                 else check_in(c, lid, co, day, mode, enrolled=enrolled['mode'] if enrolled else None))
                    if good and not enrolled and not request.form.get('walk_enroll'):
                        log(c, lid, '扣堂', f"{day.isoformat()}「{co['name']}」為臨時報到（未選這門課）")
                    if good:
                        admin.log_action('排課系統：臨時報到', f"{co['name']} {day} {ln['name']}")
                        flash(f"已為 {ln['name']} 報到" + ('，並加入這門課' if request.form.get('walk_enroll') and not enrolled else ''), 'ok')
                    else:
                        flash(f"{ln['name']} 無法報到：{why}", 'warn')
        elif act == 'legacy':
            # 舊系統學員扣課：不選課、不進新系統，只扣舊系統匯入的剩餘堂數
            amount = request.form.get('legacy_amount', co['deduct'] or 1, type=int)
            if amount is None or not 0 < amount <= 6:
                amount = co['deduct'] or 1
            with Tx() as c:
                good, msg = legacy_charge(c, request.form.get('legacy_id', type=int) or 0, co, day, amount)
            if good:
                admin.log_action('排課系統：舊系統學員扣課', f"{co['name']} {day} {msg}")
            flash(msg, 'ok' if good else 'warn')
        elif act == 'legacy_cancel':
            with Tx() as c:
                cid = request.form.get('cid', type=int) or 0
                ch = c.execute('SELECT by FROM legacy_charges WHERE id=? AND course_id=? AND day=?', (cid, course_id, day.isoformat())).fetchone()
                if admin.is_readonly() and (not ch or locked(ch['by'])):
                    abort(403, description=OTHERS_MSG)
                good, msg = legacy_uncharge(c, cid)
            flash(msg, 'ok' if good else 'warn')
        elif act == 'cancel':
            with Tx() as c:
                att = int(request.form.get('att', 0))
                a = c.execute('SELECT by FROM attendance WHERE id=? AND course_id=? AND day=?', (att, course_id, day.isoformat())).fetchone()
                if admin.is_readonly() and (not a or locked(a['by'])):
                    abort(403, description=OTHERS_MSG)
                good, msg = cancel_check_in(c, att)
            flash(('已取消報到' + msg) if good else msg, 'ok' if good and '未自動' not in msg else 'warn')
        elif act in ('part', 'part_off'):
            # 一次 2 堂的課只上 1 堂：只是標記，扣堂不變；停課補課「當月出席滿 3 次」不計這一次
            with Tx() as c:
                a = c.execute('SELECT * FROM attendance WHERE id=? AND course_id=? AND day=? AND cancelled_at IS NULL',
                              (request.form.get('att', type=int) or 0, course_id, day.isoformat())).fetchone()
                if admin.is_readonly() and (not a or locked(a['by'])):
                    abort(403, description=OTHERS_MSG)
                if not a or a['mode'] in (ABSENT_MODE, MAKEUP_MODE) or (co['deduct'] or 0) < 2:
                    flash('此筆紀錄無法標記「只上 1 堂」', 'warn')
                else:
                    c.execute('UPDATE attendance SET part=? WHERE id=?', (int(act == 'part'), a['id']))
                    log(c, a['learner_id'], '扣堂', f"{day.isoformat()}「{co['name']}」" + ('標記只上 1 堂，不計入停課補課的出席次數' if act == 'part' else '取消「只上 1 堂」標記'))
                    flash('已標記只上 1 堂（扣堂不變，不計入停課補課的出席次數）' if act == 'part' else '已取消「只上 1 堂」標記', 'ok')
        elif act == 'suspend':
            if suspended(course_id, day):
                flash('這一天已登記停課', 'warn')
                return redirect(url_for('cls.roll_call', course_id=course_id, day=day.isoformat()))
            if (k := checked_in_count(course_id, day)):
                flash(f'這堂已有 {k} 位學員報到或標記缺課，請先取消後再登記停課', 'warn')
                return redirect(url_for('cls.roll_call', course_id=course_id, day=day.isoformat()))
            with Tx() as c:
                _, n = suspend_course(c, co, day, request.form.get('reason', '').strip()[:200])
            admin.log_action('排課系統：停課', f"{co['name']} {day}，{n} 位學員受影響（只記錄）")
            flash(f'已登記停課，{n} 位學員已記錄停課影響（方案期限不變，到期前再手動判斷延期），請通知以下學生', 'ok')
            return redirect(url_for('cls.course_phones', course_id=course_id, day=day.isoformat()))
        elif act == 'unsuspend':
            with Tx() as c:
                for r in c.execute('SELECT id FROM suspensions WHERE course_id=? AND day=? AND cancelled_at IS NULL',
                                   (course_id, day.isoformat())).fetchall():
                    unsuspend(c, r['id'])
            flash('已取消停課，延長的方案期限已扣回', 'ok')
        return redirect(url_for('cls.roll_call', course_id=course_id, day=day.isoformat()))
    rows = roll(co, day)
    hybrid = len(co['modes']) > 1
    order = list(co['modes']) + sorted({r['mode'] for r in rows} - set(co['modes']))
    groups = ([(m, [r for r in rows if r['mode'] == m]) for m in order if m in co['modes'] or any(r['mode'] == m for r in rows)]
              if hybrid else [('', rows)])
    return render_template('classes/roll.html', co=co, day=day, rows=rows, groups=groups, hybrid=hybrid, sus=suspended(course_id, day), walks=walkins(co, day), olds=legacy_today(co, day),
                           runs=runs_on(co, day), today=today(), units=course_units(course_id, day=day), printable=unit_printable,
                           last=last_class(course_id, day), locked=locked)



# ---------------------------------------------------------------------------
# 舊系統學員（2026-12-15 使用者要求）：最舊的系統裡學員很多、只有一部分還有堂數，
# 不強制轉到新系統（一個一個撈會引起陳年問題），只把資料匯進來，點名時由專門的區塊扣舊系統的剩餘堂數。
# 這些學員不選課、不進 AI學習系統，和新系統的學員（learners）完全分開。
# ---------------------------------------------------------------------------

LEGACY_HEADERS = ['學號', '姓名', '手機', '電子郵件', '校區', '方案', '剩餘堂數', '到期日', '備註', '來源系統']


def legacy(lid):
    return q1('SELECT * FROM legacy_learners WHERE id=?', (lid or 0,))


def legacy_search(s, limit=20, only_left=False):
    s = (s or '').strip()
    if not s:
        return []
    like = f'%{s}%'
    sql = ('SELECT * FROM legacy_learners WHERE active=1 AND (name LIKE ? OR student_no LIKE ? OR phone LIKE ? OR email LIKE ?)'
           + (' AND lessons_left>0' if only_left else '') + ' ORDER BY lessons_left>0 DESC, name LIMIT ?')
    return q(sql, (like, like, like, like, limit))


def legacy_charge(c, lid, co, day, amount):
    """扣舊系統學員一次課。回 (成功?, 訊息)。"""
    lg = c.execute('SELECT * FROM legacy_learners WHERE id=? AND active=1', (lid,)).fetchone()
    if not lg:
        return False, '找不到這位舊系統學員'
    if c.execute('SELECT 1 FROM legacy_charges WHERE legacy_id=? AND course_id=? AND day=? AND kind=? AND cancelled_at IS NULL',
                 (lid, co['id'], day.isoformat(), 'charge')).fetchone():
        return False, f"{lg['name']} 這堂已扣過"
    exp = pdate(lg['expire'])
    if exp and exp < day:
        return False, f"{lg['name']} 的課程已於 {lg['expire']} 到期，請先在「舊系統學員」調整到期日"
    if (lg['lessons_left'] or 0) < amount:
        return False, f"{lg['name']} 剩餘 {lg['lessons_left'] or 0} 堂，不足 {amount} 堂"
    after = lg['lessons_left'] - amount
    c.execute('UPDATE legacy_learners SET lessons_left=?, updated_at=? WHERE id=?', (after, now_str(), lid))
    c.execute('INSERT INTO legacy_charges (legacy_id, course_id, day, amount, kind, before, after, by, at) VALUES (?,?,?,?,?,?,?,?,?)',
              (lid, co['id'], day.isoformat(), amount, 'charge', lg['lessons_left'], after, who(), now_str()))
    return True, f"{lg['name']} 已扣 {amount} 堂（剩 {after} 堂）"


def legacy_uncharge(c, charge_id):
    ch = c.execute('SELECT * FROM legacy_charges WHERE id=? AND kind=? AND cancelled_at IS NULL', (charge_id, 'charge')).fetchone()
    if not ch:
        return False, '找不到這筆扣課紀錄'
    c.execute('UPDATE legacy_learners SET lessons_left=lessons_left+?, updated_at=? WHERE id=?', (ch['amount'], now_str(), ch['legacy_id']))
    c.execute('UPDATE legacy_charges SET cancelled_at=?, cancelled_by=? WHERE id=?', (now_str(), who(), charge_id))
    return True, f"已取消，補回 {ch['amount']} 堂"


def legacy_today(co, day):
    return q('SELECT ch.*, l.name, l.student_no, l.lessons_left, l.origin FROM legacy_charges ch JOIN legacy_learners l ON l.id=ch.legacy_id '
             "WHERE ch.course_id=? AND ch.day=? AND ch.kind='charge' AND ch.cancelled_at IS NULL ORDER BY ch.id", (co['id'], day.isoformat()))


def legacy_import(text, commit=False):
    """舊系統學員 CSV：同「來源系統＋學號」或「姓名＋手機」視為同一人，更新資料與剩餘堂數。"""
    reader = csv.DictReader(io.StringIO(text.lstrip('﻿')))
    results = []
    with Tx() as c:
        for i, row in enumerate(reader, start=2):
            row = {(k or '').strip(): (v or '').strip() for k, v in row.items()}
            res = dict(line=i, name=row.get('姓名', ''), errors=[], notes=[])
            if not res['name']:
                res['errors'].append('缺姓名')
            left_raw = row.get('剩餘堂數', '')
            try:
                left = int(float(left_raw)) if left_raw else 0
                if left < 0:
                    raise ValueError
            except ValueError:
                left = 0
                res['errors'].append(f'剩餘堂數「{left_raw}」不是數字')
            exp = row.get('到期日', '')
            if exp and not pdate(exp):
                res['errors'].append(f'到期日「{exp}」請寫成 YYYY-MM-DD')
            origin = row.get('來源系統', '')[:30]
            existing = None
            if row.get('學號'):
                existing = c.execute('SELECT * FROM legacy_learners WHERE student_no=? AND origin=?', (row['學號'], origin)).fetchone()
            if not existing and row.get('手機'):
                existing = c.execute('SELECT * FROM legacy_learners WHERE name=? AND phone=?', (res['name'], row['手機'])).fetchone()
            if not branch_ok(existing['branch'] if existing else row.get('校區', '')):
                res['errors'].append('這位學員不屬於您負責的校區')
            res['notes'].append(('更新' if existing else '新增') + f'，剩 {left} 堂' + (f'，到期 {exp}' if exp else ''))
            results.append(res)
            if res['errors'] or not commit:
                continue
            vals = (origin, row.get('學號', ''), res['name'], row.get('手機', ''), row.get('電子郵件', '').lower(), row.get('校區', ''),
                    row.get('方案', '')[:80], left, pdate(exp).isoformat() if exp else '', row.get('備註', '')[:200], now_str())
            if existing:
                c.execute('UPDATE legacy_learners SET origin=?, student_no=?, name=?, phone=?, email=?, branch=?, plan=?, lessons_left=?, '
                          'expire=?, note=?, updated_at=?, active=1 WHERE id=?', vals + (existing['id'],))
                lid = existing['id']
                if existing['lessons_left'] != left:
                    c.execute('INSERT INTO legacy_charges (legacy_id, amount, kind, note, before, after, by, at) VALUES (?,?,?,?,?,?,?,?)',
                              (lid, 0, 'adjust', '重新匯入', existing['lessons_left'], left, who(), now_str()))
            else:
                lid = c.execute('INSERT INTO legacy_learners (origin, student_no, name, phone, email, branch, plan, lessons_left, expire, note, '
                                'updated_at, created_at, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                vals + (now_str(), who())).lastrowid
                c.execute('INSERT INTO legacy_charges (legacy_id, amount, kind, note, before, after, by, at) VALUES (?,?,?,?,?,?,?,?)',
                          (lid, 0, 'adjust', '匯入', None, left, who(), now_str()))
        if not commit:
            c.rollback()
    return results


# ---------------------------------------------------------------------------
# 實體簽到表（2026-12-15 使用者要求）：從課表列印當天實體課的簽名表。
# 名單＝有選這門課（實體）的學員＋前幾次有來上實體課的學員（新系統出席、舊系統扣課），
# 工作人員可以即時刪除、加人（新系統、舊系統學員或直接打名字），存檔後列印。
# ---------------------------------------------------------------------------

SIGN_LOOKBACK = 4      # 抓前幾次上課有出席的人


def _past_days(co, day, n=SIGN_LOOKBACK):
    """這門課在 day 之前最近 n 次有人出席或扣課的日子。"""
    rows = q("SELECT DISTINCT day FROM (SELECT day FROM attendance WHERE course_id=? AND day<? AND cancelled_at IS NULL AND mode<>'缺課' "
             "UNION SELECT day FROM legacy_charges WHERE course_id=? AND day<? AND kind='charge' AND cancelled_at IS NULL) "
             "ORDER BY day DESC LIMIT ?", (co['id'], day.isoformat(), co['id'], day.isoformat(), n))
    return [r['day'] for r in rows]


def sign_default(co, day):
    """依選課與前幾次出席自動抓的名單。"""
    items, seen = [], set()

    def add(kind, ref, name, sub, why):
        key = (kind, ref)
        if key in seen:
            return
        seen.add(key)
        items.append(dict(kind=kind, ref=ref, name=name, sub=sub, why=why))

    for r in roster(co['id']):
        if r['mode'] != ONLINE:
            add('n', r['id'], r['name'], r['student_no'] or '', '選課' + ('' if len(co['modes']) < 3 else f"・{r['mode']}"))
    past = _past_days(co, day)
    if past:
        marks = ','.join('?' * len(past))
        for r in q(f"SELECT DISTINCT l.id, l.name, l.student_no FROM attendance a JOIN learners l ON l.id=a.learner_id WHERE a.course_id=? "
                   f"AND a.day IN ({marks}) AND a.cancelled_at IS NULL AND a.mode NOT IN ('{ONLINE}', '{MAKEUP_MODE}', '{ABSENT_MODE}') AND l.status<>'demo' "
                   f"ORDER BY l.name", [co['id']] + past):
            add('n', r['id'], r['name'], r['student_no'] or '', '近期出席')
        for r in q(f"SELECT DISTINCT l.id, l.name, l.student_no FROM legacy_charges ch JOIN legacy_learners l ON l.id=ch.legacy_id "
                   f"WHERE ch.course_id=? AND ch.day IN ({marks}) AND ch.kind='charge' AND ch.cancelled_at IS NULL ORDER BY l.name",
                   [co['id']] + past):
            add('o', r['id'], r['name'], r['student_no'] or '', '舊系統・近期出席')
    for a in walkins(co, day):
        if a['mode'] != ONLINE:
            add('n', a['learner_id'], a['name'], a['student_no'] or '', '臨時報到')
    for ch in legacy_today(co, day):
        add('o', ch['legacy_id'], ch['name'], ch['student_no'] or '', '舊系統・今日已扣')
    return items


def sign_sheet(co, day):
    """存過就用存的名單，沒存過用自動抓的。回 (名單, 存檔紀錄或 None)。"""
    row = q1('SELECT * FROM sign_sheets WHERE course_id=? AND day=?', (co['id'], day.isoformat()))
    if row:
        try:
            return json.loads(row['items'] or '[]'), row
        except ValueError:
            pass
    return sign_default(co, day), None


def _sign_items_from_form(raw):
    try:
        data = json.loads(raw or '[]')
    except ValueError:
        return []
    out = []
    for it in data[:200]:
        if not isinstance(it, dict):
            continue
        kind = it.get('kind') if it.get('kind') in ('n', 'o', 'f') else 'f'
        name = str(it.get('name', '')).strip()[:40]
        if not name:
            continue
        ref = it.get('ref') if kind != 'f' and isinstance(it.get('ref'), int) else None
        out.append(dict(kind=kind, ref=ref, name=name, sub=str(it.get('sub', ''))[:40], why=str(it.get('why', ''))[:20]))
    return out


def sign_rows(co, day, items):
    """列印與編輯用：補上剩餘堂數等即時資訊。"""
    out = []
    for it in items:
        r = dict(it, left='')
        if it['kind'] == 'n' and it.get('ref'):
            c = conn()
            try:
                card_id, info = usable_card(c, it['ref'], co['subject_id'], day, co['deduct'])
                n = (stop_left(c, card_id, day) if info is True else pool_left(c, card_id, co['subject_id'])) if card_id else None
                r['left'] = ('不限' if n is None else f'剩 {n} 堂') if card_id else info
            finally:
                c.close()
        elif it['kind'] == 'o' and it.get('ref'):
            lg = legacy(it['ref'])
            r['left'] = f"舊系統剩 {lg['lessons_left']} 堂" if lg else ''
        out.append(r)
    return out


@bp.route('/admin/classes/signsheets')
@staff_only
def signsheets():
    """課表進入：選日期，列出當天有實體上課的課程，點進去編輯、列印簽到表。"""
    day = _day_arg()
    br = request.args.get('branch', '')
    rows = []
    for co in all_courses():
        if not runs_on(co, day):
            continue
        phys = [m for m in co['modes'] if m != ONLINE]
        if not phys or (br and br not in phys):
            continue
        saved = q1('SELECT updated_at, updated_by FROM sign_sheets WHERE course_id=? AND day=?', (co['id'], day.isoformat()))
        rows.append(dict(co=co, phys=phys, saved=saved, sus=suspended(co['id'], day), n=len(sign_sheet(co, day)[0])))
    rows.sort(key=lambda r: r['co']['start'])
    return render_template('classes/signsheets.html', day=day, rows=rows, branch=br, branches=branches(), today=today(),
                           prev=day - timedelta(days=1), next=day + timedelta(days=1))


@bp.route('/admin/classes/sign/<int:course_id>', methods=['GET', 'POST'])
@staff_only
def sign_edit(course_id):
    co = course(course_id)
    if not co:
        abort(404)
    day = _day_arg()
    if request.method == 'POST':
        act = request.form.get('action')
        with Tx() as c:
            if act == 'reset':
                c.execute('DELETE FROM sign_sheets WHERE course_id=? AND day=?', (course_id, day.isoformat()))
                flash('已依選課與近期出席重新抓名單', 'ok')
            else:
                items = _sign_items_from_form(request.form.get('items'))
                c.execute('INSERT OR REPLACE INTO sign_sheets (course_id, day, items, updated_at, updated_by) VALUES (?,?,?,?,?)',
                          (course_id, day.isoformat(), json.dumps(items, ensure_ascii=False), now_str(), who()))
                admin.log_action('排課系統：簽到表', f"{co['name']} {day} {len(items)} 人")
        if act == 'print':
            return redirect(url_for('cls.sign_print', course_id=course_id, day=day.isoformat()))
        if act != 'reset':
            flash('簽到表已儲存', 'ok')
        return redirect(url_for('cls.sign_edit', course_id=course_id, day=day.isoformat()))
    items, saved = sign_sheet(co, day)
    return render_template('classes/sign_edit.html', co=co, day=day, rows=sign_rows(co, day, items), saved=saved,
                           runs=runs_on(co, day), sus=suspended(course_id, day), lookback=SIGN_LOOKBACK)


@bp.route('/admin/classes/sign/<int:course_id>/print')
@staff_only
def sign_print(course_id):
    co = course(course_id)
    if not co:
        abort(404)
    day = _day_arg()
    items, saved = sign_sheet(co, day)
    admin.log_action('排課系統：列印簽到表', f"{co['name']} {day}")
    return render_template('classes/sign_print.html', co=co, day=day, rows=sign_rows(co, day, items), sus=suspended(course_id, day),
                           printed=now_str(), phys=[m for m in co['modes'] if m != ONLINE])


@bp.route('/admin/classes/api/legacy')
@staff_only
def api_legacy():
    return jsonify([dict(id=r['id'], name=r['name'], student_no=r['student_no'], phone=r['phone'][-3:] if r['phone'] else '',
                         left=r['lessons_left'], expire=r['expire'], origin=r['origin'], branch=r['branch'])
                    for r in legacy_search(request.args.get('q', ''))])


@bp.route('/admin/classes/legacy', methods=['GET', 'POST'])
@staff_only
def legacy_page():
    results, text, done = None, '', False
    if request.method == 'POST':
        f = request.files.get('file')
        if f and f.filename:
            raw = f.read(10 * 1024 * 1024)
            for enc in ('utf-8-sig', 'cp950', 'big5'):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
        else:
            text = request.form.get('text', '')
        commit = request.form.get('commit') == '1'
        if text.strip():
            results = legacy_import(text, commit=commit)
            done = commit
            if commit:
                ok = sum(1 for r in results if not r['errors'])
                admin.log_action('排課系統：匯入舊系統學員', f'{ok} 筆')
                flash(f'已匯入 {ok} 筆，{len(results) - ok} 筆有問題未匯入', 'ok' if ok == len(results) else 'warn')
    s = request.args.get('q', '').strip()
    show = request.args.get('show', 'left')
    sql = 'SELECT * FROM legacy_learners WHERE active=1'
    args = []
    if s:
        sql += ' AND (name LIKE ? OR student_no LIKE ? OR phone LIKE ? OR email LIKE ?)'
        args += [f'%{s}%'] * 4
    if show == 'left':
        sql += ' AND lessons_left>0'
    rows = [r for r in q(sql + ' ORDER BY name LIMIT 300', args) if branch_ok(r['branch'])]
    mine = [r['lessons_left'] or 0 for r in q('SELECT branch, lessons_left FROM legacy_learners WHERE active=1') if branch_ok(r['branch'])]
    stats = dict(n=len(mine), has_left=sum(x > 0 for x in mine), total=sum(mine))
    return render_template('classes/legacy.html', rows=rows, s=s, show=show, stats=stats, results=results, text=text, done=done,
                           headers=LEGACY_HEADERS, bad=sum(1 for r in results or [] if r['errors']))


@bp.route('/admin/classes/legacy/template.csv')
@staff_only
def legacy_template():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(LEGACY_HEADERS)
    w.writerow(['S10023', '陳小華', '0912345678', '', '台北站前校', '多益 48 堂', '12', '2027-03-31', '', '最舊系統'])
    return Response('﻿' + buf.getvalue(), mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': 'attachment; filename="legacy_learners_template.csv"'})


@bp.route('/admin/classes/legacy/<int:lid>', methods=['GET', 'POST'])
@staff_only
def legacy_detail(lid):
    lg = legacy(lid)
    if not lg or not branch_ok(lg['branch']):
        abort(404)
    if request.method == 'POST':
        act = request.form.get('action')
        with Tx() as c:
            if act == 'adjust':
                new = request.form.get('left', type=int)
                reason = request.form.get('reason', '').strip()[:200]
                exp = request.form.get('expire', '').strip()
                if new is None or new < 0 or not reason:
                    flash('請填剩餘堂數（0 以上）與調整原因', 'warn')
                elif exp and not pdate(exp):
                    flash('到期日格式不正確', 'warn')
                else:
                    c.execute('UPDATE legacy_learners SET lessons_left=?, expire=?, updated_at=? WHERE id=?',
                              (new, pdate(exp).isoformat() if exp else '', now_str(), lid))
                    c.execute('INSERT INTO legacy_charges (legacy_id, amount, kind, note, before, after, by, at) VALUES (?,?,?,?,?,?,?,?)',
                              (lid, 0, 'adjust', reason, lg['lessons_left'], new, who(), now_str()))
                    admin.log_action('排課系統：調整舊系統堂數', f"{lg['name']} {lg['lessons_left']}→{new} {reason}")
                    flash('已調整', 'ok')
            elif act == 'uncharge':
                good, msg = legacy_uncharge(c, request.form.get('cid', type=int) or 0)
                flash(msg, 'ok' if good else 'warn')
            elif act in ('off', 'on'):
                c.execute('UPDATE legacy_learners SET active=? WHERE id=?', (1 if act == 'on' else 0, lid))
                flash('已停用' if act == 'off' else '已恢復', 'ok')
        return redirect(url_for('cls.legacy_detail', lid=lid))
    hist = q('SELECT ch.*, co.name AS course_name FROM legacy_charges ch LEFT JOIN courses co ON co.id=ch.course_id '
             'WHERE ch.legacy_id=? ORDER BY ch.id DESC LIMIT 200', (lid,))
    return render_template('classes/legacy_detail.html', lg=lg, hist=hist)


@bp.route('/admin/classes/roll/<int:course_id>/print')
@staff_only
def roll_print(course_id):
    """列印點名單：選課學員＋當天臨時報到的學員，一份名單（取代以前兩個舊系統各印一份）。"""
    co = course(course_id)
    if not co:
        abort(404)
    day = _day_arg()
    admin.log_action('排課系統：列印點名單', f"{co['name']} {day}")
    return render_template('classes/roll_print.html', co=co, day=day, rows=roll(co, day), walks=walkins(co, day),
                           sus=suspended(course_id, day), printed=now_str())


# ---------------------------------------------------------------------------
# 後台：課表
# ---------------------------------------------------------------------------

def teacher_may(co):
    """目前登入的人可不可以管理這門課的講義：教師只能管自己的課。"""
    ids = admin.own_teacher_ids()
    return ids is None or co['teacher_id'] in ids


@bp.route('/admin/classes/timetable')
@staff_only
def timetable():
    # 課表管理只留月課表（2026-12-17 使用者要求「留月課表就好」）；教師只有上傳講義一頁
    if admin.is_teacher():
        return redirect(url_for('cls.teach_page'))
    return redirect(url_for('cls.month_page', branch=request.args.get('branch') or None))


def _my_branch():
    """帳號限定校區時，列印課表預設選那個校區。"""
    scope = admin.student_campuses()
    return next((b['name'] for b in branches() if scope and campus_of(b['name']) in scope), '')


def by_teacher(cos):
    """同一天的課：同一位老師的排在一起、依時間從早到晚；老師之間最早開始上課的在前面，沒有老師的排最後。
    2026-12-28 使用者要求「同一個老師的課要放在一起」，課表的畫面、列印、匯出、學生端都用這個順序。"""
    none = lambda co: co.get('teacher') in (None, '', '—')  # noqa: E731
    cos = sorted(cos, key=lambda x: (x['start'], x['end'], none(x), x.get('teacher') or '', x['name']))
    who = [co.get('teacher') for co in cos]
    return sorted(cos, key=lambda x: (none(x), 0 if none(x) else who.index(x.get('teacher'))))


def print_sheets(branch=''):
    """列印課表：每個校區一張（線上也一張），只列進行中與未開課的課，依星期排、同一位老師的課排在一起。
    branch 空白＝全部校區各一張；'線上'＝線上課表。"""
    cos = [co for co in all_courses() if co['state'] in ('on', 'soon')]
    names = [b['name'] for b in branches()] + [ONLINE]
    if branch:
        names = [n for n in names if n == branch]
    sheets = []
    for n in names:
        mine = [co for co in cos if n in co['modes']]
        if branch or mine:
            sheets.append(dict(name=n, online=n == ONLINE, days=[by_teacher(co for co in mine if co['weekday'] == i) for i in range(7)],
                               count=len(mine)))
    return sheets


# 編輯時的程度選單（也可以自己打）：前面是館前紙本課表用過的寫法，後面接目前課程已用過的
LEVEL_CHOICES = ('F', 'F-B1', 'B1', 'B1-B2', 'B2', 'B2-I1', 'I1', 'I1-I2', 'I2', 'I2-A', 'I-A', 'A',
                 '基礎', '初級', '1級', '2級', '3級', '4級', '5級', '5-6級', '6級', 'N5', 'N4', 'N3', 'N2', 'N1')


def level_choices():
    used = [r['level'] for r in q("SELECT DISTINCT level FROM courses WHERE active=1 AND level IS NOT NULL AND level<>'' ORDER BY level")]
    return list(LEVEL_CHOICES) + [x for x in used if x not in LEVEL_CHOICES]


COURSE_INFO = {'level': ('程度', 30), 'book': ('教材', 80)}   # 月課表「編輯程度・教材」可以直接改的欄位：名稱、字數上限
LEVEL_CODES = (('F', 1, '基礎'), ('B1', 2, '初級'), ('B2', 3, '初中級'), ('I1', 4, '中級'), ('I2', 5, '中高級'), ('A', 6, '高級'))


def level_tone(level):
    """程度欄（例如「F-B1」「I1-I2」）第一個代號對應手冊 LEVEL 1～6 的顏色；韓日文的「初級」「2級」等不上色。"""
    m = re.match(r'\s*(B1|B2|I1|I2|F|A)\b', level or '')
    return next((n for code, n, _ in LEVEL_CODES if m and m.group(1) == code), 0)


def pick_level(co, grp):
    """選課頁格子的程度：(色階 1～6，0＝沒有程度, 格子上的文字, 顏色對照的文字)。2026-12-31 使用者要求「顏色用程度顯示」。
    英文用月課表同一套代號（跨兩級的 I1-I2 算較低那級）；日韓文用級數（先看程度欄，再看科目），發音算第 1 階。只讀不寫，沒填的英文課不猜。"""
    text = (co['level'] or '').strip()
    if grp in ('日文', '韓文'):
        for t in (text, co['subject'], co['name']):
            n, lv = course_level(t, '', '', grp) if t else (999, '')
            if n < 999:
                lv = lv.replace(' ', '')
                return max(1, min(6, n // 10)), text or lv, lv
        return 0, text, ''
    n = level_tone(text) or (4 if re.match(r'I\b', text) else next((i for _, i, name in LEVEL_CODES if text == name), 0))
    return n, text, next((f'{code} {name}' for code, i, name in LEVEL_CODES if i == n), '')


def month_dates(ym):
    """'2026-12' → (該月第一天, [週一的日期…], …週日)。"""
    first = date(ym[0], ym[1], 1)
    nxt = date(ym[0] + (ym[1] == 12), ym[1] % 12 + 1, 1)
    days = [[] for _ in range(7)]
    d = first
    while d < nxt:
        days[d.weekday()].append(d)
        d += timedelta(days=1)
    return first, days


def closures(d0, d1):
    """全校停課（停課管理的「全校停課・延長期限」）：日期 → 名稱。"""
    out = {}
    for e in q('SELECT * FROM extensions WHERE revoked_at IS NULL'):
        f = pdate(e['first_day'])
        for i in range(e['days'] or 0):
            d = f + timedelta(days=i) if f else None
            if d and d0 <= d <= d1:
                out[d] = e['name']
    return out


def session_cells(co, dates, susp, closed, notes):
    """一門課在這個月每個上課日的格子：第幾堂（扣掉停課、全校停課）、本期第幾堂／每期堂數、進度備註、特殊狀態。"""
    sd, ed = pdate(co['start_date']), pdate(co['end_date'])
    # 從開課日數到本月第一個日期之前，已經上了幾堂
    k = 0
    if sd and dates:
        d = sd + timedelta(days=(co['weekday'] - sd.weekday()) % 7)
        while d < dates[0]:
            if d not in closed and (co['id'], d) not in susp and (not ed or d <= ed):
                k += 1
            d += timedelta(days=7)
    L = co.get('term_len') or 0

    def final(d):
        """結業前的最後一堂：到結束日為止，後面沒有其他要上的課（停課的不算）。"""
        if not ed:
            return False
        d += timedelta(days=7)
        while d <= ed:
            if d not in closed and (co['id'], d) not in susp:
                return False
            d += timedelta(days=7)
        return True
    cells = []
    for d in dates:
        note = notes.get((co['id'], d), '')
        if sd and d < sd:
            cells.append(dict(day=d, kind='new', label='新班登記中', note=note))
        elif ed and d > ed:
            cells.append(dict(day=d, kind='end', label='已結業', note=note))
        elif d in closed:
            cells.append(dict(day=d, kind='closed', label=closed[d], note=note))
        elif (co['id'], d) in susp:
            cells.append(dict(day=d, kind='stop', label=susp[(co['id'], d)] or '停課', note=note))
        else:
            k += 1
            n = (k - 1) % L + 1 if L else k
            cells.append(dict(day=d, kind='class', k=k, n=n, total=L, first=n == 1, last=bool(L) and n == L, fin=final(d), note=note))
    return cells


# 要簽名的月課表（列印、匯出帶 sign=）：1 老師簽到表、rec 錄影簽名表（只列需要錄影的線上課，工作人員簽名確認有錄）
SIGN_SHEETS = {'1': dict(name='老師簽到表', col='老師簽名', cell='簽名', file='teacher_sign'),
               'rec': dict(name='錄影簽名表', col='錄影確認簽名', cell='錄影簽名', file='record_sign')}


def month_sheet(branch, ym, ended=False, rec=False):
    """月課表：某校區（或線上）某個月，依星期分段、每門課一列（同一位老師的課排在一起）、每個上課日一格。
    rec=True（錄影簽名表）：只列有開線上、設定要錄影的課。
    ended=True（要簽名的表）：本月上過課、現在已結業的課照樣列出，月底補印時老師才有格子可簽。"""
    first, days = month_dates(ym)
    last = max(d for ds in days for d in ds)
    ahead = last + timedelta(days=35)   # 多看一個月的停課：下個月剩下的課都停課時，這個月就有最後一堂
    closed = closures(first, ahead)
    susp = {(r['course_id'], pdate(r['day'])): r['reason'] for r in
            q('SELECT course_id, day, reason FROM suspensions WHERE cancelled_at IS NULL AND day>=? AND day<=?', (first.isoformat(), ahead.isoformat()))}
    notes = {(r['course_id'], pdate(r['day'])): r['text'] for r in
             q('SELECT course_id, day, text FROM session_notes WHERE day>=? AND day<=?', (first.isoformat(), last.isoformat()))}
    cos = [co for co in all_courses() if branch in co['modes'] and (not rec or (co['online'] and co['rec']))]
    # 已結業的課自動不列（2026-12-21 使用者要求「已結業的課程要自動消失」）：看本月或之後的月份時，
    # 結束日在今天以前的課不再出現；看過去的月份照舊列出當月上過的課，方便查舊紀錄
    t = today()
    out = []
    for i in range(7):
        rows = []
        cut = max(days[i][0], t) if last >= t and not ended else days[i][0]
        for co in by_teacher(co for co in cos if co['weekday'] == i):
            sd, ed = pdate(co['start_date']), pdate(co['end_date'])
            if (ed and ed < cut) or (sd and sd > days[i][-1] + timedelta(days=60)):
                continue   # 已結業、兩個月後才開的課不列
            rows.append(dict(co=co, tone=level_tone(co['level']), sync=branch != ONLINE and co['online'],
                             cells=session_cells(co, days[i], susp, closed, notes)))
        if rows:
            out.append(dict(wd=i, dates=days[i], rows=rows))
    return out


def _ym_arg(month=None):
    m = re.match(r'^(\d{4})-(\d{2})$', month or request.values.get('month', ''))
    t = today()
    y, mo = (int(m.group(1)), int(m.group(2))) if m else (t.year, t.month)
    return (y, mo) if 1 <= mo <= 12 and 2020 <= y <= 2100 else (t.year, t.month)


@bp.route('/admin/classes/month', methods=['GET', 'POST'])
@staff_only
def month_page():
    """月課表（2026-12-16 使用者要求把每月印成實體的課表重新整理）：第幾堂由系統依開課日與停課自動算，
    工作人員只填每堂的教材進度；停課、全校停課、新班登記中、新一期開始都自動標示。"""
    # 記住上次看的校區（2026-12-17 員工反映：從月課表點進課程、修改後回課表會跳到別的校區）
    names = [b['name'] for b in branches()] + [ONLINE]
    last = session.get('cls_month_branch')
    br = (request.values.get('branch') or (last if last in names else '') or _my_branch()
          or (branches()[0]['name'] if branches() else ONLINE))
    if br != ONLINE and br not in [b['name'] for b in branches()]:
        abort(404)
    session['cls_month_branch'] = br
    # 也記住正在看的月份（2026-12-24 使用者反映：在 1 月課表點進課程編輯，回課表卻跳回本月）；只記當天，隔天打開照舊從本月開始
    seen = session.get('cls_month_ym') or ['', '']
    if not request.values.get('month') and seen[0] == today().isoformat():
        ym = _ym_arg(seen[1])
    else:
        ym = _ym_arg()
    session['cls_month_ym'] = [today().isoformat(), f'{ym[0]}-{ym[1]:02d}']
    key = f'month_note:{br}:{ym[0]}-{ym[1]:02d}'
    if request.method == 'POST':
        if admin.is_teacher():
            abort(403)
        logged = kept = None
        with Tx() as c:
            if request.form.get('action') == 'month_note':
                c.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)', (key, request.form.get('text', '').strip()[:1500]))
            elif request.form.get('action') == 'course_info':
                # 整張表直接改每門課的程度、教材（2026-12-23 使用者要求）；改前改後都記進操作紀錄，誤刪時查得到原本的內容
                f = request.form.get('field')
                old = c.execute('SELECT * FROM courses WHERE id=?', (request.form.get('course_id', type=int),)).fetchone()
                if f == 'rec' and old:      # 需要錄影的勾選
                    on = 1 if request.form.get('text') == '1' else 0
                    if on != old['rec']:
                        c.execute('UPDATE courses SET rec=?, updated_at=? WHERE id=?', (on, now_str(), old['id']))
                        logged = ('排課系統：修改課程錄影', f"{old['name']}（{'需要錄影' if on else '不需錄影'}）")
                elif f not in COURSE_INFO or not old:
                    abort(400)
                else:
                    label, size = COURSE_INFO[f]
                    text = request.form.get('text', '').strip()[:size]
                    if text != (old[f] or ''):
                        c.execute(f'UPDATE courses SET {f}=?, updated_at=? WHERE id=?', (text, now_str(), old['id']))
                        logged = (f'排課系統：修改課程{label}', f"{old['name']}（{old[f] or '空白'} → {text or '空白'}）")
            else:
                cid, d = request.form.get('course_id', type=int), pdate(request.form.get('day'))
                if not cid or not d:
                    abort(400)
                text = request.form.get('text', '').strip()[:60]
                # 自動往後填的格子帶 was（畫面上原本的內容）：這段時間別人已經改過就不蓋掉，回傳現在的內容
                old = c.execute('SELECT text FROM session_notes WHERE course_id=? AND day=?', (cid, d.isoformat())).fetchone()
                old = old['text'] if old else ''
                if request.form.get('was') is not None and old not in (request.form['was'].strip(), text):
                    kept = old
                elif text:
                    c.execute('INSERT OR REPLACE INTO session_notes (course_id, day, text, by, at) VALUES (?,?,?,?,?)',
                              (cid, d.isoformat(), text, who(), now_str()))
                else:
                    c.execute('DELETE FROM session_notes WHERE course_id=? AND day=?', (cid, d.isoformat()))
                if kept is None:      # 老師在「上傳講義」傳的檔案以這裡填的單元為名稱，之後改單元就跟著改
                    c.execute('UPDATE course_units SET title=? WHERE course_id=? AND day=? AND from_note=1', (text or UNIT_NO_NOTE, cid, d.isoformat()))
        if logged:
            admin.log_action(*logged)
        if request.headers.get('X-Requested-With') == 'fetch':
            return jsonify(ok=True) if kept is None else jsonify(ok=True, kept=kept)
        return redirect(url_for('cls.month_page', branch=br, month=f'{ym[0]}-{ym[1]:02d}'))
    # 老師簽到表（2026-12-28 使用者要求「在原有的月課表之上（進度不動）加入給老師簽名的格子」）：列印頁帶 sign=1；錄影簽名表 sign=rec
    if request.args.get('print'):
        return render_template('classes/month_print.html', **_month_view(br, ym, request.args.get('sign')))
    return render_template('classes/month.html', **_month_view(br, ym), print_branch=br, link=True, levels=LEVEL_CODES, level_choices=level_choices(),
                           view=request.args.get('view', ''), today=today())


def _month_page(br, ym, kind=None):
    """一個校區（或線上）一個月的課表：列印是一張 A4、Excel 是一張工作表。kind：要簽名的表（SIGN_SHEETS）。"""
    return dict(branch=br, sheet=month_sheet(br, ym, ended=kind in SIGN_SHEETS, rec=kind == 'rec'),
                note=(q1('SELECT value FROM settings WHERE key=?', (f'month_note:{br}:{ym[0]}-{ym[1]:02d}',)) or {'value': ''})['value'],
                campus=campus_info(br) if br != ONLINE else None)


def _month_ctx(ym, kind=None):
    """和校區無關的部分：月份、簽名表種類、校區名稱。"""
    first = date(*ym, 1)
    return dict(sign=SIGN_SHEETS.get(kind), sign_kind=kind, ym=ym, month_key=f'{ym[0]}-{ym[1]:02d}',
                prev=(first - timedelta(days=1)).strftime('%Y-%m'), nxt=(first + timedelta(days=32)).replace(day=1).strftime('%Y-%m'),
                branches=branches(), campus_names=[b['name'] for b in branches()], online=ONLINE, weekdays=WEEKDAYS, printed=now_str()[:10])


def _month_view(br, ym, kind=None):
    """月課表畫面、列印頁共用的資料。"""
    return dict(_month_ctx(ym, kind), **_month_page(br, ym, kind))


def _slot(co):
    """上午、下午、晚上（和課程報到的時段同一套）。"""
    h, m = map(int, (co['start'] or '0:0').split(':')[:2])
    return next((k for k, (_, a, b) in ROLL_PERIODS.items() if a <= h * 60 + m < b), 'eve')


SHEET_FILTERS = {      # 網址參數（都可以重複＝複選）→ 課程的值
    's': lambda co: str(co['subject_id'] or ''), 'lv': lambda co: (co['level'] or '').strip() or '-', 'wd': lambda co: str(co['weekday']),
    'tp': _slot, 'c': lambda co: str(co['id'])}


def sheet_picked():
    """網址帶的課表篩選：科目 s、程度 lv（- 是未填）、星期 wd、時段 tp、課程 c。沒帶的項目＝全部。"""
    return {k: v for k in SHEET_FILTERS if (v := [x for x in request.args.getlist(k) if x])}


def filter_sheet(sheet, picked):
    """只留符合的課（各項之間要同時符合），沒有課的星期整段不列。
    有勾選課程時勾了哪幾門就是哪幾門，科目、程度、星期、時段只用來找課（2026-12-30 使用者勾 11 門、程度還選著 5 級，只印出 2 門）。"""
    if 'c' in picked:
        picked = {'c': picked['c']}
    hit = lambda co: all(SHEET_FILTERS[k](co) in v for k, v in picked.items())  # noqa: E731
    out = [dict(sec, rows=[row for row in sec['rows'] if hit(row['co'])]) for sec in sheet]
    return [sec for sec in out if sec['rows']]


def _sheet_branches():
    """網址帶的校區（branch 可重複＝複選，沒帶＝全部），照校區順序、線上課排最後。"""
    names, got = [b['name'] for b in branches()] + [ONLINE], [x for x in request.args.getlist('branch') if x]
    if any(x not in names for x in got):
        abort(404)
    return [n for n in names if n in got]


def _picked_pages(names, ym, picked, split=True):
    """各校區篩選後的課表；選了好幾校時，沒有符合課程的校區不印空白的一張。split=False 不分頁（Excel 一張工作表）。"""
    pages = [_month_page(n, ym) for n in names]
    for p in pages:
        p['sheet'] = filter_sheet(p['sheet'], picked)
    pages = [p for p in pages if p['sheet']] or pages[:1]
    # 有篩選或勾選課程時一律合併，不依校區分張（2026-12-30 使用者要求「勾起來的要合併成一張」）
    if not picked or len(pages) < 2:
        return pages
    one = _merge_pages(pages)
    return _split_page(one) if split else [one]


MERGE_MAX = 30      # 合併後一張 A4 最多幾門課，超過時接續下一張，字才不會太小


def _split_page(page):
    """合併後超過 MERGE_MAX 門課時平均分成幾張，星期照順序接續。"""
    rows = [(sec, row) for sec in page['sheet'] for row in sec['rows']]
    n = max(1, -(-len(rows) // MERGE_MAX))
    size, out = -(-len(rows) // n), []
    for i in range(n):
        sheet = []
        for sec, row in rows[i * size:(i + 1) * size]:
            if not sheet or sheet[-1]['wd'] != sec['wd']:
                sheet.append(dict(sec, rows=[]))
            sheet[-1]['rows'].append(row)
        out.append(dict(page, sheet=sheet, part=f'第 {i + 1}／{n} 張' if n > 1 else '', note=page['note'] if i == n - 1 else ''))
    return out


def _merge_pages(pages):
    """好幾個校區的課合成一張，同一門課（例如實體與線上同步）只列一次，教室欄寫出校區。"""
    secs = {}
    for p in pages:
        for sec in p['sheet']:
            old = secs.setdefault(sec['wd'], dict(sec, rows={}))
            for row in sec['rows']:
                old['rows'].setdefault(row['co']['id'], row)
    sheet = []
    for wd in sorted(secs):
        rows = secs[wd]['rows']
        sheet.append(dict(secs[wd], rows=[rows[co['id']] for co in by_teacher([r['co'] for r in rows.values()])]))
    names = [p['branch'] for p in pages]
    return dict(branch='、'.join('線上課' if n == ONLINE else n for n in names) if len(names) < 4 else '各校區', sheet=sheet, campus=None, mixed=True, names=names,
                note='\n'.join(f"{campus_short(p['branch'])}：{p['note']}" for p in pages if p['note']))


def _branches_label(pages):
    return pages[0]['branch'] if len(pages) == 1 or pages[0].get('mixed') else f'{len(pages)}張課表' if pages[-1]['branch'] == ONLINE else f'{len(pages)}個校區'


def sheet_choices(sheets, picked):
    """篩選選單：只列這個月有的（sheets：校區 → 課表）；已勾選但這個月沒有的仍留著，才看得出為什麼沒有課、也才能取消。"""
    at, seen = {}, {}
    for name, sheet in sheets.items():
        for sec in sheet:
            for row in sec['rows']:
                seen[row['co']['id']] = row['co']
                at.setdefault(row['co']['id'], []).append(name)
    cos, smap = sorted(seen.values(), key=lambda co: (co['weekday'], co['start'], co['name'])), subject_map()
    groups = {}
    for i in {SHEET_FILTERS['s'](co) for co in cos} | set(picked.get('s', [])):
        sub = smap.get(int(i)) if i.isascii() and i.isdigit() else None
        if sub:
            groups.setdefault(sub['grp'] or '其他', []).append((i, sub['name']))
    lv = {SHEET_FILTERS['lv'](co) for co in cos} | set(picked.get('lv', []))
    order = {x: i for i, x in enumerate(LEVEL_CHOICES)}
    here = {str(co['id']) for co in cos}
    gone = [co for co in all_courses(include_off=True) if str(co['id']) in picked.get('c', []) and str(co['id']) not in here]
    return dict(s=[(g, sorted(groups[g], key=lambda x: x[1])) for g in sorted(groups, key=group_rank)],
                lv=[(x, '未填程度' if x == '-' else x) for x in sorted(lv, key=lambda x: (x == '-', order.get(x, 99), x))],
                wd=[(str(i), '週' + WEEKDAYS[i]) for i in range(7)], tp=[(k, v[0]) for k, v in ROLL_PERIODS.items()],
                c=[dict({k: f(co) for k, f in SHEET_FILTERS.items()}, name=co['name'], at='|'.join(at.get(co['id'], [])), gone=co in gone,
                        sub='・'.join([f"週{co['wd']} {co['start']}"] + ([co['teacher']] if co['teacher'] != '—' else []) + ['／'.join(campus_short(n) for n in at.get(co['id'], []))])) for co in cos + gone])


@bp.route('/admin/classes/sales-timetable')
@staff_only
def sales_timetable():
    """業務專區「課表匯出列印」（2026-12-29 使用者要求「在業務專區加入各校課表匯出列印區」）：選月份，看到的就是印出來的月課表，
    只能看、列印、匯出，不能改。可依校區（一校一張）、科目、程度、星期、時段篩選或指定課程（同一天使用者要求「要可以篩查 只匯出指定的課程」「還有時間」「跟程度」）。不動課表管理記住的校區與月份。print=1 列印頁（pdf=1 直接下載 PDF、preview=1 頁面裡的預覽）。"""
    ym, picked, mine = _ym_arg(), sheet_picked(), _my_branch()
    chosen = _sheet_branches()
    if not chosen and mine and not request.args.get('month'):      # 剛打開：帳號限定校區時先選那個校區；自己取消勾選後就是全部
        chosen = [mine]
    ctx, names = _month_ctx(ym), [b['name'] for b in branches()] + [ONLINE]
    if request.args.get('print'):
        pages = _picked_pages(chosen or names, ym, picked)
        return render_template('classes/month_print.html', **ctx, pages=pages, branch=_branches_label(pages), picked=picked, preview=bool(request.args.get('preview')),
                               back=url_for('cls.sales_timetable', branch=chosen, month=ctx['month_key'], **picked))
    sheets = {n: month_sheet(n, ym) for n in names}
    return render_template('classes/sales_timetable.html', **ctx, names=names, chosen=chosen, picked=picked, whole=any(sheets.values()), opts=sheet_choices(sheets, picked))


@bp.route('/admin/classes/timetable/print')
@staff_only
def timetable_print():
    br = request.args.get('branch', '')
    if br and br != ONLINE and br not in [b['name'] for b in branches()]:
        abort(404)
    return render_template('classes/timetable_print.html', sheets=print_sheets(br), branch=br, online=ONLINE,
                           printed=now_str()[:16], weekdays=WEEKDAYS, campus_names=[b['name'] for b in branches()])


# ---------------------------------------------------------------------------
# 課表匯出 Excel（2026-12-24 使用者要求「課表要可以匯出成檔案供儲存」）
# 內容和列印的課表一致，會議 ID、密碼、上課連結同樣不匯出；PDF 由列印頁在瀏覽器裡產生（static/sheet_pdf.js）。
# ---------------------------------------------------------------------------

SHEET_HEAD, SHEET_TILES = 'CBBFE6', ('F2BE82', 'B3CFEC', 'BFDFB9', 'F0C3D3', 'B5E0DE')      # 月課表 Excel 配色，同 theme.css 的 --tile-hero、--tile-1～5


def _xlsx_kit():
    """兩種課表共用的格子寫法：外框、置中、換行。文字一律存成文字（「=」開頭不會變成公式）。"""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    thin = Side(style='thin', color='8A8A8A')
    box = Border(left=thin, right=thin, top=thin, bottom=thin)

    def put(ws, r, c, text, bold=False, fill=None, color='111111', size=11, left=False, top=False):
        x = ws.cell(row=r, column=c)
        if text not in (None, ''):
            x.value = ILLEGAL_CHARACTERS_RE.sub('', str(text))
            x.data_type = 's'
        x.font, x.border = Font(bold=bold, color=color, size=size), box
        x.alignment = Alignment(horizontal='left' if left else 'center', vertical='top' if top else 'center', wrap_text=True)
        if fill:
            x.fill = PatternFill('solid', fgColor=fill)
        return x
    return put


def _xlsx_page(ws, orientation, fit_height=1):
    ws.page_setup.orientation, ws.page_setup.paperSize = orientation, 9     # A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, fit_height
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = ws.page_margins.top = ws.page_margins.bottom = 0.3


def _xlsx_bytes(wb):
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _xlsx_response(data, ascii_name, name):
    from urllib.parse import quote
    return Response(data, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': f"attachment; filename={ascii_name}; filename*=UTF-8''{quote(name)}",
                             'Cache-Control': 'no-store'})


def _text_lines(text, width):
    """文字在這個欄寬大約要幾行（全形字算 2 個字寬），用來估列高。"""
    return sum(max(1, -(-sum(2 if ord(ch) > 0x2E7F else 1 for ch in line) // max(1, int(width) - 1)))
               for line in str(text or '').split('\n'))


def month_xlsx(pages, ym, sign=None):
    """月課表 Excel：一個校區一張工作表（pages 是 _month_page 的清單）。"""
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for p in pages:
        month = f'{ym[0]}-{ym[1]:02d}'
        ws = wb.create_sheet(month if len(pages) == 1 else re.sub(r'[\[\]:*?/\\]', ' ', '線上課' if p['branch'] == ONLINE else p['branch'])[:31])
        _month_ws(ws, p['branch'], ym, p['sheet'], p['note'], p['campus'], sign, p.get('mixed'))
    return _xlsx_bytes(wb)


def _month_ws(ws, branch, ym, sheet, note='', campus=None, sign=None, mixed=False):
    """欄位照列印的 A4 月課表（時間、教室、程度、課程、老師、教材、本月每個上課日的進度）。
    sign（SIGN_SHEETS 的一種）：內容照月課表，每門課下面多一列簽名格。"""
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    put = _xlsx_kit()
    online = branch == ONLINE
    maxn = max((len(sec['dates']) for sec in sheet), default=4)
    ncol = 6 + maxn
    widths = [13, 18, 9, 24, 14, 20] + [12] * maxn
    if sign:      # 最多印兩張：課越多縮得越小，欄位跟著加寬、少換行，兩張才會印滿紙寬
        k = min(1.7, max(1, sum(len(sec['rows']) for sec in sheet) / 38))
        widths = [round(w * k, 1) for w in widths]
    for i, w in enumerate(widths):
        ws.column_dimensions[get_column_letter(i + 1)].width = w
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncol)
    ws['A1'] = f'驅勢英日韓｜{branch} {ym[0]} 年 {ym[1]} 月{sign['name'] if sign else '課表'}'
    ws['A1'].font = Font(bold=True, size=16)
    ws.row_dimensions[1].height = 28
    for i, h in enumerate(['時間', '會議室' if online else '教室', '程度', '課程', '老師', '教材'] + ['本月上課日・進度' + ('／' + sign['col'] if sign else '')] + [''] * (maxn - 1)):
        put(ws, 2, i + 1, h, bold=True, fill=SHEET_HEAD)
    ws.merge_cells(start_row=2, start_column=7, end_row=2, end_column=ncol)
    r = 3
    for sec in sheet:
        tone = SHEET_TILES[sec['wd'] % 5]
        light = ''.join(f'{round(255 - (255 - int(tone[k:k + 2], 16)) * 0.32):02X}' for k in (0, 2, 4))      # 同畫面的 --wd2
        for i in range(ncol):
            put(ws, r, i + 1, None, fill=tone)
        put(ws, r, 1, f"週{WEEKDAYS[sec['wd']]}", bold=True, fill=tone, size=12)
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=6)
        for i, d in enumerate(sec['dates']):
            put(ws, r, 7 + i, f'{d.month}/{d.day}', bold=True, fill=tone)
        ws.row_dimensions[r].height = 20
        r += 1
        for row in sec['rows']:
            co = row['co']
            room = co['rooms'].get(branch) or '—'
            if mixed:      # 好幾個校區合成一張：每個校區一行，寫出校區
                room = '\n'.join([f"{campus_short(p)} {co['rooms'].get(p) or ''}".rstrip() for p in co['places']] + ([('＋' if co['places'] else '') + (co['rooms'].get(ONLINE) or '線上')] if co['online'] else []))
            elif online:
                room += ''.join(f"\n{campus_short(p)} {co['rooms'].get(p) or ''}".rstrip() for p in co['places'])
            elif row['sync']:
                room += f"\n＋{co['rooms'].get(ONLINE) or '線上'}"
            texts = [f"{co['start']}–{co['end']}", room, co['level'] or '', co['name'],
                     co['teacher'] if co['teacher'] != '—' else '未定', co['book'] or '']
            for i, t in enumerate(texts):
                put(ws, r, i + 1, t, bold=i in (0, 1, 3), left=i == 3, fill=light if i in (0, 3) else None)
            for i in range(maxn):
                x = row['cells'][i] if i < len(row['cells']) else None
                if not x:
                    t, fill = '', 'F4F4F2'
                elif x['kind'] == 'class':
                    tag = '新一期開始' if x['first'] and x['total'] else '本期最後一堂' if x['last'] else ''
                    t, fill = '\n'.join(v for v in (tag, *progress_lines(x['note'])) if v), 'E6E6E4' if x['fin'] else None   # 最後一堂淡灰，同畫面的 --ended
                elif x['kind'] == 'stop':
                    t, fill = '\n'.join(v for v in (x['label'], *progress_lines(x['note'])) if v), 'FDF1E2'
                else:
                    t, fill = x['label'], 'EDEDEA' if x['kind'] == 'closed' else None
                put(ws, r, 7 + i, t, fill=fill)
                texts.append(t)
            lines = [_text_lines(t, w) for t, w in zip(texts, widths)]
            ws.row_dimensions[r].height = 16 * max(1 if sign else 2, *lines[6 if sign else 0:]) + 4
            r += 1
            if sign:      # 簽名列：課程資料的格子上下合併，不用上課的日子灰底
                for i in range(ncol):
                    x = row['cells'][i - 6] if 6 <= i < 6 + len(row['cells']) else None
                    put(ws, r, i + 1, None, fill=None if i < 6 or (x and x['kind'] == 'class') else 'EDEDEA')
                for i in range(6):
                    ws.merge_cells(start_row=r - 1, start_column=i + 1, end_row=r, end_column=i + 1)
                # 課程資料跨進度、簽名兩列，兩列合起來放得下就好，才壓得進兩張
                ws.row_dimensions[r].height = max(24, 16 * max(lines[:6]) + 4 - ws.row_dimensions[r - 1].height)
                r += 1
    foot = [f'本月公告：{note}'] if note else []
    if not sheet:
        foot.insert(0, f"{branch}本月沒有{'需要簽名的' if sign else ''}課程。")
    if campus:
        foot.append('　'.join(v for v in (f"驅勢英日韓 {campus.get('label') or campus.get('name') or ''}",
                                         f"電話 {campus['phone']}" if campus.get('phone') else '', campus.get('address') or '') if v))
    for t in foot:
        r += 1
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)
        put(ws, r, 1, t, left=True)
        ws.row_dimensions[r].height = 16 * _text_lines(t, sum(widths)) + 6
    ws.freeze_panes = 'A3'
    if sign:      # 最多印兩張（同列印版，2026-12-30 使用者要求「要壓到2張」）；每一頁都印標題與欄名
        ws.print_title_rows = '1:2'
    _xlsx_page(ws, 'portrait', 2 if sign else 1)


def week_xlsx(sheets):
    """週課表 Excel：每個校區一張工作表，週一～週日七欄、一格一門課，內容照列印的週課表。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    put = _xlsx_kit()
    wb = Workbook()
    wb.remove(wb.active)
    for sh in sheets:
        ws = wb.create_sheet(re.sub(r'[\[\]:*?/\\]', ' ', sh['name'])[:31] or '課表')
        ws.merge_cells('A1:G1')
        ws['A1'] = f"驅勢英日韓｜{sh['name']}課表"
        ws['A1'].font = Font(bold=True, size=16)
        ws.row_dimensions[1].height = 28
        for i, w in enumerate(WEEKDAYS):
            put(ws, 2, i + 1, f'週{w}', bold=True, fill='111111', color='FFFFFF')
            ws.column_dimensions[get_column_letter(i + 1)].width = 24
        for n in range(max((len(d) for d in sh['days']), default=0)):
            lines = 1
            for i, day in enumerate(sh['days']):
                t = ''
                if n < len(day):
                    co = day[n]
                    soon = f"（{co['start_date'][5:]} 開課）" if co['state'] == 'soon' and co['start_date'] else ''
                    parts = [f"{co['start']}–{co['end']}", co['name'], f"{co['teacher']}{soon}"]
                    if sh['online']:
                        parts.append(co['rooms'].get(ONLINE) or '會議室未設定')
                        parts += [f"{campus_short(p)} {co['rooms'].get(p) or '教室未設定'}" for p in co['places']] or ['純線上']
                    else:
                        parts.append(co['rooms'].get(sh['name']) or '教室未設定')
                        if ONLINE in co['modes']:
                            parts.append(f"同步線上：{co['rooms'].get(ONLINE) or '會議室未設定'}")
                    t = '\n'.join(parts)
                    lines = max(lines, _text_lines(t, 24))
                put(ws, n + 3, i + 1, t, left=True, top=True)
            ws.row_dimensions[n + 3].height = 16 * lines + 6
        if not sh['count']:
            put(ws, 3, 1, '目前沒有進行中或未開課的課程。', left=True)
            ws.merge_cells('A3:G3')
        ws.freeze_panes = 'A3'
        _xlsx_page(ws, 'landscape')
    if not wb.worksheets:
        wb.create_sheet('課表')['A1'] = '目前沒有可匯出的課程。'
    return _xlsx_bytes(wb)


@bp.route('/admin/classes/month/export')
@staff_only
def month_export():
    ym, kind = _ym_arg(), request.args.get('sign')
    key = f'{ym[0]}-{ym[1]:02d}'
    sign = SIGN_SHEETS.get(kind)
    name = sign['name'] if sign else '月課表'
    picked = sheet_picked()      # 業務專區「課表匯出列印」選了課程時只匯出選到的
    names = _sheet_branches() or [b['name'] for b in branches()] + [ONLINE]
    pages = [_month_page(names[0], ym, kind)] if sign else _picked_pages(names, ym, picked, split=False)
    data, br = month_xlsx(pages, ym, sign), _branches_label(pages)
    admin.log_action(f'排課系統：匯出{name}', f"{'、'.join(n for p in pages for n in p.get('names', [p['branch']]))} {key}" + ('（部分課程）' if picked else ''))
    return _xlsx_response(data, f"{sign['file'] if sign else 'timetable'}_{key}.xlsx", f'{name}_{br}_{key}.xlsx')


@bp.route('/admin/classes/timetable/export')
@staff_only
def timetable_export():
    br = request.args.get('branch', '')
    if br and br != ONLINE and br not in [b['name'] for b in branches()]:
        abort(404)
    data = week_xlsx(print_sheets(br))
    day = today().isoformat()
    admin.log_action('排課系統：匯出週課表', br or '全部校區')
    return _xlsx_response(data, f'week_{day}.xlsx', f"週課表_{br or '全部校區'}_{day}.xlsx")


def _course_form(co=None):
    fm = request.form
    modes = []
    if fm.get('online'):
        modes.append(ONLINE)
    modes += [b['name'] for b in branches() if fm.get('b_' + str(b['id']))]
    keys = {ONLINE: 'room_online', **{b['name']: 'room_b_' + str(b['id']) for b in branches()}}
    rooms = {m: fm.get(keys[m], '').strip()[:60] for m in modes if m in keys and fm.get(keys[m], '').strip()}
    vals = dict(name=fm.get('name', '').strip()[:80], subject_id=fm.get('subject_id', type=int), teacher_id=fm.get('teacher_id', type=int),
                weekday=fm.get('weekday', type=int), start=fm.get('start', ''), end=fm.get('end', ''),
                deduct=fm.get('deduct', 1, type=int), level=fm.get('level', '').strip()[:30], modes=modes,
                start_date=fm.get('start_date') or None, end_date=fm.get('end_date') or None,
                live_url=fm.get('live_url', '').strip()[:300], replay_url=fm.get('replay_url', '').strip()[:300], meeting=fm.get('meeting', '').strip()[:300],
                note=fm.get('note', '').strip()[:300], tag=fm.get('tag', '').strip()[:20], capacity=fm.get('capacity', 0, type=int) or 0,
                rooms=rooms, book=fm.get('book', '').strip()[:80], term_len=min(max(fm.get('term_len', 0, type=int) or 0, 0), 200),
                # 表單沒有這個欄位（更新前就開著的頁面）時不更動
                rec=(1 if fm.get('rec') else 0) if fm.get('rec_set') else (co['rec'] if co else 1))
    errs = []
    if not vals['name']:
        errs.append('請填課程名稱')
    if not vals['subject_id']:
        errs.append('請選科目')
    if vals['weekday'] is None or not 0 <= vals['weekday'] <= 6:
        errs.append('請選星期')
    if not re.match(r'^\d\d:\d\d$', vals['start']) or not re.match(r'^\d\d:\d\d$', vals['end']) or mins(vals['end']) <= mins(vals['start']):
        errs.append('上課時間不正確')
    if not modes:
        errs.append('請至少勾選線上或一個校區')
    if vals['deduct'] not in (0, 1, 2, 3):
        errs.append('每次扣堂數不正確')
    if not vals['start_date']:
        errs.append('請填開課日期')
    for k, lb in (('live_url', '上課連結'), ('replay_url', '雲端補課錄影連結')):
        if vals[k] and not re.match(r'^https?://', vals[k]):
            errs.append(f'{lb}須以 https:// 開頭')
    return vals, errs


@bp.route('/admin/classes/course/new', methods=['GET', 'POST'])
@bp.route('/admin/classes/course/<int:course_id>/edit', methods=['GET', 'POST'])
@staff_only
def course_edit(course_id=None):
    co = course(course_id) if course_id else None
    if course_id and not co:
        abort(404)
    errs = []
    if request.method == 'POST':
        vals, errs = _course_form(co)
        if not errs:
            cols = ['name', 'subject_id', 'teacher_id', 'weekday', 'start', 'end', 'deduct', 'level', 'modes', 'start_date', 'end_date',
                    'live_url', 'replay_url', 'meeting', 'note', 'tag', 'capacity', 'rooms', 'book', 'term_len', 'rec']
            args = [json.dumps(vals[k], ensure_ascii=False) if k in ('modes', 'rooms') else vals[k] for k in cols]
            with Tx() as c:
                if co:
                    c.execute('UPDATE courses SET ' + ', '.join(f'{k}=?' for k in cols) + ', updated_at=? WHERE id=?', args + [now_str(), co['id']])
                    cid = co['id']
                else:
                    cid = c.execute('INSERT INTO courses (' + ', '.join(cols) + ', updated_at) VALUES (' + ','.join('?' * len(cols)) + ',?)',
                                    args + [now_str()]).lastrowid
            admin.log_action('排課系統：' + ('修改課程' if co else '新增課程'), vals['name'])
            flash('已儲存課程', 'ok')
            return redirect(url_for('cls.course_page', course_id=cid))
        co = dict(co or {}, **vals, own_live_url=vals['live_url'], own_meeting=vals['meeting'])
    if not co:
        co = dict(name='', subject_id=None, teacher_id=None, weekday=None, start='19:00', end='20:30', deduct=1, level='', modes=[],
                  start_date=today().isoformat(), end_date='', live_url='', replay_url='', meeting='', note='', tag='', capacity=0, rooms={},
                  book='', term_len=0, rec=1)
    return render_template('classes/course_edit.html', co=co, errs=errs, subjects=subjects(True), teachers=teachers(True),
                           branches=branches(), new=not course_id, zrooms=online_rooms(), level_choices=level_choices())


def _mins_overlap(a, b):
    return a['weekday'] == b['weekday'] and mins(a['start']) < mins(b['end']) and mins(b['start']) < mins(a['end'])


def room_usage():
    """每間固定線上教室被哪些課使用（進行中與未開課），以及同一時段重複使用的課。"""
    cos = [co for co in all_courses() if co['state'] in ('on', 'soon') and co['online']]
    out = []
    for r in online_rooms(True):
        mine = sorted([co for co in cos if co['rooms'].get(ONLINE) == r['name']], key=lambda x: (x['weekday'], x['start']))
        clash = set()
        for i, a in enumerate(mine):
            for b in mine[i + 1:]:
                if _mins_overlap(a, b):
                    clash.update((a['id'], b['id']))
        out.append(dict(r, courses=mine, days=[[co for co in mine if co['weekday'] == i] for i in range(7)], clash=clash))
    names = {r['name'] for r in out}
    nobody = [co for co in cos if co['rooms'].get(ONLINE, '') not in names]
    return out, nobody


@bp.route('/admin/classes/rooms', methods=['GET', 'POST'])
@staff_only
def rooms_page():
    """教務設定 › 線上教室：固定的 Zoom 會議室（名稱、上課連結、會議號碼與密碼）與每週使用情形。"""
    if request.method == 'POST':
        if admin.is_teacher():
            abort(403)
        act, rid = request.form.get('action'), request.form.get('id', type=int)
        name = request.form.get('name', '').strip()[:40]
        url = request.form.get('url', '').strip()[:300]
        meeting = request.form.get('meeting', '').strip()[:200]
        note = request.form.get('note', '').strip()[:200]
        if act in ('add', 'save'):
            if not name:
                flash('請填教室名稱', 'warn')
                return redirect(url_for('cls.rooms_page'))
            if url and not re.match(r'^https?://', url):
                flash('上課連結須以 https:// 開頭', 'warn')
                return redirect(url_for('cls.rooms_page'))
        with Tx() as c:
            try:
                if act == 'add':
                    n = c.execute('SELECT COALESCE(MAX(sort), 0) + 1 n FROM online_rooms').fetchone()['n']
                    c.execute('INSERT INTO online_rooms (name, url, meeting, note, sort, updated_at, updated_by) VALUES (?,?,?,?,?,?,?)',
                              (name, url, meeting, note, n, now_str(), who()))
                elif act == 'save' and rid:
                    old = c.execute('SELECT name FROM online_rooms WHERE id=?', (rid,)).fetchone()
                    if not old:
                        abort(404)
                    c.execute('UPDATE online_rooms SET name=?, url=?, meeting=?, note=?, updated_at=?, updated_by=? WHERE id=?',
                              (name, url, meeting, note, now_str(), who(), rid))
                    if old['name'] != name:   # 改名時，用這間教室的課一起改
                        for co in c.execute('SELECT id, rooms FROM courses').fetchall():
                            try:
                                rm = json.loads(co['rooms'] or '{}')
                            except ValueError:
                                continue
                            if isinstance(rm, dict) and rm.get(ONLINE) == old['name']:
                                rm[ONLINE] = name
                                c.execute('UPDATE courses SET rooms=? WHERE id=?', (json.dumps(rm, ensure_ascii=False), co['id']))
                elif act == 'toggle' and rid:
                    c.execute('UPDATE online_rooms SET active=1-active WHERE id=?', (rid,))
            except sqlite3.IntegrityError:
                flash('教室名稱重複', 'warn')
                return redirect(url_for('cls.rooms_page'))
        g._cls_rooms = None
        admin.log_action('排課系統：線上教室', f'{act} {name}')
        flash('已儲存', 'ok')
        return redirect(url_for('cls.rooms_page') + (f'#r{rid}' if rid else ''))
    rooms, nobody = room_usage()
    return render_template('classes/rooms.html', rooms=rooms, nobody=nobody, weekdays=WEEKDAYS)


@bp.route('/admin/classes/course/<int:course_id>', methods=['GET', 'POST'])
@staff_only
def course_page(course_id):
    co = course(course_id)
    if not co:
        abort(404)
    if not teacher_may(co):
        if request.method == 'POST':
            abort(403, description='僅可管理本人任課課程的講義')
        flash('僅可查看與上傳本人任課課程的講義', 'warn')
        return redirect(url_for('cls.teach_page'))
    if request.method == 'GET' and admin.is_teacher():
        return redirect(url_for('cls.teach_page'))
    if request.method == 'POST':
        act = request.form.get('action')
        if act and act.startswith('unit_'):
            if not admin.is_teacher():   # 2026-12-15 使用者要求：講義只有老師可以新增，工作人員負責列印
                abort(403, description='講義由老師上傳；工作人員負責列印')
            unit_action(co, act)
            return redirect(url_for('cls.course_page', course_id=course_id, tab='units'))
        if admin.is_teacher():
            abort(403, description='教師帳號僅可管理課程單元')
        with Tx() as c:
            if act == 'add':
                lid = request.form.get('lid', type=int)
                mode = request.form.get('mode') or (co['modes'][0] if co['modes'] else ONLINE)
                if lid and c.execute('SELECT 1 FROM learners WHERE id=?', (lid,)).fetchone():
                    enroll(c, lid, course_id, mode)
                    log(c, lid, '選課', f"加入「{co['name']}」（{mode}）")
                    flash('已加入學員', 'ok')
            elif act == 'remove':
                lid = request.form.get('lid', type=int)
                unenroll(c, lid, course_id)
                log(c, lid, '選課', f"移出「{co['name']}」")
                flash('已移出', 'ok')
            elif act == 'move':
                lid, to = request.form.get('lid', type=int), request.form.get('to', type=int)
                dest = c.execute('SELECT * FROM courses WHERE id=?', (to,)).fetchone()
                if dest:
                    modes = json.loads(dest['modes'] or '[]')
                    old = c.execute('SELECT mode FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (lid, course_id)).fetchone()
                    mode = old['mode'] if old and old['mode'] in modes else (modes[0] if modes else ONLINE)
                    unenroll(c, lid, course_id)
                    enroll(c, lid, to, mode)
                    log(c, lid, '選課', f"轉課：「{co['name']}」→「{dest['name']}」")
                    flash('已轉課', 'ok')
            elif act in ('disable', 'enable'):
                c.execute('UPDATE courses SET active=? WHERE id=?', (1 if act == 'enable' else 0, course_id))
                flash('已停用課程' if act == 'disable' else '已恢復課程', 'ok')
        return redirect(url_for('cls.course_page', course_id=course_id))
    others = [x for x in all_courses() if x['id'] != course_id and x['subject_id'] == co['subject_id']]
    recent = q('SELECT day, COUNT(*) n FROM attendance WHERE course_id=? AND cancelled_at IS NULL AND mode<>\'缺課\' GROUP BY day ORDER BY day DESC LIMIT 8', (course_id,))
    return render_template('classes/course.html', co=co, members=roster(course_id), others=others, recent=recent,
                           states=STATE_NAMES, units=course_units(course_id, active_only=False), tab=request.args.get('tab', 'units'),
                           today=today().isoformat(), last=last_class(course_id, today() + timedelta(days=1)))


# ---------------------------------------------------------------------------
# 課程單元（講義、影片）：比照舊系統課程詳情的「課程單元」，老師（教師帳號）也能上傳
# ---------------------------------------------------------------------------

UNIT_EXT = ('.pdf', '.doc', '.docx', '.ppt', '.pptx', '.xls', '.xlsx', '.jpg', '.jpeg', '.png', '.zip', '.mp3', '.m4a')
UNIT_MAX_MB = 50


def unit_dir():
    d = os.path.join(_['app'].instance_path, 'class_files')
    os.makedirs(d, exist_ok=True)
    return d


def course_units(course_id, active_only=True, day=None):
    """課程單元（講義），依上課日期排（沒有日期的舊單元排最前）。day 給了就只列那一堂的講義（加上沒有日期的）。"""
    sql = 'SELECT * FROM course_units WHERE course_id=?' + (' AND active=1' if active_only else '')
    args = [course_id]
    if day:
        sql += " AND (COALESCE(day,'')='' OR day=?)"
        args.append(day.isoformat() if hasattr(day, 'isoformat') else day)
    return [dict(r) for r in q(sql + " ORDER BY COALESCE(day,''), sort, id", args)]


UNIT_DAYS_BACK, UNIT_DAYS_AHEAD = 28, 112      # 老師可以上傳講義的日期：前 4 週到後 16 週
UNIT_NO_NOTE = '課堂講義'                       # 月課表那一堂還沒填單元時，講義先用這個名稱


def save_unit_file(up):
    """存一份講義檔，回 (存的檔名, 原始檔名, 大小)；種類或大小不合時 ValueError。"""
    ext = os.path.splitext(up.filename)[1].lower()
    if ext not in UNIT_EXT:
        raise ValueError('講義檔僅接受 ' + '、'.join(e[1:] for e in UNIT_EXT))
    new = secrets.token_hex(12) + ext
    path = os.path.join(unit_dir(), new)
    up.save(path)
    size = os.path.getsize(path)
    if not size or size > UNIT_MAX_MB * 1024 * 1024:
        os.remove(path)
        raise ValueError(f'講義檔超過 {UNIT_MAX_MB} MB' if size else '這個檔案是空的')
    return new, os.path.basename(up.filename)[:120], size


@bp.route('/admin/classes/teach', methods=['GET', 'POST'])
@staff_only
def teach_page():
    """教師唯一的一頁：選哪天 → 那天自己的課與單元 → 上傳講義（2026-12-30 使用者要求「每個老師只能看到自己的課程，
    教師介面只有上傳講義功能，最簡潔的介面讓他們選哪天，依照我們key的單元上傳」）。單元＝工作人員在月課表填的進度（session_notes）。"""
    if not admin.is_teacher():
        return redirect(url_for('cls.month_page'))
    if request.method == 'POST':
        return _teach_post()
    ids, preview, names = admin.own_teacher_ids(), [], ''
    cos = [co for co in all_courses() if co['teacher_id']]
    if ids is None:      # 擁有者切到教師視角：選一位老師，看到的和那位老師的帳號相同
        used = {co['teacher_id'] for co in cos if co['state'] in ('on', 'soon')}
        preview = [t for t in teachers() if t['id'] in used]
        tid = request.args.get('t', type=int) or session.get('teach_as')
        if tid not in used:
            tid = preview[0]['id'] if preview else None
        session['teach_as'] = tid
        ids = admin.own_teacher_ids(dict(role='teacher', cls_teacher=tid)) if tid else set()
        names = tid
    cos = [co for co in cos if co['teacher_id'] in ids]
    t = today()
    lo, hi = t - timedelta(days=UNIT_DAYS_BACK), t + timedelta(days=UNIT_DAYS_AHEAD)
    day = pdate(request.args.get('day'))
    if day:
        day = min(max(day, lo), hi)
    else:                # 預設今天；今天沒課就是下一個有課的日子
        day = next((d for d in (t + timedelta(days=i) for i in range(UNIT_DAYS_AHEAD + 1)) if any(runs_on(co, d) for co in cos)), t)
    mon = day - timedelta(days=day.weekday())
    closed = closures(mon, mon + timedelta(days=6))
    week = []
    for d in (mon + timedelta(days=i) for i in range(7)):
        week.append(dict(d=d, n=sum(1 for co in cos if runs_on(co, d)), ok=lo <= d <= hi))
    rows = []
    for co in sorted((co for co in cos if runs_on(co, day)), key=lambda x: (x['start'], x['end'], x['name'])):
        note = q1('SELECT text FROM session_notes WHERE course_id=? AND day=?', (co['id'], day.isoformat()))
        sus = suspended(co['id'], day)
        rows.append(dict(co=co, unit=note['text'] if note else '', stop=(sus['reason'] or '停課') if sus else closed.get(day),
                         files=[u for u in course_units(co['id'], day=day) if u['day']]))
    return render_template('classes/teach.html', rows=rows, day=day, week=week, today=t, linked=bool(ids), any_course=bool(cos),
                           prev=(mon - timedelta(days=7)) if mon > lo else None, next=(mon + timedelta(days=7)) if mon + timedelta(days=7) <= hi else None,
                           preview=preview, as_id=names, exts=','.join(UNIT_EXT), unit_max=UNIT_MAX_MB, weekdays=WEEKDAYS)


def _teach_post():
    """上傳一份講義（前端一次送一個檔案，回 JSON）或移除一份（下架，工作人員仍看得到）。"""
    if request.form.get('action') == 'remove':
        u = q1('SELECT * FROM course_units WHERE id=? AND active=1', (request.form.get('id', type=int),))
        co = course(u['course_id']) if u else None
        if not co:
            abort(404)
        if not teacher_may(co):
            abort(403, description='僅可管理本人任課課程的講義')
        with Tx() as c:
            c.execute('UPDATE course_units SET active=0 WHERE id=?', (u['id'],))
        admin.log_action('排課系統：課程單元下架', f"{co['name']} {u['day'] or ''}：{u['file_name'] or u['title']}")
        flash('已移除', 'ok')
        return redirect(url_for('cls.teach_page', day=u['day'] or None))
    co = course(request.form.get('course_id', type=int) or 0)
    if not co:
        abort(404)
    if not teacher_may(co):
        abort(403, description='僅可管理本人任課課程的講義')

    def bad(msg):
        return jsonify(ok=False, msg=msg), 400
    day, up = pdate(request.form.get('day')), request.files.get('file')
    if not day or not runs_on(co, day) or not -UNIT_DAYS_BACK <= (day - today()).days <= UNIT_DAYS_AHEAD:
        return bad('這門課這一天沒有上課，請重新整理後再選一次')
    if suspended(co['id'], day) or closures(day, day):
        return bad('這一天停課，不能上傳')
    if not up or not up.filename:
        return bad('請選擇講義檔')
    try:
        fname, orig, size = save_unit_file(up)
    except ValueError as e:
        return bad(str(e))
    with Tx() as c:
        note = c.execute('SELECT text FROM session_notes WHERE course_id=? AND day=?', (co['id'], day.isoformat())).fetchone()
        title = (note['text'] if note else '') or UNIT_NO_NOTE
        sort = (c.execute('SELECT MAX(sort) m FROM course_units WHERE course_id=?', (co['id'],)).fetchone()['m'] or 0) + 1
        c.execute('INSERT INTO course_units (course_id, sort, title, file, file_name, size, day, from_note, created_at, created_by) '
                  'VALUES (?,?,?,?,?,?,?,1,?,?)', (co['id'], sort, title, fname, orig, size, day.isoformat(), now_str(), who()))
    admin.log_action('排課系統：課程單元新增', f"{co['name']} {day}：{title}（{orig}）")
    return jsonify(ok=True)


def unit_action(co, act):
    fm = request.form
    uid = fm.get('id', type=int)
    old = q1('SELECT * FROM course_units WHERE id=? AND course_id=?', (uid, co['id'])) if act != 'unit_add' else None
    if act != 'unit_add' and not old:
        abort(404)
    if act == 'unit_toggle':
        with Tx() as c:
            c.execute('UPDATE course_units SET active=1-active WHERE id=?', (uid,))
        admin.log_action('排課系統：課程單元' + ('下架' if old['active'] else '上架'), f"{co['name']}：{old['title']}")
        flash('已下架' if old['active'] else '已重新上架', 'ok')
        return
    if act not in ('unit_add', 'unit_edit'):
        abort(400)
    title = fm.get('title', '').strip()[:100]
    note = fm.get('note', '').strip()[:300]
    uday = pdate(fm.get('day'))
    if not uday and not (old and not old['day']):
        flash('請選擇這份講義是哪一天上課用的', 'warn')
        return
    if uday and uday.weekday() != co['weekday']:
        flash(f"「{co['name']}」是週{co['wd']}的課，{uday} 不是週{co['wd']}", 'warn')
        return
    video = fm.get('video_url', '').strip()[:500]
    sort = fm.get('sort', type=int)
    if not title:
        flash('請填寫單元名稱', 'warn')
        return
    if video and not video.startswith('https://'):
        flash('影片連結須以 https:// 開頭', 'warn')
        return
    fname, orig, size = (old['file'], old['file_name'], old['size']) if old else ('', '', 0)
    up = request.files.get('file')
    if up and up.filename:
        try:
            new, new_name, new_size = save_unit_file(up)
        except ValueError as e:
            flash(str(e), 'warn')
            return
        if fname:
            try:
                os.remove(os.path.join(unit_dir(), os.path.basename(fname)))
            except OSError:
                pass
        fname, orig, size = new, new_name, new_size
    elif fm.get('drop_file') and old:
        try:
            os.remove(os.path.join(unit_dir(), os.path.basename(fname)))
        except OSError:
            pass
        fname, orig, size = '', '', 0
    if not fname and not video and not note:
        flash('請上傳講義、貼上影片連結或填寫說明', 'warn')
        return
    with Tx() as c:
        if sort is None:
            sort = (c.execute('SELECT MAX(sort) m FROM course_units WHERE course_id=?', (co['id'],)).fetchone()['m'] or 0) + 1 \
                if not old else old['sort']
        if old:
            c.execute('UPDATE course_units SET sort=?, title=?, note=?, video_url=?, file=?, file_name=?, size=?, day=? WHERE id=?',
                      (sort, title, note, video, fname, orig, size, uday.isoformat() if uday else '', uid))
        else:
            c.execute('INSERT INTO course_units (course_id, sort, title, note, video_url, file, file_name, size, day, created_at, created_by) '
                      'VALUES (?,?,?,?,?,?,?,?,?,?,?)', (co['id'], sort, title, note, video, fname, orig, size, uday.isoformat(), now_str(), who()))
    admin.log_action('排課系統：課程單元' + ('修改' if old else '新增'), f"{co['name']} {uday or ''}：{title}")
    flash('已儲存課程單元', 'ok')


def _send_unit(u, as_name=True):
    from flask import send_file
    if not u['file']:
        abort(404)
    path = os.path.join(unit_dir(), os.path.basename(u['file']))
    if not os.path.exists(path):
        abort(404)
    r = send_file(path, as_attachment=as_name, download_name=u['file_name'] or os.path.basename(u['file']))
    r.headers['Cache-Control'] = 'private, no-store'
    return r


@bp.route('/admin/classes/unit/<int:uid>/file')
@staff_only
def unit_file_staff(uid):
    u = q1('SELECT * FROM course_units WHERE id=?', (uid,))
    if not u:
        abort(404)
    co = course(u['course_id'])
    if not co or not teacher_may(co):
        abort(403)
    return _send_unit(u, as_name=request.args.get('inline') != '1')


PRINT_DIRECT = ('.pdf', '.jpg', '.jpeg', '.png')


def last_class(course_id, day):
    """上次上課（day 之前、有人報到的最近一天）的人數：新系統報到＋舊系統學員扣課，各算一人。
    建議講義列印份數＝上次上課人數－1（2026-12-15 使用者要求）。回 dict(day, n, copies)；沒有紀錄回 None。"""
    d = day.isoformat() if hasattr(day, 'isoformat') else str(day)
    r = q1('SELECT MAX(day) d FROM (SELECT day FROM attendance WHERE course_id=? AND day<? AND cancelled_at IS NULL AND mode<>\'缺課\' '
           "UNION SELECT day FROM legacy_charges WHERE course_id=? AND day<? AND cancelled_at IS NULL AND kind='charge')",
           (course_id, d, course_id, d))
    if not r or not r['d']:
        return None
    n = q1('SELECT COUNT(DISTINCT learner_id) n FROM attendance WHERE course_id=? AND day=? AND cancelled_at IS NULL AND mode<>\'缺課\'', (course_id, r['d']))['n']
    n += q1("SELECT COUNT(DISTINCT legacy_id) n FROM legacy_charges WHERE course_id=? AND day=? AND cancelled_at IS NULL AND kind='charge'",
            (course_id, r['d']))['n']
    return dict(day=r['d'], n=n, copies=max(n - 1, 0))


def unit_printable(u):
    """瀏覽器可以直接列印的講義（PDF、圖片）；Word、PowerPoint、Excel 要下載後列印。"""
    return bool(u['file']) and os.path.splitext(u['file'])[1].lower() in PRINT_DIRECT


@bp.route('/admin/classes/unit/<int:uid>/print')
@staff_only
def unit_print(uid):
    """列印講義（2026-12-15 使用者要求「老師上傳講義後工作人員要可以在當天課程的地方列印」）：開新分頁顯示講義並跳出列印。"""
    u = q1('SELECT u.*, c.name AS course_name FROM course_units u LEFT JOIN courses c ON c.id=u.course_id WHERE u.id=?', (uid,))
    if not u or not u['file']:
        abort(404)
    ext = os.path.splitext(u['file'])[1].lower()
    admin.log_action('排課系統：列印講義', f"{u['course_name']}：{u['title']}")
    day = pdate(request.args.get('day')) or today()
    return render_template('classes/unit_print.html', u=u, kind='pdf' if ext == '.pdf' else ('img' if ext in PRINT_DIRECT else 'other'),
                           src=url_for('cls.unit_file_staff', uid=uid, inline='1'), last=last_class(u['course_id'], day))


# ---------------------------------------------------------------------------
# 出缺管理 › 出席查詢、停課管理（舊系統的分頁）
# ---------------------------------------------------------------------------

@bp.route('/admin/classes/attendance')
@staff_only
def attendance_query():
    """出席查詢：依日期、課程、上課方式查報到紀錄。"""
    d1 = pdate(request.args.get('from')) or today() - timedelta(days=6)
    d2 = pdate(request.args.get('to')) or today()
    if d2 < d1:
        d1, d2 = d2, d1
    if (d2 - d1).days > 92:
        d1 = d2 - timedelta(days=92)
    cid = request.args.get('course', type=int)
    kind = request.args.get('kind', '')
    s_q = request.args.get('q', '').strip()
    sql = ('SELECT a.*, l.name, l.student_no, l.branch, c.name AS course_name, c.weekday, c.start, s.name AS subject FROM attendance a '
           'JOIN learners l ON l.id=a.learner_id LEFT JOIN courses c ON c.id=a.course_id LEFT JOIN subjects s ON s.id=a.subject_id '
           "WHERE a.cancelled_at IS NULL AND l.status<>'demo' AND a.day BETWEEN ? AND ?")
    args = [d1.isoformat(), d2.isoformat()]
    if cid:
        sql += ' AND a.course_id=?'
        args.append(cid)
    if kind == 'online':
        sql += " AND a.mode IN ('線上', '雲端補課')"
    elif kind == 'onsite':
        sql += " AND a.mode NOT IN ('線上', '雲端補課')"
    if s_q:
        sql += ' AND (l.name LIKE ? OR l.student_no LIKE ? OR c.name LIKE ?)'
        args += [f'%{s_q}%'] * 3
    # 只列看得到的學員（2026-12-31 使用者要求「各分校只看得到各分校資訊」）；先篩校區再取前 2000 筆
    rows = mark_free([r for r in q(sql + ' ORDER BY a.day DESC, c.start, c.name, l.name', args) if learner_ok(r)][:2000])
    return render_template('classes/attendance.html', rows=rows, learner_ok=learner_ok, d1=d1, d2=d2, cid=cid, kind=kind, s_q=s_q,
                           courses=all_courses(include_off=True), wds=WEEKDAYS)


# 講義盤點（2027-01-02 使用者要求「有拿講義視同扣課 在月底盤點拿講義的學生那些有報到那些沒有」）：
# 學生從系統下載某一堂的講義就記在 handout_takes（一堂一筆）；沒報到的由工作人員核對後才扣，不自動扣，也不補扣上線前的下載。
HANDOUT_FROM = '2027-01-02'
HANDOUT_TABS = (('todo', '沒報到・待核對'), ('in', '有報到'), ('done', '沒報到・已處理'), ('skip', '不用扣課'))


def handout_rows(d0, d1, check=None):
    """上課日在 d0～d1 之間、拿過講義的學員，一人一堂一列。group 見 HANDOUT_TABS，label／tone 是畫面上的狀態。"""
    a0, a1 = d0.isoformat(), d1.isoformat()
    rows = [r for r in q("SELECT h.*, l.name, l.student_no, l.branch, l.origin FROM handout_takes h JOIN learners l ON l.id=h.learner_id "
                         "WHERE l.status<>'demo' AND h.day BETWEEN ? AND ? ORDER BY h.day, l.name, h.course_id", (a0, a1)) if not check or check(r)]
    if not rows:
        return []
    cos = {co['id']: co for co in all_courses(include_off=True)}
    atts = {}
    for a in q('SELECT a.* FROM attendance a JOIN handout_takes h ON h.learner_id=a.learner_id AND h.course_id=a.course_id AND h.day=a.day '
               "WHERE a.cancelled_at IS NULL AND a.day BETWEEN ? AND ? ORDER BY a.mode<>'缺課', a.id", (a0, a1)):
        atts[a['learner_id'], a['course_id'], a['day']] = a      # 同一堂有兩筆時以不是缺課的那筆為準（同 ABSENT_LAST）
    off = {}
    for r in q("SELECT learner_id, start, end FROM leaves WHERE status='approved' AND start<=? AND end>=?", (a1, a0)):
        off.setdefault(r['learner_id'], []).append((r['start'], r['end']))
    joined = {(r['learner_id'], r['course_id']): r['d'] for r in
              q('SELECT learner_id, course_id, MIN(substr(created_at,1,10)) d FROM enrollments GROUP BY learner_id, course_id')}
    now, stops, out = datetime.now(TW), {}, []
    for r in rows:
        co, key = cos.get(r['course_id']), (r['learner_id'], r['course_id'], r['day'])
        day, att = pdate(r['day']), atts.get(key)
        if (r['course_id'], r['day']) not in stops:
            stops[r['course_id'], r['day']] = day_stop(r['course_id'], day)
        if att and att['mode'] == ABSENT_MODE:
            g, label, tone = 'done', '已視同扣課' if att['handout'] else '已標缺課', 'bad'
        elif att:
            g, label, tone = 'in', MAKEUP_MODE if att['mode'] == MAKEUP_MODE else f"已報到・{att['mode']}", 'ok'
        elif stops[r['course_id'], r['day']]:
            g, label, tone = 'skip', '停課', ''
        elif any(s <= r['day'] <= e for s, e in off.get(r['learner_id'], ())):
            g, label, tone = 'skip', '已核准請假', ''
        elif not co or not co['deduct']:
            g, label, tone = 'skip', '本課程不扣堂' if co else '課程已刪除', ''
        elif day > now.date() or (day == now.date() and now.hour * 60 + now.minute < mins(co['end'])):
            g, label, tone = 'skip', '尚未上課', ''
        elif r['waived_at']:
            g, label, tone = 'done', '不扣課', ''
        else:
            g, label, tone = 'todo', '沒報到', 'warn'
        out.append(dict(r, key='-'.join(map(str, key[:2])) + '-' + r['day'], co=co, date=day, wd=WEEKDAYS[day.weekday()], att=att, group=g, label=label, tone=tone,
                        files=[x for x in (r['files'] or '').split('\n') if x], early=r['day'] < (joined.get(key[:2]) or '')))
    return out


def handout_due(check=None):
    """後台首頁提醒：上個月還沒核對的；月底最後一天起也提醒本月的。回 [(月份, 幾筆)]。"""
    t = today()
    first = t.replace(day=1)
    spans = [((first - timedelta(days=1)).replace(day=1), first - timedelta(days=1))]
    if (t + timedelta(days=1)).month != t.month:
        spans.append((first, t))
    out = [(a.strftime('%Y-%m'), sum(1 for r in handout_rows(a, b, check) if r['group'] == 'todo')) for a, b in spans]
    return [x for x in out if x[1]]


@bp.route('/admin/classes/handouts', methods=['GET', 'POST'])
@staff_only
def handout_audit():
    """講義盤點：這個月拿講義的學員，哪些有報到、哪些沒有；沒報到的勾選後視同扣課或不扣課。"""
    ym = _ym_arg()
    d0 = date(*ym, 1)
    d1 = add_months(d0, 1) - timedelta(days=1)
    rows = handout_rows(d0, d1, learner_ok)
    if request.method == 'POST':
        _handout_post(rows, request.form.get('action'), set(request.form.getlist('key')))
        return redirect(request.full_path.rstrip('?'))
    s, br = request.args.get('q', '').strip(), request.args.get('branch', '')
    rows = [r for r in rows if (not br or r['branch'] == br)
            and (not s or s.lower() in f"{r['name']} {r['student_no'] or ''} {r['co']['name'] if r['co'] else ''}".lower())]
    count = {k: sum(1 for r in rows if r['group'] == k) for k, _n in HANDOUT_TABS}
    tab = request.args.get('tab') if request.args.get('tab') in count else 'todo'
    found = [r for r in rows if r['group'] == tab]
    pages = max(1, -(-len(found) // 50))
    page = min(max(1, request.args.get('page', 1, type=int)), pages)
    show = found[(page - 1) * 50:page * 50]
    for r in show if tab == 'todo' else []:      # 扣了會怎樣：扣幾堂、不限堂數只記缺課，或為什麼不能扣
        why, r['can'] = charge_hint(r['learner_id'], r['co']['subject_id'], r['date'], r['co']['deduct'])
        r['effect'] = why if not r['can'] else '不限堂數，不扣堂' if charge_free(r['learner_id'], r['co']['subject_id'], r['date'], r['co']['deduct']) \
            else f"扣 {r['co']['deduct']} 堂"
    return render_template('classes/handouts.html', rows=show, tab=tab, tabs=HANDOUT_TABS, count=count, total=len(rows), page=page, pages=pages,
                           people=len({r['learner_id'] for r in rows}), s=s, br=br, branches=my_branches(), month=d0.strftime('%Y-%m'), d0=d0, since=HANDOUT_FROM)


def _handout_post(rows, act, keys):
    hit = [r for r in rows if r['key'] in keys and r['group'] == ('done' if act == 'undo' else 'todo')]
    if act not in ('charge', 'waive', 'undo') or not hit:
        flash('請先勾選要處理的學員' if act != 'undo' else '這一筆已經更新過，請重新確認', 'warn')
        return
    done, bad = 0, []
    with Tx() as c:
        for r in hit:
            lid, where = r['learner_id'], (r['learner_id'], r['course_id'], r['day'])
            what = f"{r['day']}「{r['co']['name'] if r['co'] else ''}」"
            if act == 'charge':
                ok, msg = mark_absent(c, lid, r['co'], r['date'], handout=True)
            elif act == 'waive':
                c.execute('UPDATE handout_takes SET waived_at=?, waived_by=? WHERE learner_id=? AND course_id=? AND day=?', (now_str(), who()) + where)
                log(c, lid, '扣堂', f'{what}已拿講義、未報到，核對後不扣課')
                ok, msg = True, ''
            elif r['att']:
                ok, msg = cancel_check_in(c, r['att']['id']) if r['att']['handout'] else (False, '由點名單標的缺課，請到點名單取消')
            else:
                c.execute("UPDATE handout_takes SET waived_at=NULL, waived_by='' WHERE learner_id=? AND course_id=? AND day=?", where)
                log(c, lid, '扣堂', f'{what}已拿講義、未報到，改回待核對')
                ok, msg = True, ''
            if ok:
                done += 1
            else:
                bad.append(f"{r['name']} {r['day'][5:].replace('-', '/')}（{msg}）")
    name = {'charge': '視同扣課', 'waive': '不扣課', 'undo': '改回待核對'}[act]
    if done:
        admin.log_action('排課系統：講義盤點', f'{name} {done} 筆')
        flash(f'已將 {done} 筆{name if act == "undo" else "設為" + name}', 'ok')
    if bad:
        flash('未處理：' + '、'.join(bad[:10]) + (f' 等 {len(bad)} 筆' if len(bad) > 10 else ''), 'warn')


PHONE_BACK_DAYS = 90


def phone_list(course_id, back=PHONE_BACK_DAYS):
    """停課通知的電話名單（2026-12-16 使用者要求「要顯示近三個月有出席或選課紀錄的學生」）：
    目前選課的學員，加上近 back 天曾報到（不含缺課）或曾選過這門課的學員，以及近 back 天在這門課扣過堂的舊系統學員。
    學員資料沒有電話時用 AI學習系統帳號登記的電話。每筆的 src 說明為何列入。"""
    since = (today() - timedelta(days=back)).isoformat()
    out, seen = [], set()

    def tel_of(d):
        ph = (d.get('phone') or '').strip()
        if not ph and d.get('student_id'):
            st = _['db'].session.get(_['Student'], d['student_id'])
            ph = ((st.phone if st else '') or '').strip()
        return ph

    for r in roster(course_id):
        d = dict(r)
        d.update(tel=tel_of(d), src='選課中', legacy=False)
        seen.add(d['id'])
        out.append(d)
    last = {}
    for a in q("SELECT a.learner_id, MAX(a.day) day, a.mode FROM attendance a WHERE a.course_id=? AND a.cancelled_at IS NULL "
               "AND a.mode<>? AND a.day>=? GROUP BY a.learner_id", (course_id, ABSENT_MODE, since)):
        last[a['learner_id']] = ('近三個月出席・%s' % a['day'][5:].replace('-', '/'), a['mode'])
    for e in q('SELECT learner_id, mode, removed_at FROM enrollments WHERE course_id=? AND removed_at IS NOT NULL AND removed_at>=? '
               'ORDER BY removed_at', (course_id, since)):
        last.setdefault(e['learner_id'], ('近三個月曾選課（已退選）', e['mode']))
    extra = []
    for lid_, (src, mode) in last.items():
        if lid_ in seen:
            continue
        r = q1("SELECT * FROM learners WHERE id=? AND status<>'demo'", (lid_,))
        if not r:
            continue
        d = dict(r)
        d.update(tel=tel_of(d), src=src, mode=mode, legacy=False)
        seen.add(lid_)
        extra.append(d)
    for r in q("SELECT l.*, MAX(g.day) last_day FROM legacy_charges g JOIN legacy_learners l ON l.id=g.legacy_id "
               "WHERE g.course_id=? AND g.cancelled_at IS NULL AND g.kind='charge' AND g.day>=? GROUP BY l.id", (course_id, since)):
        d = dict(r)
        d.update(tel=(d.get('phone') or '').strip(), src='舊系統學員・近三個月出席 %s' % d['last_day'][5:].replace('-', '/'),
                 mode='舊系統', legacy=True)
        extra.append(d)
    extra.sort(key=lambda d: d['name'] or '')
    return out + extra


@bp.route('/admin/classes/course/<int:course_id>/phones')
@staff_only
def course_phones(course_id):
    """學生電話名單（2026-12-15 使用者要求「老師請假時工作人員需要知道這堂課所有學生的電話，要寄簡訊通知」）：
    可一鍵複製全部電話、複製通知範本、下載 CSV。電話是個資，每次查看與下載都記操作紀錄；教師帳號不能看。"""
    co = course(course_id)
    if not co:
        abort(404)
    day = pdate(request.args.get('day'))
    rows = phone_list(course_id)
    sus = suspended(course_id, day) if day else None
    if request.args.get('fmt') == 'csv':
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['姓名', '學號', '電話', '上課方式', '報名校區', '列入原因'])
        for r in rows:
            w.writerow([csv_cell(x) for x in (r['name'], r['student_no'], r['tel'], r['mode'], r['branch'], r['src'])])
        admin.log_action('排課系統：下載學生電話', f"{co['name']} {day or ''} {len(rows)} 位")
        fn = f"phones_{course_id}_{day.isoformat() if day else 'all'}.csv"
        return Response('\ufeff' + buf.getvalue(), mimetype='text/csv; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="{fn}"', 'Cache-Control': 'no-store'})
    admin.log_action('排課系統：查看學生電話', f"{co['name']} {day or ''} {len(rows)} 位")
    reason = ((sus['reason'] if sus else '') or request.args.get('reason', '')).strip()
    reason = reason[:-2] if reason.endswith('停課') else reason
    when = f"{day.month}/{day.day}（週{WEEKDAYS[day.weekday()]}）" if day else f"週{co['wd']}"
    msg = (f"【驅勢英日韓】{when} {co['start']}「{co['name']}」" + (f"因{reason}" if reason else '') +
           "停課一次，請勿到課。補課安排將另行通知，如有疑問請洽櫃台。")
    resp = Response(render_template('classes/phones.html', co=co, rows=rows, day=day, sus=sus, msg=msg,
                                    tels=[r['tel'] for r in rows if r['tel']]))
    resp.headers['Cache-Control'] = 'no-store'
    return resp


def csv_cell(v):
    """CSV 防 Excel 公式注入。"""
    v = '' if v is None else str(v)
    return "'" + v if v[:1] in ('=', '+', '-', '@') and not v[1:2].isdigit() else v


@bp.route('/admin/classes/suspensions', methods=['GET', 'POST'])
@staff_only
def suspensions_page():
    """停課管理：登記某門課某一天停課（點名頁也可以登記），學生的課表會標示停課，該日不能改雲端補課。"""
    if request.method == 'POST':
        act = request.form.get('action')
        if act == 'add':
            co = course(request.form.get('course', type=int))
            day = pdate(request.form.get('day'))
            reason = request.form.get('reason', '').strip()[:200]
            if not co or not day:
                flash('請選擇課程與停課日期', 'warn')
            elif day.weekday() != co['weekday']:
                flash(f"「{co['name']}」是週{co['wd']}的課，日期 {day} 不是週{co['wd']}", 'warn')
            elif suspended(co['id'], day):
                flash('這一天已登記停課', 'warn')
            elif (k := checked_in_count(co['id'], day)):
                flash(f"{day} 這堂已有 {k} 位學員報到或標記缺課，請先到點名頁取消後再登記停課", 'warn')
            else:
                with Tx() as c:
                    _, n = suspend_course(c, co, day, reason)
                admin.log_action('排課系統：停課', f"{co['name']} {day} {reason}，{n} 位學員受影響（只記錄）")
                flash(f"已登記停課：{co['name']} {day}，{n} 位學員已記錄停課影響（方案期限不變，到期前再手動判斷延期），請通知以下學生", 'ok')
                return redirect(url_for('cls.course_phones', course_id=co['id'], day=day.isoformat()))
        elif act == 'cancel':
            sid = request.form.get('id', type=int)
            with Tx() as c:
                unsuspend(c, sid)
            admin.log_action('排課系統：取消停課', str(sid))
            flash('已取消停課（恢復上課），停課紀錄一併移除', 'ok')
        return redirect(url_for('cls.suspensions_page'))
    rows = q('SELECT s.*, c.name AS course_name, c.weekday, c.start, c.end, t.name AS teacher FROM suspensions s '
             'LEFT JOIN courses c ON c.id=s.course_id LEFT JOIN teachers t ON t.id=c.teacher_id '
             'WHERE s.cancelled_at IS NULL AND s.day>=? ORDER BY s.day, c.start', ((today() - timedelta(days=60)).isoformat(),))
    return render_template('classes/suspensions.html', rows=rows, today=today().isoformat(), courses=all_courses(), wds=WEEKDAYS)


@bp.route('/admin/classes/stop-records')
@staff_only
def stop_records_page():
    """停課・請假紀錄。停課影響紀錄（2026-12-21 使用者要求）：一次停課一筆，展開看受影響的學員，點進學員頁手動延期（stop_events）。"""
    tab = request.args.get('tab') if request.args.get('tab') in ('leave', 'old') else 'stop'
    s, st = request.args.get('q', '').strip()[:40], request.args.get('st', '')
    leaves = []
    if tab == 'leave':      # 請假紀錄放在這裡（2026-12-28 使用者要求「請假紀錄要在影響紀錄裡面」）；待審核的在請假專區處理
        for r in q("SELECT lv.*, l.name, l.student_no, l.branch FROM leaves lv JOIN learners l ON l.id=lv.learner_id WHERE lv.status<>'pending' "
                   "AND l.status<>'demo' AND (l.name LIKE ? OR l.student_no LIKE ?) ORDER BY lv.start DESC, lv.id DESC", (f'%{s}%', f'%{s}%')):
            v = leave_view(r)
            if learner_ok(r) and st in ('', v['label']):
                leaves.append(v)
    events, handled = stop_events(learner_ok, s) if tab == 'stop' else ([], [])
    kind = request.args.get('kind') if request.args.get('kind') in OLD_EXT_KINDS else 'auto'
    br = request.args.get('branch', '')
    old = old_ext_list(kind, st, s, br) if tab == 'old' else []
    page = max(1, request.args.get('page', 1, type=int))
    old_n, old_people = len(old), len({x['lid'] for x in old})
    pages = max(1, -(-len(old) // 50)) if kind not in OLD_EXT_JUDGE else 1      # 分區列出時不分頁，一種狀態才不會被切成好幾頁
    page = min(page, pages)
    if pages > 1:
        old = old[(page - 1) * 50:page * 50]
    for x in old:      # 清單只寫幾筆、共幾天；狀態混在一起或只同意部分天數時才註明
        labels = [old_ext_label(r) for r in x['rows']] if kind in OLD_EXT_JUDGE else []
        x['marks'] = '、'.join(f'{k} {labels.count(k)} 筆' for k in dict.fromkeys(labels)) if len(set(labels)) > 1 or set(labels) - set(OLD_EXT_STATUS.values()) else ''
    secs = [(k, n, [x for x in old if x['sec'] == k]) for k, n in OLD_EXT_SECS] if kind in OLD_EXT_JUDGE else [('', '', old)]
    secs = [x for x in secs if x[2]]
    return render_template('classes/stop_records.html', events=events, handled=handled, tab=tab, leaves=leaves[:300], s=s, st=st, old=old, old_n=old_n, old_people=old_people,
                           page=page, pages=pages, kind=kind, kinds=OLD_EXT_KINDS, ext_status=OLD_EXT_STATUS, secs=secs, br=br, branches=my_branches(), leave_labels=LEAVE_LABELS, due_days=STOP_DUE_DAYS, stop_min=STOP_MIN_MONTHLY, stop_week=STOP_WEEK_DAYS)


def makeup_todo(branch_check=None):
    """舊系統搬來、還沒設定補課日期的方案（2026-12-26 使用者要求「要提醒工作人員設定補課日期」）：使用中、可用期限還沒過、
    依規則有補課期間的（算時間的方案沒有補課期間，不用設定）。auto＝依規則算的日期，當作建議值；結束日早的排前面。"""
    rows = q('SELECT * FROM (SELECT cards.id, cards.learner_id, cards.plan_name, cards.start_date, cards.end_date, l.name, l.student_no, l.branch, '
             + CARD_MAKEUP + " AS auto FROM cards JOIN learners l ON l.id=cards.learner_id WHERE cards.makeup_off=1 AND COALESCE(cards.makeup_end,'')='' "
             "AND cards.active=1 AND l.status='active' AND cards.end_date IS NOT NULL) WHERE auto>end_date AND auto>=? ORDER BY end_date, name, id", (today().isoformat(),))
    return [r for r in rows if not branch_check or branch_check(r)]


@bp.route('/admin/classes/makeup-dates', methods=['GET', 'POST'])
@staff_only
def makeup_dates():
    """設定補課日期：搬來的方案一張一列，日期先帶建議值，可逐筆或勾選多筆儲存。"""
    todo = makeup_todo(learner_ok)
    if request.method == 'POST':
        one = request.form.get('one', type=int)
        ids = {one} if one else {int(x) for x in request.form.getlist('id') if x.isdigit()}
        none = not one and request.form.get('act') == 'none'
        done, bad = 0, []
        with Tx() as c:
            for r in todo:      # 只處理還沒設定、而且這個帳號看得到的
                if r['id'] not in ids:
                    continue
                d = pdate(r['end_date']) if none else pdate(request.form.get(f"d_{r['id']}"))
                if not d or d < pdate(r['end_date']):
                    bad.append(r['name'])
                    continue
                c.execute('UPDATE cards SET makeup_end=? WHERE id=?', (d.isoformat(), r['id']))
                log(c, r['learner_id'], '方案', f"設定補課日期「{r['plan_name']}」：" + ('不另給補課期間' if d.isoformat() == r['end_date'] else f'可補課至 {d}'))
                done += 1
        if done:
            admin.log_action('排課系統：設定補課日期', f'{done} 張方案')
            flash(f'已設定 {done} 張方案的補課日期', 'ok')
        if bad:
            flash('補課日期未填或早於課程結束日，未儲存：' + '、'.join(bad[:10]), 'warn')
        if not done and not bad:
            flash('請先勾選要設定的方案', 'warn')
        return redirect(request.full_path.rstrip('?'))
    s, br, due = request.args.get('q', '').strip(), request.args.get('branch', ''), request.args.get('due', '')
    t = today().isoformat()
    lim = (today() + timedelta(days=30)).isoformat()
    rows = [r for r in todo if (not s or s.lower() in f"{r['name']} {r['student_no'] or ''} {r['plan_name']}".lower()) and (not br or r['branch'] == br)
            and (due != 'past' or r['end_date'] < t) and (due != '30' or t <= r['end_date'] <= lim)]
    pages = max(1, -(-len(rows) // 50))
    page = min(max(1, request.args.get('page', 1, type=int)), pages)
    return render_template('classes/makeup_dates.html', rows=rows[(page - 1) * 50:page * 50], found=len(rows), total=len(todo), page=page, pages=pages,
                           s=s, br=br, due=due, today=t, branches=sorted({r['branch'] for r in todo if r['branch']}))


@bp.route('/admin/classes/api/learners')
@staff_only
def api_learners():
    """搜尋學員（加入課程、加入方案時用）。"""
    s = request.args.get('q', '').strip()
    if len(s) < 1:
        return jsonify([])
    like = f'%{s}%'
    rows = q("SELECT id, name, student_no, email, branch, origin FROM learners WHERE (name LIKE ? OR student_no LIKE ? OR email LIKE ? OR phone LIKE ?) "
             "AND status<>'demo' ORDER BY name LIMIT 20", (like, like, like, like))
    return jsonify([dict(r) for r in rows])


# ---------------------------------------------------------------------------
# 後台：學員
# ---------------------------------------------------------------------------

ORIGIN_NEW = 'new'      # 學員列表篩選「新系統」：直接在網站建立、沒有來源的學員
ORIGIN_NAMES = {'BrainBox': '舊系統（BrainBox）'}


def origins_of(l):
    """學員的來源系統；兩個系統合併成一人的（A＋B）兩個都算，沒有來源的算新系統。"""
    return [x for x in (l['origin'] or '').split('＋') if x] or [ORIGIN_NEW]


def plan_lines(cards, langs, day):
    """學員列表的方案欄：一個語言一行（2026-12-28 使用者要求「方案就不用全部展示 太亂」），完整清單在學員頁。
    cards 是有效方案（依結束日排好），langs 是 {方案卡id: 科目分類集合}。回 [dict]：
    name（只有一項時是方案名稱，否則是語言）、n 項數、end 最近的到期日（None＝不限）、mixed 到期日不只一種、
    past 已過結束日的項數、until 全部都在補課期間時最早的補課期限、full 全部方案（滑鼠提示）。"""
    groups = {}
    for c in cards:
        g = langs.get(c['id'], set()) - {''}
        if len(g) > 1:
            g -= {'雲端', '贈課'}
        groups.setdefault('雙修／多科' if len(g) > 1 else (min(g) if g else '其他'), []).append(c)
    order = {g: i for i, g in enumerate(SUBJECT_GROUP_ORDER)}
    out = []
    for g in sorted(groups, key=lambda k: (order.get(k, len(order)), k)):
        cs = groups[g]
        now = [c for c in cs if not c['end_date'] or c['end_date'] >= day]
        past = [c for c in cs if c not in now]
        ends = {c['end_date'] or '' for c in now}
        out.append(dict(name=cs[0]['plan_name'] if len(cs) == 1 else g, n=len(cs), end=min(ends - {''}, default=None),
                        mixed=len(ends) > 1, past=len(past),
                        until=None if now or any(c['hide_makeup'] for c in past) else min(c['until'] for c in past),
                        full='\n'.join(f"{c['plan_name']} 至 {c['end_date'] or '不限'}" for c in cs)))
    return out


@bp.route('/admin/classes/learners')
@staff_only
def learners():
    s = request.args.get('q', '').strip()
    br = request.args.get('branch', '')
    st = request.args.get('status', 'active')
    og = request.args.get('origin', '')
    sql = "SELECT * FROM learners WHERE status<>'demo'"
    args = []
    if s:
        sql += ' AND (name LIKE ? OR student_no LIKE ? OR email LIKE ? OR phone LIKE ?)'
        args += [f'%{s}%'] * 4
    if br:
        sql += ' AND branch=?'
        args.append(br)
    if st:
        sql += ' AND status=?'
        args.append(st)
    # 先篩帳號可看的校區再分頁（以前只取最新 300 位，搬入舊系統 770 位後較早的學員會列不出來）
    rows = [r for r in q(sql + ' ORDER BY id DESC', args) if learner_ok(r) and (not og or og in origins_of(r))]
    # 已開通但沒有學員資料的帳號：接在所有學員後面一起分頁（2026-12-31 使用者要求移到下面），點進去可補建（不自動建立）
    lone_all = accounts_without_learner()
    lone, key = [], s.lower()
    if st in ('', 'active') and og in ('', ORIGIN_NEW):
        lone = [x for x in lone_all if (not br or campus_of(br) == campus_of(x.campus))
                and (not s or any(key in (v or '').lower() for v in (x.name, x.student_no, x.email, x.phone)))]
    n_rows, found = len(rows), len(rows) + len(lone)
    pages = max(1, -(-found // LEARNERS_PER_PAGE))
    page = min(max(1, request.args.get('page', 1, type=int)), pages)
    first, last = (page - 1) * LEARNERS_PER_PAGE, page * LEARNERS_PER_PAGE
    rows, lone = rows[first:last], lone[max(0, first - n_rows):max(0, last - n_rows)]
    data = []
    t = today().isoformat()
    gmap = {x['id']: x['grp'] or '' for x in q('SELECT id, grp FROM subjects')}
    for r in rows:
        cards = q("SELECT id, plan_name, end_date, COALESCE(makeup_off,0)=1 AND COALESCE(makeup_end,'')='' AS hide_makeup, " + CARD_UNTIL + ' AS until FROM cards WHERE learner_id=? AND active=1 '
                  'AND (end_date IS NULL OR ' + CARD_UNTIL + '>=?) ORDER BY end_date', (r['id'], t))
        n_left, unlim, has, langs = 0, False, False, {}
        for cd in q('SELECT * FROM cards WHERE learner_id=? AND active=1 AND (end_date IS NULL OR ' + CARD_UNTIL + '>=?)', (r['id'], t)):
            subs = q('SELECT * FROM card_subjects WHERE card_id=?', (cd['id'],))
            langs[cd['id']] = {gmap.get(x['subject_id'], '') for x in subs if not x['lent']}
            unlim = unlim or is_timed(cd['plan_name']) or any(x['quota'] is None for x in subs)
            total, used = pool_numbers(cd, subs)
            if total is not None:
                has = True
                n_left += max(0, total - used)
        nc = q1('SELECT COUNT(*) n FROM enrollments WHERE learner_id=? AND removed_at IS NULL', (r['id'],))['n']
        data.append(dict(l=r, plans=plan_lines(cards, langs, t), left=n_left if has else None, unlimited=unlim, courses=nc))
    mine = [r for r in q("SELECT branch, student_no, origin FROM learners WHERE status<>'demo'") if learner_ok(r)]
    total = len(mine)
    olds = sorted({x for r in mine for x in origins_of(r)} - {ORIGIN_NEW})
    origins = [(ORIGIN_NEW, '新系統')] + [(x, ORIGIN_NAMES.get(x, x)) for x in olds]
    ai_st = _ai_status_of([r['student_id'] for r in rows if r['student_id']])
    from accounts import check_name
    return render_template('classes/learners.html', rows=data, lone=[(x, bool(alike_learners(x))) for x in lone], lone_n=len(lone_all), ai_st=ai_st, ai_counts=ai_pending_counts(), check_name=check_name(), s=s, br=br, st=st, og=og, origins=origins, total=total, today_str=t,
                           found=found, page=page, pages=pages,
                           branches=my_branches(), scope=admin.student_campuses(),
                           statuses=LEARNER_STATUS)


def _ai_status_of(ids):
    """學員列表的 AI學習系統欄：學生帳號編號 → (狀態代號, 狀態名稱)。"""
    if not ids:
        return {}
    Student = _['Student']
    from accounts import account_label
    return {st.id: (st.status, account_label(st))
            for st in Student.query.filter(Student.id.in_(ids)).all()}


def _ai_scope_query():
    Student = _['Student']
    qy = Student.query
    scope = admin.student_campuses()
    if scope:
        qy = qy.filter(Student.campus.in_(scope))
    return qy


def ai_pending_counts():
    """AI學習系統待處理的件數（照帳號可看的校區）：待校區設定、已開通待管理者檢查（只有管理者看得到，其他人只算請校區修正的）；
    尚未綁定（學生本人還沒註冊，例如從舊系統搬來的）另外算，不列入待辦件數。"""
    import accounts
    return dict(pending=_ai_scope_query().filter(accounts.waiting_filter()).count(),
                unbound=_ai_scope_query().filter(accounts.unbound_filter()).count(),
                review=_ai_scope_query().filter(accounts.check_filter(accounts.check_states())).count(),
                moved=_ai_scope_query().filter(accounts.check_filter(('moved',))).count())


def money(v):
    """金額的顯示文字：'36100'、'36,100元' → NT$36,100；空白與 0（沒有登記）回空字串，看不懂的照原文。"""
    s = str(v if v is not None else '').strip()
    n = re.sub(r'(?i)nt|[$,，元\s]', '', s)
    try:
        n = float(n)
    except ValueError:
        return s if n else ''
    return f'NT${n:,.0f}' if n > 0 else ''


def payments(lids):
    """核對用的金額（2026-12-30 使用者要求「課程期限跟金額要顯示出來」「買了什麼、花多少錢」）：回 (方案卡 → 說明, 學員 → 舊系統報名費)。
    新系統的方案看錄入它的協議書「完成註冊金額」；舊系統只有整位學員一筆報名費、沒有各方案的金額，所以分開列。沒有資料就說沒有，不顯示 0。"""
    import agreements
    lids = [x for x in set(lids) if x]
    if not lids:
        return {}, {}
    marks = ','.join('?' * len(lids))
    pays, fees = {}, {}
    for a in q("SELECT * FROM agreements WHERE learner_id IN (%s) AND status IN ('open','signed') AND COALESCE(deleted_at,'')='' "
               "AND COALESCE(plan_rec,'')<>'' ORDER BY id" % marks, lids):
        rec = agreements._load(a['plan_rec'])
        ids = rec.get('cards') or []
        if rec.get('lid') != a['learner_id'] or not ids:
            continue
        text = agreements.amount_of(a)
        text = (text + (f'（{len(ids)} 項方案合計）' if len(ids) > 1 else '') if text else '協議書未填金額')
        for cid in ids:
            pays[cid] = text
    for r in q('SELECT learner_id, raw FROM import_records WHERE card_id IS NULL AND learner_id IN (%s) ORDER BY id' % marks, lids):
        try:
            fee = money(json.loads(r['raw'] or '{}').get('報名費'))
        except ValueError:
            fee = ''
        if fee:
            fees.setdefault(r['learner_id'], []).append(fee)
    return pays, fees


def with_pay(lid, cards):
    """學員頁、審核頁的方案卡加上 pay（金額說明），回舊系統報名費。"""
    pays, fees = payments([lid])
    fee = fees.get(lid, [])
    for c in cards:
        c['pay'] = pays.get(c['id']) or ('' if fee and c['created_by'] == MOVED_BY else '無金額資料')
    return fee


def purchases(lids):
    """名單上每位學員買了什麼：使用中的方案（期間、金額）與舊系統報名費。全部到期時列最近的一項。"""
    lids = [x for x in set(lids) if x]
    if not lids:
        return {}
    pays, fees = payments(lids)
    out = {x: dict(cards=[], fee=fees.get(x, [])) for x in lids}
    t = today().isoformat()
    for r in q('SELECT cards.id, learner_id, plan_name, start_date, end_date, cards.created_by, ' + CARD_UNTIL + ' AS until FROM cards '
               'WHERE active=1 AND deleted_at IS NULL AND learner_id IN (%s) ORDER BY COALESCE(end_date, \'9999\') DESC, id' % ','.join('?' * len(lids)), lids):
        d = dict(r)
        d['over'] = bool(r['end_date'] and (r['until'] or r['end_date']) < t)
        d['pay'] = pays.get(r['id']) or ('' if out[r['learner_id']]['fee'] and r['created_by'] == MOVED_BY else '無金額資料')
        out[r['learner_id']]['cards'].append(d)
    for v in out.values():
        now = [c for c in v['cards'] if not c['over']] or v['cards'][:1]
        v['more'], v['cards'] = len(v['cards']) - len(now), now
    return out


def learners_by_student(sts):
    """AI學習系統帳號 → 排課選課學員（已連結的優先，其次同電子郵件）。"""
    linked = {}
    if sts:
        ids = [st.id for st in sts]
        for r in q('SELECT id, student_id, email, name FROM learners WHERE student_id IN (%s)' % ','.join('?' * len(ids)), ids):
            linked[r['student_id']] = r
        emails = {(st.email or '').strip().lower(): st.id for st in sts if st.id not in linked and st.email}
        if emails:
            for r in q('SELECT id, student_id, email, name FROM learners WHERE lower(email) IN (%s)' % ','.join('?' * len(emails)),
                       list(emails)):
                linked.setdefault(emails[r['email'].lower()], r)
    return linked


def student_purchases(sts):
    """已開通的學生名單用：帳號編號 → 買了什麼。看不到排課選課的帳號不列。"""
    if not can_see():
        return {}
    linked = learners_by_student(sts)
    buys = purchases([r['id'] for r in linked.values()])
    return {sid: buys[r['id']] for sid, r in linked.items()}


def approval_items(sts):
    """審核名單的每一列：學生、報名課程、對應的排課選課學員與使用中的方案（ready＝已有方案，核對後即可開通）。"""
    import agreements
    from accounts import course_names, is_unbound, spam_reasons, status_label
    notes = agreements.pending_notes([st for st in sts if st.status == 'pending' and not is_unbound(st)])      # 協議書簽完會不會自動開通
    linked = learners_by_student(sts)
    buys = purchases([r['id'] for r in linked.values()])
    items = []
    for st in sts:
        lr = linked.get(st.id)
        buy = buys[lr['id']] if lr else None
        cards = [c['plan_name'] for c in buy['cards']] if buy else []
        items.append(dict(st=st, courses=course_names(st), learner=lr, cards=cards, buy=buy, ready=bool(cards), agr=notes.get(st.id),
                          status=status_label(st),
                          spam=bool(spam_reasons(st.name, st.student_no, st.email)) if st.status == 'pending' and not is_unbound(st) else False))
    return items


def waiting_students():
    """後台首頁「等待開通的學生」：本人已註冊、等校區開通的，已有方案的排前面（照帳號可看的校區）。"""
    from accounts import waiting_filter
    Student = _['Student']
    items = approval_items(_ai_scope_query().filter(waiting_filter()).order_by(Student.applied_at, Student.id).all())
    return sorted((it for it in items if not it['spam']), key=lambda it: not it['ready'])


@bp.route('/admin/classes/approvals')
@staff_only
def learner_approvals():
    """學員審核開通（2026-12-17 使用者要求「AI學習系統開通也直接融合到學員這裡」）：
    列出 AI學習系統待校區設定的申請與已開通待檢查的學生，對應的排課選課學員一起列，點選進開通審核頁。"""
    from accounts import CAMPUSES, check_filter, check_name, check_states, unbound_filter, waiting_filter
    Student = _['Student']
    scope = admin.student_campuses()
    campuses = [x for x in CAMPUSES if not scope or x in scope]
    s = request.args.get('q', '').strip()
    campus = request.args.get('campus', '')
    campus = campus if campus in campuses else ''
    base = _ai_scope_query()
    if campus:
        base = base.filter(Student.campus == campus)
    if s:
        like = f'%{s}%'
        base = base.filter(Student.name.like(like) | Student.student_no.like(like) | Student.email.like(like) | Student.phone.like(like))
    lists = dict(pending=base.filter(waiting_filter()), review=base.filter(check_filter(check_states())),
                 moved=base.filter(check_filter(('moved',))), unbound=base.filter(unbound_filter()))
    counts = {k: v.count() for k, v in lists.items()}      # 件數跟著搜尋與校區，看得出要找的人在哪一個分頁
    # 「待檢查」只給管理者看（2026-12-28 使用者要求）；其他人這一格是「待校區修正」，有需要修正的才出現
    tabs = [(k, n) for k, n in (('pending', '待校區設定'), ('review', check_name()), ('moved', '舊生待檢查'), ('unbound', '尚未綁定'))
            if counts[k] or k in ('pending', 'unbound') or (k == 'review' and admin.is_admin())]
    tab = request.args.get('tab')
    if tab not in dict(tabs):
        tab = next((k for k in lists if counts[k]), 'pending')
    qy = lists[tab].order_by((Student.staff_ok_at if tab == 'moved' else Student.applied_at).desc(), Student.id.desc())
    page, pages, groups = 1, 1, {}
    if tab == 'pending':
        items = sorted(approval_items(qy.limit(1000).all()), key=lambda it: not it['ready'])      # 已有方案、可以直接開通的排前面
        groups = {k: sum(it['ready'] == k for it in items) for k in (True, False)}
    else:
        pages = max(1, -(-counts[tab] // LEARNERS_PER_PAGE))
        page = min(max(1, request.args.get('page', 1, type=int)), pages)
        items = approval_items(qy.offset((page - 1) * LEARNERS_PER_PAGE).limit(LEARNERS_PER_PAGE).all())
    keep = {k: v for k, v in (('q', s), ('campus', campus)) if v}
    return render_template('classes/approvals.html', items=items, tab=tab, tabs=tabs, s=s, campus=campus, campuses=campuses, keep=keep,
                           counts=counts, groups=groups, page=page, pages=pages, scope=scope, is_admin=admin.is_admin())


def _learner_form():
    fm = request.form
    vals = dict(student_no=fm.get('student_no', '').strip()[:30], name=fm.get('name', '').strip()[:50],
                email=fm.get('email', '').strip().lower()[:120], phone=fm.get('phone', '').strip()[:30],
                branch=fm.get('branch', '').strip(), specialist=fm.get('specialist', '').strip()[:50],
                class_note=fm.get('class_note', '').strip()[:200], note=fm.get('note', '').strip()[:500],
                status=fm.get('status', 'active') if fm.get('status') in LEARNER_STATUS else 'active')
    errs = []
    if not vals['name']:
        errs.append('請填姓名')
    if vals['email'] and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', vals['email']):
        errs.append('電子郵件格式不正確')
    return vals, errs


@bp.route('/admin/classes/learner/new', methods=['GET', 'POST'])
@staff_only
def learner_new():
    errs = []
    vals = dict(student_no='', name='', email='', phone='', branch=_my_branch(), specialist='', class_note='', note='', status='active')
    if request.method == 'POST':
        vals, errs = _learner_form()
        if not branch_ok(vals['branch']):      # 建到別的校區自己就看不到了
            errs.append('請選擇您負責的校區')
        if vals['email'] and q1('SELECT 1 FROM learners WHERE lower(email)=?', (vals['email'],)):
            errs.append('這個電子郵件已有學員使用')
        if not errs:
            with Tx() as c:
                lid = c.execute('INSERT INTO learners (student_no, name, email, phone, branch, specialist, class_note, note, status, created_at, created_by) '
                                'VALUES (?,?,?,?,?,?,?,?,?,?,?)', tuple(vals[k] for k in ('student_no', 'name', 'email', 'phone', 'branch', 'specialist',
                                                                                           'class_note', 'note', 'status')) + (now_str(), who())).lastrowid
                log(c, lid, '資料', '建立學員')
                pid = request.form.get('plan_id', type=int)
                added = False
                if pid:
                    start, end = plan_dates_from_form(request.form)
                    added = bool(give_plan(c, lid, pid, start, end, gift=gift_from_form(request.form)[0], gift_cloud=gift_from_form(request.form)[1]))
                    if added:
                        p = c.execute('SELECT name FROM plans WHERE id=?', (pid,)).fetchone()
                        if not vals['class_note']:
                            c.execute('UPDATE learners SET class_note=? WHERE id=?', (p['name'], lid))
            admin.log_action('排課系統：新增學員', vals['name'])
            if added:
                flash('已建立學員並加入班別，接著選課', 'ok')
                msg = sync_ai_application(lid)
                if msg:
                    flash(msg, 'ok')
            else:
                flash('已建立學員，接著加入方案與選課', 'ok')
            return redirect(url_for('cls.learner_page', lid=lid))
    return render_template('classes/learner_edit.html', v=vals, errs=errs, branches=my_branches(), statuses=LEARNER_STATUS, new=True,
                           plans=q('SELECT * FROM plans WHERE active=1 ORDER BY grp, name'), today=today())


@bp.route('/admin/classes/learner/<int:lid>/edit', methods=['GET', 'POST'])
@staff_only
def learner_edit(lid):
    r = learner(lid)
    if not r or not learner_ok(r):
        abort(404)
    errs = []
    vals = dict(r)
    if request.method == 'POST':
        vals, errs = _learner_form()
        if vals['email'] and q1('SELECT 1 FROM learners WHERE lower(email)=? AND id<>?', (vals['email'], lid)):
            errs.append('這個電子郵件已有其他學員使用')
        if not errs:
            with Tx() as c:
                c.execute('UPDATE learners SET student_no=?, name=?, email=?, phone=?, branch=?, specialist=?, class_note=?, note=?, status=? WHERE id=?',
                          tuple(vals[k] for k in ('student_no', 'name', 'email', 'phone', 'branch', 'specialist', 'class_note', 'note', 'status')) + (lid,))
                if (r['email'] or '') != vals['email']:
                    c.execute('UPDATE learners SET student_id=NULL WHERE id=?', (lid,))
                    c.execute('UPDATE cards SET ai_auto=NULL WHERE learner_id=? AND ai_auto=1', (lid,))      # 換了帳號：新帳號也要自動開通
                names = {b['name'] for b in branches()}
                extra = [b for b in request.form.getlist('extra_branches') if b in names and b != vals['branch']]
                c.execute('UPDATE learners SET extra_branches=? WHERE id=?', (json.dumps(extra, ensure_ascii=False), lid))
                changed = [n for k, n in LEARNER_FIELDS if (r[k] or '') != (vals[k] or '')]
                if r['status'] != vals['status']:
                    log(c, lid, '狀態', f"學員狀態「{LEARNER_STATUS.get(r['status'], r['status'])}」改為「{LEARNER_STATUS.get(vals['status'], vals['status'])}」")
                log(c, lid, '資料', '修改學員資料' + (f"（{'、'.join(changed)}）" if changed else '') + (f"（另外開放選課校區：{'、'.join(extra)}）" if extra != extra_branches_of(r) and extra else
                                                    '（取消另外開放的選課校區）' if extra != extra_branches_of(r) else ''))
            flash('已儲存', 'ok')
            msg = sync_ai_application(lid)
            if msg:
                flash(msg, 'ok')
            return redirect(url_for('cls.learner_page', lid=lid))
    return render_template('classes/learner_edit.html', v=vals, errs=errs, branches=branches(), statuses=LEARNER_STATUS, new=False, lid=lid,
                           extra=request.form.getlist('extra_branches') if request.method == 'POST' else extra_branches_of(r))


@bp.route('/admin/classes/learner/<int:lid>/card/<int:card_id>', methods=['GET', 'POST'])
@staff_only
def card_edit(lid, card_id):
    """單獨編輯學員的某一張方案（2026-12-17 使用者要求「學生每個方案要可以單獨設定、單編輯該方案期限等」）：
    方案名稱、期間、補課期限、各語言剩餘堂數、請假、狀態、備註一頁改完；改期間或堂數要寫原因，全部記在學員紀錄。"""
    r = learner(lid)
    if not r or not learner_ok(r):
        abort(404)
    card = q1('SELECT * FROM cards WHERE id=? AND learner_id=? AND deleted_at IS NULL', (card_id, lid))
    if not card:
        abort(404)
    cd = next(x for x in cards_of(lid, include_inactive=True) if x['id'] == card_id)
    errs = []
    if request.method == 'POST' and request.form.get('action') == 'split':
        with Tx() as c:
            ids = split_card(c, card_id)
        if ids:
            admin.log_action('排課系統：拆分合併方案', f'學員 {lid} 方案 {card_id} → {ids}')
            flash(f'已拆成 {len(ids) + 1} 張方案，每張可單獨編輯', 'ok')
        return redirect(url_for('cls.learner_page', lid=lid) + '#plans')
    if request.method == 'POST':
        fm = request.form
        name = fm.get('plan_name', '').strip()[:100] or card['plan_name']
        sd, ed = pdate(fm.get('start')), pdate(fm.get('end'))
        me_raw = fm.get('makeup_end', '').strip()
        me = pdate(me_raw) if me_raw else None
        reason = fm.get('reason', '').strip()[:200]
        note = fm.get('note', '').strip()[:300]
        can_leave = (card['can_leave'] or 0) if cd['leave_always'] else 1 if fm.get('can_leave') else 0   # 走時間的方案一律可請假，不看這個設定
        lmax = leave_max_of(fm.get('leave_max'))
        wmax = week_max_of(fm.get('week_max')) if 'week_max' in fm else card['week_max']
        active = 1 if fm.get('active') == '1' else 0
        # 停課補課：不限堂數上到哪一天、之後可上幾堂（有延長過才有這兩欄；日期清空或不早於結束日＝取消）
        sf, sn = card['stop_from'], card['stop_n'] or 0
        if sf and 'stop_n' in fm:
            d_, n_ = pdate(fm.get('stop_from')), fm.get('stop_n', '').strip()
            if not n_.isdigit() or int(n_) > 99:
                errs.append('停課補課堂數請填 0～99')
            else:
                sf, sn = (d_.isoformat(), int(n_)) if d_ and ed and d_ < ed else (None, 0)
        changed_stop = (sf, sn) != (card['stop_from'], card['stop_n'] or 0)
        lefts = {}
        for g in cd['groups']:
            raw = fm.get('left_' + g['key'], '').strip()
            if raw == '':
                continue
            if not raw.isdigit() or int(raw) > 999:
                errs.append(f"{g['grp'] or '總'}剩餘堂數請填 0～999")
            elif int(raw) != g['left']:
                lefts[g['key']] = int(raw)
        g1, g2 = gift_from_form(fm)
        ggrp = fm.get('gift_grp', card['gift_grp'] or '')
        if g2 < (card['gift_cloud_used'] or 0):
            errs.append(f"贈送雲端課已使用 {card['gift_cloud_used']} 堂，不能少於已使用的堂數")
        changed_gift = g1 != (card['gift'] or 0) or g2 != (card['gift_cloud'] or 0) or (g1 and ggrp != (card['gift_grp'] or ''))
        if not sd:
            errs.append('請填開始日期')
        if sd and ed and ed < sd:
            errs.append('結束日期不能早於開始日期')
        if me_raw and not me:
            errs.append('補課期限日期不正確')
        if me and not ed:
            errs.append('不限期的方案不需要補課期限')
        elif me and ed and me < ed:
            errs.append('補課期限不能早於結束日期')
        changed_dates = (sd and sd.isoformat() != card['start_date']) or ((ed.isoformat() if ed else None) != card['end_date']) \
            or ((me.isoformat() if me else None) != card['makeup_end'])
        if (changed_dates or lefts or changed_gift or changed_stop) and not reason:
            errs.append('修改期間、補課期限、剩餘堂數或贈課請填原因')
        if not errs:
            changes = []
            with Tx() as c:
                if name != card['plan_name']:
                    changes.append(f"名稱「{card['plan_name']}」→「{name}」")
                if changed_dates:
                    changes.append(f"期間 {card['start_date']}～{card['end_date'] or '不限'} → {sd}～{ed or '不限'}")
                    if (me.isoformat() if me else None) != card['makeup_end']:
                        changes.append(f"補課期限 {card['makeup_end'] or '自動'} → {me or '自動'}")
                c.execute('UPDATE cards SET plan_name=?, start_date=?, end_date=?, makeup_end=?, can_leave=?, leave_max=?, active=?, note=? WHERE id=?',
                          (name, sd.isoformat(), ed.isoformat() if ed else None, me.isoformat() if me else None,
                           can_leave, lmax, active, note, card_id))
                if (ed.isoformat() if ed else None) != card['end_date']:
                    old_ext_settle(c, card_id)
                if changed_stop:
                    c.execute('UPDATE cards SET stop_from=?, stop_n=? WHERE id=?', (sf, sn, card_id))
                    changes.append(f'停課補課：{sf} 之後可上 {sn} 堂' if sf else '取消停課補課堂數')
                if changed_gift:
                    c.execute('UPDATE cards SET gift=?, gift_grp=?, gift_cloud=? WHERE id=?', (g1, ggrp, g2, card_id))
                    changes.append(f"贈課 {card['gift'] or 0} → {g1} 堂、贈送雲端課 {card['gift_cloud'] or 0} → {g2} 堂")
                cur = c.execute('SELECT * FROM cards WHERE id=?', (card_id,)).fetchone()
                for g in cd['groups']:
                    if g['key'] in lefts:
                        set_group_total(c, cur, g['key'], g['used'] + lefts[g['key']])
                        changes.append(f"{g['grp'] or '總'}剩餘 {max(0, g['left'])} → {lefts[g['key']]} 堂")
                if can_leave != (card['can_leave'] or 0) or lmax != card['leave_max']:
                    changes.append(f"請假{'開放' if can_leave or cd['leave_always'] else '關閉'}（{'合計' if cd['leave_always'] else '一次'}最多 {lmax or cd['leave_default']} 天）")
                if wmax != card['week_max']:
                    c.execute('UPDATE cards SET week_max=? WHERE id=?', (wmax, card_id))
                    changes.append(f'每週最多上 {wmax} 堂' if wmax else '取消每週堂數限制')
                if active != card['active']:
                    changes.append('恢復方案' if active else '停用方案')
                if note != (card['note'] or ''):
                    changes.append('修改備註')
                if changes:
                    log(c, lid, '方案', f"編輯方案「{name}」：" + '；'.join(changes) + (f'（原因：{reason}）' if reason else ''))
            admin.log_action('排課系統：編輯學員方案', f'學員 {lid} 方案 {card_id}')
            flash('已儲存方案設定' if changes else '沒有變更', 'ok')
            msg = sync_ai_application(lid)
            if msg:
                flash(msg, 'ok')
            return redirect(url_for('cls.learner_page', lid=lid) + '#plans')
    return render_template('classes/card_edit.html', l=r, c=cd, card=dict(card), errs=errs, leave_default=cd['leave_default'],
                           ratio=int(MAKEUP_RATIO * 100))


@bp.route('/admin/classes/learner/<int:lid>', methods=['GET', 'POST'])
@staff_only
def learner_page(lid):
    r = learner(lid)
    if not r or not learner_ok(r):
        abort(404)
    if request.method == 'POST':
        act = request.form.get('action')
        reason = request.form.get('reason', '').strip()[:200]
        synced = []
        if act != 'card_restore' and q1('SELECT 1 FROM cards WHERE id=? AND learner_id=? AND deleted_at IS NOT NULL', (request.form.get('card', type=int), lid)):
            flash('此方案已刪除，請先復原再操作', 'warn')      # 刪除前就開著的頁面
            return redirect(url_for('cls.learner_page', lid=lid) + '#plans')
        if act == 'ai_open':
            sid, err = open_ai_account(lid, request.form.get('email'))
            if err:
                flash(err, 'warn')
                return redirect(url_for('cls.learner_page', lid=lid))
            return redirect(url_for('admin.student_review', sid=sid, back='learner') + '#ai')
        with Tx() as c:
            if act == 'add_plan':
                start, end = plan_dates_from_form(request.form)
                pid = request.form.get('plan_id', type=int)
                g1, g2 = gift_from_form(request.form)
                if give_plan(c, lid, pid, start, end, gift=g1, gift_cloud=g2):
                    flash('已加入方案', 'ok')
                    synced.append(lid)
                else:
                    flash('請選方案', 'warn')
            elif act == 'pool':
                card_id = request.form.get('card', type=int)
                raw = request.form.get('left', '').strip()
                card = c.execute('SELECT * FROM cards WHERE id=? AND learner_id=?', (card_id, lid)).fetchone()
                if not card:
                    abort(404)
                subs = c.execute('SELECT * FROM card_subjects WHERE card_id=?', (card_id,)).fetchall()
                gs = group_pools(c, card, subs)
                g = next((x for x in gs if x['key'] == request.form.get('grp', '')), gs[0] if len(gs) == 1 else None)
                left = int(raw) if raw.isdigit() else None
                if not reason:
                    flash('調整堂數請填原因', 'warn')
                elif not gs:
                    flash('這張方案的科目都是不限堂數，請先加入限堂數的科目', 'warn')
                elif g is None:
                    flash('請選擇要調整哪一種語言的堂數', 'warn')
                elif left is None or left > 999:
                    flash('剩餘堂數請填 0～999', 'warn')
                else:
                    set_group_total(c, card, g['key'], g['used'] + left)
                    lab = f"{g['grp']}" if len(gs) > 1 else '總'
                    log(c, lid, '堂數調整', f"「{card['plan_name']}」{lab}剩餘 {max(0, g['left'])} → {left} 堂（原因：{reason}）")
                    flash('已調整堂數', 'ok')
            elif act == 'unlimit':
                card_id, sub = request.form.get('card', type=int), request.form.get('subject', type=int)
                cs = c.execute('SELECT cs.*, cards.learner_id, cards.plan_name FROM card_subjects cs JOIN cards ON cards.id=cs.card_id WHERE cs.card_id=? AND cs.subject_id=?',
                               (card_id, sub)).fetchone()
                if not cs or cs['learner_id'] != lid:
                    abort(404)
                to_unlimited = request.form.get('to') == 'unlimited'
                if not reason:
                    flash('調整堂數請填原因', 'warn')
                elif to_unlimited != (cs['quota'] is None):
                    card = c.execute('SELECT * FROM cards WHERE id=?', (card_id,)).fetchone()
                    grp = _grp_map(c).get(sub, '')
                    g = next((x for x in group_pools(c, card) if x['key'] == grp), None)
                    name = c.execute('SELECT name FROM subjects WHERE id=?', (sub,)).fetchone()['name']
                    # 該語言剩餘堂數不變：改不限時把該科已上的堂數移出池子；改回共用池時再加回
                    if to_unlimited:
                        c.execute('UPDATE card_subjects SET quota=NULL WHERE card_id=? AND subject_id=?', (card_id, sub))
                        if g is not None:
                            card = c.execute('SELECT * FROM cards WHERE id=?', (card_id,)).fetchone()
                            set_group_total(c, card, grp, g['total'] - (cs['used'] or 0))
                        log(c, lid, '堂數調整', f'{name} 改為不限堂數（原因：{reason}）')
                    else:
                        c.execute('UPDATE card_subjects SET quota=0 WHERE card_id=? AND subject_id=?', (card_id, sub))
                        card = c.execute('SELECT * FROM cards WHERE id=?', (card_id,)).fetchone()
                        set_group_total(c, card, grp, (g['total'] if g else 0) + (cs['used'] or 0))
                        log(c, lid, '堂數調整', f'{name} 改為從總堂數池扣堂（原因：{reason}）')
                    flash('已調整', 'ok')
            elif act == 'add_subject':
                card_id, sub = request.form.get('card', type=int), request.form.get('subject', type=int)
                raw = request.form.get('quota', '').strip()
                card = c.execute('SELECT * FROM cards WHERE id=? AND learner_id=?', (card_id, lid)).fetchone()
                if card and sub:
                    quota = int(raw) if raw.isdigit() else None
                    grp = _grp_map(c).get(sub, '')
                    g = next((x for x in group_pools(c, card) if x['key'] == grp), None)
                    overridden = (card['pool'] is not None if len(group_pools(c, card)) <= 1 else
                                  c.execute('SELECT 1 FROM card_group_pools WHERE card_id=? AND grp=?', (card_id, grp)).fetchone())
                    if g is not None and overridden and quota is not None:
                        old = c.execute('SELECT quota FROM card_subjects WHERE card_id=? AND subject_id=?', (card_id, sub)).fetchone()
                        set_group_total(c, card, grp, g['total'] + quota - ((old['quota'] or 0) if old else 0))
                    c.execute('INSERT OR REPLACE INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,?,?,COALESCE((SELECT used FROM card_subjects WHERE card_id=? AND subject_id=?),0))',
                              (card_id, sub, quota, card_id, sub))
                    name = c.execute('SELECT name FROM subjects WHERE id=?', (sub,)).fetchone()['name']
                    log(c, lid, '堂數調整', f"方案「{card['plan_name']}」加入科目 {name}（{f'總堂數池加 {quota} 堂' if quota is not None else '不限堂數'}）" + (f'（{reason}）' if reason else ''))
                    flash('已加入科目', 'ok')
            elif act == 'card_dates':
                card_id = request.form.get('card', type=int)
                card = c.execute('SELECT * FROM cards WHERE id=? AND learner_id=?', (card_id, lid)).fetchone()
                s, e = pdate(request.form.get('start')), pdate(request.form.get('end'))
                if not card or not s or (e and e < s):
                    flash('日期不正確', 'warn')
                elif not reason:
                    flash('修改方案期限請填原因', 'warn')
                else:
                    c.execute('UPDATE cards SET start_date=?, end_date=? WHERE id=?', (s.isoformat(), e.isoformat() if e else None, card_id))
                    if (e.isoformat() if e else None) != card['end_date']:
                        old_ext_settle(c, card_id)
                    log(c, lid, '方案', f"「{card['plan_name']}」期限 {card['start_date']}～{card['end_date'] or '不限'} → {s}～{e or '不限'}（原因：{reason}）")
                    flash('已修改期限', 'ok')
            elif act in ('stop_extend', 'stop_waive', 'stop_reset'):
                # 停課影響紀錄的手動處理（2026-12-21 使用者要求「等方案要到期了再由工作人員手動調整，判斷應該延期多久」）
                keys = [k for k in request.form.getlist('rec') if '|' in k]
                card_id = request.form.get('card', type=int)
                card = c.execute('SELECT * FROM cards WHERE id=? AND learner_id=?', (card_id, lid)).fetchone() if card_id else None
                days = request.form.get('days', '').strip()
                lessons = request.form.get('lessons', '').strip()
                if not keys:
                    flash('請勾選要處理的停課紀錄', 'warn')
                elif act == 'stop_extend' and (not card or not card['end_date']):
                    flash('找不到要延期的方案（或這張方案沒有結束日）', 'warn')
                elif act == 'stop_extend' and not (days.isdigit() and int(days) <= 365 and (int(days) or (card['stop_from'] and lessons.isdigit() and int(lessons)))):
                    # 同一週的天數已經延過時可以填 0 天、只補堂數
                    flash('延期天數請填 1～365', 'warn')
                elif act == 'stop_extend' and lessons and not (lessons.isdigit() and int(lessons) <= 99):
                    flash('補課堂數請填 0～99', 'warn')
                else:
                    recs = []
                    for k in keys:
                        cid_s, day = k.split('|', 1)
                        if cid_s.isdigit() and pdate(day):
                            recs.append((int(cid_s), day))
                    if act == 'stop_extend':
                        n = int(days)
                        before, after = shift_card_end(c, card['id'], n, same_makeup=True)
                        extra = ''
                        if c.execute('SELECT ' + CARD_BY_TIME + ' b FROM cards WHERE id=?', (card['id'],)).fetchone()['b']:
                            # 算時間的方案：延長的那段時間改算堂數，沒填就照停掉的課一次扣幾堂相加
                            cos_ = {r_['id']: r_ for r_ in c.execute('SELECT id, deduct FROM courses').fetchall()}
                            ln = int(lessons) if lessons else sum(stop_lessons_of(cos_[cid_]) for cid_, _d in recs if cid_ in cos_)
                            give_stop_lessons(c, card, ln)
                            extra = f'、可上 {ln} 堂'
                        note = (f'延長 {n} 天{extra}' if n else extra[1:]) + (f'（{reason}）' if reason else '')
                        for cid_, day in recs:
                            set_owed(c, lid, cid_, day, 'extended', note)
                        log(c, lid, '停課延期', f"停課影響 {len(recs)} 堂，方案「{card['plan_name']}」手動延長 {n} 天{extra}（{before} → {after}）"
                                              + (f'（原因：{reason}）' if reason else ''))
                        flash(f'已延長 {n} 天{extra}：{before} → {after}' if n else f'已補課：{extra[1:]}（天數不變）', 'ok')
                    elif act == 'stop_waive':
                        for cid_, day in recs:
                            set_owed(c, lid, cid_, day, 'waived', reason)
                        log(c, lid, '停課紀錄', f'{len(recs)} 筆停課影響標為不需延期' + (f'（{reason}）' if reason else ''))
                        flash('已標為不需延期', 'ok')
                    else:
                        for cid_, day in recs:
                            set_owed(c, lid, cid_, day, 'owed')
                        log(c, lid, '停課紀錄', f'{len(recs)} 筆停課影響改回待處理（已延長的天數不會自動扣回，請到「編輯方案」調整）')
                        flash('已改回待處理；已延長的天數不會自動扣回，如需扣回請到「編輯方案」修改結束日', 'ok')
            elif act in ('oldext_extend', 'oldext_waive', 'oldext_reset'):
                # 舊系統停課延長的期限逐筆判斷（2026-12-28 使用者要求）
                status = {'oldext_extend': 'extended', 'oldext_waive': 'waived', 'oldext_reset': 'pending'}[act]
                ids = [int(x) for x in request.form.getlist('ox') if x.isdigit()][:200]
                picked = [x for x in (c.execute("SELECT * FROM old_extends WHERE id=? AND learner_id=? AND kind IN ('auto','stop')", (i, lid)).fetchone() for i in ids)
                          if x and not (status == 'pending' and x['kind'] == 'stop')]
                by_time = {x['card_id']: c.execute('SELECT ' + CARD_BY_TIME + ' b FROM cards WHERE id=?', (x['card_id'],)).fetchone()['b'] for x in picked}
                picked = [(x, *old_ext_pick(x, status, request.form.get(f"okd_{x['id']}"), request.form.get(f"okn_{x['id']}"), by_time[x['card_id']], request.form.get(f"okw_{x['id']}") == '1')) for x in picked]
                picked = [p for p in picked if p[1:] != (p[0]['status'], p[0]['ok_days'], p[0]['ok_n'])]
                if not picked:
                    flash('請勾選要處理的延長紀錄', 'warn')
                for card_id in {p[0]['card_id'] for p in picked}:
                    rows = [p for p in picked if p[0]['card_id'] == card_id]
                    before = c.execute('SELECT plan_name, end_date FROM cards WHERE id=?', (card_id,)).fetchone()
                    for x, st, n, ln in rows:
                        old_ext_set(c, x, st, reason, n, ln)
                    after = c.execute('SELECT end_date FROM cards WHERE id=?', (card_id,)).fetchone()['end_date']
                    moved = f"，方案結束日 {before['end_date']} → {after}" if after != before['end_date'] else ''
                    part = [f"{x['stop_date'] or x['at'][:10]} {x['reason']} 原 {x['days']} 天、同意 {(x['days'] if n is None else n) if st == 'extended' else 0} 天" + (f'、可上 {ln} 堂' if ln is not None else '')
                            for x, st, n, ln in rows if n is not None or ln is not None or st != status]
                    log(c, lid, '停課延期', f"舊系統停課延長 {len(rows)} 筆（{sum(p[0]['days'] for p in rows)} 天）標為「{OLD_EXT_STATUS[status]}」，方案「{before['plan_name']}」{moved}"
                                          + (f"（調整：{'；'.join(part)}）" if part else '')
                                          + (f'（{reason}）' if reason else ''))
                    flash(f'已標為「{OLD_EXT_STATUS[status]}」{moved}', 'ok')
            elif act == 'card_leave':
                card_id = request.form.get('card', type=int)
                card = c.execute('SELECT * FROM cards WHERE id=? AND learner_id=?', (card_id, lid)).fetchone()
                if card:
                    c.execute('UPDATE cards SET can_leave=? WHERE id=?', (0 if card['can_leave'] else 1, card_id))
                    log(c, lid, '方案', f"「{card['plan_name']}」{'關閉' if card['can_leave'] else '開放'}請假")
            elif act == 'card_leave_max':
                card_id = request.form.get('card', type=int)
                card = c.execute('SELECT * FROM cards WHERE id=? AND learner_id=?', (card_id, lid)).fetchone()
                n = leave_max_of(request.form.get('leave_max'))
                if card:
                    c.execute('UPDATE cards SET leave_max=? WHERE id=?', (n, card_id))
                    log(c, lid, '方案', f"「{card['plan_name']}」請假最多 {f'{n} 天' if n else '天數依方案規則'}")
                    flash(f'已設定：請假最多 {n} 天' if n else '已改回依方案規則', 'ok')
            elif act == 'card_off':
                card_id = request.form.get('card', type=int)
                card = c.execute('SELECT * FROM cards WHERE id=? AND learner_id=?', (card_id, lid)).fetchone()
                if card:
                    c.execute('UPDATE cards SET active=? WHERE id=?', (0 if card['active'] else 1, card_id))
                    log(c, lid, '方案', f"{'停用' if card['active'] else '恢復'}方案「{card['plan_name']}」" + (f'（{reason}）' if reason else ''))
            elif act in ('card_delete', 'card_restore'):
                card_id = request.form.get('card', type=int)
                if not q1('SELECT 1 FROM cards WHERE id=? AND learner_id=?', (card_id, lid)):
                    abort(404)
                name = (delete_card if act == 'card_delete' else restore_card)(c, lid, card_id, reason)
                if name:
                    word = '刪除' if act == 'card_delete' else '復原'
                    admin.log_action(f'排課系統：{word}學員方案', f'學員 {lid} 方案 {card_id}')
                    flash(f'已{word}方案「{name}」' + ('，可於「已刪除的方案」復原' if act == 'card_delete' else ''), 'ok')
                    if act == 'card_restore':
                        synced.append(lid)
            elif act == 'enroll':
                cid = request.form.get('course', type=int)
                co = c.execute('SELECT * FROM courses WHERE id=?', (cid,)).fetchone()
                if co:
                    mode = request.form.get('mode') or json.loads(co['modes'] or '[]')[0]
                    enroll(c, lid, cid, mode)
                    log(c, lid, '選課', f"加入「{co['name']}」（{mode}）")
                    flash('已選課', 'ok')
            elif act == 'unenroll':
                cid = request.form.get('course', type=int)
                co = c.execute('SELECT name FROM courses WHERE id=?', (cid,)).fetchone()
                unenroll(c, lid, cid)
                log(c, lid, '選課', f"退選「{co['name'] if co else cid}」")
                flash('已退選', 'ok')
            elif act == 'cancel_att':
                good, msg = cancel_check_in(c, request.form.get('att', type=int))
                flash(('已取消報到' + msg) if good else msg, 'ok' if good else 'warn')
            elif act == 'unlink':
                c.execute('UPDATE learners SET student_id=NULL WHERE id=?', (lid,))
        for x in synced:      # Tx 結束後再處理（sync 自己會開 Tx）
            msg = sync_ai_application(x)
            if msg:
                flash(msg, 'ok')
        return redirect(url_for('cls.learner_page', lid=lid) + request.form.get('anchor', ''))
    cards = cards_of(lid, include_inactive=True)
    mine = enrolled(lid)
    subs_ok = subject_ids_of_learner(lid)
    pick = [co for co in all_courses() if co['state'] in ('on', 'soon') and co['id'] not in {m['id'] for m in mine}]
    linked = None
    if r['student_id']:
        linked = _['db'].session.get(_['Student'], r['student_id'])
    owed = stop_records(lid)
    old_ext = old_ext_groups(lid, cards)
    logs, log_cats = learner_logs(lid)
    import pplus
    for cd in cards:
        cd['del_info'] = delete_info(cd, cards, mine)
    return render_template('classes/learner.html', l=r, cards=cards, old_fee=with_pay(lid, cards), gone=cards_of(lid, deleted=True), card_left_text=card_left_text, mine=mine, pick=pick, subs_ok=subs_ok, owed=owed, old_ext=old_ext, ox_max=OLD_EXT_MAX, stop_due_days=STOP_DUE_DAYS, stop_min=STOP_MIN_MONTHLY, stop_week=STOP_WEEK_DAYS,
                           plans=q('SELECT * FROM plans WHERE active=1 ORDER BY grp, name'), subjects=subjects(True),
                           hist=history(lid), logs=logs, log_cats=log_cats, service=pplus.of_learner(lid), service_edit=bool(pplus.learner(lid)),
                           imports=[dict(r, fields=json.loads(r['raw'] or '{}')) for r in q(
                               'SELECT ir.*, cd.plan_name AS card_name FROM import_records ir LEFT JOIN cards cd ON cd.id=ir.card_id '
                               'WHERE ir.learner_id=? ORDER BY ir.id DESC', (lid,))],
                           leaves=[leave_view(x) for x in q('SELECT * FROM leaves WHERE learner_id=? ORDER BY start DESC, id DESC', (lid,))],
                           can_leave=r['status'] == 'active' and any(x['leave_ok'] and x['state'] == 'on' and x['end_date'] for x in cards), linked=linked, ai=ai_account(r),
                           statuses=LEARNER_STATUS, leave_status=LEAVE_STATUS, today=today())


# ---- 學員匯入（CSV）----

IMPORT_HEADERS = ['學號', '姓名', '電子郵件', '手機', '校區', '負責專員', '報名班別', '方案', '方案開始日', '方案結束日', '各科剩餘堂數', '來源系統',
                  '舊系統編號', '原購買堂數']
# 匯入時把舊系統的原始資料留一份（2026-12-21 使用者決定「只多記原始資料」）：舊系統編號、原購買堂數、匯入時的剩餘堂數與整列原文，
# 存在 import_records，學員頁「舊系統匯入紀錄」查得到；之後堂數有爭議時對得回舊資料。不做整批撤回。


def parse_subject_counts(text, smap_by_name):
    """「Conversation 10、Grammar 12、Reading 不限」→ {科目id: 堂數或 None}；認不得的科目回傳在 unknown。"""
    out, unknown = {}, []
    for part in re.split(r'[、,，;；\n]+', text or ''):
        part = part.strip()
        if not part:
            continue
        m = re.match(r'^(.*?)[\s:：=]*(\d+|不限)\s*堂?$', part)
        if not m:
            unknown.append(part)
            continue
        name = m.group(1).strip()
        sid = smap_by_name.get(name.lower()) or smap_by_name.get({'writng': 'writing'}.get(name.lower(), ''))
        if not sid:
            unknown.append(name)
            continue
        out[sid] = None if m.group(2) == '不限' else int(m.group(2))
    return out, unknown


def import_rows(text, commit=False):
    """解析 CSV（第一列是欄名，見 IMPORT_HEADERS），回傳每列的結果；commit=True 才寫入。
    已有同電子郵件或同學號的學員：更新資料、再加一張方案卡（同方案、同開始日的卡已存在就只更新剩餘堂數）。"""
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    smap_by_name = {s['name'].lower(): s['id'] for s in subjects()}
    plans_by_name = {p['name']: p for p in q('SELECT * FROM plans')}
    branch_names = {b['name'] for b in branches(False)} | {b['short'] for b in branches(False)}
    short_to_name = {b['short']: b['name'] for b in branches(False)}
    results = []
    with Tx() as c:
        for i, row in enumerate(reader, start=2):
            row = {(k or '').strip(): (v or '').strip() for k, v in row.items()}
            res = dict(line=i, name=row.get('姓名', ''), errors=[], notes=[])
            if not res['name']:
                res['errors'].append('缺姓名')
            email = row.get('電子郵件', '').lower()
            br = row.get('校區', '')
            if br and br not in branch_names:
                res['errors'].append(f'校區「{br}」不存在')
            br = short_to_name.get(br, br)
            plan = plans_by_name.get(row.get('方案', '')) if row.get('方案') else None
            if row.get('方案') and not plan:
                res['errors'].append(f"方案「{row.get('方案')}」不存在")
            start = pdate(row.get('方案開始日')) if row.get('方案開始日') else None
            if plan and not start:
                res['errors'].append('有方案就要填方案開始日（YYYY-MM-DD）')
            end = pdate(row.get('方案結束日')) if row.get('方案結束日') else None
            counts, unknown = parse_subject_counts(row.get('各科剩餘堂數', ''), smap_by_name)
            if unknown:
                res['errors'].append('認不得的科目：' + '、'.join(unknown))
            if counts and not plan:
                res['errors'].append('有各科剩餘堂數就要填方案')
            existing = None
            if email:
                existing = c.execute('SELECT * FROM learners WHERE lower(email)=?', (email,)).fetchone()
            if not existing and row.get('學號'):
                existing = c.execute('SELECT * FROM learners WHERE student_no=?', (row['學號'],)).fetchone()
            if not (learner_ok(existing) if existing else branch_ok(br)):
                res['errors'].append('這位學員不屬於您負責的校區')
            origin = row.get('來源系統', '')[:30]
            if existing and origin and existing['origin'] and origin not in existing['origin'].split('＋'):
                res['notes'].append(f"另一個系統（{existing['origin']}）已有此學員，自動合併成同一人")
            else:
                res['notes'].append('更新既有學員' if existing else '新學員')
            if plan:
                res['notes'].append(f"方案 {plan['name']}" + (f"，{len(counts)} 科指定剩餘堂數" if counts else '，堂數照方案'))
            results.append(res)
            if res['errors'] or not commit:
                continue
            fields = dict(student_no=row.get('學號', ''), name=res['name'], email=email, phone=row.get('手機', ''), branch=br,
                          specialist=row.get('負責專員', ''), class_note=row.get('報名班別', ''))
            if existing:
                lid = existing['id']
                sets = {k: v for k, v in fields.items() if v}
                c.execute('UPDATE learners SET ' + ', '.join(f'{k}=?' for k in sets) + ' WHERE id=?', list(sets.values()) + [lid])
                if origin and origin not in (existing['origin'] or '').split('＋'):
                    c.execute('UPDATE learners SET origin=? WHERE id=?', ('＋'.join(filter(None, [existing['origin'], origin])), lid))
            else:
                lid = c.execute('INSERT INTO learners (student_no, name, email, phone, branch, specialist, class_note, status, created_at, created_by, origin) '
                                'VALUES (?,?,?,?,?,?,?,?,?,?,?)', tuple(fields.values()) + ('active', now_str(), who(), origin)).lastrowid
                log(c, lid, '資料', '匯入學員' + (f'（來源：{origin}）' if origin else ''))
            res['lid'] = lid
            if plan:
                card = c.execute('SELECT * FROM cards WHERE learner_id=? AND plan_id=? AND start_date=? AND deleted_at IS NULL', (lid, plan['id'], start.isoformat())).fetchone()
                if card:
                    card_id = card['id']
                    if end:
                        c.execute('UPDATE cards SET end_date=? WHERE id=?', (end.isoformat(), card_id))
                        if end.isoformat() != card['end_date']:
                            old_ext_settle(c, card_id)
                else:
                    card_id = give_plan(c, lid, plan['id'], start, end)
                for sid, left in counts.items():
                    cur = c.execute('SELECT used FROM card_subjects WHERE card_id=? AND subject_id=?', (card_id, sid)).fetchone()
                    used = cur['used'] if cur else 0
                    c.execute('INSERT OR REPLACE INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,?,?,?)',
                              (card_id, sid, None if left is None else used + left, used))
                if counts:
                    c.execute('UPDATE cards SET pool=NULL WHERE id=?', (card_id,))
                    c.execute('DELETE FROM card_group_pools WHERE card_id=?', (card_id,))
                    log(c, lid, '堂數調整', '匯入剩餘堂數：' + row.get('各科剩餘堂數', ''))
            else:
                card_id = None
            left_total = sum(v for v in counts.values() if v is not None) if counts and None not in counts.values() else None
            c.execute('INSERT INTO import_records (learner_id, card_id, origin, legacy_no, bought, left_text, left_total, raw, at, by) '
                      'VALUES (?,?,?,?,?,?,?,?,?,?)',
                      (lid, card_id, origin, row.get('舊系統編號', '')[:60], row.get('原購買堂數', '')[:200],
                       row.get('各科剩餘堂數', '')[:500], left_total,
                       json.dumps({k: v for k, v in row.items() if k and v}, ensure_ascii=False)[:4000], now_str(), who()))
        if not commit:
            c.rollback()
    return results


@bp.route('/admin/classes/learners/import', methods=['GET', 'POST'])
@staff_only
def learner_import():
    results, text, done = None, '', False
    if request.method == 'POST':
        f = request.files.get('file')
        if f and f.filename:
            raw = f.read(5 * 1024 * 1024)
            for enc in ('utf-8-sig', 'cp950', 'big5'):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
        else:
            text = request.form.get('text', '')
        commit = request.form.get('commit') == '1'
        if text.strip():
            results = import_rows(text, commit=commit)
            done = commit
            if commit:
                ok = sum(1 for r in results if not r['errors'])
                for r in results:
                    if not r['errors'] and r.get('lid'):
                        sync_ai_application(r['lid'])
                admin.log_action('排課系統：匯入學員', f'{ok} 筆')
                flash(f'已匯入 {ok} 筆，{len(results) - ok} 筆有問題未匯入', 'ok' if ok == len(results) else 'warn')
    return render_template('classes/import.html', results=results, text=text, done=done, headers=IMPORT_HEADERS,
                           bad=sum(1 for r in results or [] if r['errors']))


@bp.route('/admin/classes/learners/import/template.csv')
@staff_only
def import_template():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(IMPORT_HEADERS)
    w.writerow(['A21311512001', '王小美', 'example@gmail.com', '0912345678', '台北站前校', '專員名字', 'TE全方位96堂(6個月)',
                'TE全方位96堂(6M)*', '2026-11-11', '2027-05-10', 'Conversation 10、Grammar 12、Reading 不限', 'BrainBox',
                'BB-00123', '96'])
    return Response('\ufeff' + buf.getvalue(), mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': 'attachment; filename="classes_import_template.csv"'})


# ---------------------------------------------------------------------------
# 後台：方案、科目、老師、校區
# ---------------------------------------------------------------------------

@bp.route('/admin/classes/plans')
@staff_only
def plans_page():
    """方案建立：首頁一個分類（語言）一張卡片，點進去（?grp=）是該分類的方案清單；搜尋（?q=）跨分類列出。"""
    s = request.args.get('q', '').strip()
    grp = request.args.get('grp', '').strip()
    show_off = request.args.get('off') == '1'
    rows = [dict(p, grp=p['grp'] or OTHER_GRP, timed=is_timed(p['name'])) for p in q('SELECT * FROM plans ORDER BY name')]
    names = {p['grp'] for p in rows}
    order = [g for g in SUBJECT_GROUP_ORDER if g in names] + sorted(names - set(SUBJECT_GROUP_ORDER) - {OTHER_GRP})
    if OTHER_GRP in names:
        order.append(OTHER_GRP)
    if not grp and not s:
        users = {r['g'] or OTHER_GRP: r['n'] for r in q(
            """SELECT p.grp g, COUNT(DISTINCT k.learner_id) n FROM cards k JOIN plans p ON p.id=k.plan_id
               WHERE k.active=1 GROUP BY p.grp""")}
        cards = [dict(name=g, n=sum(1 for p in rows if p['grp'] == g and p['active']),
                      off=sum(1 for p in rows if p['grp'] == g and not p['active']), users=users.get(g, 0)) for g in order]
        return render_template('classes/plans.html', cards=cards, plans=None, grp='', s='', show_off=False, n_off=0)
    hit = [p for p in rows if (not grp or p['grp'] == grp) and s.lower() in p['name'].lower()]
    plans = [p for p in hit if show_off or p['active']]
    plans.sort(key=lambda p: order.index(p['grp']))      # 同分類內維持依名稱排序
    smap = subject_map()
    for p in plans:
        subs = q('SELECT * FROM plan_subjects WHERE plan_id=?', (p['id'],))
        p['subjects'] = sorted(([smap[x['subject_id']]['name'], x['quota']] for x in subs if x['subject_id'] in smap),
                               key=lambda x: x[0])
        p['leave'] = leave_rule(p['name'], p['subjects'], (p['months'] or 0) * 30 + (p['days'] or 0))
        lim = [x[1] for x in p['subjects'] if x[1] is not None]
        p['total'] = sum(lim) if lim else None
        p['users'] = q1('SELECT COUNT(DISTINCT learner_id) n FROM cards WHERE plan_id=? AND active=1', (p['id'],))['n']
    return render_template('classes/plans.html', cards=None, plans=plans, grp=grp, s=s, show_off=show_off,
                           n_off=sum(1 for p in hit if not p['active']))


@bp.route('/admin/classes/plan/new', methods=['GET', 'POST'])
@bp.route('/admin/classes/plan/<int:plan_id>', methods=['GET', 'POST'])
@staff_only
def plan_edit(plan_id=None):
    p = q1('SELECT * FROM plans WHERE id=?', (plan_id,)) if plan_id else None
    if plan_id and not p:
        abort(404)
    subs = subjects(True)
    errs = []
    if request.method == 'POST':
        fm = request.form
        name = fm.get('name', '').strip()[:80]
        unit = fm.get('unit', 'm')
        length = fm.get('length', 0, type=int) or 0
        cloud_raw = fm.get('cloud', '').strip()
        vals = dict(name=name, grp=fm.get('grp', '').strip()[:30], note=fm.get('note', '').strip()[:300],
                    months=length if unit == 'm' else 0, days=length if unit == 'd' else 0,
                    cloud=int(cloud_raw) if cloud_raw.isdigit() else None,
                    can_exam=1 if fm.get('can_exam') else 0, can_cloud=1 if fm.get('can_cloud') else 0,
                    can_leave=1 if fm.get('can_leave') else 0, active=1 if fm.get('active') else 0,
                    leave_max=leave_max_of(fm.get('leave_max')), week_max=week_max_of(fm.get('week_max')))
        chosen = {}
        for s in subs:
            if fm.get(f's_{s["id"]}'):
                raw = fm.get(f'q_{s["id"]}', '').strip()
                chosen[s['id']] = int(raw) if raw.isdigit() else None
        if not name:
            errs.append('請填方案名稱')
        if not length:
            errs.append('請填有效期限')
        if not chosen:
            errs.append('請至少勾選一個科目')
        if q1('SELECT 1 FROM plans WHERE name=? AND id<>?', (name, plan_id or 0)):
            errs.append('已有同名方案')
        if not errs:
            cols = list(vals)
            with Tx() as c:
                if p:
                    c.execute('UPDATE plans SET ' + ', '.join(f'{k}=?' for k in cols) + ', updated_at=? WHERE id=?', [vals[k] for k in cols] + [now_str(), plan_id])
                    pid = plan_id
                else:
                    pid = c.execute('INSERT INTO plans (' + ', '.join(cols) + ', updated_at) VALUES (' + ','.join('?' * len(cols)) + ',?)',
                                    [vals[k] for k in cols] + [now_str()]).lastrowid
                c.execute('DELETE FROM plan_subjects WHERE plan_id=?', (pid,))
                for sid, quota in chosen.items():
                    c.execute('INSERT INTO plan_subjects VALUES (?,?,?)', (pid, sid, quota))
            admin.log_action('排課系統：' + ('修改方案' if p else '新增方案'), name)
            flash('已儲存方案。已發給學員的方案卡不受影響，如需調整請至學員頁', 'ok')
            return redirect(url_for('cls.plans_page', grp=vals['grp'] or OTHER_GRP, off=None if vals['active'] else '1'))
        p = dict(vals, id=plan_id)
        cur = {sid: q_ for sid, q_ in chosen.items()}
    else:
        cur = {r['subject_id']: r['quota'] for r in q('SELECT * FROM plan_subjects WHERE plan_id=?', (plan_id,))} if p else {}
        if not p:
            g0 = request.args.get('grp', '').strip()[:30]     # 從某個分類的清單按新增：分類先帶好
            p = dict(id=None, name='', grp='' if g0 == OTHER_GRP else g0, note='', months=6, days=0, cloud=None, can_exam=0, can_cloud=0, can_leave=0, active=1, leave_max=None, week_max=None)
    groups = {}
    for s in subs:
        groups.setdefault(s['grp'] or '其他', []).append(s)
    users = q1('SELECT COUNT(DISTINCT learner_id) n FROM cards WHERE plan_id=?', (plan_id,))['n'] if plan_id else 0
    return render_template('classes/plan_edit.html', p=p, timed_leave=(TIMED_LEAVE_MIN, TIMED_LEAVE_MAX, EXAM_LEAVE_SHORT), cur=cur, groups=groups, errs=errs, users=users,
                           grps=[r['grp'] for r in q("SELECT DISTINCT grp FROM plans WHERE grp<>'' ORDER BY grp")])


@bp.route('/admin/classes/subjects', methods=['GET', 'POST'])
@staff_only
def subjects_page():
    """教務設定 › 科目建立（舊系統的名稱與位置；和老師、校區共用同一套處理）。"""
    return settings(sec='subject')


@bp.route('/admin/classes/settings', methods=['GET', 'POST'])
@staff_only
def settings(sec=''):
    if request.method == 'POST' and request.form.get('kind') == 'open':
        if not admin.is_owner():
            abort(403)
        act = request.form.get('action')
        if act in ('staff', 'staff_off'):
            set_staff_open(act == 'staff')
            admin.log_action('排課系統：' + ('開放後台給工作人員' if act == 'staff' else '後台改回僅擁有者'), '')
            flash('已開放排課選課後台給所有工作人員，學生端仍關閉。' if act == 'staff' else '後台已改回僅擁有者可見。', 'ok')
            return redirect(url_for('cls.settings'))
        if act in ('beta_add', 'beta_remove'):
            em = request.form.get('email', '').strip().lower()[:120]
            cur = beta_emails()
            if act == 'beta_add':
                import accounts
                if not em or '@' not in em:
                    flash('請輸入學生登入用的電子郵件', 'warn')
                    return redirect(url_for('cls.settings') + '#open')
                if not accounts._['db'].session.query(accounts._['Student']).filter(accounts._['db'].func.lower(accounts._['Student'].email) == em).first():
                    flash(f'AI學習系統找不到使用 {em} 的學生帳號', 'warn')
                    return redirect(url_for('cls.settings') + '#open')
                set_beta_emails(cur + [em])
            else:
                set_beta_emails([x for x in cur if x != em])
            admin.log_action('排課系統：學生端搶先試用' + ('加入' if act == 'beta_add' else '移除'), em)
            flash(f'已讓 {em} 先使用學生端' if act == 'beta_add' else f'已將 {em} 移出搶先試用', 'ok')
            return redirect(url_for('cls.settings') + '#open')
        on = act == 'on'
        sent = set_open(on)
        admin.log_action('排課系統：開放' if on else '排課系統：關閉', f'自動送出 {sent} 筆 AI學習系統開通申請' if on else '')
        flash(f'已開放排課選課系統{f"，並替 {sent} 位已購課學員送出 AI學習系統開通申請" if sent else ""}。' if on else '已關閉排課選課系統。', 'ok')
        return redirect(url_for('cls.settings'))
    if request.method == 'POST' and request.form.get('kind') == 'test':
        u = admin.current_user() or {}
        if not (admin.is_owner() or u.get('role') == 'admin'):
            abort(403)
        with Tx() as c:
            if request.form.get('action') == 'remove':
                n = remove_test_learners(c)
                flash(f'已刪除 {n} 位測試學員與其上課紀錄', 'ok')
            else:
                n = make_test_learners(c)
                flash(f'已建立 {n} 位測試學員，請至「學員列表」查看' if n else '已有測試學員（或尚無可用的方案），未重複建立', 'ok' if n else 'warn')
        admin.log_action('排課系統：測試學員', '刪除' if request.form.get('action') == 'remove' else '建立')
        return redirect(url_for('cls.settings') + '#test')
    if request.method == 'POST':
        kind, act = request.form.get('kind'), request.form.get('action')
        name = request.form.get('name', '').strip()[:50]
        table = {'subject': 'subjects', 'teacher': 'teachers', 'branch': 'branches'}.get(kind)
        if not table:
            abort(400)
        with Tx() as c:
            if act == 'add' and name:
                try:
                    if kind == 'subject':
                        c.execute('INSERT INTO subjects (name, grp, sort) VALUES (?,?,?)', (name, request.form.get('grp', '').strip()[:20], 999))
                    elif kind == 'branch':
                        c.execute('INSERT INTO branches (name, short, sort) VALUES (?,?,?)', (name, request.form.get('short', '').strip()[:10] or name[:2], 99))
                    else:
                        c.execute('INSERT INTO teachers (name) VALUES (?)', (name,))
                    flash('已新增', 'ok')
                except sqlite3.IntegrityError:
                    flash('名稱重複', 'warn')
            elif act == 'toggle':
                rid = request.form.get('id', type=int)
                c.execute(f'UPDATE {table} SET active=1-active WHERE id=?', (rid,))
            elif act == 'rename' and name:
                rid = request.form.get('id', type=int)
                try:
                    c.execute(f'UPDATE {table} SET name=? WHERE id=?', (name, rid))
                    if kind == 'subject':
                        c.execute('UPDATE subjects SET grp=? WHERE id=?', (request.form.get('grp', '').strip()[:20], rid))
                except sqlite3.IntegrityError:
                    flash('名稱重複', 'warn')
        admin.log_action('排課系統：設定', f'{kind} {act} {name}')
        return redirect(url_for('cls.subjects_page') if kind == 'subject' else url_for('cls.settings') + '#' + kind)
    if sec == 'subject':
        n_course = {r['subject_id']: r['n'] for r in q('SELECT subject_id, COUNT(*) n FROM courses WHERE active=1 GROUP BY subject_id')}
        n_plan = {r['subject_id']: r['n'] for r in q('SELECT ps.subject_id, COUNT(*) n FROM plan_subjects ps JOIN plans p ON p.id=ps.plan_id '
                                                      'WHERE p.active=1 GROUP BY ps.subject_id')}
        subs = [dict(r, n_course=n_course.get(r['id'], 0), n_plan=n_plan.get(r['id'], 0)) for r in subjects()]
        grps = []
        for r in subs:
            if (r['grp'] or '') not in grps:
                grps.append(r['grp'] or '')
        return render_template('classes/subjects.html', subjects=subs, grps=grps)
    used_t = {r['teacher_id'] for r in q('SELECT DISTINCT teacher_id FROM courses WHERE active=1')}
    u = admin.current_user() or {}
    tests = q('SELECT * FROM learners WHERE created_by=? ORDER BY id', (TEST_BY,))
    return render_template('classes/settings.html', sec=sec, is_open=is_open(), staff_open=staff_open(), beta=beta_emails(), is_owner=admin.is_owner(), tests=tests, can_test=admin.is_owner() or u.get('role') == 'admin', subjects=subjects(), teachers=teachers(), branches=branches(False), used_t=used_t)


# ---------------------------------------------------------------------------
# 後台：停課延期（停課管理的「全校停課・延長期限」）、請假審核
# ---------------------------------------------------------------------------

@bp.route('/admin/classes/breaks', methods=['GET', 'POST'])
@staff_only
def breaks():
    preview = None
    if request.method == 'POST':
        act = request.form.get('action')
        if act in ('preview', 'create'):
            name = request.form.get('name', '').strip()[:60]
            first = pdate(request.form.get('first'))
            days = request.form.get('days', 0, type=int)
            if not name or not first or not 1 <= days <= 60:
                flash('請填停課名稱、第一天與天數（1～60 天）', 'warn')
            else:
                with Tx() as c:
                    plan = extension_plan(c, first, days)
                    if act == 'create':
                        # 2026-12-21 起只記錄、不延長方案期限：受影響的上課日列進各學員的停課影響紀錄，到期前由工作人員手動延期
                        eid = c.execute('INSERT INTO extensions (name, first_day, days, by, at) VALUES (?,?,?,?,?)',
                                        (name, first.isoformat(), days, who(), now_str())).lastrowid
                        line().on_break(c, eid)
                        for it in plan:
                            log(c, it['card']['learner_id'], '停課紀錄', f"「{name}」停課影響 {it['added']} 堂（方案「{it['card']['plan_name']}」），"
                                                                       f"已記錄，方案期限不變（到期前由工作人員判斷延期）")
                        admin.log_action('排課系統：全校停課', f'{name} {len(plan)} 張方案受影響（只記錄）')
                        flash(f'已建立：{len(plan)} 張方案受影響，已記錄在各學員的停課影響紀錄（方案期限不變）', 'ok')
                        return redirect(url_for('cls.breaks'))
                people = {r['id']: r for r in q('SELECT id, name, student_no, branch FROM learners')}
                preview = dict(name=name, first=first, days=days, who=people,      # 登記照樣是全校；名單只列看得到的學員
                               rows=[it for it in plan if it['card']['learner_id'] in people and learner_ok(people[it['card']['learner_id']])])
        elif act == 'revoke':
            eid = request.form.get('id', type=int)
            with Tx() as c:
                e = c.execute('SELECT * FROM extensions WHERE id=? AND revoked_at IS NULL', (eid,)).fetchone()
                if e:
                    for it in c.execute('SELECT * FROM extension_items WHERE ext_id=?', (eid,)).fetchall():
                        before, after = shift_card_end(c, it['card_id'], -it['added'])
                        card = c.execute('SELECT learner_id, plan_name FROM cards WHERE id=?', (it['card_id'],)).fetchone()
                        if card:
                            log(c, card['learner_id'], '停課延期', f"撤銷「{e['name']}」，方案「{card['plan_name']}」扣回 {it['added']} 天（{before} → {after}）")
                    c.execute('UPDATE extensions SET revoked_at=?, revoked_by=? WHERE id=?', (now_str(), who(), eid))
                    line().on_break(c, eid, back=True)
                    flash('已撤銷，停課紀錄一併移除', 'ok')
            return redirect(url_for('cls.breaks'))
    exts = []
    for e in q('SELECT * FROM extensions ORDER BY id DESC'):
        d = dict(e)
        d['n'] = q1('SELECT COUNT(*) n FROM extension_items WHERE ext_id=?', (e['id'],))['n']     # 舊的自動延長才有
        exts.append(d)
    return render_template('classes/breaks.html', learner_ok=learner_ok, exts=exts, preview=preview, today=today())


@bp.route('/admin/classes/leaves', methods=['GET', 'POST'])
@staff_only
def leaves_page():
    """請假專區（2026-12-28 使用者要求「非扣堂制方案的學生需要請假，專員也要可以幫忙 KEY」）：工作人員代學生登記（直接生效）、審核學生的申請。
    處理過的請假紀錄在「停課・請假紀錄」（stop_records_page?tab=leave）。"""
    if request.method == 'POST':
        act = request.form.get('action')
        reply = request.form.get('reply', '').strip()[:200]
        if act == 'add':
            return _leave_add()
        with Tx() as c:
            lv = c.execute('SELECT lv.*, l.branch, l.student_no FROM leaves lv JOIN learners l ON l.id=lv.learner_id WHERE lv.id=?', (request.form.get('id', type=int),)).fetchone()
            if not lv or not learner_ok(lv):
                abort(404)
            if act == 'cancel':
                if lv['status'] != 'approved' or not lv['items']:
                    flash('這筆請假無法取消，請到學員頁「編輯方案」調整結束日', 'warn')
                else:
                    back = cancel_leave(c, lv, reply)
                    flash('已取消請假' + (f"，方案結束日已扣回：{'；'.join(back)}" if back else ''), 'ok')
            elif lv['status'] != 'pending':
                flash('這筆申請已處理過', 'warn')
            elif act == 'approve':
                added = approve_leave(c, lv, reply, student=True)
                flash(f"已核准，方案期限已自動延長：{'；'.join(added)}" if added else '已核准，但沒有可延長的方案，方案期限未變', 'ok' if added else 'warn')
            elif act == 'reject':
                if not reply:
                    flash('未通過請填原因', 'warn')
                else:
                    c.execute("UPDATE leaves SET status='rejected', reply=?, by=? WHERE id=?", (reply, who(), lv['id']))
                    log(c, lv['learner_id'], '請假', f"請假 {lv['start']}～{lv['end']} 未通過：{reply}")
                    flash('已退回', 'ok')
        return redirect(url_for('cls.stop_records_page', tab='leave') if act == 'cancel' else url_for('cls.leaves_page'))
    rows = [r for r in q("SELECT lv.*, l.name, l.student_no, l.branch FROM leaves lv JOIN learners l ON l.id=lv.learner_id "
                         "WHERE lv.status='pending' ORDER BY lv.id") if learner_ok(r)]
    f = {k: request.args.get(k, '')[:200] for k in ('start', 'end', 'reason')}
    rows = [leave_view(r) for r in rows]
    for r in rows:      # 核准後各方案延幾天、還剩幾天
        ok = [x for x in cards_of(r['learner_id']) if x['leave_ok'] and x['end_date'] and x['end_date'] >= r['start'] and (x['start_date'] or '') <= r['end']]
        ok = [x for x in ok if x['leave_always']] or ok
        grant = leave_grant(ok, r, leave_history(r['learner_id']))
        r['plans'] = [dict(name=x['plan_name'], end=x['end_date'], new=(pdate(x['end_date']) + timedelta(days=grant[x['id']])).isoformat(), n=grant[x['id']],
                           cap=x['leave_cap'], left=x['leave_left'] if x['leave_always'] else None) for x in ok]
    return render_template('classes/leaves.html', rows=rows, people=leave_people(learner_ok) if can_write() else [],
                           pick=request.args.get('learner', type=int), f=f)


def _leave_add():
    """工作人員代學生登記請假：不用再審核，直接延長方案。"""
    lid = request.form.get('learner', type=int)
    s, e = pdate(request.form.get('start')), pdate(request.form.get('end'))
    reason = request.form.get('reason', '').strip()[:200]
    l = learner(lid) if lid else None
    if not l or not learner_ok(l):
        flash('請先從清單選擇學員', 'warn')
        return redirect(url_for('cls.leaves_page', start=s, end=e, reason=reason or None))
    err = leave_error(lid, s, e)
    if not err and not leave_cards(lid, s.isoformat()):
        err = '開始日不在方案期間內'
    if err:
        flash(f"{l['name']}：{err}", 'warn')
        return redirect(url_for('cls.leaves_page', learner=lid, start=s, end=e, reason=reason or None))
    with Tx() as c:
        # 同一位學員同時送出兩次時只收一次
        err = leave_error(lid, s, e)
        if err:
            flash(err, 'warn')
            return redirect(url_for('cls.leaves_page', learner=lid))
        lv_id = c.execute('INSERT INTO leaves (learner_id, start, end, reason, at) VALUES (?,?,?,?,?)',
                          (lid, s.isoformat(), e.isoformat(), reason, now_str())).lastrowid
        added = approve_leave(c, c.execute('SELECT * FROM leaves WHERE id=?', (lv_id,)).fetchone(), verb='工作人員代為登記請假')
    n = q1('SELECT COUNT(*) n FROM attendance WHERE learner_id=? AND day>=? AND day<=? AND cancelled_at IS NULL AND mode<>?',
           (lid, s.isoformat(), e.isoformat(), ABSENT_MODE))['n']
    flash(f"已登記 {l['name']} 請假 {s}～{e}，{'；'.join(added)}", 'ok')
    if n:
        flash(f'提醒：這段期間已有 {n} 筆報到紀錄，請確認日期是否正確', 'warn')
    return redirect(url_for('cls.stop_records_page', tab='leave'))


# ---------------------------------------------------------------------------
# 雲端課程（2026-12-15 使用者要求「雲端課在系統會有一個區域可以看，影片之後會上傳，有多個科目多回」）
# - 工作人員在後台依「科目＋第幾回」上傳影片檔，或貼影片連結（YouTube 不公開影片、Google 雲端硬碟…）
# - 學生能看哪些：有效期間內、方案勾了「可看雲端課程」的方案卡；方案含該科就能看該科的影片，
#   方案含「雲端」分類的科目（例如「雲端課程」）則全部科目的影片都能看
# - 扣堂（使用者選「每回第一次觀看扣 1 堂」）：扣堂後 48 小時內重看不再扣、逾時重看再扣（cloud_views.until）；先扣雲端課額度，用完才扣含影片那一科的方案；
#   該科不限堂數不扣；堂數用完不能開新的一回。紀錄在 cloud_views
# ---------------------------------------------------------------------------

CLOUD_DEDUCT = True
CLOUD_EXT = {'.mp4': 'video/mp4', '.m4v': 'video/mp4', '.webm': 'video/webm', '.mov': 'video/quicktime'}
CLOUD_MAX_MB = 2048


def cloud_dir():
    d = os.path.join(_['app'].instance_path, 'cloud_videos')
    os.makedirs(d, exist_ok=True)
    return d


def youtube_id(url):
    m = re.search(r'(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/))([A-Za-z0-9_-]{11})', url or '')
    return m.group(1) if m else None


def youtube_list_id(url):
    """YouTube 播放清單代碼（網址的 list=）。自動產生的合輯（RD…）、稍後觀看（WL）、喜歡的影片（LL）不算。"""
    if not re.search(r'(?:youtube\.com|youtu\.be)/', url or ''):
        return None
    m = re.search(r'[?&]list=([A-Za-z0-9_-]{10,64})', url or '')
    if not m or m.group(1).startswith(('RD', 'WL', 'LL')):
        return None
    return m.group(1)


# ---------------------------------------------------------------------------
# YouTube 播放清單一次上架（2026-12-21 使用者要求「雲端課程要貼 YouTube 連結，我會貼一整個合輯的連結」）
# 主機讀 YouTube 的播放清單頁面（ytInitialData），清單裡每支可播放的影片依序變成一個單元；
# 超過一頁（100 支）用頁面給的 continuation 代碼接著讀。不用 YouTube API 金鑰。
# 清單要「公開」或「不公開」、裡面的影片也要「不公開」以上，設成「私人」的影片 YouTube 不會列出來。
# ---------------------------------------------------------------------------

YT_LIST_MAX = 300          # 一次最多上架幾支
YT_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
         'Chrome/131.0.0.0 Safari/537.36')


class PlaylistError(Exception):
    pass


def _yt_get(url, data=None):
    """向 YouTube 要資料（網路只在這裡，檢查程式會換掉它）。data 有值時 POST JSON、回 dict，否則回 HTML 字串。"""
    import urllib.request
    headers = {'User-Agent': YT_UA, 'Accept-Language': 'zh-TW,zh;q=0.9,en;q=0.8', 'Cookie': 'SOCS=CAI; CONSENT=YES+'}
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read().decode('utf-8', 'replace')
    return json.loads(raw) if data is not None else raw


def _yt_items(d):
    """從 YouTube 回的資料找出清單裡的影片 [(影片代碼, 標題)] 和下一頁的 continuation 代碼。
    新版頁面是 lockupViewModel（contentId），舊版是 playlistVideoRenderer（videoId），兩種都認。"""
    out, tok = [], None

    def text(t):
        if isinstance(t, dict):
            if 'content' in t:
                return t['content']
            if 'simpleText' in t:
                return t['simpleText']
            return ''.join(r.get('text', '') for r in t.get('runs', []))
        return t or ''

    def walk(o):
        nonlocal tok
        if isinstance(o, list):
            for x in o:
                walk(x)
        elif isinstance(o, dict):
            for k, v in o.items():
                if k == 'lockupViewModel' and isinstance(v, dict):
                    if v.get('contentType', 'LOCKUP_CONTENT_TYPE_VIDEO') == 'LOCKUP_CONTENT_TYPE_VIDEO' and v.get('contentId'):
                        meta = (v.get('metadata') or {}).get('lockupMetadataViewModel') or {}
                        out.append((v['contentId'], text(meta.get('title'))))
                    continue
                if k == 'playlistVideoRenderer' and isinstance(v, dict):
                    if v.get('videoId') and v.get('isPlayable', True):
                        out.append((v['videoId'], text(v.get('title'))))
                    continue
                if k in ('continuationItemViewModel', 'continuationItemRenderer') and isinstance(v, dict):
                    m = re.search(r'"token":\s*"([^"]+)"', json.dumps(v))
                    if m:
                        tok = m.group(1)
                    continue
                walk(v)
    walk(d)
    return out, tok


def youtube_playlist(list_id):
    """讀播放清單：回 (清單名稱, [(影片代碼, 標題)…])，照清單順序、不重複。讀不到丟 PlaylistError。"""
    try:
        html = _yt_get(f'https://www.youtube.com/playlist?list={list_id}&hl=zh-TW&gl=TW')
    except Exception as e:  # noqa: BLE001  網路錯誤、YouTube 擋下
        raise PlaylistError(f'讀取 YouTube 播放清單失敗（{type(e).__name__}），請稍後再試') from e
    m = re.search(r'(?:var ytInitialData|window\["ytInitialData"\])\s*=\s*(\{.*?\});\s*</script>', html, re.S)
    if not m:
        raise PlaylistError('讀不到這個播放清單：請確認連結正確，且清單設成「公開」或「不公開」（不能是「私人」）')
    try:
        d = json.loads(m.group(1))
    except ValueError as e:
        raise PlaylistError('YouTube 回傳的格式無法辨識，請稍後再試') from e
    tm = re.search(r'<meta property="og:title" content="([^"]*)"', html)
    import html as _h
    title = _h.unescape(tm.group(1)) if tm else ''
    items, tok = _yt_items(d)
    ver = (re.search(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"', html) or [None, '2.20261217.11.00'])[1]
    pages = 0
    while tok and len(items) < YT_LIST_MAX and pages < 10:
        pages += 1
        try:
            more = _yt_get('https://www.youtube.com/youtubei/v1/browse?prettyPrint=false',
                           {'context': {'client': {'clientName': 'WEB', 'clientVersion': ver, 'hl': 'zh-TW', 'gl': 'TW'}},
                            'continuation': tok})
        except Exception as e:  # noqa: BLE001
            raise PlaylistError(f'播放清單第 {len(items) + 1} 支以後讀取失敗，請稍後再試') from e
        got, tok = _yt_items(more)
        if not got:
            break
        items += got
    seen, uniq = set(), []
    for vid, t in items:
        if re.fullmatch(r'[A-Za-z0-9_-]{11}', vid or '') and vid not in seen:
            seen.add(vid)
            uniq.append((vid, (t or '').strip()[:100]))
    return title, uniq[:YT_LIST_MAX]


def yt_of(v):
    """學生端播放器要的 YouTube 資料：單支影片給影片代碼（不給清單代碼，學生拿不到整個清單），整個清單才給清單代碼。"""
    if v['kind'] != 'link':
        return None
    y = youtube_id(v['url'])
    if y:
        return dict(video=y, list='')
    pl = youtube_list_id(v['url'])
    return dict(video='', list=pl) if pl else None


def parse_tc(text):
    """時間 → 秒：「5:23」「1:05:23」「323」「5分23秒」都收；空白＝0，看不懂回 None。"""
    t = unicodedata.normalize('NFKC', text or '').strip()
    if not t:
        return 0
    m = re.fullmatch(r'(?:(\d{1,2})\s*(?:小時|時))?\s*(?:(\d{1,3})\s*分)?\s*(?:(\d{1,2})\s*秒?)?', t) if re.search('[時分秒]', t) else None
    if m:
        h, mi, se = (int(x or 0) for x in m.groups())
        return h * 3600 + mi * 60 + se
    if re.fullmatch(r'\d{1,5}', t):
        return int(t)
    m = re.fullmatch(r'(?:(\d{1,2}):)?(\d{1,3}):([0-5]\d)', t)
    return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else None


def fmt_tc(sec):
    sec = int(sec or 0)
    return (f'{sec // 3600}:{sec % 3600 // 60:02d}' if sec >= 3600 else f'{sec // 60}') + f':{sec % 60:02d}'


CUT_MAX_SEGS = 60        # 每段各存成一個單元時最多幾段
CUT_MAX_KEEP = 300       # 存成一個單元時最多保留幾段（找 30 秒的空白時，一支長影片會剪出很多段）


def cuts_of(v):
    """這個單元剪掉的中間段落：[[起, 訖], …]（影片本身的秒數，由前到後）。"""
    try:
        return [[int(a), int(b)] for a, b in json.loads(v['cuts'] or '[]')]
    except (ValueError, TypeError):
        return []


def can_cut(v):
    """能不能剪輯：系統裡的影片檔（含由雲端硬碟存入的）、YouTube 單支影片（整個清單、雲端硬碟的播放器控制不到時間）。"""
    return v['kind'] == 'file' or bool(youtube_id(v['url']))


def clip_cuts(cuts, t0, t1):
    """改了起訖時間後，剪掉的段落只留落在範圍裡的部分。"""
    out = [[max(a, t0), min(b, t1) if t1 else b] for a, b in cuts]
    return [[a, b] for a, b in out if b > a]


def segs_to_cut(segs, dur):
    """剪輯頁保留的段落 → (t0, t1, cuts)；從頭開始、播到最後的存 0（不限）。"""
    return (segs[0][0], 0 if segs[-1][1] >= dur else segs[-1][1],
            [[a[1], b[0]] for a, b in zip(segs, segs[1:]) if b[0] > a[1]])


def watermark_of(student, l=None):
    """影片浮水印：學生姓名＋學號（沒有學號用手機末 4 碼），轉傳或錄影時查得到是誰。"""
    name = student.display_name if hasattr(student, 'display_name') else ''
    no = (getattr(student, 'student_no', '') or (l['student_no'] if l else '') or '').strip()
    if not no:
        ph = re.sub(r'\D', '', (getattr(student, 'phone', '') or (l['phone'] if l else '') or ''))
        no = ('手機末四碼 ' + ph[-4:]) if len(ph) >= 4 else ''
    return f'{name} {no}'.strip()


def drive_id(url):
    m = re.search(r'drive\.google\.com/(?:file/(?:u/\d+/)?d/|(?:open|uc)\?(?:[^#]*&)?id=)([A-Za-z0-9_-]{20,})', url or '')
    return m.group(1) if m else None


# ---- 雲端硬碟影片存入系統（2026-12-24 使用者要求雲端硬碟的影片也能剪輯、試看、防複製、不受播放次數限制）----
# 雲端硬碟自己的播放器控制不到時間、會露出連結、太多人看會被 Google 暫停播放；所以貼硬碟連結時，
# 主機在背景把影片存一份到 instance/cloud_videos，完成後單元變成影片檔（kind='file'），剪輯、試看、浮水印都照影片檔的做法。
DRIVE_MAX_GB = 5          # 一支影片的上限
DISK_KEEP_GB = 6          # 主機至少保留的空間（資料庫、備份要用），不夠就不存入
_pull_lock, _pull_live = threading.Lock(), {}      # 一次只存一支；_pull_live：暫存檔名 → [已存, 總大小]


class PullError(Exception):
    pass


def _drive_open(url, start=0):
    """向雲端硬碟要影片檔（start＞0 從那裡接著下載）。網路只在這裡，檢查程式換掉它。"""
    from urllib.request import Request, urlopen
    rk = re.search(r'[?&]resourcekey=([\w-]+)', url)
    u = f'https://drive.usercontent.google.com/download?id={drive_id(url)}&export=download&confirm=t' + (f'&resourcekey={rk.group(1)}' if rk else '')
    h = {'User-Agent': 'Mozilla/5.0'}
    if start:
        h['Range'] = f'bytes={start}-'
    return urlopen(Request(u, headers=h), timeout=60)


def _drive_name(resp):
    from urllib.parse import unquote
    cd = resp.headers.get('Content-Disposition') or ''
    m = re.search(r"filename\*=UTF-8''([^;]+)", cd)
    if m:
        return os.path.basename(unquote(m.group(1)))[:200]
    m = re.search(r'filename="([^"]*)"', cd)
    if not m:
        return ''
    try:
        return os.path.basename(m.group(1).encode('latin-1').decode('utf-8'))[:200]
    except UnicodeError:
        return os.path.basename(m.group(1))[:200]


def _drive_save(url, tok):
    """把雲端硬碟的影片存成暫存檔 tok.part，回 (原始檔名, 大小)。中斷會從斷掉的地方接著下載。"""
    import shutil
    import time
    from urllib.error import HTTPError
    path = os.path.join(cloud_dir(), tok + '.part')
    share = '無法讀取影片：請將雲端硬碟的共用設為「知道連結的任何人」，並允許檢視者下載'
    name, total, fails = '', 0, 0
    while True:
        got = os.path.getsize(path) if os.path.exists(path) else 0
        try:
            with _drive_open(url, got) as resp:
                if 'text/html' in (resp.headers.get('Content-Type') or ''):
                    raise PullError('Google 暫時限制這支影片的下載次數，請於 24 小時後再試' if b'uota' in resp.read(200000) else share)
                if got and resp.status != 206:
                    got = 0
                name = _drive_name(resp) or name
                if os.path.splitext(name)[1].lower() not in CLOUD_EXT:
                    raise PullError(f'「{name}」不是可播放的影片檔，只接受 mp4、m4v、webm、mov')
                total = got + int(resp.headers.get('Content-Length') or 0)
                if total > DRIVE_MAX_GB << 30:
                    raise PullError(f'影片超過 {DRIVE_MAX_GB} GB，請先壓縮或分成幾支')
                if shutil.disk_usage(cloud_dir()).free - (total - got) < DISK_KEEP_GB << 30:
                    raise PullError('主機空間不足，無法存入這支影片')
                with open(path, 'ab' if got else 'wb') as f:
                    while True:
                        b = resp.read(1 << 20)
                        if not b:
                            break
                        f.write(b)
                        got += len(b)
                        _pull_live[tok] = [got, total]
                        if got > DRIVE_MAX_GB << 30:
                            raise PullError(f'影片超過 {DRIVE_MAX_GB} GB，請先壓縮或分成幾支')
            if got and got >= total:
                return name, got
        except HTTPError as e:
            if e.code == 416:      # 暫存檔對不上：重新下載
                os.remove(path)
            elif e.code in (401, 403, 404):
                raise PullError(share)
        except OSError:
            pass
        fails += 1
        if fails > 5:
            raise PullError('下載中斷，請按「重試」')
        time.sleep(min(30, 3 * fails))


def _drive_pull(vid, url, tok):
    path = os.path.join(cloud_dir(), tok + '.part')
    fname = err = ''
    try:
        with _pull_lock:
            if not q1_bg('SELECT 1 FROM cloud_videos WHERE id=? AND pull=?', (vid, 'ing:' + tok)):
                raise PullError('')      # 排隊時連結已被換掉
            name, size = _drive_save(url, tok)
        fname = tok + os.path.splitext(name)[1].lower()
        os.replace(path, os.path.join(cloud_dir(), fname))
        with Tx() as c:
            n = c.execute("UPDATE cloud_videos SET kind='file', file=?, size=?, fname=?, src=url, url='', pull='' WHERE id=? AND pull=?",
                          (fname, size, name, vid, 'ing:' + tok)).rowcount
        if not n:      # 存入途中連結已被換掉
            os.remove(os.path.join(cloud_dir(), fname))
    except Exception as e:
        err = str(e) if isinstance(e, PullError) else '存入失敗，請按「重試」'
        try:
            os.remove(path)
        except OSError:
            pass
        with Tx() as c:
            c.execute('UPDATE cloud_videos SET pull=? WHERE id=? AND pull=?', ('err:' + err, vid, 'ing:' + tok))
    finally:
        _pull_live.pop(tok, None)


def q1_bg(sql, args=()):
    """背景執行緒用的查詢（沒有網頁請求可以掛連線）。"""
    with Tx() as c:
        return c.execute(sql, args).fetchone()


def drive_pull_start(vid, url, tok=None):
    """開始在背景把這個單元的雲端硬碟影片存入系統（tok：網站重啟後接著存同一個暫存檔）。"""
    tok = tok or secrets.token_hex(12)
    _pull_live[tok] = [0, 0]
    with Tx() as c:
        c.execute('UPDATE cloud_videos SET pull=? WHERE id=?', ('ing:' + tok, vid))
    threading.Thread(target=_drive_pull, args=(vid, url, tok), daemon=True).start()


def pull_state(v):
    """存入狀態：None＝沒有；{'ing': True, 'text': …} 存入中；{'ing': False, 'text': 原因} 失敗。"""
    p = v['pull'] or ''
    if p.startswith('err:'):
        return dict(ing=False, text=p[4:])
    if not p.startswith('ing:'):
        return None
    got, total = _pull_live.get(p[4:], (0, 0))
    return dict(ing=True, text=f'{got * 100 // total}%（{total / 1048576:.0f} MB）' if total else '排隊中')


def drop_video_file(fname, vid):
    """單元不再使用的影片檔刪掉；同一個影片檔剪成好幾個單元時，還有別的單元在用就不能刪。"""
    if fname and not q1('SELECT 1 FROM cloud_videos WHERE file=? AND id<>?', (fname, vid)):
        try:
            os.remove(os.path.join(cloud_dir(), os.path.basename(fname)))
        except OSError:
            pass


@bp.before_app_request
def _resume_pulls():
    # 更新網站會中斷存入：重啟後第一次有人開網站時接著存
    if _.get('pulls_checked'):
        return
    _['pulls_checked'] = True
    for v in q("SELECT id, url, pull FROM cloud_videos WHERE pull LIKE 'ing:%'"):
        if v['pull'][4:] not in _pull_live:
            drive_pull_start(v['id'], v['url'], v['pull'][4:])


def embed_of(v):
    """影片的嵌入網址（YouTube、Google 雲端硬碟）；其他連結回 None（頁面改給「開啟影片」按鈕）。"""
    if v['kind'] != 'link':
        return None
    y = youtube_id(v['url'])
    if y:
        return f'https://www.youtube-nocookie.com/embed/{y}?rel=0&modestbranding=1'
    pl = youtube_list_id(v['url'])
    if pl:      # 整個播放清單放在同一個單元（例如修改單元時貼了清單連結）
        return f'https://www.youtube-nocookie.com/embed/videoseries?list={pl}&rel=0&modestbranding=1'
    d = drive_id(v['url'])
    if d:
        return f'https://drive.google.com/file/d/{d}/preview'
    return None


def _norm_name(t):
    return re.sub(r'[\s_\-．.・、，,()（）\[\]【】]+', '', (t or '')).lower()


def natural_key(text):
    """依字串裡的數字大小排序：「1-1(4-2)」排在「1-1(4-10)」前面。"""
    return [(0, int(t), '') if t.isdigit() else (1, 0, t.lower()) for t in re.split(r'(\d+)', text) if t]


def sort_series(c, ser_id):
    """一門雲端課程的單元依標題裡的數字自動排序（2026-12-21 使用者要求「改成默認自動排序」：
    新增、修改單元、匯入播放清單後都自動排）。只在每個單元標題都有數字時才排（沒有數字的標題排了沒有意義）；
    排序只對調順序、沿用原本那組單元編號（「第 8 回」這種跳號照留）。
    手動拖過順序的課程（cloud_series.manual）不重排，新單元接在最後；按「重新依標題排序」才恢復自動。"""
    if not ser_id or c.execute('SELECT 1 FROM cloud_series WHERE id=? AND manual=1', (ser_id,)).fetchone():
        return
    rows = [dict(r) for r in c.execute('SELECT id, ep, title FROM cloud_videos WHERE series_id=? ORDER BY ep, id', (ser_id,)).fetchall()]
    if len(rows) < 2 or not all(re.search(r'\d', r['title'] or '') for r in rows):
        return
    eps = sorted(r['ep'] or 0 for r in rows)
    rows.sort(key=lambda r: (natural_key(r['title'] or ''), r['ep'] or 0, r['id']))
    for n, r in zip(eps, rows):
        if r['ep'] != n:
            c.execute('UPDATE cloud_videos SET ep=? WHERE id=?', (n, r['id']))


def mark_manual(c, ser_id):
    """目前的單元順序和依標題排的不同＝手動排過，記在 cloud_series.manual；排回標題順序就恢復自動排序。"""
    t = [r['title'] or '' for r in c.execute('SELECT title FROM cloud_videos WHERE series_id=? AND (active=1 OR draft=1) ORDER BY ep, id', (ser_id,)).fetchall()]
    c.execute('UPDATE cloud_series SET manual=? WHERE id=?', (int(t != sorted(t, key=natural_key)), ser_id))


def dragged(ids, have):
    """拖曳後送來的編號順序：只收 have 裡有的；頁面開著時別人新增的（沒送來的）照原本順序接在最後。"""
    out = [x for x in dict.fromkeys(ids) if x in have]
    return out + [x for x in have if x not in out]


def guess_from_filename(name, subs=None):
    """依影片檔名判斷科目與第幾回（2026-12-16 使用者要求「依照檔名篩選」）。
    科目：檔名含哪個科目名稱（忽略空白、底線、大小寫，取最長的）；第幾回：「第3回／第3堂／EP3／Lesson 3／L03／#3」，
    沒有這些字樣時取科目名稱之後的第一個數字。回 (科目id或None, 第幾回或None, 標題)。"""
    stem = os.path.splitext(os.path.basename(name or ''))[0].strip()
    n = _norm_name(stem)
    best, rest = None, n
    for s in (subs if subs is not None else subjects(True)):
        k = _norm_name(s['name'])
        if k and k in n and (not best or len(k) > len(_norm_name(best['name']))):
            best = s
    if best:
        rest = n.replace(_norm_name(best['name']), ' ', 1)
    m = (re.search(r'第(\d{1,3})[回堂課集講]', stem) or re.search(r'(?:ep|lesson|lec|unit|part|l|#)(\d{1,3})(?!\d)', _norm_name(stem))
         or re.search(r'(?<!\d)(\d{1,3})(?!\d)', rest))
    ep = int(m.group(1)) if m and int(m.group(1)) > 0 else None
    title = re.sub(r'[_]+', ' ', stem).strip()[:100]
    return (best['id'] if best else None), ep, title


def video_search_text(v):
    """篩選用的文字：課程、老師、科目、第幾單元、標題、說明、原始檔名。"""
    return ' '.join(str(x) for x in (v.get('series') or '', v.get('teacher') or '', v.get('subject') or '', f"第{v.get('ep')}回",
                                     f"第{v.get('ep')}單元", v.get('title') or '', v.get('note') or '', v.get('fname') or '') if x).lower()


COVER_EXT = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp'}
COVER_MAX_MB = 5


def default_series(c, subject_id):
    """某科目「不分課程」的影片放的課程（課程名稱＝科目名稱），沒有就建一門。回課程 id。"""
    r = c.execute('SELECT name FROM subjects WHERE id=?', (subject_id,)).fetchone()
    name = r['name'] if r else '雲端課程'
    x = c.execute('SELECT id FROM cloud_series WHERE subject_id=? AND title=? ORDER BY id LIMIT 1', (subject_id, name)).fetchone()
    if x:
        return x['id']
    return c.execute('INSERT INTO cloud_series (subject_id, title, created_at, created_by) VALUES (?,?,?,?)',
                     (subject_id, name, now_str(), '系統')).lastrowid


def group_rank(grp, sgrp=''):
    """分類的先後：英文、日文、韓文…；自訂的分類（例如「多益」）跟著科目的分類排在它後面。"""
    o = {g: i for i, g in enumerate(SUBJECT_GROUP_ORDER)}
    return (o.get(grp, o.get(sgrp, len(o))), 0 if grp in o else 1, grp or '')


def course_level(title, level, subject, grp):
    """課程的程度，排序與篩選用，回 (順序, 顯示文字)：日文 發音→N5→…→N1、韓文 發音→1 級→…→6 級，先看課程名稱、
    再看程度標籤、最後看科目；英文沒有固定級數，照 F、B1、B2…，沒寫的排最後。"""
    if grp in ('日文', '韓文'):
        for t in (title, level, subject):
            t = t or ''
            if grp == '韓文' and '發音' not in t:
                m = re.search(r'[1-6]', t)
                if m:
                    return int(m.group()) * 10, m.group() + ' 級'
            lv = subject_level(dict(name=t, grp=grp))
            if lv:
                n = lv[1] // 10 * 10      # 初級一、初級二的先後由名稱裡的數字決定
                return n, '發音' if n == 0 else f'N{6 - n // 10}' if grp == '日文' else f'{n // 10} 級'
        return 999, ''
    return (level_tone(level) if level else 0) or 999, level or ''


def course_key(d):
    """課程排序（2026-12-24 使用者要求「同一種課程擺在一起，然後也要排序」）：分類 → 手動拖的順序（sort；0＝沒有排過，接在排過的後面）
    → 日韓文依級數，英文等其他依科目再依程度 → 名稱裡的數字（初級韓語1-1 在「韓語初級1級」後面、1-2 前面，字的先後寫法不同也排得對）→ 名稱 → 老師。"""
    t = d['title'] or ''
    lang = d.get('sgrp') in ('日文', '韓文')
    nums = re.findall(r'\d+', t.translate(str.maketrans('一二三四五六', '123456')) if lang else t)
    return (group_rank(d['cat'], d.get('sgrp') or ''), d.get('sort') or 10 ** 6, 0 if lang else d.get('ssort') or 0, d['rank'][0],
            [int(x) for x in nums], natural_key(t), d['teacher'] or '')


def teacher_key(name):
    """「Hiroshi」「Hiroshi老師」是同一位，篩選時算同一個。"""
    return re.sub(r'\s*老師$', '', (name or '').strip())


def cloud_series(active_only=True):
    """雲端課程（一門課＝一張封面卡片，底下是各單元影片）。回 dict 清單，含科目、分類、影片數。"""
    rows = q('SELECT cs.*, s.name subject, s.grp sgrp, s.sort ssort, '
             '(SELECT COUNT(*) FROM cloud_videos v WHERE v.series_id=cs.id' + (' AND v.active=1' if active_only else ' AND (v.active=1 OR v.draft=1)') + ') n '
             'FROM cloud_series cs LEFT JOIN subjects s ON s.id=cs.subject_id'
             + (' WHERE cs.active=1' if active_only else '') + ' ORDER BY cs.sort, s.sort, cs.id')
    out = []
    for r in rows:
        d = dict(r)
        d['cat'] = d['category'] or d['sgrp'] or '其他'
        d['rank'] = course_level(d['title'], d['level'], d['subject'], d['sgrp'])
        d['tkey'] = teacher_key(d['teacher'])
        out.append(d)
    return sorted(out, key=course_key)


def series_or_404(series_id, active_only=True):
    r = next((x for x in cloud_series(active_only) if x['id'] == series_id), None)
    if not r:
        abort(404)
    return r


def series_groups(series):
    """依分類分段；清單已經照 course_key 排好（同分類相鄰），照順序分開即可。"""
    out = []
    for x in series:
        if not out or out[-1]['cat'] != x['cat']:
            out.append(dict(cat=x['cat'], items=[]))
        out[-1]['items'].append(x)
    return out


def _save_cover(old_cover):
    """封面圖片（選填）：回 (檔名, 錯誤訊息)。"""
    up = request.files.get('cover')
    if request.form.get('drop_cover') and old_cover:
        _rm(os.path.join(cover_dir(), old_cover))
        old_cover = ''
    if not up or not up.filename:
        return old_cover, None
    ext = os.path.splitext(up.filename)[1].lower()
    if ext not in COVER_EXT:
        return old_cover, '封面圖片只接受 jpg、png、webp'
    data = up.read(COVER_MAX_MB * 1024 * 1024 + 1)
    if len(data) > COVER_MAX_MB * 1024 * 1024:
        return old_cover, f'封面圖片上限 {COVER_MAX_MB} MB'
    name = secrets.token_hex(10) + ext
    with open(os.path.join(cover_dir(), name), 'wb') as f:
        f.write(data)
    if old_cover:
        _rm(os.path.join(cover_dir(), old_cover))
    return name, None


def _rm(path):
    try:
        os.remove(path)
    except OSError:
        pass


def cover_dir():
    d = os.path.join(_['app'].instance_path, 'cloud_covers')
    os.makedirs(d, exist_ok=True)
    return d


def _send_cover(sr):
    from flask import send_file
    if not sr.get('cover'):
        abort(404)
    path = os.path.join(cover_dir(), os.path.basename(sr['cover']))
    if not os.path.exists(path):
        abort(404)
    return send_file(path, mimetype=COVER_EXT.get(os.path.splitext(path)[1].lower(), 'image/jpeg'), max_age=3600)


def cloud_cards(lid, day=None):
    """可看雲端課程的有效方案卡：[(card_row, 科目id集合, 雲端分類科目id或None)]。"""
    day = (day or today()).isoformat()
    smap = subject_map()
    out = []
    for r in q('SELECT cards.* FROM cards JOIN plans ON plans.id=cards.plan_id WHERE cards.learner_id=? AND cards.active=1 '
               'AND plans.can_cloud=1 AND cards.start_date<=? AND (cards.end_date IS NULL OR ' + CARD_UNTIL + '>=?) '
               'ORDER BY cards.end_date IS NULL, cards.end_date', (lid, day, day)):
        subs = {x['subject_id'] for x in q('SELECT subject_id FROM card_subjects WHERE card_id=? AND COALESCE(lent,0)=0', (r['id'],))}
        cloud_sub = next((sid for sid in subs if sid in smap and smap[sid]['grp'] == '雲端'), None)
        out.append((r, subs, cloud_sub))
    return out


# 免費試看（2026-12-21 使用者要求「看雲端影片前四分鐘不扣課，超過四分鐘跳出提示，確認之後扣」）：
# 還沒看過的 YouTube／影片檔單元可以直接播放前 FREE_PREVIEW_SEC 秒，播到那裡（或往後拖）先暫停並詢問，學生確定才扣堂。
# 試看由播放器（static/cloud_player.js）擋，懂電腦的人可以繞過，只擋一般學生。Google 雲端硬碟等其他連結照舊先按「開始觀看」。
FREE_PREVIEW_SEC = 240


def cloud_subjects_for(lid):
    """學員看得到哪些科目的雲端課程（科目id集合；None＝全部）。
    只列方案買的科目（2026-12-26 使用者要求「只買韓文 1、2 級，就只能看到韓文 1、2 級的影片」，取代 2026-12-16 的「全部學員都看得到」）：
    和選課、報到同一套範圍，日韓文含較低級數、英文多益方案含可互選的英文科目。
    方案含「雲端」分類科目的照舊全部都能看；只有贈送雲端課、方案沒有任何科目的學員也是全部（贈課不限科目，不擋下）。"""
    if any(cloud_sub for _r, _subs, cloud_sub in cloud_cards(lid)):
        return None
    allowed = subject_ids_of_learner(lid)
    if not allowed and any(c['gift_cloud_left'] for c in cards_of(lid) if c['state'] in ('on', 'makeup')):
        return None
    return allowed


def cloud_videos(subject_ids=None, active_only=True, series_id=None):
    rows = q("SELECT v.*, s.name subject, s.sort ssort, cs.title series, cs.teacher series_teacher, "
             "COALESCE(NULLIF(v.teacher, ''), cs.teacher, '') teacher FROM cloud_videos v "
             'LEFT JOIN subjects s ON s.id=v.subject_id LEFT JOIN cloud_series cs ON cs.id=v.series_id WHERE 1=1'
             + (' AND v.active=1 AND COALESCE(cs.active,1)=1' if active_only else '')
             + (' AND v.series_id=?' if series_id else '') + ' ORDER BY cs.sort, s.sort, cs.id, v.ep, v.id',
             (series_id,) if series_id else ())
    hs = {}
    for h in q('SELECT * FROM cloud_handouts ORDER BY id'):
        hs.setdefault(h['video_id'], []).append(dict(h))
    return [dict(r, handouts=hs.get(r['id'], [])) for r in rows if subject_ids is None or r['subject_id'] in subject_ids]


# 雲端課程一個單元扣幾堂：日文、韓文 2 堂（2026-12-21 使用者要求「日韓文看一個影片扣 2 堂」），其他 1 堂
CLOUD_COST_BY_GROUP = {'日文': 2, '韓文': 2}


def cloud_cost(video, c=None):
    """看這個單元要扣幾堂（依影片科目的分類）。"""
    sid = video['subject_id'] if video else None
    if not sid:
        return 1
    r = (c.execute('SELECT grp FROM subjects WHERE id=?', (sid,)).fetchone() if c else q1('SELECT grp FROM subjects WHERE id=?', (sid,)))
    return CLOUD_COST_BY_GROUP.get((r['grp'] if r else '') or '', 1)


def cloud_charge(c, lid, video, n=1):
    """看某一回要扣 n 堂時從哪裡扣（只算、不扣）。回 (parts, 錯誤訊息)；parts 是 [dict(kind, card_id, sid, n)]，照扣的順序，空的＝不扣堂。
    kind：gift 贈送雲端課（只能看雲端課程的堂數）、cloud 方案的「雲端」分類科目、plan 扣堂制方案、free 不限堂數（n＝0）。
    順序（2026-12-29 使用者要求「扣堂制的課可以拿去上雲端課，如果學生上雲端課就優先扣雲端的額度」）：
    ①雲端額度：贈送雲端課 → 方案的「雲端」分類科目（不管哪張方案先到期、方案有沒有勾「可看雲端課程」）
    ②雲端額度不夠的部分，才扣含影片那一科的扣堂制方案；一個單元 2 堂、雲端只剩 1 堂時兩邊各扣 1 堂
      （同一天使用者要求「雲端一堂實體一堂」）。報到（實體、線上）不會用到①。"""
    parts, rest = [], n
    if CLOUD_DEDUCT:
        d = today().isoformat()
        smap = subject_map()

        def near(r):      # 日韓文：同級方案的雲端額度先，再來最接近的較高級數；其餘（贈課不限科目）排最後，一樣近的先到期的先
            o = level_options(c, r['id'], video['subject_id'], smap)
            return o[0][0] if o else LEVEL_LAST
        for r in sorted(c.execute('SELECT id, COALESCE(gift_cloud,0) - COALESCE(gift_cloud_used,0) AS left FROM cards WHERE learner_id=? AND active=1 AND start_date<=? '
                                  'AND (end_date IS NULL OR ' + CARD_UNTIL + '>=?) ORDER BY end_date IS NULL, end_date', (lid, d, d)).fetchall(), key=near):
            k = min(rest, r['left'])
            if k > 0:
                parts.append(dict(kind='gift', card_id=r['id'], sid=video['subject_id'], n=k))
                rest -= k
        if not rest:
            return parts, None
        for r in sorted(c.execute("SELECT cards.id, cards.plan_name, cs.subject_id, cs.quota FROM cards JOIN card_subjects cs ON cs.card_id=cards.id "
                           "JOIN subjects s ON s.id=cs.subject_id WHERE cards.learner_id=? AND cards.active=1 AND s.grp='雲端' AND COALESCE(cs.lent,0)=0 "
                           'AND cards.start_date<=? AND (cards.end_date IS NULL OR ' + CARD_UNTIL + '>=?) ORDER BY cards.end_date IS NULL, cards.end_date',
                           (lid, d, d)).fetchall(), key=near):
            if r['quota'] is None or is_timed(r['plan_name']):
                return parts + [dict(kind='free', card_id=r['id'], sid=r['subject_id'], n=0)], None
            k = min(rest, pool_left(c, r['id'], r['subject_id']) or 0)
            if k > 0:
                parts.append(dict(kind='cloud', card_id=r['id'], sid=r['subject_id'], n=k))
                rest -= k
            if not rest:
                return parts, None
    for r, subs, _cloud_sub in cloud_cards(lid):
        sid = video['subject_id'] if video['subject_id'] in subs else None
        if not sid or subject_level(subject_map().get(sid)):      # 日韓文一律走下面的級數順序
            continue
        cs = c.execute('SELECT * FROM card_subjects WHERE card_id=? AND subject_id=?', (r['id'], sid)).fetchone()
        if not CLOUD_DEDUCT or cs['quota'] is None or is_timed(r['plan_name']):
            return parts + [dict(kind='free', card_id=r['id'], sid=sid, n=0)], None
        cid = pool_card(c, lid, today(), rest, [r['id']], sid)
        if cid:
            return parts + [dict(kind='plan', card_id=cid, sid=sid, n=rest)], None
    # 方案沒有勾「可看雲端課程」也能看方案買的科目：
    # 和實體報到同一套，從含影片那一科（或日韓文更高級數）的有效方案扣
    if video['subject_id']:
        cid, info = usable_card(c, lid, video['subject_id'], today(), rest, weekly=False)
        if cid:
            free = info is True or not CLOUD_DEDUCT
            return parts + [dict(kind='free' if free else 'plan', card_id=cid, sid=charge_subject(c, cid, video['subject_id'], rest), n=0 if free else rest)], None
        if '堂數不足' in info:
            return [], '堂數不足：方案的剩餘堂數已用完，請洽櫃台。'
    if parts:
        return [], f'堂數不足：雲端課額度剩 {n - rest} 堂，此單元需要 {n} 堂，請洽櫃台。'
    return [], '您的方案未包含這一科，無法觀看；如需觀看請洽櫃台。'


def cloud_source(lid, video):
    """現在開始看這個單元會扣哪裡（學生確認扣堂前顯示，和實際扣堂同一套 cloud_charge，只看不扣）。
    kind：cloud 雲端課額度、plan 扣堂制方案、mix 兩個以上的地方各扣一部分、free 不扣堂、none 不能扣（err 是原因）；
    n 共扣幾堂，parts 每個地方各扣幾堂（left 是扣之前剩幾堂），只有一個地方時 plan、left、level 直接看外層。"""
    c = conn()
    try:
        found, err = cloud_charge(c, lid, video, cloud_cost(video, c))
        if err:
            return dict(kind='none', plan='', left=0, err=err, level='', n=0, parts=[])
        parts = []
        for x in found:
            card = c.execute('SELECT * FROM cards WHERE id=?', (x['card_id'],)).fetchone()
            left = ((card['gift_cloud'] or 0) - (card['gift_cloud_used'] or 0) if x['kind'] == 'gift' else
                    None if x['kind'] == 'free' else pool_left(c, x['card_id'], x['sid']))
            parts.append(dict(kind='cloud' if x['kind'] == 'gift' else x['kind'], plan=card['plan_name'], left=left, n=x['n'],
                              level=level_note(c, video['subject_id'], x['sid']) if x['kind'] == 'plan' else ''))
        paid = [x for x in parts if x['n']]
        top = (paid or parts)[0]
        return dict(top, kind='mix' if len(paid) > 1 else top['kind'], n=sum(x['n'] for x in paid), parts=paid, err='')
    finally:
        c.close()


# 扣堂後可以看幾小時，過了要重看就再扣一次（2026-12-23 使用者要求；原本是扣一次永久重看）
CLOUD_HOURS = 48
# 影片檔播到一半剛好到期：檔案再多給幾小時，才不會看到一半斷掉（頁面照樣顯示已到期）
CLOUD_FILE_GRACE = 6


def cloud_until():
    return (datetime.now(TW) + timedelta(hours=CLOUD_HOURS)).strftime('%Y-%m-%d %H:%M')


def view_active(r, grace=0):
    """這筆觀看紀錄現在還能不能看：沒扣堂的（不限堂數的科目）不限時間，扣過堂的看 until。"""
    return bool(r) and (not r['until'] or r['until'] >= (datetime.now(TW) - timedelta(hours=grace)).strftime('%Y-%m-%d %H:%M'))


def cloud_watch(lid, video):
    """開始看某一回：扣堂後 CLOUD_HOURS 小時內重看不再扣，過了再看就再扣一次。回 (ok, 訊息)。"""
    with Tx() as c:
        old = c.execute('SELECT * FROM cloud_views WHERE learner_id=? AND video_id=?', (lid, video['id'])).fetchone()
        if view_active(old):
            return True, ''
        n = cloud_cost(video, c)
        parts, err = cloud_charge(c, lid, video, n)
        if err:
            return False, err
        said = []
        for x in parts:
            if not x['n']:
                continue
            k, gift_n, lv = x['n'], 0, ''
            if x['kind'] == 'gift':
                c.execute('UPDATE cards SET gift_cloud_used=COALESCE(gift_cloud_used,0)+? WHERE id=?', (k, x['card_id']))
            else:
                gift_n = charge(c, x['card_id'], x['sid'], k)
                lv = level_note(c, video['subject_id'], x['sid']) if x['kind'] == 'plan' else ''
            plan = c.execute('SELECT plan_name FROM cards WHERE id=?', (x['card_id'],)).fetchone()['plan_name']      # 寫清楚扣的是哪一個方案
            said.append(f'「{plan}」' + (f'使用雲端課額度 {k} 堂' if x['kind'] != 'plan' else
                                       f'扣 {k} 堂贈課' if gift_n >= k else f'扣 {k} 堂（含贈課 {gift_n} 堂）' if gift_n else f'扣 {k} 堂') + (f'，{lv}' if lv else ''))
        how, total = '；'.join(said), sum(x['n'] for x in parts)
        until = cloud_until() if total else ''
        vals = (parts[0]['card_id'], parts[0]['sid'], (2 if parts[0]['kind'] == 'gift' else 1) if total else 0, now_str(), total, until, how)
        if old:     # 一人一回一筆，記最近一次；每次扣堂都另外寫在學員紀錄
            c.execute('UPDATE cloud_views SET card_id=?, subject_id=?, counted=?, at=?, n=?, until=?, how=? WHERE id=?', (*vals, old['id']))
        else:
            c.execute('INSERT INTO cloud_views (card_id, subject_id, counted, at, n, until, how, learner_id, video_id) VALUES (?,?,?,?,?,?,?,?,?)',
                      (*vals, lid, video['id']))
        log(c, lid, '雲端課程', f"{'重看' if old else '觀看'}「{video['subject']} 第 {video['ep']} 回 {video['title']}」" + (f'（{how}）' if how else ''), by='學生')
    return True, f'已{how}，{until[5:].replace("-", "/")} 前可重複觀看' if how else ''


def _rm_handout_files(names):
    for f in names:
        try:
            os.remove(os.path.join(unit_dir(), os.path.basename(f)))
        except OSError:
            pass


def _new_handouts(fm):
    """這次送出的講義，可以一次多份：上傳的檔案＋從講義庫勾選的（存在 class_files，檔案種類與上限同課程單元講義）。
    回 [(檔名, 原始檔名, 大小)…]；有一份不合格就全部不收，回 None（已 flash 是哪一份、什麼原因）。"""
    out, err = [], ''
    for up in request.files.getlist('handout'):
        if not up.filename:
            continue
        name = os.path.basename(up.filename)[-120:]
        ext = os.path.splitext(name)[1].lower()
        if ext not in UNIT_EXT:
            err = f'「{name}」無法上傳：講義檔僅接受 ' + '、'.join(e[1:] for e in UNIT_EXT)
            break
        new = secrets.token_hex(12) + ext
        path = os.path.join(unit_dir(), new)
        up.save(path)
        out.append((new, name, os.path.getsize(path)))
        if out[-1][2] > UNIT_MAX_MB * 1024 * 1024:
            err = f'「{name}」無法上傳：講義檔超過 {UNIT_MAX_MB} MB'
            break
    for key in [] if err else [k for k in fm.getlist('handout_pick') if k]:
        got = _copy_library_handout(key)
        if not got:
            err = '找不到選擇的講義，請重新選擇'
            break
        out.append(got)
    if err:
        _rm_handout_files(f for f, _n, _s in out)
        flash(err, 'warn')
        return None
    return out


def _add_handouts(c, vid, new):
    """把講義加進單元；同一單元已有相同檔名的視為更新版，取代舊的那份。回要刪掉的舊檔（交易完成後再刪）。"""
    gone = []
    for f, name, size in new:
        for r in c.execute('SELECT id, file FROM cloud_handouts WHERE video_id=? AND name=?', (vid, name)).fetchall():
            gone.append(r['file'])
            c.execute('DELETE FROM cloud_handouts WHERE id=?', (r['id'],))
        c.execute('INSERT INTO cloud_handouts (video_id, file, name, size, created_at, created_by) VALUES (?,?,?,?,?,?)',
                  (vid, f, name, size, now_str(), who()))
    return gone


def _drop_handouts(c, vid, ids):
    """移除單元裡勾選的講義。回要刪掉的檔案。"""
    gone = []
    for hid in ids:
        r = c.execute('SELECT file FROM cloud_handouts WHERE id=? AND video_id=?', (hid, vid)).fetchone()
        if r:
            gone.append(r['file'])
            c.execute('DELETE FROM cloud_handouts WHERE id=?', (hid,))
    return gone


def _ext_label(*names):
    """講義卡片上的檔案種類：PDF、DOCX…；檔名看不出來時用存檔的副檔名。"""
    return next((e[1:].upper() for e in (os.path.splitext(n or '')[1] for n in names) if e), '檔案')


def handout_library():
    """講義庫：老師在課程單元上傳的講義＋雲端課程各單元的講義（2026-12-17 使用者要求「新增雲端影片時，
    講義可以選之前相關科目或老師上傳過的講義」，工作人員也可以下載）。
    和課程卡片同一套排序，同一門課的放在一起，課程內依單元、上課日期、檔名排（2026-12-24 使用者要求自動排序）。"""
    out = []
    for r in q("SELECT u.id, u.title, u.file, u.file_name, u.day, u.created_at, c.id cid, c.name course, c.level, c.subject_id, "
               "s.name subject, s.grp sgrp, s.sort ssort, t.name teacher "
               "FROM course_units u JOIN courses c ON c.id=u.course_id LEFT JOIN teachers t ON t.id=c.teacher_id "
               "LEFT JOIN subjects s ON s.id=c.subject_id WHERE u.active=1 AND u.file<>''"):
        out.append(dict(key=f"u{r['id']}", name=r['file_name'] or r['title'], subject_id=r['subject_id'], teacher=r['teacher'] or '',
                        src=f"{r['course']}{'・' + r['day'] if r['day'] else ''}・{r['title']}", at=(r['created_at'] or '')[:10],
                        gid=f"c{r['cid']}", kind='課程', title=r['course'], cat=r['sgrp'] or '其他', sgrp=r['sgrp'], ssort=r['ssort'],
                        rank=course_level(r['course'], r['level'], r['subject'], r['sgrp']), pos=(0, r['day'] or ''),
                        part='・'.join(x for x in (r['day'], r['title']) if x),
                        ext=_ext_label(r['file'], r['file_name']), url=url_for('cls.unit_file_staff', uid=r['id'])))
    series = {x['id']: x for x in cloud_series(active_only=False)}
    for r in q("SELECT h.id, h.video_id, h.name, h.file, h.created_at, v.ep, v.title vtitle, v.subject_id, v.series_id, "
               "COALESCE(v.teacher, '') teacher FROM cloud_handouts h JOIN cloud_videos v ON v.id=h.video_id"):
        x = series.get(r['series_id']) or dict(title='', cat='其他', sgrp='', ssort=0, sort=0, rank=(999, ''), teacher='')
        out.append(dict(key=f"h{r['id']}", name=r['name'], subject_id=r['subject_id'], teacher=r['teacher'] or x['teacher'] or '',
                        src=f"雲端課程「{x['title']}」第 {r['ep']} 單元", at=(r['created_at'] or '')[:10],
                        gid=f"s{r['series_id'] or 0}", kind='雲端課程', title=x['title'], cat=x['cat'], sgrp=x['sgrp'], ssort=x['ssort'], sort=x['sort'],
                        rank=x['rank'], pos=(r['ep'] or 0, ''), gteacher=x['teacher'] or '',
                        part=f"第 {r['ep']} 單元" + (f"・{r['vtitle']}" if r['vtitle'] else ''),
                        ext=_ext_label(r['file'], r['name']), url=url_for('cls.cloud_handout_staff', vid=r['video_id'], hid=r['id'])))
    for h in out:
        h.setdefault('gteacher', h['teacher'])
        h['tkey'] = teacher_key(h['teacher'])
    out.sort(key=lambda h: (course_key(dict(h, teacher=h['gteacher'])), h['gid'], h['pos'], natural_key(h['name'] or '')))
    return out


def library_groups(library):
    """講義庫分段：分類 → 課程 → 講義（清單已經排好，照順序分開）。"""
    out = []
    for h in library:
        if not out or out[-1]['cat'] != h['cat']:
            out.append(dict(cat=h['cat'], n=0, courses=[]))
        g = out[-1]
        if not g['courses'] or g['courses'][-1]['gid'] != h['gid']:
            g['courses'].append(dict(gid=h['gid'], title=h['title'], kind=h['kind'], teacher=h['gteacher'], items=[]))
        g['courses'][-1]['items'].append(h)
        g['n'] += 1
    return out


def filter_options(rows):
    """篩選選單的選項（只列清單裡真的有的）：分類、程度照排序的先後，老師照名稱。"""
    lv = {}
    for x in rows:
        if x['rank'][1]:
            lv.setdefault((group_rank(x['cat'], x.get('sgrp') or ''), x['rank'][0], x['rank'][1]), (x['cat'], x['rank'][1]))
    return dict(cats=list(dict.fromkeys(x['cat'] for x in rows)), teachers=sorted({x['tkey'] for x in rows if x['tkey']}),
                levels=[lv[k] for k in sorted(lv)])


def _copy_library_handout(key):
    """從講義庫選的講義複製一份給這個單元（各自一份，原本那份下架或刪除不受影響）。回 (檔名, 原始檔名, 大小) 或 None。"""
    import shutil
    m = re.fullmatch(r'([uh])(\d+)', key or '')
    if not m:
        return None
    if m.group(1) == 'u':
        r = q1("SELECT file, file_name name FROM course_units WHERE id=? AND file<>''", (int(m.group(2)),))
    else:
        r = q1("SELECT file, name FROM cloud_handouts WHERE id=?", (int(m.group(2)),))
    if not r:
        return None
    src = os.path.join(unit_dir(), os.path.basename(r['file']))
    if not os.path.exists(src):
        return None
    new = secrets.token_hex(12) + os.path.splitext(r['file'])[1].lower()
    shutil.copyfile(src, os.path.join(unit_dir(), new))
    return new, r['name'], os.path.getsize(src)


def _handout_or_404(v, hid):
    """單元裡的某一份講義；沒指定（以前的連結）就是第一份。"""
    h = next((x for x in v['handouts'] if hid is None or x['id'] == hid), None)
    return h or abort(404)


def _send_handout(h):
    return _send_unit(dict(file=h['file'], file_name=h['name']))


@bp.route('/admin/classes/cloud', methods=['GET', 'POST'])
@staff_only
def cloud_admin():
    if request.method == 'POST':
        if request.headers.get('X-Drop') == '1':
            # 拖曳上傳：頁面用 fetch 送出，回 JSON（訊息照一般送出的提示）
            session.pop('_flashes', None)
            _cloud_admin_post()
            fl = session.pop('_flashes', [])
            return jsonify(ok=not any(c == 'warn' for c, _m in fl), msg='；'.join(m for _c, m in fl))
        return _cloud_admin_post()
    series = cloud_series(active_only=False)
    cur = request.args.get('series', type=int)
    cur = next((x for x in series if x['id'] == cur), None)
    if cur:
        maybe_sync_playlists([cur])
    lib = request.args.get('tab') == 'lib' and not cur        # 「講義庫」分頁
    vids = cloud_videos(None, active_only=False, series_id=cur['id'] if cur else None)
    views = {r['video_id']: r['n'] for r in q('SELECT video_id, COUNT(*) n FROM cloud_views GROUP BY video_id')}
    # 自己下架的不列在主要清單，收在最下面「已下架」可以找回（2026-12-30 使用者要求「後台下架的影片直接消失」）；
    # 「尚未上架」（draft）是還沒處理完的，照舊列在清單裡
    vids_off = [v for v in vids if not v['active'] and not v['draft']] if cur else []
    if cur:
        vids = [v for v in vids if v['active'] or v['draft']]
    live, series_off = [x for x in series if x['active']], [x for x in series if not x['active']]
    nxt = {}
    for v in cloud_videos(None, active_only=False):
        if v['series_id']:
            nxt[v['series_id']] = max(nxt.get(v['series_id'], 0), v['ep'] or 0)
    cats = sorted({x['category'] for x in series if x['category']} | set(SUBJECT_GROUP_ORDER))
    library = handout_library()
    return render_template('classes/cloud_admin.html', vids=vids, views=views, subjects=subjects(True), series=series, cur=cur,
                           vids_off=vids_off, live=live, series_off=series_off, groups=series_groups(live), cats=cats, nxt=nxt, cover_max=COVER_MAX_MB,
                           library=library, lib=lib, lib_groups=library_groups(library), opts=filter_options(library if lib else live), teacher_names=[t['name'] for t in teachers(True)],
                           embed_of=embed_of, tc=fmt_tc, can_cut=can_cut, cuts_of=cuts_of, pull_state=pull_state, drive_id=drive_id, hours=CLOUD_HOURS, max_mb=CLOUD_MAX_MB, exts=', '.join(CLOUD_EXT), search_text=video_search_text,
                           unit_exts=', '.join(UNIT_EXT), unit_max=UNIT_MAX_MB)


SERIES_FIELDS = ('title', 'subject_id', 'teacher', 'level', 'category', 'note', 'sort')      # 課程（cloud_series）的欄位


def _toggle_to(fm, old):
    """上架／下架要變成哪一個：表單的 to（連按兩次也不會變回來），沒帶就是和目前相反。"""
    return int(fm['to'] == '1') if fm.get('to') in ('0', '1') else 1 - int(old['active'] or 0)


def _cloud_admin_post():
    fm = request.form
    act = fm.get('action')
    # 「新增影片或課程」（2026-12-23 使用者要求播放清單與影片合成一個貼上區，最前面先選類型）：
    # ptype＝list 播放清單、video 單支影片、none 只建立課程；series_id=new 同時建立新課程（課程欄位是 s_ 開頭）
    ptype = fm.get('ptype', '') if act == 'add' else ''
    new_ser = act == 'add' and (ptype == 'none' or fm.get('series_id') == 'new')
    if ptype == 'list' and not youtube_list_id(fm.get('url')):
        flash('這不是 YouTube 播放清單的連結；單支影片請選「單支影片連結」', 'warn')
        return redirect(url_for('cls.cloud_admin', series=fm.get('series_id', type=int) or ''))
    if new_ser and (ptype in ('list', 'none') or (youtube_list_id(fm.get('url')) and ptype != 'video')):
        # 建立課程（並匯入播放清單）：走原本的新增課程，讀不到清單就不建立空課程
        fm = fm.copy()
        for k in SERIES_FIELDS:
            fm[k] = fm.get('s_' + k, '')
        fm['playlist'] = fm.get('url', '') if ptype != 'none' else ''
        act, new_ser = 'series_add', False
    if act in ('add', 'edit'):
        vid = fm.get('id', type=int)
        old = q1('SELECT * FROM cloud_videos WHERE id=?', (vid,)) if act == 'edit' else None
        if act == 'edit' and not old:
            abort(404)
        sid, ep = fm.get('subject_id', type=int), fm.get('ep', type=int)
        ser_id = fm.get('series_id', type=int)
        draft = act == 'add' and fm.get('draft') == '1'     # 先不上架：剪輯完再上架（2026-12-23 使用者要求）
        ser = q1('SELECT * FROM cloud_series WHERE id=?', (ser_id,)) if ser_id else None
        if ser:
            sid = ser['subject_id']     # 選了課程：科目跟著課程
        title, note, url = fm.get('title', '').strip()[:100], fm.get('note', '').strip()[:300], fm.get('url', '').strip()[:500]
        vteacher = fm.get('teacher', '').strip()[:40]
        if ser and vteacher == (ser['teacher'] or ''):
            vteacher = ''      # 和課程的老師一樣就不另存
        s_title = fm.get('s_title', '').strip()[:60]
        if new_ser:
            sid, ep = fm.get('s_subject_id', type=int), ep or 1
            if not s_title or not sid or not q1('SELECT 1 FROM subjects WHERE id=?', (sid,)):
                flash('請填寫課程名稱並選擇扣堂科目', 'warn')
                return redirect(url_for('cls.cloud_admin'))
        up = request.files.get('file')
        if ptype == 'video' and youtube_list_id(url):
            if not youtube_id(url):
                flash('這是播放清單的連結；請選「YouTube 播放清單」', 'warn')
                return redirect(url_for('cls.cloud_admin', series=ser_id or ''))
            url = f'https://www.youtube.com/watch?v={youtube_id(url)}'     # 選了單支影片：只要這一支，不帶清單
        if act == 'add' and not (up and up.filename) and youtube_list_id(url):
            return _cloud_add_playlist(fm, ser, sid, ep, url, note, vteacher)
        orig = (old['fname'] or '') if old else ''
        if up and up.filename:
            # 依檔名自動帶科目、第幾回、標題（工作人員有選、有填的優先）
            orig = os.path.basename(up.filename)[:200]
            g_sid, g_ep, g_title = guess_from_filename(orig)
            sid, ep, title = sid or g_sid, ep or g_ep, title or g_title
            if sid and not ep and not old:
                ep = (q1('SELECT MAX(ep) m FROM cloud_videos WHERE ' + ('series_id=?' if ser else 'subject_id=?'),
                         (ser['id'] if ser else sid,))['m'] or 0) + 1
        if sid and not ep and not old:
            # 沒填第幾單元：接在這門課（或這一科）最後一個單元後面
            ep = (q1('SELECT MAX(ep) m FROM cloud_videos WHERE ' + ('series_id=?' if ser else 'subject_id=?'),
                     (ser['id'] if ser else sid,))['m'] or 0) + 1
        if not sid or not ep or ep < 1:
            flash('無法由檔名判斷科目或第幾單元，請選擇課程並填寫第幾單元' if up and up.filename else '請選擇課程並填寫第幾單元', 'warn')
            return redirect(url_for('cls.cloud_admin', series=ser_id or ''))
        # 只播影片的一段：先檢查時間，再存檔案
        t0, t1 = parse_tc(fm.get('t0')), parse_tc(fm.get('t1'))
        is_file = bool(up and up.filename) or (not url and old and old['kind'] == 'file')
        bad = ('開始、結束時間請寫成 5:23 或 1:05:23 這種格式' if t0 is None or t1 is None else
               '結束時間須晚於開始時間' if t1 and t1 <= t0 else
               '這是雲端硬碟資料夾的連結，請改貼單一影片的連結' if re.search(r'drive\.google\.com/.*folders/', url) else
               '只有 YouTube 單支影片與 Google 雲端硬碟的影片能設定開始、結束時間' if (t0 or t1) and not is_file and not youtube_id(url) and not drive_id(url) else '')
        if bad:
            flash(bad, 'warn')
            return redirect(url_for('cls.cloud_admin', series=ser_id or ''))
        kind, fname, size = (old['kind'], old['file'], old['size']) if old else ('link', '', 0)
        if up and up.filename:
            ext = os.path.splitext(up.filename)[1].lower()
            if ext not in CLOUD_EXT:
                flash('影片檔只接受 mp4、m4v、webm、mov', 'warn')
                return redirect(url_for('cls.cloud_admin'))
            fname = secrets.token_hex(12) + ext
            path = os.path.join(cloud_dir(), fname)
            up.save(path)
            size = os.path.getsize(path)
            kind = 'file'
        elif url:
            if not re.match(r'^https://', url):
                flash('影片連結須以 https:// 開頭', 'warn')
                return redirect(url_for('cls.cloud_admin'))
            kind = 'link'
        elif not old:
            flash('請貼上影片連結', 'warn')
            return redirect(url_for('cls.cloud_admin'))
        new = _new_handouts(fm)
        if new is None:
            return redirect(url_for('cls.cloud_admin', series=ser_id or ''))
        cover, err = _save_cover('') if new_ser else ('', None)
        if err:
            flash(err, 'warn')
            return redirect(url_for('cls.cloud_admin'))
        with Tx() as c:
            if new_ser:
                ser_id = _insert_series(c, (sid, s_title, fm.get('s_teacher', '').strip()[:40], fm.get('s_level', '').strip()[:20],
                                            fm.get('s_category', '').strip()[:30], cover, fm.get('s_note', '').strip()[:300],
                                            fm.get('s_sort', type=int) or 0))
            elif not ser:
                ser_id = old['series_id'] if old and old['series_id'] and old['subject_id'] == sid else default_series(c, sid)
            if old:
                c.execute('UPDATE cloud_videos SET subject_id=?, ep=?, title=?, note=?, kind=?, url=?, file=?, size=?, fname=?, series_id=?, teacher=? WHERE id=?',
                          (sid, ep, title, note, kind, url if kind == 'link' else '', fname if kind == 'file' else '', size,
                           orig if kind == 'file' else '', ser_id, vteacher, vid))
            else:
                vid = c.execute('INSERT INTO cloud_videos (subject_id, ep, title, note, kind, url, file, size, fname, series_id, teacher, created_at, created_by) '
                          'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', (sid, ep, title, note, kind, url if kind == 'link' else '',
                                                                     fname if kind == 'file' else '', size,
                                                                     orig if kind == 'file' else '', ser_id, vteacher, now_str(), who())).lastrowid
                if draft:
                    c.execute('UPDATE cloud_videos SET active=0, draft=1 WHERE id=?', (vid,))
            # 剪輯頁剪掉的段落：影片沒換就保留（只留在新起訖範圍內的），換了影片就清掉
            vkey = lambda u: youtube_id(u) or drive_id(u)
            same = old and kind == old['kind'] and (fname == old['file'] if kind == 'file' else vkey(url) and vkey(url) == vkey(old['url']))
            if old and not same:
                c.execute("UPDATE cloud_videos SET pull='', src='' WHERE id=?", (vid,))
            cuts = clip_cuts(cuts_of(old), t0, t1) if same else []
            c.execute('UPDATE cloud_videos SET t0=?, t1=?, cuts=? WHERE id=?', (t0, t1, json.dumps(cuts) if cuts else '', vid))
            gone = _drop_handouts(c, vid, fm.getlist('drop_handout', type=int)) + _add_handouts(c, vid, new)
            sort_series(c, ser_id)
            if old and old['series_id'] and old['series_id'] != ser_id:
                sort_series(c, old['series_id'])
        _rm_handout_files(gone)
        if old and not same:
            drop_video_file(old['file'], vid)
        pulling = kind == 'link' and drive_id(url) and not same
        if pulling:
            drive_pull_start(vid, url)
        admin.log_action('排課系統：雲端課程' + ('修改' if old else '新增'), f'課程 {ser_id} 科目 {sid} 第 {ep} 單元 {title}')
        if pulling:
            flash('已儲存，正在將雲端硬碟的影片存入系統，進度顯示在單元旁；' + ('完成後請按「剪輯」，再上架' if draft else '完成後學生即可觀看，也可以剪輯'), 'ok')
            return redirect(url_for('cls.cloud_admin', series=ser_id) + f'#u{vid}')
        if draft:
            flash('已新增，尚未上架，學生看不到。剪輯完成後請按「儲存並上架」', 'ok')
            if can_cut(_video_or_404(vid, active_only=False)):
                return redirect(url_for('cls.cloud_cut', vid=vid))
            return redirect(url_for('cls.cloud_admin', series=ser_id) + f'#u{vid}')
        flash('已儲存', 'ok')
        return redirect(url_for('cls.cloud_admin', series=ser_id))
    elif act in ('series_add', 'series_edit'):
        old = q1('SELECT * FROM cloud_series WHERE id=?', (fm.get('id', type=int),)) if act == 'series_edit' else None
        if act == 'series_edit' and not old:
            abort(404)
        sid, title = fm.get('subject_id', type=int), fm.get('title', '').strip()[:60]
        # 建立課程時可以直接貼 YouTube 播放清單（2026-12-21 使用者要求「在新增課程這邊就可以貼連結」）：
        # 先讀清單，讀不到就不建立空課程；課程名稱留空時用清單名稱
        purl, plist = fm.get('playlist', '').strip(), None
        if purl:
            if not youtube_list_id(purl):
                flash('「YouTube 播放清單連結」需為含 list= 的播放清單網址，例如 https://www.youtube.com/playlist?list=…', 'warn')
                return redirect(url_for('cls.cloud_admin', series=old['id'] if old else ''))
            if not sid or not q1('SELECT 1 FROM subjects WHERE id=?', (sid,)):
                flash('請選擇扣堂科目', 'warn')
                return redirect(url_for('cls.cloud_admin', series=old['id'] if old else ''))
            try:
                plist = youtube_playlist(youtube_list_id(purl))
            except PlaylistError as e:
                flash(str(e), 'warn')
                return redirect(url_for('cls.cloud_admin', series=old['id'] if old else ''))
            if not plist[1]:
                flash('這個播放清單裡沒有學生能播放的影片：請到 YouTube 把清單裡的影片設成「不公開」（設成「私人」的影片別人看不到），再貼一次', 'warn')
                return redirect(url_for('cls.cloud_admin', series=old['id'] if old else ''))
            title = title or (plist[0] or '').strip()[:60]
        if not sid or not q1('SELECT 1 FROM subjects WHERE id=?', (sid,)) or not title:
            flash('請填寫課程名稱並選擇扣堂科目', 'warn')
            return redirect(url_for('cls.cloud_admin', series=old['id'] if old else ''))
        cover, err = _save_cover(old['cover'] if old else '')
        if err:
            flash(err, 'warn')
            return redirect(url_for('cls.cloud_admin', series=old['id'] if old else ''))
        vals = (sid, title, fm.get('teacher', '').strip()[:40], fm.get('level', '').strip()[:20], fm.get('category', '').strip()[:30],
                cover, fm.get('note', '').strip()[:300], fm.get('sort', type=int) or 0)
        with Tx() as c:
            if old:
                c.execute('UPDATE cloud_series SET subject_id=?, title=?, teacher=?, level=?, category=?, cover=?, note=?, sort=? WHERE id=?', (*vals, old['id']))
                c.execute('UPDATE cloud_videos SET subject_id=? WHERE series_id=?', (sid, old['id']))   # 換扣堂科目：單元一起換
                ser_id = old['id']
            else:
                ser_id = _insert_series(c, vals)
        admin.log_action('排課系統：雲端課程' + ('修改課程' if old else '新增課程'), f'{ser_id} {title}')
        if plist:
            flash('已儲存課程' if old else f'已新增課程「{title}」', 'ok')
            return _cloud_add_playlist(fm, {'id': ser_id}, sid, None, purl, '', '', pre=plist)
        flash('已儲存課程' if old else '已新增課程，請接著上架各單元影片', 'ok')
        return redirect(url_for('cls.cloud_admin', series=ser_id))
    elif act == 'series_toggle':
        ser_id = fm.get('id', type=int)
        old = q1('SELECT title, active FROM cloud_series WHERE id=?', (ser_id,))
        if not old:
            abort(404)
        on = _toggle_to(fm, old)
        with Tx() as c:
            c.execute('UPDATE cloud_series SET active=? WHERE id=?', (on, ser_id))
        admin.log_action('排課系統：雲端課程（課程）上架／下架', f"{ser_id} {'上架' if on else '下架'}")
        if not on:
            flash(f"「{old['title']}」已下架，可在最下面的「已下架的課程」重新上架", 'ok')
            return redirect(url_for('cls.cloud_admin'))
        flash(f"「{old['title']}」已重新上架", 'ok')
        return redirect(url_for('cls.cloud_admin', series=ser_id))
    elif act == 'handout':
        # 拖曳講義到某個單元、或按「加入講義」：只加講義，不影響原有的（2026-12-17 工作人員反映「後續新增講義要快速簡單」）
        old = q1('SELECT * FROM cloud_videos WHERE id=?', (fm.get('id', type=int),))
        if not old:
            abort(404)
        new = _new_handouts(fm)
        if new is None:
            return redirect(url_for('cls.cloud_admin', series=old['series_id']))
        if not new:
            flash('請選擇講義檔案', 'warn')
            return redirect(url_for('cls.cloud_admin', series=old['series_id']))
        with Tx() as c:
            gone = _add_handouts(c, old['id'], new)
        _rm_handout_files(gone)
        names = '、'.join(n for _f, n, _s in new)
        admin.log_action('排課系統：雲端課程講義', f"單元 {old['id']} {names}")
        flash(f"已加入第 {old['ep']} 單元的講義「{names}」", 'ok')
        return redirect(url_for('cls.cloud_admin', series=old['series_id']))
    elif act == 'series_order':
        # 課程卡片拖曳排序：同一個分類裡的順序，學生端的錄影課也照這個順序；auto=1 恢復自動排序
        every = cloud_series(active_only=False)
        ids = fm.getlist('ids', type=int)
        cat = next((x['cat'] for x in every if ids and x['id'] == ids[0]), None)
        if cat is None:
            abort(404)
        ids = dragged(ids, [x['id'] for x in every if x['cat'] == cat])
        auto = fm.get('auto') == '1'
        with Tx() as c:
            for n, i in enumerate(ids, 1):
                c.execute('UPDATE cloud_series SET sort=? WHERE id=?', (0 if auto else n, i))
        admin.log_action('排課系統：雲端課程排序', f"{cat} {'恢復自動排序' if auto else '手動排序'}")
        flash(f'「{cat}」已恢復自動排序' if auto else '已儲存順序', 'ok')
        return redirect(url_for('cls.cloud_admin'))
    elif act in ('move', 'sort_title', 'order'):
        # 單元排序（2026-12-21 使用者反映播放清單匯入後順序是 4-3、4-1、4-4、4-2）：
        # 上移／下移一個單元，或依標題裡的數字自動排序；排完整門課重新編號 1、2、3…
        ser_id = fm.get('series_id', type=int)
        if not ser_id or not q1('SELECT id FROM cloud_series WHERE id=?', (ser_id,)):
            abort(404)
        rows = [dict(r) for r in q('SELECT id, ep, title, (active=0 AND COALESCE(draft,0)=0) off FROM cloud_videos WHERE series_id=? ORDER BY ep, id', (ser_id,))]
        if act != 'sort_title':
            rows.sort(key=lambda r: r['off'])       # 已下架的不在畫面上，不佔位置：排在最後，看得到的單元編號才會連續
        if act == 'sort_title':
            rows.sort(key=lambda r: (natural_key(r['title'] or ''), r['ep'] or 0, r['id']))
        elif act == 'order':        # 直接拖曳單元（2026-12-30 使用者要求）
            by = {r['id']: r for r in rows}
            rows = [by[i] for i in dragged(fm.getlist('ids', type=int), list(by))]
        else:
            vid, up = fm.get('id', type=int), fm.get('dir') == 'up'
            i = next((k for k, r in enumerate(rows) if r['id'] == vid), None)
            if i is None:
                abort(404)
            j = i - 1 if up else i + 1
            if 0 <= j < len(rows) and rows[i]['off'] == rows[j]['off']:
                rows[i], rows[j] = rows[j], rows[i]
        with Tx() as c:
            for n, r in enumerate(rows, 1):
                if r['ep'] != n:
                    c.execute('UPDATE cloud_videos SET ep=? WHERE id=?', (n, r['id']))
            if act == 'sort_title':
                c.execute('UPDATE cloud_series SET manual=0 WHERE id=?', (ser_id,))
            else:
                mark_manual(c, ser_id)
        admin.log_action('排課系統：雲端課程單元排序', f"課程 {ser_id} {'依標題排序' if act == 'sort_title' else '拖曳排序' if act == 'order' else '移動單元 %s' % fm.get('id')}")
        if act != 'move':
            flash('已依標題重新排序單元' if act == 'sort_title' else '已儲存順序', 'ok')
        return redirect(url_for('cls.cloud_admin', series=ser_id) + ('#u%s' % fm.get('id') if act == 'move' else '#cur'))
    elif act == 'toggle':
        vid = fm.get('id', type=int)
        old = q1('SELECT * FROM cloud_videos WHERE id=?', (vid,))
        if not old:
            abort(404)
        on = _toggle_to(fm, old)
        with Tx() as c:
            c.execute('UPDATE cloud_videos SET active=?, draft=0 WHERE id=?', (on, vid))
        admin.log_action('排課系統：雲端課程上架／下架', f"{vid} {'上架' if on else '下架'}")
        name = f"「{old['title'] or '第 %s 單元' % old['ep']}」"
        flash(name + ('已上架' if on else '已下架，可在最下面的「已下架的單元」重新上架'), 'ok')
        if not on:      # 這個單元會從清單消失：畫面停在它的下一個（沒有就前一個）單元
            rows = [r['id'] for r in q('SELECT id FROM cloud_videos WHERE series_id=? AND (active=1 OR draft=1 OR id=?) ORDER BY ep, id', (old['series_id'], vid))]
            i = rows.index(vid) if vid in rows else 0
            vid = (rows[i + 1:] or rows[:i][-1:] or [vid])[0]
        return redirect(url_for('cls.cloud_admin', series=old['series_id'] or '') + f'#u{vid}')
    elif act == 'drive_pull':
        # 以前貼的雲端硬碟影片存入系統，或失敗後重試
        v = _video_or_404(fm.get('id', type=int), active_only=False)
        if v['kind'] == 'link' and drive_id(v['url']) and not (v['pull'] or '').startswith('ing:'):
            drive_pull_start(v['id'], v['url'])
            admin.log_action('排課系統：雲端硬碟影片存入系統', f"單元 {v['id']}")
        return redirect(url_for('cls.cloud_admin', series=v['series_id'] or '') + f"#u{v['id']}")
    elif act == 'publish_drafts':
        # 這門課尚未上架的單元一次全部上架（自己按「下架」的不動）
        ser_id = fm.get('series_id', type=int)
        with Tx() as c:
            n = c.execute('UPDATE cloud_videos SET active=1, draft=0 WHERE series_id=? AND draft=1', (ser_id,)).rowcount
        admin.log_action('排課系統：雲端課程一次上架', f'課程 {ser_id} 共 {n} 個單元')
        flash(f'已上架 {n} 個單元', 'ok')
    elif act == 'pl_refresh':
        # 「重新整理清單」：馬上讀一次這門課的 YouTube 播放清單，補上新影片
        ser_id = fm.get('series_id', type=int)
        n, err = sync_playlist(ser_id, by=who())
        if err:
            flash(err, 'warn')
        else:
            flash(f'已從播放清單新增 {n} 個單元' if n else '播放清單沒有新的影片', 'ok')
    return redirect(url_for('cls.cloud_admin', series=fm.get('series_id', '')))



def _insert_series(c, vals):
    """新增一門雲端課程。vals：科目、名稱、老師、程度、分類、封面、說明、排序。"""
    return c.execute('INSERT INTO cloud_series (subject_id, title, teacher, level, category, cover, note, sort, created_at, created_by) '
                     'VALUES (?,?,?,?,?,?,?,?,?,?)', (*vals, now_str(), who())).lastrowid


def _cloud_add_playlist(fm, ser, sid, ep, url, note, vteacher, pre=None):
    """貼 YouTube 播放清單連結：清單裡每支影片依序新增為單元（標題用 YouTube 上的影片標題）。
    這門課已經有的影片（同一個影片代碼）跳過，所以清單之後加了新影片，再貼一次只會補上新的。"""
    ser_id = ser['id'] if ser else None
    if not sid:
        flash('請選擇課程', 'warn')
        return redirect(url_for('cls.cloud_admin', series=ser_id or ''))
    try:
        ptitle, items = pre or youtube_playlist(youtube_list_id(url))
    except PlaylistError as e:
        flash(str(e), 'warn')
        return redirect(url_for('cls.cloud_admin', series=ser_id or ''))
    if not items:
        flash('這個播放清單裡沒有學生能播放的影片：請到 YouTube 把清單裡的影片設成「不公開」（設成「私人」的影片別人看不到），再貼一次', 'warn')
        return redirect(url_for('cls.cloud_admin', series=ser_id or ''))
    lid = youtube_list_id(url)
    if not ser_id:
        with Tx() as c:
            ser_id = default_series(c, sid)
    with Tx() as c:      # 課程記住這個清單，之後清單加了影片網站自動補上（sync_playlist）
        c.execute("UPDATE cloud_series SET playlist=?, pl_checked_at=?, pl_error='', pl_note='' WHERE id=?", (lid, now_str(), ser_id))
    draft = fm.get('draft') == '1'
    have = {youtube_id(r['url']) for r in q('SELECT url FROM cloud_videos WHERE series_id=?', (ser_id,))}
    new = [(v, t) for v, t in items if v not in have]
    hand = _new_handouts(fm) if new else []
    if hand is None:
        return redirect(url_for('cls.cloud_admin', series=ser_id))
    with Tx() as c:
        start = ep or (c.execute('SELECT MAX(ep) m FROM cloud_videos WHERE series_id=?', (ser_id,)).fetchone()['m'] or 0) + 1
        for i, (vid, t) in enumerate(new):
            # 講義（有選的話）只給第一個新單元，其他單元之後拖曳講義進去
            new_id = c.execute('INSERT INTO cloud_videos (subject_id, ep, title, note, kind, url, file, size, fname, series_id, teacher, created_at, created_by) '
                      'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                      (sid, start + i, t, note, 'link', f'https://www.youtube.com/watch?v={vid}&list={lid}', '', 0, '',
                       ser_id, vteacher, now_str(), who())).lastrowid
            if draft:
                c.execute('UPDATE cloud_videos SET active=0, draft=1 WHERE id=?', (new_id,))
            if i == 0:
                _add_handouts(c, new_id, hand)
        if new:
            sort_series(c, ser_id)
    skipped = len(items) - len(new)
    admin.log_action('排課系統：雲端課程匯入 YouTube 播放清單', f'課程 {ser_id} 清單 {lid}「{ptitle}」新增 {len(new)} 支、略過 {skipped} 支')
    if new:
        msg = f'已從播放清單「{ptitle or lid}」{"新增" if draft else "上架"} {len(new)} 個單元'
        if draft:
            msg += '；尚未上架，學生看不到，請逐一剪輯後上架'
        if skipped:
            msg += f'；{skipped} 支這門課已經有了，略過'
        flash(msg, 'ok')
    else:
        flash(f'播放清單「{ptitle or lid}」的 {len(items)} 支影片這門課都已經有了，沒有新增', 'ok')
    return redirect(url_for('cls.cloud_admin', series=ser_id))


# ---------------------------------------------------------------------------
# 播放清單自動同步（2026-12-29 使用者反映「建立好後我又在清單裡加入影片，但系統裡沒有出現」：原本只在貼上時讀一次）
# 課程記住匯入的清單（cloud_series.playlist）。後台或學生打開課程時，距離上次檢查超過 PL_SYNC_MIN 分鐘就在背景讀一次，
# 清單裡新的影片接在最後面新增為單元（再依標題排序）；後台也可以按「重新整理清單」馬上更新。
# 只新增、不刪除：YouTube 上移除或改成私人的影片，網站的單元與學生的觀看、扣堂紀錄都保留，只提示工作人員。
# ---------------------------------------------------------------------------

PL_SYNC_MIN = 60
_pl_busy, _pl_lock = set(), threading.Lock()


def _pl_bg(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def sync_playlist(ser_id, by='播放清單自動同步'):
    """讀課程記住的播放清單，補上這門課還沒有的影片。回 (新增幾支, 錯誤訊息或 '')。"""
    ser = q1('SELECT * FROM cloud_series WHERE id=?', (ser_id,))
    if not ser or not ser['playlist']:
        return 0, ''
    lid = ser['playlist']
    with Tx() as c:
        c.execute('UPDATE cloud_series SET pl_checked_at=? WHERE id=?', (now_str(), ser_id))
    try:
        ptitle, items = youtube_playlist(lid)
    except PlaylistError as e:
        err = str(e)
    else:
        err = '' if items else '播放清單裡讀不到學生能播放的影片：請確認清單與影片都是「公開」或「不公開」（「私人」的影片讀不到）'
    if err:
        with Tx() as c:
            c.execute('UPDATE cloud_series SET pl_error=? WHERE id=?', (err, ser_id))
        return 0, err
    with Tx() as c:      # 在同一個寫入鎖裡比對與新增，兩個人同時同步也不會重複新增
        rows = c.execute('SELECT url, active, draft FROM cloud_videos WHERE series_id=?', (ser_id,)).fetchall()
        if any(not youtube_id(r['url']) and youtube_list_id(r['url']) == lid for r in rows):
            return 0, ''      # 整個清單已放在同一個單元裡播放，不另外拆成單元
        have = {youtube_id(r['url']) for r in rows}
        new = [(v, t) for v, t in items if v not in have]
        # 已有單元目前就是依標題排的，才在補上新影片後重新依標題排；工作人員自己調過順序的課程不動原本的順序，新影片只接在最後
        cur = [(r['title'] or '') for r in c.execute('SELECT title FROM cloud_videos WHERE series_id=? AND (active=1 OR draft=1) ORDER BY ep, id', (ser_id,))]
        resort = cur == sorted(cur, key=natural_key)
        # 整門課都還沒上架（先剪輯再上架）時，新影片也先不上架
        draft = bool(rows) and not any(r['active'] for r in rows) and any(r['draft'] for r in rows)
        start = (c.execute('SELECT MAX(ep) m FROM cloud_videos WHERE series_id=?', (ser_id,)).fetchone()['m'] or 0) + 1
        for i, (vid, t) in enumerate(new):
            nid = c.execute('INSERT INTO cloud_videos (subject_id, ep, title, note, kind, url, file, size, fname, series_id, teacher, created_at, created_by) '
                            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (ser['subject_id'], start + i, t, '', 'link', f'https://www.youtube.com/watch?v={vid}&list={lid}', '', 0, '',
                             ser_id, '', now_str(), by)).lastrowid
            if draft:
                c.execute('UPDATE cloud_videos SET active=0, draft=1 WHERE id=?', (nid,))
        if new and resort:
            sort_series(c, ser_id)
        inlist = {v for v, _t in items}
        gone = sum(1 for r in rows if youtube_id(r['url']) and youtube_id(r['url']) not in inlist
                   and youtube_list_id(r['url']) == lid)
        note = (f'{gone} 個單元的影片已不在 YouTube 清單中（可能被移除或改成「私人」），網站照樣保留' if gone else '')
        c.execute("UPDATE cloud_series SET pl_error='', pl_note=? WHERE id=?", (note, ser_id))
    if new and has_request_context():
        admin.log_action('排課系統：雲端課程同步 YouTube 播放清單', f'課程 {ser_id} 清單 {lid}「{ptitle}」新增 {len(new)} 支（{by}）')
    return len(new), ''


def _pl_due(ser):
    if not ser.get('playlist'):
        return False
    try:
        last = datetime.strptime((ser.get('pl_checked_at') or '')[:16], '%Y-%m-%d %H:%M')
    except ValueError:
        return True
    return datetime.strptime(now_str()[:16], '%Y-%m-%d %H:%M') - last >= timedelta(minutes=PL_SYNC_MIN)


def _pl_run(ids):
    for sid_ in ids:
        try:
            sync_playlist(sid_)
        except Exception:  # noqa: BLE001  背景同步失敗不影響頁面
            pass
        finally:
            with _pl_lock:
                _pl_busy.discard(sid_)


def maybe_sync_playlists(series):
    """打開課程頁時：該檢查的播放清單在背景同步（同一門課同時只跑一個）。"""
    ids = []
    with _pl_lock:
        for ser in series:
            if ser and _pl_due(ser) and ser['id'] not in _pl_busy:
                _pl_busy.add(ser['id'])
                ids.append(ser['id'])
    if ids:
        _pl_bg(_pl_run, ids)


@bp.route('/admin/classes/cloud/cover/<int:series_id>')
@staff_only
def cloud_cover_staff(series_id):
    return _send_cover(series_or_404(series_id, active_only=False))


@bp.route('/admin/classes/cloud/guess')
@staff_only
def cloud_guess():
    """選了影片檔後，頁面先用檔名問科目與第幾回，帶進表單讓工作人員確認。"""
    sid, ep, title = guess_from_filename(request.args.get('name', '')[:200])
    nxt = None
    ser = request.args.get('series', type=int)
    if ser and not ep:
        nxt = (q1('SELECT MAX(ep) m FROM cloud_videos WHERE series_id=?', (ser,))['m'] or 0) + 1
    elif sid and not ep:
        nxt = (q1('SELECT MAX(ep) m FROM cloud_videos WHERE subject_id=?', (sid,))['m'] or 0) + 1
    return jsonify(subject_id=sid, ep=ep or nxt, title=title)


@bp.route('/admin/classes/cloud/pulls')
@staff_only
def cloud_pulls():
    """雲端硬碟影片存入進度：後台單元清單每幾秒來問一次。"""
    return jsonify({r['id']: pull_state(r) for r in q("SELECT id, pull FROM cloud_videos WHERE COALESCE(pull,'')<>''")})


@bp.before_app_request
def _cloud_upload_limit():
    # 影片檔比一般表單大很多：只有雲端課程上傳放寬上限
    if request.endpoint == 'cls.cloud_admin' and request.method == 'POST':
        request.max_content_length = CLOUD_MAX_MB * 1024 * 1024


def _video_or_404(vid, active_only=True):
    v = q1('SELECT v.*, s.name subject FROM cloud_videos v LEFT JOIN subjects s ON s.id=v.subject_id WHERE v.id=?', (vid,))
    if not v or (active_only and not v['active']):
        abort(404)
    return dict(v, handouts=[dict(h) for h in q('SELECT * FROM cloud_handouts WHERE video_id=? ORDER BY id', (vid,))])


@bp.route('/admin/classes/cloud/<int:vid>/cut', methods=['GET', 'POST'])
@staff_only
def cloud_cut(vid):
    """影片剪輯頁（2026-12-23 使用者要求「做一個類剪輯系統在後台」）：看著影片在時間軸上切開、刪掉不要的段落，
    存成一個單元（刪掉的段落播放時跳過），或每一段各存成一個單元。影片本身不會被改，隨時可以重剪。"""
    v = _video_or_404(vid, active_only=False)
    if not can_cut(v):
        flash('影片正在存入系統，完成後即可剪輯' if (v['pull'] or '').startswith('ing:') else '只有 YouTube 單支影片與存入系統的影片能剪輯', 'warn')
        return redirect(url_for('cls.cloud_admin', series=v['series_id'] or ''))
    if request.method == 'GET':
        return render_template('classes/cloud_cut.html', v=v, cuts=cuts_of(v), yt=youtube_id(v['url']) if v['kind'] == 'link' else '',
                               max_segs=CUT_MAX_SEGS, max_keep=CUT_MAX_KEEP, tc=fmt_tc)
    try:
        dur = int(request.form.get('dur', ''))
        segs = [(int(x['s']), int(x['e']), str(x.get('title') or '').strip()[:100]) for x in json.loads(request.form.get('segs', ''))]
    except (ValueError, TypeError, KeyError, AttributeError):
        abort(400)
    if (not 0 < dur <= 86400 or not 1 <= len(segs) <= (CUT_MAX_SEGS if request.form.get('mode') == 'many' else CUT_MAX_KEEP) or any(not 0 <= s < e <= dur for s, e, _t in segs)
            or any(b[0] < a[1] for a, b in zip(segs, segs[1:]))):
        flash('剪輯內容有誤，請確認每一段的開始與結束時間', 'warn')
        return redirect(url_for('cls.cloud_cut', vid=vid))
    many = request.form.get('mode') == 'many' and len(segs) > 1
    publish = not v['active'] and request.form.get('publish') == '1'     # 尚未上架的單元：剪輯完一起上架
    with Tx() as c:
        if publish:      # 先改原本的單元，分出來的單元照抄上架狀態
            c.execute('UPDATE cloud_videos SET active=1, draft=0 WHERE id=?', (vid,))
        if not many:
            t0, t1, cuts = segs_to_cut(segs, dur)
            c.execute('UPDATE cloud_videos SET t0=?, t1=?, cuts=? WHERE id=?', (t0, t1, json.dumps(cuts) if cuts else '', vid))
        else:
            # 第一段留在原本的單元，其餘接在它後面；同一門課後面的單元往後移
            c.execute('UPDATE cloud_videos SET ep=ep+? WHERE series_id=? AND ep>? AND id<>?', (len(segs) - 1, v['series_id'], v['ep'], vid))
            for i, (s, e, title) in enumerate(segs):
                t0, t1, _c = segs_to_cut([(s, e)], dur)
                title = title or f"{(v['title'] or '第 %d 單元' % v['ep'])[:90]}（{i + 1}）"
                if i == 0:
                    c.execute("UPDATE cloud_videos SET t0=?, t1=?, cuts='', title=? WHERE id=?", (t0, t1, title, vid))
                    continue
                nid = c.execute('INSERT INTO cloud_videos (subject_id, ep, title, note, kind, url, file, size, fname, src, series_id, teacher, active, draft, t0, t1, created_at, created_by) '
                                'SELECT subject_id, ep+?, ?, note, kind, url, file, size, fname, src, series_id, teacher, active, draft, ?, ?, ?, ? FROM cloud_videos WHERE id=?',
                                (i, title, t0, t1, now_str(), who(), vid)).lastrowid
                # 已經為整支影片扣過堂、還在 48 小時內的學員：分出來的單元同樣看到原本的期限，不再扣一次
                for r in c.execute('SELECT * FROM cloud_views WHERE video_id=?', (vid,)).fetchall():
                    if view_active(r):
                        c.execute('INSERT INTO cloud_views (learner_id, video_id, card_id, subject_id, counted, at, n, until) VALUES (?,?,?,?,?,?,0,?)',
                                  (r['learner_id'], nid, r['card_id'], r['subject_id'], r['counted'], r['at'], r['until']))
    admin.log_action('排課系統：雲端課程剪輯', f"單元 {vid} " + (f'分成 {len(segs)} 個單元' if many else f'保留 {len(segs)} 段') + ('，並上架' if publish else ''))
    flash((f'已分成 {len(segs)} 個單元' if many else '已儲存剪輯，學生只會看到保留的段落')
          + ('，並已上架' if publish else '' if v['active'] else '；尚未上架，學生看不到'), 'ok')
    return redirect(url_for('cls.cloud_admin', series=v['series_id'] or '') + f'#u{vid}')


@bp.route('/admin/classes/cloud/<int:vid>/file')
@staff_only
def cloud_file_staff(vid):
    v = _video_or_404(vid, active_only=False)
    return _send_video(v)


@bp.route('/admin/classes/cloud/<int:vid>/handout')
@bp.route('/admin/classes/cloud/<int:vid>/handout/<int:hid>')
@staff_only
def cloud_handout_staff(vid, hid=None):
    return _send_handout(_handout_or_404(_video_or_404(vid, active_only=False), hid))


def _send_video(v):
    from flask import send_file
    if v['kind'] != 'file' or not v['file']:
        abort(404)
    path = os.path.join(cloud_dir(), os.path.basename(v['file']))
    if not os.path.exists(path):
        abort(404)
    ext = os.path.splitext(path)[1].lower()
    # 播放器要「從這裡到最後」時一次只給 4 MB，看完再要下一段：否則每個觀看的人從頭到尾占住一條連線，
    # 主機只有 16 條，十幾個人同時看影片整個網站就會停住
    m = re.fullmatch(r'bytes=(\d+)-', request.headers.get('Range', ''))
    if m:
        request.environ['HTTP_RANGE'] = f'bytes={m.group(1)}-{int(m.group(1)) + (4 << 20) - 1}'
    resp = send_file(path, mimetype=CLOUD_EXT.get(ext, 'video/mp4'), conditional=True, max_age=0)
    resp.headers['Cache-Control'] = 'private, no-store'
    resp.headers['Content-Disposition'] = 'inline'
    return resp


# ---------------------------------------------------------------------------
# 學生端
# ---------------------------------------------------------------------------

# 科目分類的顯示順序（後台選班別、學生選課共用）
SUBJECT_GROUP_ORDER = ['英文', '日文', '韓文', '雙修／多科', SPEAKING_GRP, '雲端', '贈課']
OTHER_GRP = '其他'       # 沒填分類的方案在方案建立頁歸在這一張卡片


def _student_or_404(student_id):
    s = _['db'].session.get(_['Student'], student_id)
    if not s:
        abort(404)
    if request.method == 'POST' and request.form.get('csrf') != session.get('cls_csrf'):
        abort(400)
    return s


def student_csrf():
    """學生頁表單的 csrf（後台表單用 admin_csrf）。"""
    if not session.get('cls_csrf'):
        session['cls_csrf'] = secrets.token_hex(16)
    return session['cls_csrf']


def next_class(lid, mine, days=21):
    """學生「課程」頁最上面的下一堂課：今天起第一堂還沒結束、沒停課、還沒報到（含已改雲端補課）的課；沒有回 None。"""
    now = datetime.now(TW)
    begin = {s: begins_on(lid, s) for s in {c['subject_id'] for c in mine}}      # 等課中：方案開始日以前的課不算
    wait = max([(b - today()).days for b in begin.values() if b] or [0])
    for i in range(min(days + wait, 400)):
        d = today() + timedelta(days=i)
        for co in sorted((c for c in mine if c['weekday'] == d.weekday()), key=lambda c: c['start']):
            if begin[co['subject_id']] and d < begin[co['subject_id']]:
                continue
            if (i == 0 and now.hour * 60 + now.minute >= mins(co['end'])) or not runs_on(co, d) or day_stop(co['id'], d):
                continue
            if q1('SELECT 1 FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND cancelled_at IS NULL', (lid, co['id'], d.isoformat())):
                continue
            return dict(co, day=d, wd=WEEKDAYS[d.weekday()])
    return None


ZONES = {'onsite': '實體課', 'online': '線上課'}


def home_is_class(student):
    """這個學生的主頁是不是「我的課程」（實體課與線上課）：看得到排課選課，而且有方案或選過課（只用 AI學習系統的學生主頁是選科目頁）。"""
    l = learner_of_student(student) if can_see() else None
    if not l:
        return False
    if q1('SELECT 1 FROM cards WHERE learner_id=? AND deleted_at IS NULL', (l['id'],)) or q1('SELECT 1 FROM enrollments WHERE learner_id=?', (l['id'],)):
        return True
    # 只買 AI學習系統的學生也有學員資料（學員列表才找得到），沒有方案、沒選過課時主頁照舊是選科目頁
    import exams as _exams
    return not any(isinstance(v, dict) and v.get('on') for v in (_exams.access_of(student) or {}).values())


def class_url(student_id, **kw):
    """學生端課程頁（和主頁同一個畫面）的網址。"""
    return url_for('cls.my_onsite', student_id=student_id, **kw)


def student_view_model(student):
    l = learner_of_student(student)
    if not l:
        return None, [], []
    return l, student_cards(l['id']), enrolled(l['id'])


def student_branch(l, student=None):
    """學員的校區（排課系統的校區全名）：先看學員資料的校區，其次 AI學習系統帳號填的校區；對不到回 ''。"""
    for raw in ((l['branch'] if l else ''), getattr(student, 'campus', '') or ''):
        key = campus_of(raw)
        if not key:
            continue
        for b in branches():
            if b['name'] == raw or campus_of(b['name']) == key:
                return b['name']
    return ''


def extra_branches_of(l):
    """學員另外開放可選課的校區（轉區時工作人員在學員資料勾選）。"""
    try:
        v = json.loads((l['extra_branches'] if l and 'extra_branches' in l.keys() else '') or '[]')
    except ValueError:
        return []
    names = {b['name'] for b in branches()}
    return [x for x in v if isinstance(x, str) and x in names] if isinstance(v, list) else []


def pick_branches(l, student=None):
    """學生選課可選實體課的校區：所屬校區＋轉區時另外開放的校區。"""
    out = []
    for b in [student_branch(l, student)] + extra_branches_of(l):
        if b and b not in out:
            out.append(b)
    return out


def campus_timetable(branch):
    """校區課表（2026-12-16 使用者要求「學生也要可以看課表，哪個校區就只能看哪個校區的」）：
    有開這個校區實體上課的課程（進行中與未開課），依星期分 7 天。"""
    if not branch:
        return [[] for _ in range(7)]
    cos = [co for co in all_courses() if co['state'] in ('on', 'soon') and branch in co['modes']]
    return [by_teacher(co for co in cos if co['weekday'] == i) for i in range(7)]


STOP_NOTICE_DAYS = 14


def old_stop_rows(lid, cards):
    """學生端「停課補課」裡，換系統以前的停課（2026-12-30 使用者要求「之前的紀錄也要列出來」）：old_extends 停課造成的那幾筆，
    依推算受影響的課一門一列（格式同 owed_sessions）；查不到課的只列停課日期。同一天同一門課只列一次。
    待處理的不寫舊系統延了幾天，延長後的日期不能出現在學生端。"""
    if not q1("SELECT 1 FROM old_extends WHERE learner_id=? AND kind IN ('auto','stop')", (lid,)):
        return []
    out = {}
    rank = {'extended': 0, 'pending': 1, 'waived': 2}
    rows = [(g['card'], r) for g in old_ext_groups(lid, cards) for r in g['judge']]
    for card, r in sorted(rows, key=lambda x: rank.get(x[1]['status'], 9)):
        a = r['aff']
        cos = [x for x in a['courses'] if x['seen'] or x['month_n']] or a['courses']
        # 直接修改過方案結束日的，實際延幾天看不出來，不寫天數
        given = r['days'] if r['ok_days'] is None else r['ok_days']
        note = '' if r['status'] != 'extended' or r['note'] == '已直接修改方案結束日' else '、'.join(([f'延長 {given} 天'] if given or not r['ok_n'] else []) + ([f"可上 {r['ok_n']} 堂"] if r['ok_n'] else []))
        for x in cos or [None]:
            day = x['day'] if x else (a['days'] or [r['stop_date'] or (r['at'] or '')[:10]])[0]
            d = pdate(day)
            if not d:
                continue
            start, _x, end = (x['time'] if x else '').partition('～')
            ok = bool(x and x['month_n'] >= STOP_MIN_MONTHLY)
            out.setdefault((day, x['name'] if x else r['reason'], start), dict(
                course=dict(id=x['id'] if x else None, name=x['name'] if x else '停課', wd='一二三四五六日'[d.weekday()], start=start, end=end), day=day, kind='停課',
                reason=r['reason'] or '未填原因', note=note, future=False, status='owed' if r['status'] == 'pending' else r['status'], old=True, unknown=not x,
                when=r['when'], month_n=x['month_n'] if x else 0, counted=ok))
    return list(out.values())


def stop_rate_text(p):
    return f"{p['label']}出席 {p['n']}/{p['of']} 次"


def stop_chip(r):
    """學生端「停課補課」每一筆的補課狀態。工作人員判斷前一律寫「確認中」，不先寫補幾堂、延幾天（2026-12-30：之後判斷不延會變成承諾落空）。"""
    if r['future']:
        return '即將停課'
    if r['status'] in ('done', 'extended', 'waived'):
        return {'done': '已補課', 'extended': '可以補課', 'waived': '不延期'}[r['status']]
    if r.get('past'):
        return STOP_ASK
    if r.get('unknown') or r['counted']:
        return '確認中'
    if r['prev']['wait'] if r.get('prev') else r['day'][:7] >= today().isoformat()[:7]:      # 出席次數還會增加
        return '確認中'
    return STOP_NO


STOP_NO = '不符合補課條件'
STOP_ASK = '請洽櫃台'      # 照建議延長後的日期也已過去，不會再列入後台待處理（2026-12-31 使用者選的，原本會一直寫「確認中」）


def mark_past(lid, rows):
    """待處理、但照建議延長後的日期也已過去的停課標上 past（和後台待處理清單同一套判斷，只影響學生端顯示）。"""
    for g in stop_records(lid, rows):
        for r in g['pending'] if g['past'] else ():
            r['past'] = True
    return rows


def stop_why(r):
    """狀態下面的說明：可以補課的寫實際延長天數與堂數，不符合、不延期的寫原因。工作人員填的不延期原因是內部備註，不直接給學生看。"""
    if r['status'] == 'extended':
        return r['note'].split('（')[0] or '期限已由櫃台更新'      # 括號裡是工作人員填的原因
    if stop_chip(r) == STOP_ASK:
        return '原方案已到期'
    low = ''
    if not r.get('unknown') and not r['counted']:
        low = f"{stop_rate_text(r['prev'])}，未超過一半" if r.get('prev') else f"當月出席 {r['month_n']} 次，未滿 {STOP_MIN_MONTHLY} 次"
    if r['status'] == 'waived':
        return f'不延期原因：{low}' if low else '櫃台確認後不另外延長，如有疑問請洽櫃台'
    return low if stop_chip(r) == STOP_NO else ''


def stop_courses(rows):
    """學生端「停課補課」（2026-12-31 使用者要求「顯示該學生有被影響到的課程 以及補課狀態」）：一門課一組，裡面是每次停課的日期與補課狀態，
    新的在前；查不到是哪門課的（舊系統沒有記）放最後。回 [dict(course, rows)]，course 為 None＝查不到課程。"""
    out = {}
    for r in sorted(rows, key=lambda x: (x['day'], x['course']['start'] or ''), reverse=True):
        co = r['course']
        k = None if r.get('unknown') else co['id'] or (co['name'], co['wd'], co['start'])
        out.setdefault(k, dict(course=co if k else None, rows=[]))['rows'].append(dict(r, chip=stop_chip(r), why=stop_why(r), date=pdate(r['day'])))
    return sorted(out.values(), key=lambda x: x['course'] is None)


def stop_notices(student, l=None):
    """學生端的停課公告（主頁「下一堂課」下面；2026-12-16 使用者要求「停課公告要放在學生端明顯的地方」）：
    接下來 STOP_NOTICE_DAYS 天內的全校停課（每位學生都看得到），以及自己選的課的單一課程停課。"""
    try:
        l = l or learner_of_student(student)
        if not l:
            return []
        t = today()
        out = []
        groups = {}
        for d, name in sorted(closures(t, t + timedelta(days=STOP_NOTICE_DAYS)).items()):
            groups.setdefault(name or '全校停課', []).append(d)
        for name, ds in groups.items():
            out.append(dict(kind='全校停課', title=name, first=ds[0], last=ds[-1], text='全校停課，當天所有課程暫停'))
        for r in owed_sessions(l['id'], back=0, ahead=STOP_NOTICE_DAYS):
            if r['kind'] != '單一課程停課' or r['day'] < t.isoformat():
                continue
            d = pdate(r['day'])
            co = r['course']
            out.append(dict(kind='課程停課', title=co['name'], first=d, last=d,
                            text=f"{co['start']}–{co['end']}・{r['reason']}", course_id=co['id']))
        out.sort(key=lambda x: x['first'])
        for x in out:      # 今天、明天停課的不用點開就要看得到
            x['near'] = {0: '今天', 1: '明天'}.get((x['first'] - t).days, '')
        return out
    except sqlite3.Error:
        return []


def week_days(start=None):
    start = start or today()
    monday = start - timedelta(days=start.weekday())
    return [monday + timedelta(days=i) for i in range(7)]


INFO_PAGES = {'plans': '方案', 'weekly': '每週課程', 'hist': '扣課紀錄', 'leave': '請假', 'agreements': '學員須知', 'me': '基本資料'}


@bp.route('/classes/<int:student_id>')
@bp.route('/classes/<int:student_id>/profile', endpoint='my_profile', defaults={'page': 'profile'})
@bp.route('/classes/<int:student_id>/profile/<pane>', endpoint='my_info', defaults={'page': 'profile'})
@bp.route('/classes/<int:student_id>/onsite', endpoint='my_onsite')
def my_classes(student_id, page='courses', pane=''):
    """學生端主頁（課表資訊、線上教室、講義）與「個人資料」（方案、剩餘堂數、扣課紀錄、請假）。
    2026-12-31 使用者要求「主頁要跟線上課合併 有甚麼課顯示甚麼課」：實體課與線上課列在同一頁，不再分成兩區。
    /classes/<id>、/classes/<id>/onsite 和主頁 /dashboard/<id> 是同一個畫面。"""
    student = _student_or_404(student_id)
    l, cards, mine = student_view_model(student)
    # 個人資料只放入口，內容各自一頁（2026-12-30 使用者要求「內容也不要展開 點進去後跳轉到資訊頁」）
    if pane and pane not in INFO_PAGES:
        abort(404)
    # 第一次進來還沒選過課：直接帶到選課系統，選一次之後每週自動排進課表（2026-12-16 使用者要求）
    # 主頁不轉走，否則還沒選課的學生永遠回不到主頁
    if (page == 'courses' and request.endpoint != 'dashboard' and l and not mine and any(c['state'] in ('soon', 'on', 'makeup') for c in cards)
            and not q1('SELECT 1 FROM enrollments WHERE learner_id=?', (l['id'],))):
        return redirect(url_for('cls.pick_courses', student_id=student_id))
    only_online = bool(mine) and all(co['mode'] == ONLINE for co in mine)      # 只選線上課的學生：選課、月課表先列線上課
    days = week_days(pdate(request.args.get('week')) or today())
    for co in mine:
        co['day'] = days[co['weekday']]
        co['suspended'] = bool(day_stop(co['id'], co['day']))
        co['runs'] = runs_on(co, co['day'])
        co['begin'] = begins_on(l['id'], co['subject_id'], co['day'])
        att = l and q1('SELECT mode FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND cancelled_at IS NULL' + ABSENT_LAST,
                       (l['id'], co['id'], co['day'].isoformat()))
        co['done'] = bool(att)
        co['cloud'] = bool(att and att['mode'] == MAKEUP_MODE)
        co['units'] = course_units(co['id'])
    hist = history(l['id'], 500) if l else []
    branch = student_branch(l, student) if l else ''
    leave_min, leave_max = leave_range([dict(x, state=x['real_state']) for x in cards], student=True)
    leave_plans = leave_open([dict(x, state=x['real_state']) for x in cards], student=True)
    leaves = q('SELECT * FROM leaves WHERE learner_id=? ORDER BY id DESC LIMIT 10', (l['id'],)) if l else []
    leaves = [leave_view(x) for x in leaves]
    ok_subs = subject_ids_of_learner(l['id']) if l else set()
    owed = owed_sessions(l['id']) if l else []
    if l and page == 'courses':
        mark_past(l['id'], owed)
        owed += old_stop_rows(l['id'], cards)
    import agreements
    if pane and (not l or (pane == 'leave' and not leave_max)):
        return redirect(url_for('cls.my_profile', student_id=student_id))      # 沒有開放的項目回到個人資料
    return render_template('classes/student_home.html', student=student, l=l, cards=cards, mine=mine, days=days, today=today(),
                           nx=next_class(l['id'], mine) if l and page == 'courses' else None, picked=pick_result(mine) if l and page == 'courses' else None,
                           attended_n=q1('SELECT COUNT(*) AS n FROM attendance WHERE learner_id=? AND cancelled_at IS NULL AND mode<>?',
                                         (l['id'], ABSENT_MODE))['n'] if l and page == 'profile' else 0,
                           hist=hist, can_leave=bool(leave_max), leave_min=leave_min, leave_max=leave_max, leave_plans=leave_plans,
                           leave_stop=leave_short(max(x['leave_left'] for x in leave_plans), leave_min, leave_max) if leave_plans else '', leaves=leaves, leave_status=LEAVE_STATUS, timedelta=timedelta,
                           owed=owed, stop_cos=stop_courses(owed), stop_new=any(r['day'][:7] >= STOP_RATE_FROM for r in owed), stop_old=any(r['day'][:7] < STOP_RATE_FROM for r in owed), stop_min=STOP_MIN_MONTHLY, stop_week=STOP_WEEK_DAYS,
                           stop_timed=any(x['by_time'] for x in cards if x['real_state'] != 'off'), stop_pool=any(x['has_pool'] and not x['by_time'] for x in cards if x['real_state'] != 'off'), pane=pane, info_pages=INFO_PAGES, only_online=only_online,
                           class_url=lambda **kw: class_url(student_id, **kw),
                           page=page,
                           branch=branch, campus_days=campus_timetable(branch), mine_ids={co['id'] for co in mine},
                           allowed_names=[s['name'] for s in subjects(True) if s['id'] in ok_subs])


def pick_result(mine):
    """剛存好的選課結果（只顯示一次）：[(標題, [課程])…]、有沒有選成、目前共幾門。"""
    done = session.pop('pick_done', None)
    if not done:
        return None
    cos = {co['id']: co for co in all_courses()}
    rows = [(k, t, [dict(cos[cid], mode=mode) for cid, mode in done.get(k, []) if cid in cos])
            for k, t in (('no', '沒有選成'), ('add', '已加選'), ('mode', '已更改上課方式'), ('off', '已取消'))]
    rows = [r for r in rows if r[2]]
    ok = [r for r in rows if r[0] != 'no']
    title = '部分課程沒有選成' if ok and len(ok) < len(rows) else '沒有選成' if rows and not ok else \
        '選課沒有變動' if not rows else '選課成功' if any(r[0] != 'off' for r in rows) else '已取消選課'
    return {'title': title, 'rows': rows, 'bad': len(ok) < len(rows), 'n': len(mine), 'online': any(co['mode'] == ONLINE for co in mine)}


def _student_month(student_id):
    """學生端月課表的資料（畫面與 A4 列印共用）。網址參數：branch 自己可上課的校區或線上（預設學員所屬校區）、
    s 課程（科目 id，或「g:分類」例如 g:韓文）、way 上課方式（空白＝實體課＋線上課、onsite、online）、month 年-月。
    選校區時線上課一起列（2026-12-31 使用者要求「學生端月課表也要看到線上課」），同步上課的只列一次；branch=線上 只列線上課。
    只能看自己的校區（2026-12-31 使用者要求「只能看該學生的校區」，取代 12-26 可看每個校區）：和選課同一套 pick_branches
    （所屬校區＋轉區另外開放的校區）；網址帶別的校區一律換成自己的，沒有校區的學員只看得到線上課。
    會議 ID、密碼、上課連結在伺服器端就拿掉，不只是畫面藏起來。"""
    student = _student_or_404(student_id)
    l = learner_of_student(student)
    homes = pick_branches(l, student)
    branch = request.args.get('branch')
    if branch not in homes + [ONLINE]:
        branch = homes[0] if homes else ONLINE
    ym = _ym_arg()
    page, way = _month_page(branch, ym), ''
    if branch != ONLINE:
        way = request.args.get('way', '') if request.args.get('way') in ('onsite', 'online') else ''
        if way != 'onsite':
            both = _merge_pages([page, _month_page(ONLINE, ym)])
            page = dict(both, branch='線上課' if way else f'{branch}・線上課', campus=page['campus'])
            for sec in page['sheet']:      # 只寫這個校區的教室；這個校區沒有開的就是線上課
                sec['rows'] = [dict(row, sync=branch in row['co']['modes'] and row['co']['online'],
                                    co=dict(row['co'], places=[branch] if branch in row['co']['modes'] else []))
                               for row in sec['rows'] if not way or row['co']['online']]
            page['sheet'] = [sec for sec in page['sheet'] if sec['rows']]
    sheet = page['sheet']
    smap = subject_map()
    s = request.args.get('s', '')
    grp_of = lambda sid: (smap[sid]['grp'] if sid in smap else '') or '其他'  # noqa: E731
    if s.startswith('g:'):
        s_name = s[2:] if s[2:] in {grp_of(i) for i in smap} else ''
        hit = lambda co: grp_of(co['subject_id']) == s_name  # noqa: E731
    else:
        sid = int(s) if s.isascii() and s.isdigit() else 0
        s_name = smap[sid]['name'] if sid in smap else ''
        hit = lambda co: co['subject_id'] == sid  # noqa: E731
    if not s_name:      # 沒有這個科目或分類：當成全部課程
        s = ''
    # 選單只列這個校區本月有開的科目；換校區後沒有開的那一科仍留在選單上，畫面說明沒有開課
    have = {row['co']['subject_id'] for sec in sheet for row in sec['rows']} & set(smap)
    groups = {}
    for i in have | ({int(s)} if s and not s.startswith('g:') else set()):
        groups.setdefault(grp_of(i), []).append((str(i), smap[i]['name']))
    if s.startswith('g:'):
        groups.setdefault(s_name, [])
    out = []
    for sec in sheet:
        rows = [dict(row, co=dict(row['co'], places=[p for p in row['co']['places'] if p in homes], meeting='', live_url='', own_meeting='', own_live_url='', zoom_room=None))
                for row in sec['rows'] if not s or hit(row['co'])]
        if rows:
            out.append(dict(sec, rows=rows))
    first = date(*ym, 1)
    mk = f'{ym[0]}-{ym[1]:02d}'
    return dict(student=student, l=l, homes=homes, sheet=out, branch=branch, ym=ym, month_key=mk, s=s, s_name=s_name, way=way,
                pages=_split_page(dict(page, sheet=out)) if page.get('mixed') else None,      # A4：課多時分成幾張，字才不會太小
                groups=[(g, sorted(groups[g], key=lambda x: x[1])) for g in sorted(groups, key=group_rank)],
                online=ONLINE, weekdays=WEEKDAYS, levels=LEVEL_CODES, note=page['note'],
                campus=page['campus'], printed=now_str()[:10],
                prev=(first - timedelta(days=1)).strftime('%Y-%m'),
                nxt=(first + timedelta(days=32)).replace(day=1).strftime('%Y-%m'))


@bp.route('/classes/<int:student_id>/month')
def my_month(student_id):
    """學生端「月課表」分頁（2026-12-26 使用者要求「學生這邊要可以看到課表，讓學員可以篩選校區跟課程，
    就是看到我們印出來的月課表的感覺」）：版面照館前列印的月課表，手機改成一門課一格、日期與進度列在下面。"""
    d = _student_month(student_id)
    mine = {e['id'] for e in enrolled(d['l']['id'])} if d['l'] else set()
    return render_template('classes/student_month.html', mine_ids=mine, today=today(), **d)


@bp.route('/classes/<int:student_id>/month/print', endpoint='my_month_print')
def my_month_a4(student_id):
    """學生看、列印 A4 月課表：和工作人員列印的同一張表（2026-12-21 使用者要求「學生也要可以看到這張表，但不能看到會議密碼」），
    帶著月課表分頁選的校區與課程。endpoint 結尾是 _print：手機版 APP 外殼不套用，A4 整張照原比例顯示、可以放大看。"""
    return render_template('classes/month_print.html', student_view=True, **_student_month(student_id))


def campus_info(branch):
    """校區（排課系統的名稱，例如「桃園南崁校」）對應官網 site_info.json 的地址、電話；找不到回 None。"""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'public_site', 'site_info.json'), encoding='utf-8') as f:
            camps = json.load(f).get('campuses') or []
    except (OSError, ValueError):
        return None
    for key in ('南崁', '中壢', '新竹', '台北', '桃園'):      # 「桃園南崁校」要先比對到南崁
        if key in (branch or ''):
            return next((c for c in camps if c.get('name') == key), None)
    return None


@bp.route('/classes/<int:student_id>/course/<int:course_id>')
def my_course(student_id, course_id):
    """學生點課表上的一堂課：這門課的課堂資訊（2026-12-15 使用者要求「學生從課表點進去也要可以看到課堂資訊」）。
    只能看自己選的課；上課連結、會議號碼只在選線上上課時顯示。"""
    student = _student_or_404(student_id)
    l, cards, mine = student_view_model(student)
    co = next((c for c in mine if c['id'] == course_id), None)
    if not l or not co:
        abort(404)
    day = pdate(request.args.get('day'))
    if not day or day.weekday() != co['weekday']:
        t = today()
        day = t + timedelta(days=(co['weekday'] - t.weekday()) % 7)
    att = q1('SELECT * FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND cancelled_at IS NULL' + ABSENT_LAST, (l['id'], course_id, day.isoformat()))
    sus = day_stop(course_id, day)
    nxt, d = [], today()
    while len(nxt) < 4 and d <= today() + timedelta(days=60):
        if runs_on(co, d):
            nxt.append(dict(day=d, suspended=bool(day_stop(course_id, d))))
        d += timedelta(days=1)
    past = q('SELECT day, mode FROM attendance WHERE learner_id=? AND course_id=? AND cancelled_at IS NULL ORDER BY day DESC LIMIT 8', (l['id'], course_id))
    return render_template('classes/student_course.html', student=student, l=l, cards=cards, co=dict(co, free=charge_free(l['id'], co['subject_id'], today(), co['deduct'])), day=day, today=today(), class_url=lambda **kw: class_url(student_id, **kw),
                           runs=runs_on(co, day), att=att, sus=sus, nxt=nxt, past=past, units=course_units(course_id),
                           campus=None if co['mode'] == ONLINE else campus_info(co['mode']), makeup_mode=MAKEUP_MODE, weekdays=WEEKDAYS)


@bp.route('/classes/<int:student_id>/unit/<int:uid>/file', methods=['GET', 'POST'])
def unit_file(student_id, uid):
    """學生下載講義：只能下載自己有選的課（示範帳號、工作人員預覽可以看）。"""
    student = _student_or_404(student_id)
    l = learner_of_student(student)
    u = q1('SELECT * FROM course_units WHERE id=? AND active=1', (uid,))
    if not l or not u:
        abort(404)
    if student.status != 'demo' and not admin.current_user():
        if not q1('SELECT 1 FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (l['id'], u['course_id'])):
            abort(403)
        day = pdate(u['day'])
        ask = handout_ask(l, course(u['course_id']), day) if day and u['file'] else None
        if request.method == 'POST':      # 在提示頁按了確認：先記下來，再轉回同一個網址下載（這次不會再問）
            if day and u['file']:
                with Tx() as c:
                    take_handout(c, l['id'], u)
            return redirect(url_for('cls.unit_file', student_id=student_id, uid=uid), code=303)
        if ask:
            return render_template('classes/student_handout.html', student=student, l=l, u=u, day=day, back=class_url(student_id) + '#units', **ask)
        with Tx() as c:
            log(c, l['id'], '講義下載', f"下載「{u['title']}」{u['file_name']}", by='學生')
            if day and u['file']:
                take_handout(c, l['id'], u)
    return _send_unit(u)


def take_handout(c, lid, u):
    """記下學生拿了哪一堂的講義：同一堂不管幾份、下載幾次都只算一筆，拿講義的時間以第一次為準。"""
    t = now_str()
    old = c.execute('SELECT files FROM handout_takes WHERE learner_id=? AND course_id=? AND day=?', (lid, u['course_id'], u['day'])).fetchone()
    files = [x for x in (old['files'] if old else '').split('\n') if x]
    if u['file_name'] not in files:
        files.append(u['file_name'])
    c.execute('INSERT INTO handout_takes (learner_id, course_id, day, files, at, last_at) VALUES (?,?,?,?,?,?) '
              'ON CONFLICT (learner_id, course_id, day) DO UPDATE SET files=excluded.files, last_at=excluded.last_at',
              (lid, u['course_id'], u['day'], '\n'.join(files), t, t))


def handout_ask(l, co, day):
    """學生拿這一堂的講義前要不要先提示「拿講義視同扣課」（2027-01-02 使用者要求）。要提示時回 dict(co, free)，
    這一堂已經拿過、已經扣過、停課、已核准請假，或這門課不扣堂時不用問，回 None。"""
    if not co or not co['deduct'] or day_stop(co['id'], day):
        return None
    d = day.isoformat()
    if (q1('SELECT 1 FROM handout_takes WHERE learner_id=? AND course_id=? AND day=?', (l['id'], co['id'], d))
            or q1('SELECT 1 FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND cancelled_at IS NULL', (l['id'], co['id'], d))):
        return None
    with Tx() as c:
        if on_leave(c, l['id'], day):
            return None
    return dict(co=co, free=charge_free(l['id'], co['subject_id'], day, co['deduct']))


@bp.route('/classes/<int:student_id>/online')
def my_online(student_id):
    """以前的「線上課」頁（2026-12-31 併進主頁）：舊書籤與通知連結轉到主頁；#online、#makeup 由瀏覽器自動帶過去。"""
    _student_or_404(student_id)
    return redirect(class_url(student_id, **{k: v for k, v in request.args.items() if k == 'week'}))


def pickable_modes(co, homes, cur=''):
    """學生選課可選的上課方式（2026-12-21 使用者要求「學生端選課只能選線上課跟該學生所屬校區的課程」）：
    線上＋學員所屬校區（student_branch）＋轉區時另外開放的校區（pick_branches）；沒有任何校區時只有線上。
    已經選好的方式（例如櫃台安排在別的校區）照樣保留，學生儲存時才不會被自動退選。"""
    return [m for m in co['modes'] if m == ONLINE or m in homes or (cur and m == cur)]


def pop_redirect(url):
    """存好後回到 url；在主頁的小視窗（內嵌框架）裡送出時，請外面那一頁更新，提示訊息留給外面顯示。"""
    if not request.form.get('pop'):
        return redirect(url)
    js = json.dumps(url).replace('<', '\\u003c')
    return f'<!DOCTYPE html><meta charset="utf-8"><script>var u={js};if(parent!==window&&parent.popDone)parent.popDone(u);else location.replace(u);</script>'


@bp.route('/classes/<int:student_id>/pick', methods=['GET', 'POST'])
def pick_courses(student_id):
    student = _student_or_404(student_id)
    l = learner_of_student(student)
    # 先列實體課還是線上課（兩區的選課在同一張表單一起儲存，切換不會退選另一區的課）
    zone = request.form.get('zone') or request.args.get('zone')      # 表單送到帶 ?zone= 的網址，切換過的以表單為準
    if zone not in ZONES:
        zone = None
    if not l:
        return redirect(class_url(student_id))
    allowed = subject_ids_of_learner(l['id'])
    mine = {e['id']: e for e in enrolled(l['id'])}
    homes = pick_branches(l, student)
    if request.method == 'POST':
        if admin.is_readonly():
            abort(403)
        wanted = {}
        for key, val in request.form.items():
            if key.startswith('c_') and val:
                try:
                    wanted[int(key[2:])] = val
                except ValueError:
                    continue
        cos = {co['id']: co for co in all_courses()}
        added, removed, done = [], [], {'add': [], 'mode': [], 'off': [], 'no': []}      # done：存好後列給學生看的結果
        with Tx() as c:
            for cid, mode in wanted.items():
                co = cos.get(cid)
                cur = mine[cid]['mode'] if cid in mine else ''
                if not co or co['subject_id'] not in allowed or mode not in pickable_modes(co, homes, cur) or co['state'] not in ('on', 'soon'):
                    if co and cur != mode:
                        done['no'].append([cid, mode])
                    continue
                if cid not in mine or mine[cid]['mode'] != mode:
                    done['mode' if cid in mine else 'add'].append([cid, mode])
                    enroll(c, l['id'], cid, mode, 'student')
                    added.append(f"{co['name']}（{mode}）")
            # 選好的課每週自動排進課表；之後要加選、退選都由學生自己改，櫃台安排的課也可以退（2026-12-16 使用者要求）
            for cid, e in mine.items():
                if cid not in wanted:
                    unenroll(c, l['id'], cid)
                    removed.append(e['name'])
                    done['off'].append([cid, e['mode']])
            if added or removed:
                log(c, l['id'], '選課', '學生選課：' + ('加入 ' + '、'.join(added) if added else '') +
                    ('；退選 ' + '、'.join(removed) if removed else ''), by=f'{student.name}（學生）')
        # 主頁跳出「選課成功」，列出這次加選、取消了哪些課（2026-12-31 使用者要求「加入選成功的說明」）；cookie 有大小限制，只記課程編號
        session['pick_done'] = done
        if request.headers.get('X-Pick'):      # 選課頁用 fetch 送出：確定存好了才換頁，存不進去時留在原處說明原因
            return jsonify(url=class_url(student_id))
        return pop_redirect(class_url(student_id))
    cos = []
    for co in all_courses():
        if co['state'] not in ('on', 'soon') or co['subject_id'] not in allowed:
            continue
        co['modes'] = pickable_modes(co, homes, mine[co['id']]['mode'] if co['id'] in mine else '')
        if not co['modes']:
            continue  # 只開別的校區實體課的課程不列
        co['places'] = [m for m in co['modes'] if m != ONLINE]
        co['size'] = class_size(co['id'])
        cos.append(co)
    if not zone:      # 沒指定時，只有線上課可以選就先列線上課
        zone = 'online' if cos and not any(co['places'] for co in cos) else 'onsite'
    smap = subject_map()
    hints = {}      # 日韓文：同級堂數用完、會扣較高級數時，在扣堂旁邊寫出扣哪一級
    for co in cos:
        k = (co['subject_id'], co['deduct'])
        if k not in hints:
            hint, ok = charge_hint(l['id'], co['subject_id'], today(), co['deduct']) if co['deduct'] else ('', False)
            hints[k] = (hint if ok else '', charge_free(l['id'], co['subject_id'], today(), co['deduct']))
        co['hint'], co['free'] = hints[k]
        co['tone'], co['lv'], co['lvn'] = pick_level(co, smap[co['subject_id']]['grp'] if co['subject_id'] in smap else '')
    by_day = [[co for co in cos if co['weekday'] == i] for i in range(7)]
    # 先選科目分類再選科目（和後台「先選科目再選班別」同一套分類，2026-12-15 使用者要求學生端照後台邏輯）
    subj_grp = {smap[s]['name']: (smap[s]['grp'] or '其他') for s in allowed if s in smap}
    cats = [g for g in SUBJECT_GROUP_ORDER if g in subj_grp.values()] + sorted({g for g in subj_grp.values() if g not in SUBJECT_GROUP_ORDER})
    return render_template('classes/student_pick.html', student=student, l=l, by_day=by_day, mine=mine,
                           subjects=sorted(subj_grp), subj_grp=subj_grp, cats=cats, cards=student_cards(l['id']), today_wd=today().weekday(),
                           places=sorted({p for co in cos for p in co['modes']}), first=not mine, homes=homes, zone=zone)


@bp.route('/classes/<int:student_id>/leave', methods=['POST'])
def apply_leave(student_id):
    student = _student_or_404(student_id)
    l = learner_of_student(student)
    if not l or admin.is_readonly():
        abort(403)
    s, e = pdate(request.form.get('start')), pdate(request.form.get('end'))
    reason = request.form.get('reason', '').strip()[:200]
    with Tx() as c:      # 在寫入鎖裡檢查，連按兩次只收一筆
        err = leave_error(l['id'], s, e, student=True)
        if err:
            flash(err + ('，如有需要請洽櫃台' if '最多' in err or '未開放' in err or '剩餘' in err else ''), 'warn')
        else:
            c.execute('INSERT INTO leaves (learner_id, start, end, reason, at) VALUES (?,?,?,?,?)', (l['id'], s.isoformat(), e.isoformat(), reason, now_str()))
            log(c, l['id'], '請假', f'申請請假 {s}～{e}', by=f'{student.name}（學生）')
            flash('已送出請假申請，櫃台核准後方案期限會自動延長', 'ok')
    return redirect(url_for('cls.my_info', student_id=student_id, pane='leave'))


@bp.route('/classes/<int:student_id>/makeup', methods=['POST'])
def makeup(student_id):
    """學生把某一堂改成雲端補課（下課後補看；以前預先改好的，上課前仍可取消）。"""
    student = _student_or_404(student_id)
    l = learner_of_student(student)
    if not l or admin.is_readonly():
        abort(403)
    act = request.form.get('action', 'add')
    by = f'{student.name}（學生）'
    if act == 'undo':
        with Tx() as c:
            a = c.execute('SELECT a.*, c.start FROM attendance a JOIN courses c ON c.id=a.course_id WHERE a.id=? AND a.learner_id=? '
                          'AND a.mode=? AND a.cancelled_at IS NULL', (request.form.get('att', type=int), l['id'], MAKEUP_MODE)).fetchone()
            d = pdate(a['day']) if a else None
            now_m = datetime.now(TW).hour * 60 + datetime.now(TW).minute
            if not a or d < today() or (d == today() and now_m >= mins(a['start'])):
                flash('課程已開始，無法取消雲端補課；如有需要請洽櫃台', 'warn')
            else:
                c.execute('UPDATE attendance SET by=? WHERE id=?', (by, a['id']))
                cancel_check_in(c, a['id'])
                flash('已取消雲端補課，堂數已補回，請照常到課', 'ok')
        return redirect(class_url(student_id) + '#makeup')
    co = course(request.form.get('course', type=int) or 0)
    d = pdate(request.form.get('day'))
    missed = makeup_options(l['id'])
    if not co or not d or not any(x['id'] == co['id'] and x['day'] == d for x in missed):
        flash('這一堂無法雲端補課（可能尚未下課、已報到、已停課或超過補課期限）', 'warn')
    else:
        with Tx() as c:
            ok, why = check_in(c, l['id'], co, d, MAKEUP_MODE)
            if ok:
                c.execute('UPDATE attendance SET by=? WHERE learner_id=? AND course_id=? AND day=? AND mode=? AND cancelled_at IS NULL',
                          (by, l['id'], co['id'], d.isoformat(), MAKEUP_MODE))
        if ok:
            a = mark_free(q('SELECT * FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND mode=? AND cancelled_at IS NULL',
                            (l['id'], co['id'], d.isoformat(), MAKEUP_MODE)))[0]
            flash(f"已改成雲端補課：{d.month}/{d.day}「{co['name']}」" + ('，扣 %d 堂' % a['deducted'] if a['deducted'] and not a['free'] else ''), 'ok')
        else:
            flash(f'無法改成雲端補課：{why}，請洽櫃台', 'warn')
    return redirect(class_url(student_id) + '#makeup')


# ---------------------------------------------------------------------------

def nav_counts():
    try:
        d = dict(leaves=pending_leave_count())
    except sqlite3.Error:
        d = dict(leaves=0)
    try:
        # 學員審核開通：校區工作人員看待校區設定與請校區修正的，管理者另加待檢查
        c = ai_pending_counts()
        d['ai'] = c['pending'] + c['review'] + c['moved']
    except Exception:
        d['ai'] = 0
    try:
        import agreements
        d['agr'] = agreements.new_count()      # 學生剛簽好、還沒看過的協議書
    except sqlite3.Error:
        d['agr'] = 0
    return d


@bp.route('/classes/<int:student_id>/cloud')
def cloud_home(student_id):
    """雲端課程首頁：一門課一張封面卡片，依分類分段（2026-12-17 使用者給舊系統畫面，照那個樣式）。"""
    student = _student_or_404(student_id)
    l = learner_of_student(student)
    groups, watched, total = [], {}, 0
    demo = student.status == 'demo'
    if l:
        allowed = None if demo else cloud_subjects_for(l['id'])
        vids = cloud_videos(allowed) if allowed is None or allowed else []
        watched = {r['video_id']: r for r in q('SELECT * FROM cloud_views WHERE learner_id=?', (l['id'],))}
        by = {}
        for v in vids:
            by.setdefault(v['series_id'], []).append(v)
        series = [dict(x, vids=by[x['id']], seen=sum(1 for v in by[x['id']] if v['id'] in watched),
                       handouts=sum(1 for v in by[x['id']] if v['handouts']),
                       q=' '.join([x['title'] or '', x['teacher'] or '', x['level'] or '', x['cat'], x['subject'] or '']
                                  + [video_search_text(v) for v in by[x['id']]]).lower())
                  for x in cloud_series() if by.get(x['id'])]
        maybe_sync_playlists(series)
        total = len(vids)
        groups = series_groups(series)
    for g in groups:
        g['n'] = len(g['items'])
    # 「繼續觀看」：最近一次開始觀看的單元（示範帳號大家共用，不顯示）
    last = None
    if l and not demo:
        titles = {v['id']: (v, x['title']) for g in groups for x in g['items'] for v in x['vids']}
        seen_ids = [i for i in sorted(watched, key=lambda i: watched[i]['at'] or '', reverse=True) if i in titles]
        if seen_ids:
            last = dict(v=titles[seen_ids[0]][0], title=titles[seen_ids[0]][1])
    # 首頁只放語言字卡，?grp= 才是該語言的課程（2026-12-30 使用者要求）
    grp = request.args.get('grp', '')
    if grp:
        groups = [x for x in groups if x['cat'] == grp]
        if not groups:
            return redirect(url_for('cls.cloud_home', student_id=student_id))
    eligible = bool(l and (demo or allowed is None or allowed))
    # 這裡列的科目全部算在不限堂數的方案時，不寫扣堂說明
    free = bool(grp and l and not demo and groups) and all(cloud_source(l['id'], v)['kind'] == 'free' for v in
                                                          {v['subject_id']: v for g in groups for x in g['items'] for v in x['vids']}.values())
    left = None
    if l:
        cards = [c for c in cards_of(l['id']) if c['state'] in ('on', 'makeup')]
        smap = subject_map()
        cl = [c for c in cards if any(s['subject_id'] in smap and smap[s['subject_id']]['grp'] == '雲端' for s in c['subjects'])]
        if cl:
            left = None if any(s['quota'] is None for c in cl for s in c['subjects'] if s['subject_id'] in smap and smap[s['subject_id']]['grp'] == '雲端') \
                else sum(max(0, g['left']) for c in cl for g in c['groups'] if g['key'] == '雲端')      # 只算雲端的堂數，不含同方案其他語言
    gift_cloud = sum(c['gift_cloud_left'] for c in cards_of(l['id']) if c['state'] in ('on', 'makeup')) if l else 0
    unlimited = bool(l and cl and left is None)
    left = None if unlimited or (left is None and not gift_cloud) else (left or 0) + gift_cloud      # 上方只顯示一個數字：雲端額度＋贈送雲端課
    return render_template('classes/student_cloud.html', student=student, l=l, groups=groups, grp=grp, watched=watched, hours=CLOUD_HOURS, eligible=eligible, total=total,
                           cloud_left=left, deduct=CLOUD_DEDUCT and not free, demo=demo, last=last)


def _student_video(student, vid):
    l = learner_of_student(student)
    if not l:
        abort(404)
    v = _video_or_404(vid)
    allowed = None if student.status == 'demo' else cloud_subjects_for(l['id'])
    if allowed is not None and v['subject_id'] not in allowed:
        abort(404)
    if v.get('series_id') and not q1('SELECT 1 FROM cloud_series WHERE id=? AND active=1', (v['series_id'],)):
        abort(404)
    return l, v


def _series_page(student, l, ser, v):
    """課程頁：左邊播放目前這一單元，右邊是課程內容（各單元清單）。"""
    maybe_sync_playlists([ser])
    units = cloud_videos(None if student.status == 'demo' else cloud_subjects_for(l['id']), series_id=ser['id'])
    watched = {r['video_id']: r for r in q('SELECT * FROM cloud_views WHERE learner_id=?', (l['id'],))}
    if v is None:
        if not units:
            abort(404)
        v = next((u for u in units if u['id'] not in watched), units[0])     # 從還沒看的第一個單元開始
    idx = next((i for i, x in enumerate(units) if x['id'] == v['id']), 0)
    seen, demo, yt = watched.get(v['id']), student.status == 'demo', yt_of(v)
    expired = seen if seen and not view_active(seen) else None      # 扣過堂但 48 小時已過：和沒看過一樣，重看要再扣
    if expired:
        seen = None
    src = cloud_source(l['id'], v) if CLOUD_DEDUCT and not seen and not demo else None
    preview = FREE_PREVIEW_SEC if (src and src['kind'] != 'free' and FREE_PREVIEW_SEC and (yt or v['kind'] == 'file')) else 0
    if preview:
        session['cloud_preview'] = sorted(set(session.get('cloud_preview', []) + [v['id']]))[-50:]   # 試看時才能拿影片檔、YouTube 影片代碼
    start = max(0, request.args.get('t', type=int) or 0) if seen else 0
    smap = subject_map()
    seen_cloud = bool(seen) and (seen['counted'] == 2 or seen['subject_id'] in smap and smap[seen['subject_id']]['grp'] == '雲端')
    if yt and yt['list']:
        v = dict(v, t0=0, t1=0, cuts='')     # 整個清單放在同一個單元時不裁切
    return render_template('classes/student_cloud_watch.html', student=student, l=l, ser=ser, grp=next((x['cat'] for x in cloud_series() if x['id'] == ser['id']), None), v=v, units=units, watched=watched,
                           seen=seen, expired=expired, active={k for k, r in watched.items() if view_active(r)}, hours=CLOUD_HOURS, embed=embed_of(v), yt=yt, cuts=cuts_of(v), wm=watermark_of(student, l), preview=preview, start=start, cost=cloud_cost(v),
                           prev_v=units[idx - 1] if idx > 0 else None, next_v=units[idx + 1] if idx + 1 < len(units) else None,
                           deduct=CLOUD_DEDUCT, demo=demo, seen_cloud=seen_cloud, src=src)


@bp.route('/classes/<int:student_id>/cloud/c/<int:series_id>')
def cloud_series_page(student_id, series_id):
    student = _student_or_404(student_id)
    l = learner_of_student(student)
    if not l:
        abort(404)
    ser = series_or_404(series_id)
    units = cloud_videos(None if student.status == 'demo' else cloud_subjects_for(l['id']), series_id=series_id)
    if not units:
        abort(404)
    return _series_page(student, l, ser, None)


@bp.route('/classes/<int:student_id>/cloud/cover/<int:series_id>')
def cloud_cover(student_id, series_id):
    _student_or_404(student_id)
    return _send_cover(series_or_404(series_id))


@bp.route('/classes/<int:student_id>/cloud/<int:vid>', methods=['GET', 'POST'])
def cloud_watch_page(student_id, vid):
    student = _student_or_404(student_id)
    l, v = _student_video(student, vid)
    if request.method == 'POST':
        if (v['pull'] or '').startswith('ing:'):      # 影片還在存入系統：不扣堂
            return redirect(url_for('cls.cloud_watch_page', student_id=student_id, vid=vid))
        if student.status == 'demo':
            flash('測試帳號僅供瀏覽。', 'warn')
            return redirect(url_for('cls.cloud_watch_page', student_id=student_id, vid=vid))
        ok, msg = cloud_watch(l['id'], v)
        if msg:
            flash(msg, 'ok' if ok else 'warn')
        t = request.form.get('t', type=int)     # 試看結束後確定扣堂：從試看停下的地方接著播
        return redirect(url_for('cls.cloud_watch_page', student_id=student_id, vid=vid, t=t if ok and t else None))
    ser = series_or_404(v['series_id']) if v.get('series_id') else dict(id=0, title=v['subject'], teacher='', level='', cat='', subject=v['subject'], cover='')
    return _series_page(student, l, ser, v)


@bp.route('/classes/<int:student_id>/cloud/<int:vid>/file')
def cloud_file(student_id, vid):
    student = _student_or_404(student_id)
    l, v = _student_video(student, vid)
    if student.status != 'demo' and not admin.current_user() and vid not in session.get('cloud_preview', []) and \
            not view_active(q1('SELECT * FROM cloud_views WHERE learner_id=? AND video_id=?', (l['id'], vid)), CLOUD_FILE_GRACE):
        abort(403)      # 還沒開始觀看（扣堂）、也沒開過試看頁的不能直接拿影片檔
    return _send_video(v)


@bp.route('/classes/<int:student_id>/cloud/<int:vid>/play')
def cloud_play(student_id, vid):
    """按下播放時才給 YouTube 影片代碼（2027-01-02 使用者要求：網頁原始碼不放影片代碼）。
    要登入、方案含這一科，而且已開始觀看或開過試看頁；要帶頁面上的代碼（X-Play），直接打開這個網址拿不到。
    用 GET 是因為唯讀人員預覽學生畫面時不能送出 POST。"""
    student = _student_or_404(student_id)
    l, v = _student_video(student, vid)
    if not secrets.compare_digest(request.headers.get('X-Play', '').encode(), student_csrf().encode()):
        abort(403)
    if student.status != 'demo' and vid not in session.get('cloud_preview', []) and \
            cloud_source(l['id'], v)['kind'] != 'free' and \
            not view_active(q1('SELECT * FROM cloud_views WHERE learner_id=? AND video_id=?', (l['id'], vid))):
        abort(403)
    yt = yt_of(v)
    if not yt:
        abort(404)
    r = jsonify(yt)
    r.headers['Cache-Control'] = 'no-store'
    return r


@bp.route('/classes/<int:student_id>/cloud/<int:vid>/handout')
@bp.route('/classes/<int:student_id>/cloud/<int:vid>/handout/<int:hid>')
def cloud_handout(student_id, vid, hid=None):
    """雲端課程講義：和影片一樣，按過「開始觀看」的學員才能下載（示範帳號、工作人員預覽可以看）。"""
    student = _student_or_404(student_id)
    l, v = _student_video(student, vid)
    if student.status != 'demo' and not admin.current_user():
        if not q1('SELECT 1 FROM cloud_views WHERE learner_id=? AND video_id=?', (l['id'], vid)):
            abort(403)
        h = _handout_or_404(v, hid)
        with Tx() as c:
            log(c, l['id'], '講義下載', f"下載雲端課程「{v['subject']} 第 {v['ep']} 回」講義 {h['name']}", by='學生')
    return _send_handout(_handout_or_404(v, hid))


def register(app, db, deps):
    """由 app.py 在 admin.register 之後呼叫。"""
    _['app'] = app
    _['db'] = db
    _.update(deps)
    init_db()
    import agreements      # 線上協議書：後台、學生頁掛在同一個藍圖，要在註冊之前載入
    agreements.register(app)
    import student_numbers      # 業務專區「新增學號」（後台頁面掛在同一個藍圖）
    import visitors      # 業務專區「訪客建檔」
    import pplus      # 業務專區「P+ 紀錄」
    import promos      # 業務專區「優惠活動」
    with Tx() as c:
        student_numbers.init_db(c)
        visitors.init_db(c)
        pplus.init_db(c)
        promos.init_db(c)
    line().register(app)   # LINE 綁定、通知、登入
    app.after_request(_ai_auto_after)
    app.register_blueprint(bp)
    app.jinja_env.globals['cls_nav_counts'] = nav_counts
    app.jinja_env.globals['cls_learner_of'] = learner_of_student
    app.jinja_env.globals['cls_csrf'] = student_csrf
    app.jinja_env.globals['cls_open'] = can_see
    app.jinja_env.globals['cls_learner_ok'] = learner_ok      # 看不到的學員不給學員頁連結
    app.jinja_env.globals['cls_branch_ok'] = branch_ok
    app.jinja_env.globals['cls_is_open'] = is_open
    app.jinja_env.globals['cls_stop_notices'] = stop_notices
    app.jinja_env.globals['cls_extra_branches'] = extra_branches_of
    import accounts
    accounts.purchase_hook = purchases_for_student_open
    accounts.cls_review_hook = dict(panel=approval_panel, apply=approval_apply, moved=moved_student, rebind=rebind_ok, purchases=student_purchases,
                                     add=add_learner_of, link=link_learner_of)
    if not q1("SELECT 1 FROM settings WHERE key='moved_open_v1'"):
        # 上線前已重新綁定、還在等開通的舊生一次開通（2026-12-30 使用者要求舊生跳過審核）
        try:
            with app.test_request_context():      # 寫操作紀錄要有請求環境
                accounts.open_moved_waiting()
            with Tx() as c:
                c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('moved_open_v1', '1')")
        except Exception:      # 不能讓網站開不起來；下次啟動再試
            app.logger.exception('已重新綁定的舊生一次開通失敗')
