"""Remember explicit OBS track choices against the identity of a recording."""
from __future__ import annotations
import json
from pathlib import Path
from . import storage
from .cache import fingerprint
KEYS=("game","mic","audio")

def validate(roles,n):
    if not isinstance(roles,dict) or any(k not in roles for k in KEYS):raise ValueError("Неполный выбор дорожек")
    result={k:roles[k] for k in KEYS}
    if any(v is not None and (type(v) is not int or not 0<=v<n) for v in result.values()):raise ValueError("Дорожка не существует")
    return result

def table(con):
    con.execute("CREATE TABLE IF NOT EXISTS source_tracks(path TEXT PRIMARY KEY,identity TEXT NOT NULL,roles TEXT NOT NULL)")

def save(media,roles,expected=None):
    identity=tuple(fingerprint(media.path))
    if expected is not None and identity!=tuple(expected):raise ValueError("Исходник изменился")
    clean=validate(roles,len(media.audio))
    with storage.db() as con:
        table(con)
        if tuple(fingerprint(media.path))!=identity:raise ValueError("Исходник изменился")
        con.execute("INSERT OR REPLACE INTO source_tracks VALUES(?,?,?)",(identity[0],json.dumps(identity),json.dumps(clean)))
    return clean

def get(path,n=None,identity=None):
    try:
        actual=tuple(fingerprint(path))
        if identity is not None and actual!=tuple(identity):return None
        with storage.db() as con:
            table(con)
            row=con.execute("SELECT roles FROM source_tracks WHERE path=? AND identity=?",(actual[0],json.dumps(actual))).fetchone()
        if not row:return None
        roles=json.loads(row[0])
        return validate(roles,n if n is not None else 1024)
    except (OSError,ValueError,TypeError):return None

def reset(media,expected=None):
    """Forget only the explicit mapping for the unchanged recording."""
    actual=tuple(fingerprint(media.path))
    if expected is not None and actual!=tuple(expected):raise ValueError("Исходник изменился")
    with storage.db() as con:
        table(con)
        if tuple(fingerprint(media.path))!=actual:raise ValueError("Исходник изменился")
        con.execute("DELETE FROM source_tracks WHERE path=? AND identity=?",(actual[0],json.dumps(actual)))
