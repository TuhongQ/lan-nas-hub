"""Account metadata only. OAuth credentials never enter the Hub database."""
from contextlib import closing
import sqlite3
import uuid
import hashlib

DEFAULT = 'primary'


def database(root):
    return sqlite3.connect(root/'accounts.sqlite3', timeout=8)


def initialize(root):
    with closing(database(root)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS accounts (
            id TEXT PRIMARY KEY, platform TEXT NOT NULL, identity TEXT NOT NULL,
            label TEXT NOT NULL, cap INTEGER NOT NULL, enabled INTEGER NOT NULL,
            UNIQUE(platform, identity))""")
        db.execute("INSERT OR IGNORE INTO accounts VALUES (?,?,?,?,?,1)",
                   (DEFAULT, 'youtube', 'UCGZpTATOMzOl5WvjUKeIVDg', '阿Q日記_JournalTV', 10))
        for platform in ('bilibili-web','douyin-web','xiaohongshu-web'):
            # Browser targets are placeholders, never authenticated API accounts.
            key = hashlib.sha256(('browser:'+platform).encode()).hexdigest()[:32]
            db.execute("INSERT OR IGNORE INTO accounts VALUES (?,?,?,?,?,1)",
                       (key,platform,'browser','当前浏览器',10))
        db.execute("PRAGMA user_version=2")


def accounts(root):
    if not (root/'accounts.sqlite3').exists():
        initialize(root)
    with closing(sqlite3.connect((root/'accounts.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        return {row['id']:dict(row) for row in db.execute('SELECT * FROM accounts ORDER BY rowid')}


def configure(root, platform, identity, label, cap, enabled, key=None):
    initialize(root)
    with closing(database(root)) as db, db:
        if key:
            result=db.execute("""UPDATE accounts SET label=?,cap=?,enabled=?
                WHERE id=? AND platform=? AND identity=?""",(label,cap,int(enabled),key,platform,identity))
            if not result.rowcount:
                raise ValueError('账号身份不可修改')
        else:
            key=uuid.uuid4().hex
            db.execute('INSERT INTO accounts VALUES(?,?,?,?,?,?)',
                       (key,platform,identity,label,cap,int(enabled)))
    return key
