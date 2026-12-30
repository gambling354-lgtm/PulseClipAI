"""Optional public OpenDota match lookup for precise player kill timestamps.

This network request is only made after the user enters a match ID. No API key,
Steam credentials, or account secret is requested or stored.
"""
from __future__ import annotations
import json, re
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

MAX_BYTES=20*1024*1024
MATCH_ID=re.compile(r"^[0-9]{5,20}$")

def fetch_match(match_id, timeout=20, stop=None):
    from .core import Cancelled
    value=str(match_id).strip()
    if not MATCH_ID.fullmatch(value):raise ValueError("Match ID должен содержать 5–20 цифр")
    if stop and stop.is_set():raise Cancelled("Операция отменена")
    url=f"https://api.opendota.com/api/matches/{value}"
    req=Request(url,headers={"User-Agent":"PulseClipAI/0.25 (optional public match lookup)","Accept":"application/json"})
    try:
        with urlopen(req,timeout=timeout) as response:
            raw=response.read(MAX_BYTES+1)
    except HTTPError as exc:
        if exc.code==404:raise ValueError("Матч не найден в OpenDota") from exc
        raise ValueError(f"OpenDota вернул HTTP {exc.code}") from exc
    except (URLError,TimeoutError,OSError) as exc:
        raise ValueError("Не удалось получить матч из OpenDota: "+str(exc)) from exc
    if stop and stop.is_set():raise Cancelled("Операция отменена")
    if len(raw)>MAX_BYTES:raise ValueError("Ответ OpenDota превышает 20 МБ")
    try:data=json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError,json.JSONDecodeError) as exc:raise ValueError("OpenDota вернул некорректный JSON") from exc
    if not isinstance(data,dict) or not isinstance(data.get("players"),list):
        raise ValueError("Ответ OpenDota не содержит список игроков")
    if not any(isinstance(p,dict) and isinstance(p.get("kills_log"),list) and p["kills_log"] for p in data["players"]):
        raise ValueError("У матча пока нет разобранного kills_log. Повторите импорт после обработки реплея в OpenDota.")
    return data
