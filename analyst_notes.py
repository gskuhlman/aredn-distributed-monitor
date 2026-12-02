"""Analyst notes: Markdown about this particular mesh (sites, timeline, how to
read some rows, known findings) for a person or an AI working with a backup or
download. Admins edit it on /admin; data_dictionary puts it in the guide
(`_readme` in every backup and download, and the schema.md download).
Every save is kept as a new row; the newest row is the current text."""

import database

MAX_CHARS = 200_000


def ensure_tables(conn=None):
    sql = '''CREATE TABLE IF NOT EXISTS analyst_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                author TEXT,
                saved_at TEXT DEFAULT (datetime('now', 'localtime')))'''
    if conn is not None:
        conn.execute(sql)
        return
    with database.get_connection() as c:
        c.execute(sql)


def current(conn=None):
    """{text, author, saved_at, versions} or None when nothing was saved. With
    conn (e.g. a backup copy) read from it and never create the table."""
    def read(c):
        try:
            row = c.execute('SELECT text, author, saved_at FROM analyst_notes ORDER BY id DESC LIMIT 1').fetchone()
            n = c.execute('SELECT COUNT(*) FROM analyst_notes').fetchone()[0]
        except Exception:
            return None
        return {'text': row[0], 'author': row[1], 'saved_at': row[2], 'versions': n} if row else None
    if conn is not None:
        return read(conn)
    ensure_tables()
    with database.get_connection() as c:
        return read(c)


def save(text, author=None):
    text = str(text or '').replace('\r\n', '\n').strip()
    if len(text) > MAX_CHARS:
        raise ValueError(f'Keep it under {MAX_CHARS:,} characters.')
    ensure_tables()
    with database.get_connection() as c:
        c.execute('INSERT INTO analyst_notes (text, author) VALUES (?, ?)', (text, author))
    return current()
