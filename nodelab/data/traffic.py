"""Contracts for Trafikverket TrafficFlow 1.6 and Trafik 1.2.

Built from the public XSD files only. No authenticated response has been received, so
nothing here has been verified against real data and the app makes no traffic request.
"""
import os
import re
from collections import defaultdict

from .geo import distance_km
from .series import DataError, utc

KEY = "TRAFIKVERKET_API_KEY"


def status():
    if not os.environ.get(KEY, "").strip():
        return dict(status="missing_key", message="Trafiken är syntetisk. Verkliga trafikdata används inte.")
    return dict(status="not_verified", message="Trafiken är syntetisk. En API-nyckel finns men används inte.")


def _rows(raw, kind):
    try:
        res = raw["RESPONSE"]["RESULT"]
        for r in res:
            if "ERROR" in r:
                raise DataError("Trafikverket: " + str(r["ERROR"].get("MESSAGE", "okänt fel")))
        return [x for r in res for x in r.get(kind, []) if not x.get("Deleted")]
    except (KeyError, TypeError, AttributeError) as e:
        raise DataError("Trafikverket: oväntat svarsformat") from e


def _points(geometry):
    text = (geometry or {}).get("WGS84") or (geometry or {}).get("WKT-WGS84-3D") or ""
    return [(float(la), float(lo)) for lo, la in re.findall(r"(-?\d+\.?\d*) (-?\d+\.?\d*)(?: -?\d+\.?\d*)?(?=[,)])", text)]


def _km(geometry, place):
    p = _points(geometry)
    return round(min(distance_km(place, x) for x in p), 2) if p else None


def parse_flow(raw, place):
    """Current flow per site and direction in vehicles/hour (a rate, not a count).

    Lanes are added. Within a lane anyVehicle is the total and is never added to its
    subclasses. Only the latest measurement per lane and type is used.
    """
    latest = {}
    for r in _rows(raw, "TrafficFlow"):
        k = (r["SiteId"], r.get("MeasurementSide"), r.get("SpecificLane"), r.get("VehicleType"))
        t = utc(r["MeasurementTime"])
        if k not in latest or t > latest[k][0]:
            latest[k] = (t, r)
    lanes = defaultdict(dict)
    for (site, side, lane, typ), v in latest.items():
        lanes[site, side, lane][typ] = v
    sites = {}
    for (site, side, _), types in lanes.items():
        s = sites.setdefault((site, side), dict(site=site, direction=side, vehicles_per_hour=0, lanes=0,
                                                kind="observed", quality="good", period_end=None))
        use = [types["anyVehicle"]] if "anyVehicle" in types else list(types.values())
        for t, r in use:
            if r.get("VehicleFlowRate") is None or s["vehicles_per_hour"] is None:
                s["vehicles_per_hour"] = None       # an unknown lane makes the total unknown
            else:
                s["vehicles_per_hour"] += r["VehicleFlowRate"]
            q = r.get("DataQuality", "unknown")
            if q != "good":
                s["quality"] = q
            s["period_end"] = min(filter(None, (s["period_end"], t)))
            s["distance_km"] = _km(r.get("Geometry"), place)
        s["lanes"] += 1
    return _nearest_first(sites.values())


def parse_aadt(raw, place):
    """Annual average daily traffic per road section. Heavy means over 3.5 tonnes."""
    out = []
    for r in _rows(raw, "Trafik"):
        total, heavy = r.get("ÅDT_fordon"), r.get("ÅDT_lastbilar")
        out.append(dict(section=r.get("Avsnittsidentitet"), total_per_day=total, heavy_per_day=heavy,
                        light_per_day=None if total is None or heavy is None else total - heavy,
                        uncertainty_total=r.get("Osäkerhet_fordon"), uncertainty_heavy=r.get("Osäkerhet_lastbilar"),
                        method=r.get("Mätmetod"), period=r.get("Mätårsperiod"), direction=r.get("Direction"),
                        kind="estimated", distance_km=_km(r.get("Geometry"), place)))
    return _nearest_first(out)


def _nearest_first(rows):
    """Candidates only. The nearest one may be on another road, so a person has to choose."""
    return sorted(rows, key=lambda r: (r["distance_km"] is None, r["distance_km"] or 0))
