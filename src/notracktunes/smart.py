"""Smart playlists: saved rules that are evaluated against the library whenever you open them.

Rules are validated against a fixed list of fields and operators and turned into parameterised SQL;
user input never becomes SQL text.
"""

from __future__ import annotations

import time

from pydantic import BaseModel, Field, field_validator

from .db import Database

# field -> (SQL expression, kind)
FIELDS = {
    "artist": ("COALESCE(t.albumartist, t.artist)", "text"),
    "track_artist": ("t.artist", "text"),
    "album": ("t.album", "text"),
    "title": ("t.title", "text"),
    "genre": ("t.genre", "text"),
    "format": ("t.format", "text"),
    "year": ("t.year", "number"),
    "duration": ("t.duration", "number"),       # seconds
    "plays": ("t.plays", "number"),
    "rating": ("t.rating", "number"),           # stars 0-5 (0 = not rated)
    "loved": ("t.loved", "number"),             # 1 = favourite
    "added_days": ("t.added", "age"),           # added within / more than N days ago
    "played_days": ("(SELECT MAX(h.at) FROM play_history h WHERE h.track_id = t.id)", "age"),  # last played
}
OPS = {
    "text": {"is", "is_not", "contains", "not_contains"},
    "number": {"eq", "gte", "lte", "between"},
    "age": {"within", "older", "never"},
}
SORTS = {
    "random": "RANDOM()",
    "most_played": "t.plays DESC, t.artist, t.title",
    "least_played": "t.plays ASC, t.artist, t.title",
    "recently_added": "t.added DESC",
    "recently_played": "(SELECT MAX(h.at) FROM play_history h WHERE h.track_id = t.id) DESC",
    "artist": "COALESCE(t.albumartist, t.artist) COLLATE NOCASE, t.album COLLATE NOCASE, t.disc_no, t.track_no",
    "title": "t.title COLLATE NOCASE",
    "rating": "t.rating DESC, t.loved DESC, t.plays DESC",
    "year": "t.year DESC, t.album, t.track_no",
}


class Rule(BaseModel):
    field: str
    op: str
    value: str | float | int | None = None
    value2: float | int | None = None

    @field_validator("field")
    @classmethod
    def _field(cls, v):
        if v not in FIELDS:
            raise ValueError(f"unknown field {v!r}")
        return v


class Rules(BaseModel):
    match: str = Field("all", pattern="^(all|any)$")
    rules: list[Rule] = Field(default_factory=list, max_length=20)
    sort: str = Field("artist")
    limit: int | None = Field(None, ge=1, le=5000)

    @field_validator("sort")
    @classmethod
    def _sort(cls, v):
        if v not in SORTS:
            raise ValueError(f"unknown sort {v!r}")
        return v


class SmartIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    rules: Rules


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        raise ValueError("a number is needed") from None


def _like(v: str) -> str:
    return "%" + v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def where(rules: Rules, now: float | None = None) -> tuple[str, list]:
    now = time.time() if now is None else now
    parts, params = [], []
    for r in rules.rules:
        expr, kind = FIELDS[r.field]
        if r.op not in OPS[kind]:
            raise ValueError(f"{r.op!r} doesn't work with {r.field}")
        if kind == "text":
            v = str(r.value or "")[:200]
            if r.op == "is":
                parts.append(f"{expr} = ? COLLATE NOCASE"); params.append(v)
            elif r.op == "is_not":
                parts.append(f"COALESCE({expr}, '') <> ? COLLATE NOCASE"); params.append(v)
            elif r.op == "contains":
                parts.append(f"{expr} LIKE ? ESCAPE '\\'"); params.append(_like(v))
            else:
                parts.append(f"COALESCE({expr}, '') NOT LIKE ? ESCAPE '\\'"); params.append(_like(v))
        elif kind == "number":
            if r.op == "between":
                parts.append(f"{expr} BETWEEN ? AND ?"); params += [_num(r.value), _num(r.value2)]
            else:
                parts.append(f"{expr} {({'eq': '=', 'gte': '>=', 'lte': '<='})[r.op]} ?"); params.append(_num(r.value))
        else:  # age in days
            if r.op == "never":
                parts.append(f"{expr} IS NULL")
            else:
                cutoff = now - _num(r.value) * 86400
                parts.append(f"{expr} >= ?" if r.op == "within" else f"({expr} < ? OR {expr} IS NULL)")
                params.append(cutoff)
    if not parts:
        return "1", []
    return "(" + (" AND " if rules.match == "all" else " OR ").join(parts) + ")", params


def evaluate(db: Database, rules: Rules, columns: str) -> list[dict]:
    w, params = where(rules)
    sql = f"SELECT {columns} FROM tracks t WHERE {w} ORDER BY {SORTS[rules.sort]}"
    if rules.limit:
        sql += " LIMIT ?"; params.append(rules.limit)
    return [dict(r) for r in db.execute(sql, tuple(params))]
