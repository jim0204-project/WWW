"""SQLite 資料庫：每個執行緒一條連線，WAL 模式。"""
from __future__ import annotations

import os
import sqlite3
import threading
import weakref

from .config import DATA, DB_PATH, LIB_SPAN, current_lib

_local = threading.local()
wlock = threading.RLock()   # 行程內的寫入互斥，避免多執行緒同時寫入互卡

SCHEMA = """
CREATE TABLE IF NOT EXISTS media(
  id        INTEGER PRIMARY KEY,
  path      TEXT NOT NULL UNIQUE,
  name      TEXT NOT NULL,
  ext       TEXT NOT NULL,
  kind      INTEGER NOT NULL,
  size      INTEGER NOT NULL,
  mtime     REAL NOT NULL,
  taken_at  TEXT NOT NULL,
  taken_src TEXT NOT NULL,
  year      INTEGER NOT NULL,
  month     INTEGER NOT NULL,
  day       INTEGER NOT NULL,
  width     INTEGER,
  height    INTEGER,
  duration  REAL,
  lat       REAL,
  lon       REAL,
  place_id  INTEGER,
  camera    TEXT,
  vcodec    TEXT,
  dhash     INTEGER,
  sha       TEXT,
  processed INTEGER NOT NULL DEFAULT 0,
  error     TEXT
);
CREATE INDEX IF NOT EXISTS ix_media_taken ON media(taken_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS ix_media_ym ON media(year, month);
CREATE INDEX IF NOT EXISTS ix_media_size ON media(size);
CREATE INDEX IF NOT EXISTS ix_media_geo ON media(lat, lon);
CREATE INDEX IF NOT EXISTS ix_media_place ON media(place_id);
CREATE INDEX IF NOT EXISTS ix_media_sha ON media(sha);
CREATE INDEX IF NOT EXISTS ix_media_dhash ON media(dhash);
CREATE INDEX IF NOT EXISTS ix_media_proc ON media(processed);

CREATE TABLE IF NOT EXISTS places(
  id      INTEGER PRIMARY KEY,
  cc      TEXT NOT NULL,
  country TEXT NOT NULL,
  region  TEXT NOT NULL,
  city    TEXT NOT NULL,
  lat     REAL,
  lon     REAL,
  UNIQUE(cc, region, city)
);

CREATE TABLE IF NOT EXISTS persons(
  id         INTEGER PRIMARY KEY,
  name       TEXT,
  cover_face INTEGER,
  hidden     INTEGER NOT NULL DEFAULT 0,
  created    REAL
);

CREATE TABLE IF NOT EXISTS faces(
  id        INTEGER PRIMARY KEY,
  media_id  INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  x REAL, y REAL, w REAL, h REAL,
  score     REAL,
  size_px   INTEGER,
  emb       BLOB,
  person_id INTEGER,
  manual    INTEGER NOT NULL DEFAULT 0,
  locked    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_faces_media ON faces(media_id);

CREATE TABLE IF NOT EXISTS person_reject(
  a INTEGER NOT NULL,
  b INTEGER NOT NULL,
  PRIMARY KEY(a, b)
);

CREATE TABLE IF NOT EXISTS organize_log(
  id       INTEGER PRIMARY KEY,
  batch    TEXT NOT NULL,
  media_id INTEGER,
  old_path TEXT NOT NULL,
  new_path TEXT NOT NULL,
  ts       REAL NOT NULL,
  undone   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_orglog_batch ON organize_log(batch);

CREATE TABLE IF NOT EXISTS face_reject(
  face_id   INTEGER NOT NULL REFERENCES faces(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL,
  PRIMARY KEY(face_id, person_id)
);
CREATE INDEX IF NOT EXISTS ix_reject_person ON face_reject(person_id);

CREATE TABLE IF NOT EXISTS person_link(
  a INTEGER NOT NULL,
  b INTEGER NOT NULL,
  PRIMARY KEY(a, b)
);

CREATE TABLE IF NOT EXISTS pair_model(
  a     INTEGER NOT NULL,
  b     INTEGER NOT NULL,
  sig   TEXT NOT NULL,
  model BLOB NOT NULL,
  PRIMARY KEY(a, b)
);

CREATE TABLE IF NOT EXISTS media_emb(
  media_id INTEGER PRIMARY KEY REFERENCES media(id) ON DELETE CASCADE,
  emb      BLOB,
  flags    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS media_text(
  media_id INTEGER PRIMARY KEY REFERENCES media(id) ON DELETE CASCADE,
  text     TEXT,
  norm     TEXT NOT NULL DEFAULT '',
  v        INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS kv(
  key   TEXT PRIMARY KEY,
  value TEXT
);
"""


class _Conn(sqlite3.Connection):
    """內建的連線類別不能建立弱參照，子類別可以。"""


_all: dict[int, weakref.WeakSet] = {}


def db_path(lib: int):
    return DB_PATH if lib == 1 else DB_PATH.with_name(f"{DB_PATH.stem}-{lib}{DB_PATH.suffix}")


def conn() -> sqlite3.Connection:
    lib = current_lib()
    pool = _local.__dict__.setdefault("pool", {})
    c = pool.get(lib)
    if c is None:
        DATA.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(str(db_path(lib)), timeout=60, check_same_thread=False, factory=_Conn)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA temp_store=MEMORY")
        c.execute("PRAGMA cache_size=-65536")
        pool[lib] = c
        _all.setdefault(lib, weakref.WeakSet()).add(c)
    return c


def drop(lib: int) -> None:
    """關閉並刪除某位使用者的資料庫檔。"""
    with wlock:
        for c in list(_all.pop(lib, ())):
            c.close()
    for suffix in ("-wal", "-shm", ""):
        p = db_path(lib)
        p.with_name(p.name + suffix).unlink(missing_ok=True)


def init() -> None:
    with wlock:
        c = conn()
        lib = current_lib()
        if lib == 1:
            c.executescript(SCHEMA)
        else:
            # 其他使用者的編號從自己的區間開始，且永不重複使用
            c.executescript(SCHEMA.replace("INTEGER PRIMARY KEY,", "INTEGER PRIMARY KEY AUTOINCREMENT,"))
            for t in ("media", "persons", "faces"):
                c.execute("INSERT INTO sqlite_sequence(name, seq) SELECT ?, ? WHERE NOT EXISTS "
                          "(SELECT 1 FROM sqlite_sequence WHERE name=?)", (t, (lib - 1) * LIB_SPAN, t))
        # 舊版資料庫補上新欄位
        for tab, col, typ in (("media", "category", "TEXT"), ("media", "cat_manual", "INTEGER NOT NULL DEFAULT 0"),
                              ("faces", "guess", "INTEGER"),                                    # 待確認：可能是哪一位
                              ("media", "taken_orig", "TEXT"), ("media", "twin_of", "INTEGER"),   # 同一張的另一份：代表是哪個編號
                              ("faces", "quality", "REAL"), ("faces", "fake", "REAL"),
                              ("faces", "hint", "INTEGER"), ("faces", "hint_sim", "REAL"),      # 零散的臉可能是誰
                              ("face_reject", "soft", "INTEGER NOT NULL DEFAULT 0"),            # 1：原本就不在那個人底下
                              ("pair_model", "sure", "REAL"),                                   # 自動調整出來的把握標準
                              ("persons", "nonhuman", "INTEGER NOT NULL DEFAULT 0"),
                              ("persons", "nh_manual", "INTEGER NOT NULL DEFAULT 0"),
                              ("persons", "nh_n", "INTEGER NOT NULL DEFAULT 0")):
            if col not in {r[1] for r in c.execute(f"PRAGMA table_info({tab})")}:
                c.execute(f"ALTER TABLE {tab} ADD COLUMN {col} {typ}")
        c.execute("CREATE INDEX IF NOT EXISTS ix_faces_pm ON faces(person_id, media_id)")       # 依人物找照片
        c.execute("DROP INDEX IF EXISTS ix_faces_person")                                        # 被上面那個取代
        c.execute("CREATE INDEX IF NOT EXISTS ix_faces_guess ON faces(guess)")
        c.execute("CREATE INDEX IF NOT EXISTS ix_faces_hint ON faces(hint)")
        c.execute("CREATE INDEX IF NOT EXISTS ix_media_cat ON media(category)")
        c.execute("CREATE INDEX IF NOT EXISTS ix_media_twin ON media(twin_of) WHERE twin_of IS NOT NULL")
        c.commit()


def q(sql: str, params=()) -> list[sqlite3.Row]:
    return conn().execute(sql, params).fetchall()


def q1(sql: str, params=()):
    return conn().execute(sql, params).fetchone()


def val(sql: str, params=(), default=None):
    r = q1(sql, params)
    return r[0] if r is not None else default


def col(sql: str, params=()) -> list:
    """只取第一欄。"""
    return [r[0] for r in q(sql, params)]


def count(what: str, params=()) -> int:
    """count("media WHERE kind=0")"""
    return val(f"SELECT COUNT(*) FROM {what}", params)


def marks(items) -> str:
    """IN (…) 用的問號。"""
    return ",".join("?" * len(items))


def execute(sql: str, params=()) -> sqlite3.Cursor:
    with wlock:
        c = conn()
        cur = c.execute(sql, params)
        c.commit()
        return cur


def executemany(sql: str, seq) -> None:
    with wlock:
        c = conn()
        c.executemany(sql, seq)
        c.commit()


def relocate(mid: int, rel: str, *more: tuple) -> None:
    """檔案換了位置或名字。more：要在同一次交易裡一起執行的 (SQL, 參數)。"""
    with wlock:
        c = conn()
        c.execute("UPDATE media SET path=?, name=?, ext=? WHERE id=?", (rel, *names(rel), mid))
        for sql, params in more:
            c.execute(sql, params)
        c.commit()


def names(rel: str) -> tuple[str, str]:
    """相對路徑 → (檔名, 小寫副檔名)"""
    return os.path.basename(rel), os.path.splitext(rel)[1].lower()


def kv_get(key: str, default=None):
    return val("SELECT value FROM kv WHERE key=?", (key,), default)


def kv_set(key: str, value) -> None:
    execute("INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, None if value is None else str(value)))
