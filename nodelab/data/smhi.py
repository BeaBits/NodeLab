"""SMHI parsers: MESAN analysis, SNOW forecast, station observations, STRÅNG irradiance."""
from datetime import datetime, timedelta, timezone

from .geo import distance_km
from .series import DataError, Point, Series, iso, number, ordered, utc

MET = "https://opendata-download-metanalys.smhi.se/api/category"
MISSING = {-999.0, -9999.0, 9999.0}


def mesan_url(lat, lon):
    return f"{MET}/mesan2g/version/3/geotype/point/lon/{round(lon, 4)}/lat/{round(lat, 4)}/data.json"


def snow_url(lat, lon):
    return ("https://opendata-download-metfcst.smhi.se/api/category/snow1g/version/1/geotype/point"
            f"/lon/{round(lon, 4)}/lat/{round(lat, 4)}/data.json")


def strang_url(lat, lon, start, end):
    """start and end are UTC dates; end is the day after the last one wanted."""
    return (f"{MET}/strang1g/version/1/geotype/point/lon/{round(lon, 4)}/lat/{round(lat, 4)}/parameter/117/data.json"
            f"?from={start:%Y-%m-%d}&to={end:%Y-%m-%d}&interval=hourly")


def station_url(parameter, station, period="latest-day"):
    return ("https://opendata-download-metobs.smhi.se/api/version/latest"
            f"/parameter/{parameter}/station/{station}/period/{period}/data.json")


BAD = (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError)


def _num(v):
    if v is None:
        return None
    v = number(v, "SMHI")
    return None if v in MISSING else v


def _grid(raw, place, kind, label, only=None):
    try:
        lon, lat = raw["geometry"]["coordinates"][:2]
        steps = raw["timeSeries"]
        meta = dict(created=utc(raw["createdTime"]), reference=utc(raw["referenceTime"]))
        out = {}
        for name, key, unit in (("temperature", "air_temperature", "°C"),
                                ("cloud", "cloud_area_fraction", "åttondelar"),
                                ("wind", "wind_speed", "m/s")):
            pts = []
            for s in steps:
                v = _num(s["data"].get(key))
                if key == "cloud_area_fraction" and v is not None and not 0 <= v <= 8:
                    v = None
                pts.append(Point(utc(s["time"]), None, v))
            out[name] = Series(name, kind, unit, label, ordered(pts, label), "ögonblicksvärde vid tidpunkten",
                               position=(lat, lon), distance_km=round(distance_km(place, (lat, lon)), 2), **meta)
        return out
    except BAD as e:
        if isinstance(e, DataError):
            raise
        raise DataError(f"{label}: oväntat svarsformat") from e


def parse_mesan(raw, place):
    return _grid(raw, place, "model_analysis", "SMHI MESAN")


def parse_snow(raw, place):
    out = _grid(raw, place, "forecast", "SMHI SNOW")
    try:
        steps = snow_steps(raw)
    except BAD as e:
        raise DataError("SMHI SNOW: tidsstegens början saknas eller är ogiltig") from e
    for s in out.values():
        s.notes.append("Tidssteg i timmar: " + ", ".join(f"{h} h × {n}" for h, n in sorted(steps.items())))
    return out


def snow_steps(raw):
    """Number of forecast steps per interval length in hours."""
    n = {}
    for s in raw["timeSeries"]:
        h = (utc(s["time"]) - utc(s["intervalParametersStartTime"])) / timedelta(hours=1)
        n[h] = n.get(h, 0) + 1
    return {int(k) if k == int(k) else k: v for k, v in n.items()}


def parse_strang(raw, place):
    """Global irradiance. SMHI states that values are instantaneous at the full hour, UTC."""
    try:
        pts = [Point(utc(r["date_time"]), None, _num(r["value"])) for r in raw]
    except BAD as e:
        if isinstance(e, DataError):
            raise
        raise DataError("SMHI STRÅNG: oväntat svarsformat") from e
    return Series("irradiance", "model_analysis", "W/m²", "SMHI STRÅNG", ordered(pts, "SMHI STRÅNG"),
                  "ögonblicksvärde vid hel timme", position=tuple(place),
                  notes=["Svaret anger inte vilken rutnätspunkt som användes."])


def parse_station(raw, place):
    """Station observations with quality flags. G is checked, Y is suspect or roughly checked."""
    try:
        name = {"1": "temperature", "4": "wind", "11": "irradiance"}[raw["parameter"]["key"]]
        pts = [Point(datetime.fromtimestamp(v["date"] / 1000, timezone.utc), None, _num(float(v["value"])), v["quality"])
               for v in raw["value"]]
        pos = max(raw["position"], key=lambda p: p["to"])
        where = (pos["latitude"], pos["longitude"])
        s = Series(name, "observed", raw["parameter"]["unit"], f"SMHI station {raw['station']['name']}",
                   ordered(pts, "SMHI station"), raw["parameter"]["summary"], position=where,
                   distance_km=round(distance_km(place, where), 1))
    except BAD as e:
        if isinstance(e, DataError):
            raise
        raise DataError("SMHI station: oväntat svarsformat") from e
    if name == "irradiance":
        s.notes.append("Om tidsstämpeln anger timmens början eller slut är inte kontrollerat.")
    return s


def latest(series):
    p = series.points[-1]
    return iso(p.start), p.value
