"""Place checks: inside Sweden, and a suggested price zone that the user must confirm.

Zone shapes come from entsoe-py (MIT). They are approximate: Hofors, which lies in two
zones, is about 45 km from the drawn border. They are a suggestion, never proof of a
grid connection.
"""
import json
from functools import lru_cache
from math import asin, cos, hypot, radians, sin, sqrt
from pathlib import Path

ZONES = ("SE1", "SE2", "SE3", "SE4")
BORDER_KM = 60


def distance_km(a, b):
    la1, lo1, la2, lo2 = map(radians, (*a, *b))
    h = sin((la2 - la1) / 2)**2 + cos(la1) * cos(la2) * sin((lo2 - lo1) / 2)**2
    return 12742 * asin(sqrt(h))


@lru_cache
def _shapes():
    here = Path(__file__).parent
    m = json.loads((here.parent / "web/data/map.json").read_text(encoding="utf-8"))
    sweden = []
    for f in m["sweden"]["features"]:
        g = f["geometry"]
        sweden += [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
    return sweden, json.loads((here / "zones.json").read_text(encoding="utf-8"))


def _inside(polys, lat, lon):
    for rings in polys:
        odd = False
        for r in rings:
            for (x1, y1), (x2, y2) in zip(r, r[1:]):
                if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                    odd = not odd
        if odd:
            return True
    return False


def _border_km(polys, lat, lon):
    k, best = cos(radians(lat)), 1e9
    for rings in polys:
        for r in rings:
            for (x1, y1), (x2, y2) in zip(r, r[1:]):
                ax, ay, bx, by = (x1 - lon) * k, y1 - lat, (x2 - lon) * k, y2 - lat
                dx, dy = bx - ax, by - ay
                n = dx * dx + dy * dy
                t = max(0, min(1, -(ax * dx + ay * dy) / n)) if n else 0
                best = min(best, hypot(ax + t * dx, ay + t * dy))
    return best * 111.2


def in_sweden(lat, lon, margin_km=2):
    s = _shapes()[0]
    return _inside(s, lat, lon) or _border_km(s, lat, lon) <= margin_km


def suggest_zone(lat, lon):
    """{zone, near_border, other, border_km}. zone is None outside Sweden."""
    if not in_sweden(lat, lon):
        return dict(zone=None, near_border=False, other=None, border_km=None)
    d = sorted((0 if _inside(p, lat, lon) else _border_km(p, lat, lon), z) for z, p in _shapes()[1].items())
    km = round(d[1][0], 1)
    return dict(zone=d[0][1], near_border=km < BORDER_KM, other=d[1][1] if km < BORDER_KM else None, border_km=km)
