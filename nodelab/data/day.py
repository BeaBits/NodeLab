"""One Swedish calendar day: collect sources, report their status, build engine inputs.

The result is a simulated scenario under current conditions, not a measured station.
"""
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from ..synthetic import clear_sky, traffic_day
from . import price, smhi, traffic
from .client import Raw
from .series import DataError, Point, Series, iso

SAMPLES = Path(__file__).parent.parent / "samples"
SAMPLE_PLACE, SAMPLE_DAY = (58.5812, 16.158), date(2026, 12, 25)


@dataclass
class DayData:
    place: tuple
    zone: str
    day: date
    frozen: bool = False
    series: dict = field(default_factory=dict)
    status: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)


def _add(d, key, raw, parse, covers=None):
    """Parse one source. A failing source becomes a status and never stops the others."""
    r = None
    try:
        r = raw()
        try:
            got = parse(r.json())
        except (KeyError, TypeError, ValueError, AttributeError, IndexError) as e:
            r.forget()
            raise e if isinstance(e, DataError) else DataError("Källan svarade i ett oväntat format.") from e
        got = got if isinstance(got, dict) else {key: got}
        for name, s in got.items():
            s.url, s.retrieved, s.sha256, s.stale = r.url, r.retrieved, r.sha256, r.stale
            d.series[key if len(got) == 1 else f"{key}.{name}"] = s
        d.raw[key] = r
        s = next(iter(got.values()))
        d.status[key] = dict(status="stale" if r.stale else "ok", kind=s.kind, provider=s.provider,
                             message="Källan svarar inte. Sparade data används." if r.stale else "")
    except DataError as e:
        d.status[key] = dict(status="error", kind="missing", message=str(e))


def _collect(d, get):
    la, lo = d.place
    yesterday = d.day - timedelta(days=1)
    _add(d, "price", lambda: get("price"), lambda j: price.parse_prices(j, d.day, d.zone))
    _add(d, "price_before", lambda: get("price_before"), lambda j: price.parse_prices(j, yesterday, d.zone))
    _add(d, "mesan", lambda: get("mesan"), lambda j: smhi.parse_mesan(j, d.place))
    _add(d, "snow", lambda: get("snow"), lambda j: smhi.parse_snow(j, d.place))
    if "price" in d.series and None in price.quarters(d.series["price"], d.day):
        d.status["price"].update(status="partial", message="Priset har luckor för dygnet.")
    d.status["traffic"] = dict(kind="synthetic", **traffic.status())
    return d


def fetch(client, place, zone, day):
    la, lo = (round(v, 3) for v in place)
    plan = {"price": (price.price_url(day, zone), 86400),
            "price_before": (price.price_url(day - timedelta(days=1), zone), 86400 * 30),
            "mesan": (smhi.mesan_url(la, lo), 1800), "snow": (smhi.snow_url(la, lo), 1800)}
    return _collect(DayData(place, zone, day), lambda k: client.get(*plan[k]))


def sample(zone="SE3"):
    """Frozen SMHI responses for Norrköping, 25 December 2026, and a synthetic price. Works without a network."""
    m = json.loads((SAMPLES / "manifest.json").read_text(encoding="utf-8"))
    urls = {x["filename"]: x["source_url"] for x in m["datasets"]}
    names = {"price": f"price_{zone}_2026-12-25.json", "mesan": "mesan_norrkoping.json", "snow": "snow_norrkoping.json"}

    def get(key):
        if key not in names:
            raise DataError("Ingår inte i det frysta exemplet.")
        n = names[key]
        return Raw((SAMPLES / n).read_bytes(), urls[n], datetime(2026, 12, 24, 23, 48, tzinfo=timezone.utc))
    d = _collect(DayData(SAMPLE_PLACE, zone, SAMPLE_DAY, frozen=True), get)
    s = d.series["price"]
    s.kind, s.provider = "synthetic", "NodeLab"
    s.notes[:] = [f"{zone}. Syntetisk prisprofil, inte marknadspriser."]
    d.status["price"].update(kind=s.kind, provider=s.provider)
    return d


def _hourly(d, name, hours):
    """Analysis where it exists, else forecast at exactly that hour. Gaps stay missing."""
    out, kinds = [], set()
    a = d.series.get(f"mesan.{name}")
    f = d.series.get(f"snow.{name}")
    a, f = (s.at() if s else {} for s in (a, f))
    for h in hours:
        v, k = (a[h], "model_analysis") if a.get(h) is not None else (f.get(h), "forecast")
        out.append(v)
        if v is not None:
            kinds.add(k)
    return out, sorted(kinds)


MAX_GAP = 2     # hours


def bridge(values):
    """Straight line over gaps of at most MAX_GAP hours with known values on both sides.

    The analysis ends at the latest hour and the forecast starts at the next full hour after it
    was made, so an hour in between is often missing. Returns the values and the filled positions.
    """
    out, filled, i = list(values), [], 0
    while i < len(out):
        if out[i] is None:
            j = i
            while j < len(out) and out[j] is None:
                j += 1
            if 0 < i and j < len(out) and j - i <= MAX_GAP:
                for k in range(i, j):
                    out[k] = out[i - 1] + (out[j] - out[i - 1]) * (k - i + 1) / (j - i + 1)
                    filled.append(k)
            i = j
        i += 1
    return out, filled


def coverage(d):
    """Which inputs exist for every step of the day, and what stops a run."""
    a, b = price.day_bounds(d.day)
    hours = [a + timedelta(hours=i) for i in range((b - a) // timedelta(hours=1))]
    q = price.quarters(d.series["price"], d.day) if "price" in d.series else [None] * (len(hours) * 4)
    temp, tk = _hourly(d, "temperature", hours)
    cloud, ck = _hourly(d, "cloud", hours)
    # Shown to the user, who decides. Prices are never filled.
    gap = [iso(h) for h, t, m in zip(hours, temp, cloud) if t is None or m is None]
    fillable = bool(gap) and None not in bridge(temp)[0] + bridge(cloud)[0]
    return dict(weather_gaps=gap, weather_fillable=fillable, hours=hours, price=q, temperature=temp, cloud=cloud, kinds=dict(temperature=tk, cloud=ck),
                have=dict(price=sum(x is not None for x in q), temperature=sum(x is not None for x in temp),
                          cloud=sum(x is not None for x in cloud)),
                need=dict(price=len(q), temperature=len(hours), cloud=len(hours)))


def build_inputs(d, cfg, estimate_solar, approved_gaps=()):
    """Engine inputs, provenance, notes and derived series. Never changes `d`, which
    several runs share. Raises DataError rather than filling a gap.

    `approved_gaps` holds the hours the user has agreed to fill. They must be exactly the hours
    that are missing, so an approval can never cover something else than what was shown."""
    c = coverage(d)
    short = {"price": "Elpris", "temperature": "Temperatur", "cloud": "Molnighet"}
    solar, bridged = cfg.solar_area_m2 > 0, {}
    required = ["price"] + (["temperature", "cloud"] if solar else [])
    if solar and not estimate_solar:
        raise DataError("Uppmätt sol finns inte för dygnet. Tillåt uppskattad sol eller sätt solceller till 0.")
    if solar and c["weather_fillable"]:
        if set(approved_gaps) != set(c["weather_gaps"]):
            raise DataError("Väder saknas för en kort stund. Godkänn att det räknas fram från timmarna intill, "
                            "eller sätt solceller till 0.")
        for k in ("temperature", "cloud"):
            c[k], filled = bridge(c[k])
            if filled:
                c["have"][k] += len(filled)
                c["kinds"][k] = sorted({*c["kinds"][k], "estimated"})
                bridged[k] = filled
    gaps = [f"{short[k]} ({c['have'][k]} av {c['need'][k]} värden)" for k in required if c["have"][k] < c["need"][k]]
    if gaps:
        raise DataError("Data saknas för dygnet: " + ", ".join(gaps) + ".")
    n = len(c["hours"])
    src = {"price": d.series["price"].kind, "traffic": "synthetic"}
    notes = ["Trafiken är syntetisk och följer värdena under Avancerat. Den bygger inte på lokala mätvärden.",
             "Elpriset är syntetiskt, inte marknadspriser." if d.frozen else "Elpriset är spotpris utan nätavgift, energiskatt och moms.",
             "Dygnet börjar med tomma laddplatser, så köer från kvällen före saknas."]
    if solar:
        # Hour values represent the hour that starts there; irradiance is taken mid-hour.
        clear = clear_sky(cfg.lat, cfg.lon, [h + timedelta(minutes=30) for h in c["hours"]])
        ghi = clear * (1 - .75 * (np.array(c["cloud"]) / 8)**3.4)      # Kasten and Czeplak 1980
        temp = np.array(c["temperature"], float)
        src |= {"solar": "estimated", "temperature": "+".join(c["kinds"]["temperature"]),
                "cloud": "+".join(c["kinds"]["cloud"])}
        notes.append("Solen är uppskattad från molnighet, inte uppmätt.")
        for k, at in bridged.items():
            notes.append(f"{short[k]} saknades och är framräknad från timmarna intill: "
                         + ", ".join(iso(c["hours"][i]) for i in at) + " (UTC).")
    else:
        ghi, temp = np.zeros(n), np.zeros(n)
        src |= {"solar": "not_used", "temperature": "not_used"}
    inp = dict(ghi=ghi, temp=temp, price=np.array(c["price"]), **traffic_day(cfg, c["hours"]))
    before = d.series.get("price_before")
    q = price.quarters(before, d.day - timedelta(days=1)) if before else [None]
    if None not in q:
        inp["price_history"] = np.array(q)
    else:
        notes.append("Gårdagens pris saknas. Regeln för billiga inköp använder bara dygnets egna priser.")
    if d.frozen:
        notes.insert(0, "Fryst exempel för Norrköping den 25 december 2026: väder från SMHI, syntetiskt elpris. Inget är hämtat nu.")
    for k, s in d.status.items():
        if s["status"] == "stale":
            notes.append(f"{s.get('provider', k)} svarade inte. Sparade data används.")
    derived = {}
    if solar:
        derived["solar"] = Series("irradiance", "estimated", "W/m²", "NodeLab",
                                   [Point(h, h + timedelta(hours=1), round(float(v), 2)) for h, v in zip(c["hours"], ghi)],
                                   "skattat medel för timmen", notes=["Klar himmel (Haurwitz) och molnighet (Kasten och Czeplak)."])
    return inp, src, notes, derived


def snapshot(d, inp, derived):
    """Everything a run used, as text and bytes that later runs cannot change."""
    a, b = price.day_bounds(d.day)
    step = (b - a) / len(inp["price"])
    history = inp.get("price_history")
    engine = dict(
        note="Exact values given to the engine, not rounded. All times are UTC.",
        start=iso(a), end=iso(b), hourly_step_minutes=60, price_step_minutes=int(step.total_seconds() // 60),
        price_sek_per_kwh=inp["price"].tolist(),
        price_history=None if history is None else dict(
            start=iso(price.day_bounds(d.day - timedelta(days=1))[0]), end=iso(a), sek_per_kwh=history.tolist()),
        temperature_c=inp["temp"].tolist(), irradiance_w_per_m2=inp["ghi"].tolist(),
        cars_per_hour=inp["cars"].tolist(), trucks_per_hour=inp["trucks"].tolist())
    series = {n: s.as_dict() for n, s in (d.series | derived).items()}
    return {"inputs.json": json.dumps(series, ensure_ascii=False, indent=1).encode(),
            "engine_inputs.json": json.dumps(engine, ensure_ascii=False, indent=1).encode(),
            **{f"raw/{n}.json": bytes(x.body) for n, x in d.raw.items()}}
