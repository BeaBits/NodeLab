"""Day-ahead spot prices. Energy price only: no grid fee, energy tax or VAT."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .geo import ZONES
from .series import DataError, Point, Series, number, ordered, utc

STOCKHOLM = ZoneInfo("Europe/Stockholm")


def price_url(day: date, zone: str):
    if zone not in ZONES:
        raise DataError("Välj elområde SE1, SE2, SE3 eller SE4.")
    return f"https://www.elprisetjustnu.se/api/v1/prices/{day.year}/{day:%m-%d}_{zone}.json"


def day_bounds(day: date):
    """Start and end in UTC of a Swedish calendar day: 23, 24 or 25 hours."""
    a = datetime(day.year, day.month, day.day, tzinfo=STOCKHOLM)
    n = day + timedelta(days=1)
    b = datetime(n.year, n.month, n.day, tzinfo=STOCKHOLM)
    return a.astimezone(timezone.utc), b.astimezone(timezone.utc)


def parse_prices(raw, day: date, zone: str):
    try:
        pts = [Point(utc(r["time_start"]), utc(r["time_end"]), number(r["SEK_per_kWh"], "Elpris")) for r in raw]
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        if isinstance(e, DataError):
            raise
        raise DataError("Elpris: oväntat svarsformat") from e
    pts = ordered(pts, "Elpris")
    a, b = day_bounds(day)
    for p in pts:
        if p.end - p.start not in (timedelta(minutes=15), timedelta(hours=1)):
            raise DataError("Elpris: intervallet är varken 15 eller 60 minuter")
        if p.start < a or p.end > b:
            raise DataError("Elpris: svaret innehåller tider utanför det valda dygnet")
        if (p.start - a) % (p.end - p.start):
            raise DataError("Elpris: ett intervall börjar inte på hel kvart eller timme")
    for p, q in zip(pts, pts[1:]):
        if q.start < p.end:
            raise DataError("Elpris: två prisintervall överlappar")
    s = Series("price", "market_price", "SEK/kWh", "Elpriset just nu.se", pts, "gäller hela intervallet")
    s.notes.append(f"{zone}. Spotpris utan nätavgift, energiskatt och moms.")
    miss = 96 * (b - a) // timedelta(days=1) - sum((p.end - p.start) // timedelta(minutes=15) for p in pts)
    if miss:
        s.notes.append(f"{miss} kvartar saknar pris.")
    return s


def quarters(series, day: date):
    """Price per quarter of the Swedish day; None where the source has a gap."""
    a, b = day_bounds(day)
    out = [None] * ((b - a) // timedelta(minutes=15))
    for p in series.points:
        i = (p.start - a) // timedelta(minutes=15)
        for j in range((p.end - p.start) // timedelta(minutes=15)):
            out[i + j] = p.value
    return out
