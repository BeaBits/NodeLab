"""Common time series contract with provenance. All times are timezone-aware UTC."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import isfinite

KINDS = ("observed", "model_analysis", "forecast", "market_price", "estimated", "synthetic", "missing")


class DataError(ValueError):
    """The response cannot be used. The message is shown to the user."""


@dataclass
class Point:
    start: datetime
    end: datetime | None        # None for instantaneous values
    value: float | None         # None means missing, never zero
    quality: str = ""


@dataclass
class Series:
    name: str
    kind: str
    unit: str
    provider: str
    points: list
    semantics: str              # what a value refers to in time
    url: str = ""
    created: datetime | None = None
    reference: datetime | None = None
    position: tuple | None = None       # (lat, lon) of the returned value
    distance_km: float | None = None    # to the requested place
    retrieved: datetime | None = None
    sha256: str = ""
    stale: bool = False
    notes: list = field(default_factory=list)

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(self.kind)

    def at(self):
        return {p.start: p.value for p in self.points}

    def as_dict(self, points=True):
        d = {k: (iso(v) if isinstance(v, datetime) else v) for k, v in vars(self).items() if k != "points"}
        d["count"] = len(self.points)
        d["missing"] = sum(p.value is None for p in self.points)
        d["first"] = iso(self.points[0].start) if self.points else None
        d["last"] = iso(self.points[-1].start) if self.points else None
        if points:
            d["points"] = [[iso(p.start), iso(p.end) if p.end else None, p.value, p.quality] for p in self.points]
        return d


def iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc(text):
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise DataError(f"Tidsstämpel utan tidszon: {text}")
    return t.astimezone(timezone.utc)


def number(v, what):
    """A finite JSON number. Text, booleans, NaN and infinity are rejected."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v):
        raise DataError(f"{what}: ett värde är inte ett giltigt tal")
    return float(v)


def ordered(points, what):
    """Ascending order. Identical duplicates are dropped, conflicting ones are an error."""
    out = []
    for p in sorted(points, key=lambda p: p.start):
        if out and out[-1].start == p.start:
            if (out[-1].value, out[-1].end) != (p.value, p.end):
                raise DataError(f"{what}: två olika värden för {iso(p.start)}")
            continue
        out.append(p)
    if not out:
        raise DataError(f"{what}: svaret innehåller inga värden")
    return out
