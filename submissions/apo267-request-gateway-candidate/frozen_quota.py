"""Host-side candidate. The dispatcher supplies an owner-only directory per run and stage."""
import sqlite3
from pathlib import Path

def provision(path, limit):
    if type(limit) is not int or limit < 0:
        raise ValueError("invalid frozen quota")
    path = Path(path)
    with path.open("xb"):
        pass
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE budget (remaining INTEGER NOT NULL CHECK (remaining >= 0))")
        conn.execute("INSERT INTO budget VALUES (?)", (limit,))

def reserve(path):
    uri = Path(path).resolve().as_uri() + "?mode=rw"
    with sqlite3.connect(uri, uri=True, timeout=5) as conn:
        result = conn.execute("UPDATE budget SET remaining = remaining - 1 WHERE remaining > 0")
        if result.rowcount > 1:
            raise ValueError("corrupt ledger")
        return result.rowcount == 1
