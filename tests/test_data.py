"""Data adapters against frozen responses and generated edge cases. No network is used."""
import io
import json
import zipfile
from datetime import date, datetime, timedelta, timezone

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from nodelab import api
from nodelab.config import Config
from nodelab.data import day, geo, price, smhi, traffic
from nodelab.data.client import Client
from nodelab.data.series import DataError, utc
from nodelab.engine import simulate, trailing_mean

PLACE = day.SAMPLE_PLACE
UTC = timezone.utc


def load(name):
    return json.loads((day.SAMPLES / name).read_text(encoding="utf-8"))


# ---- SMHI ----

def test_mesan_is_sorted_and_marked_as_analysis():
    raw = load("mesan_norrkoping.json")
    assert raw["timeSeries"][0]["time"] > raw["timeSeries"][-1]["time"]      # source is descending
    s = smhi.parse_mesan(raw, PLACE)["temperature"]
    assert [p.start for p in s.points] == sorted(p.start for p in s.points)
    assert (s.kind, len(s.points), s.points[-1].value) == ("model_analysis", 24, 3.9)
    assert s.distance_km < 2


def test_snow_steps_and_reference_time():
    raw = load("snow_norrkoping.json")
    n = smhi.snow_steps(raw)
    assert set(n) <= {1, 3, 6} and sum(n.values()) == 93 and len(n) == 3
    s = smhi.parse_snow(raw, PLACE)["temperature"]
    assert s.kind == "forecast" and s.reference == datetime(2026, 12, 24, 23, 15, tzinfo=UTC)


def test_strang_minus_999_is_missing_not_zero():
    raw = load("strang_norrkoping.json")
    raw[5]["value"] = -999
    s = smhi.parse_strang(raw, PLACE)
    assert s.points[5].value is None and sum(p.value is None for p in s.points) == 1
    assert max(p.value for p in s.points if p.value is not None) > 0


def test_station_keeps_flags_unit_and_distance():
    s = smhi.parse_station(load("smhi_lund_solar_latest_day.json"), (55.9, 13.72))
    assert (s.kind, s.name, len(s.points)) == ("observed", "irradiance", 24)
    assert {p.quality for p in s.points} <= {"G", "Y"} and "Y" in {p.quality for p in s.points}
    assert 30 < s.distance_km < 45
    t = smhi.parse_station(load("smhi_horby_temp_latest_day.json"), (55.9, 13.72))
    assert len(t.points) == 25 and t.points[-1].value == 4.0 and t.distance_km < 7


def test_minus_nine_degrees_is_a_temperature():
    raw = load("snow_norrkoping.json")
    raw["timeSeries"][0]["data"]["air_temperature"] = -9
    raw["timeSeries"][1]["data"]["cloud_area_fraction"] = 9
    s = smhi.parse_snow(raw, PLACE)
    assert s["temperature"].points[0].value == -9
    assert s["cloud"].points[1].value is None


def test_urls_match_the_verified_requests():
    known = {x["source_url"] for x in load("manifest.json")["datasets"] if x["provider"] != "NodeLab"}
    built = {smhi.mesan_url(*PLACE), smhi.snow_url(*PLACE), smhi.strang_url(*PLACE, date(2026, 12, 23), date(2026, 12, 24)),
             smhi.station_url(11, 53445), smhi.station_url(1, 53530)}
    assert built == known
    assert price.price_url(date(2026, 12, 25), "SE3") == "https://www.elprisetjustnu.se/api/v1/prices/2026/12-25_SE3.json"


def test_samples_are_unchanged():
    import hashlib
    for x in load("manifest.json")["datasets"]:
        assert hashlib.sha256((day.SAMPLES / x["filename"]).read_bytes()).hexdigest() == x["sha256"]


def test_broken_weather_response_is_a_data_error():
    with pytest.raises(DataError):
        smhi.parse_mesan({"timeSeries": []}, PLACE)


# ---- prices ----

def make_prices(d, minutes=15, value=lambda i: 1.0):
    a, b = price.day_bounds(d)
    step = timedelta(minutes=minutes)
    return [dict(SEK_per_kWh=value(i), time_start=(a + i * step).astimezone(price.STOCKHOLM).isoformat(),
                 time_end=(a + (i + 1) * step).astimezone(price.STOCKHOLM).isoformat()) for i in range((b - a) // step)]


@pytest.mark.parametrize("d,n", [(date(2026, 3, 29), 92), (date(2026, 12, 25), 96), (date(2026, 10, 25), 100)])
@pytest.mark.parametrize("minutes", [15, 60])
def test_quarters_follow_daylight_saving(d, n, minutes):
    raw = make_prices(d, minutes, lambda i: float(i))
    q = price.quarters(price.parse_prices(raw, d, "SE3"), d)
    assert len(q) == n and None not in q
    assert q[:5] == ([0, 1, 2, 3, 4] if minutes == 15 else [0, 0, 0, 0, 1])


@pytest.mark.parametrize("zone", geo.ZONES)
def test_frozen_prices_are_complete(zone):
    s = price.parse_prices(load(f"price_{zone}_2026-12-25.json"), day.SAMPLE_DAY, zone)
    assert None not in price.quarters(s, day.SAMPLE_DAY) and s.unit == "SEK/kWh"


def test_price_gap_is_kept_and_reported():
    raw = make_prices(day.SAMPLE_DAY)
    del raw[10:13]
    s = price.parse_prices(raw, day.SAMPLE_DAY, "SE3")
    assert price.quarters(s, day.SAMPLE_DAY).count(None) == 3
    assert any("3 kvartar" in n for n in s.notes)


def test_duplicate_prices():
    raw = make_prices(day.SAMPLE_DAY)
    assert len(price.parse_prices(raw + raw[:1], day.SAMPLE_DAY, "SE3").points) == 96
    with pytest.raises(DataError):
        price.parse_prices(raw + [dict(raw[0], SEK_per_kWh=9.0)], day.SAMPLE_DAY, "SE3")


def test_wrong_day_overlap_and_naive_time_are_rejected():
    with pytest.raises(DataError):
        price.parse_prices(make_prices(date(2026, 12, 24)), day.SAMPLE_DAY, "SE3")
    raw = make_prices(day.SAMPLE_DAY)
    raw[1] = dict(raw[1], time_start=raw[0]["time_start"], time_end=raw[3]["time_end"])
    with pytest.raises(DataError):
        price.parse_prices(raw, day.SAMPLE_DAY, "SE3")
    with pytest.raises(DataError):
        utc("2026-12-25T00:00:00")


def engine_day(q, **k):
    n = len(q) // 4
    zero = np.zeros(n)
    c = Config(**(dict(solar_area_m2=0, battery_kwh=0, battery_kw=0, grid_efficiency=1, installed_kw=100, block_kw=1) | k))
    return c, dict(cars=zero, trucks=zero, ghi=zero, temp=zero, price=np.array(q, float))


def test_cost_reference_4_kw_for_a_quarter_at_2_sek():
    # 4 kW * 0.25 h * 2 SEK/kWh = 2 SEK. The next quarters are free, so only the first one costs.
    c, inp = engine_day([2.0] + [0.0] * 95)
    r = simulate(c, inp, vehicles=[(0, 0, .1, 1000, 4)])
    assert r.cost == pytest.approx(2.0)


def test_varying_load_is_priced_per_minute_not_by_average():
    # Load only in the second quarter of an hour priced 1, 3, 1, 1: pay 3, not the mean 1.5.
    c, inp = engine_day([1, 3, 1, 1] + [1] * 92, target_soc=.31)
    r = simulate(c, inp, vehicles=[(0, 15, .3, 100, 4)])
    assert r.series["load"].sum() / 60 == pytest.approx(1)
    assert r.cost == pytest.approx(3)


def test_negative_quarter_price_is_income():
    c, inp = engine_day([-1.0] * 96)
    assert simulate(c, inp, vehicles=[(0, 0, .1, 1000, 4)]).cost < 0


def test_price_average_uses_history_but_never_the_future():
    assert trailing_mean(np.array([10., 0.]), 4, np.array([2., 2., 2., 2.])).tolist() == [4, 3.5]
    a = trailing_mean(np.array([1., 2., 3.]), 4)
    assert a.tolist() == trailing_mean(np.array([1., 2., 99.]), 4)[:2].tolist() + [2]


# ---- places ----

@pytest.mark.parametrize("name,lat,lon,zone", [
    ("Kiruna", 67.86, 20.23, "SE1"), ("Luleå", 65.58, 22.15, "SE1"), ("Umeå", 63.83, 20.26, "SE2"),
    ("Östersund", 63.18, 14.64, "SE2"), ("Stockholm", 59.33, 18.07, "SE3"), ("Visby", 57.64, 18.30, "SE3"),
    ("Göteborg", 57.71, 11.97, "SE3"), ("Malmö", 55.60, 13.00, "SE4"), ("Kalmar", 56.66, 16.36, "SE4")])
def test_zone_suggestion_across_sweden(name, lat, lon, zone):
    assert geo.suggest_zone(lat, lon)["zone"] == zone


@pytest.mark.parametrize("lat,lon", [(57.30, 13.54), (60.67, 17.14), (60.55, 16.29)])
def test_municipalities_with_two_zones_are_flagged(lat, lon):      # Gislaved, Gävle, Hofors
    s = geo.suggest_zone(lat, lon)
    assert s["near_border"] and s["other"]


@pytest.mark.parametrize("lat,lon", [(59.91, 10.75), (55.68, 12.57), (60.17, 24.94), (58.5, 19.8)])
def test_outside_sweden_has_no_zone(lat, lon):                      # Oslo, Copenhagen, Helsinki, sea
    assert geo.suggest_zone(lat, lon)["zone"] is None


# ---- traffic: synthetic fixtures built from the XSD, no real measurements ----

def flow(site=1, side="northBound", lane="lane1", typ="anyVehicle", rate=100, t="2026-12-25T10:00:00+01:00", q="good", lon=15.0):
    return dict(SiteId=site, MeasurementSide=side, SpecificLane=lane, VehicleType=typ, VehicleFlowRate=rate,
                MeasurementTime=t, MeasurementOrCalculationPeriod=60, DataQuality=q, Geometry=dict(WGS84=f"POINT ({lon} 58.0)"))


def reply(kind, rows):
    return {"RESPONSE": {"RESULT": [{kind: rows}]}}


def test_flow_adds_lanes_but_not_total_and_subclasses_or_directions():
    rows = [flow(rate=100), flow(typ="car", rate=80), flow(typ="lorry", rate=20), flow(lane="lane2", rate=50),
            flow(side="southBound", rate=70), flow(rate=999, t="2026-12-25T09:00:00+01:00")]
    r = {x["direction"]: x for x in traffic.parse_flow(reply("TrafficFlow", rows), (58, 15))}
    assert (r["northBound"]["vehicles_per_hour"], r["northBound"]["lanes"]) == (150, 2)
    assert r["southBound"]["vehicles_per_hour"] == 70
    assert r["northBound"]["period_end"] == datetime(2026, 12, 25, 9, tzinfo=UTC)


def test_flow_unknown_lane_and_quality_are_visible_and_nearest_is_first():
    rows = [flow(site=1, lon=16.0), flow(site=2, rate=None, q="bad")]
    r = traffic.parse_flow(reply("TrafficFlow", rows), (58, 15))
    assert [x["site"] for x in r] == [2, 1]
    assert r[0]["vehicles_per_hour"] is None and r[0]["quality"] == "bad"


def test_aadt_heavy_is_part_of_total():
    row = {"Avsnittsidentitet": 7, "ÅDT_fordon": 5000, "ÅDT_lastbilar": 600, "Osäkerhet_fordon": 12, "Mätmetod": "Stickprov",
           "Mätårsperiod": 202401, "Geometry": {"WGS84": "LINESTRING (15.0 58.0, 15.1 58.1)"}}
    r = traffic.parse_aadt(reply("Trafik", [row, dict(row, Deleted=True)]), (58, 15))
    assert len(r) == 1 and (r[0]["light_per_day"], r[0]["heavy_per_day"], r[0]["distance_km"]) == (4400, 600, 0)


def test_traffic_key_status_never_exposes_the_key(monkeypatch):
    monkeypatch.delenv(traffic.KEY, raising=False)
    assert traffic.status()["status"] == "missing_key"
    monkeypatch.setenv(traffic.KEY, "hemlig")
    s = traffic.status()
    assert s["status"] == "not_verified" and "hemlig" not in str(s)


# ---- client ----

def test_client_uses_cache_then_marks_old_data_stale(tmp_path):
    calls, clock, up = [], [1000.0], [True]

    def handler(req):
        calls.append(1)
        return httpx.Response(200, json=[1]) if up[0] else httpx.Response(503)
    c = Client(tmp_path, httpx.MockTransport(handler), now=lambda: clock[0])
    assert not c.get("https://x.test/a", 60).stale and not c.get("https://x.test/a", 60).stale
    assert len(calls) == 1
    clock[0], up[0] = 2000.0, False
    old = c.get("https://x.test/a", 60)
    assert old.stale and old.retrieved.timestamp() == 1000
    with pytest.raises(DataError, match="503"):
        c.get("https://x.test/b", 60)


def test_client_timeout_and_bad_json(tmp_path):
    def slow(req):
        raise httpx.ReadTimeout("x", request=req)
    with pytest.raises(DataError, match="inte i tid"):
        Client(tmp_path, httpx.MockTransport(slow)).get("https://x.test", 1)
    with pytest.raises(DataError, match="JSON"):
        Client(tmp_path, httpx.MockTransport(lambda r: httpx.Response(200, text="<html>"))).get("https://x.test", 1)


# ---- whole day ----

def test_sample_day_combines_analysis_and_forecast_without_gaps():
    c = day.coverage(day.sample())
    assert c["have"] == c["need"] == dict(price=96, temperature=24, cloud=24)
    assert c["kinds"]["temperature"] == ["forecast", "model_analysis"]


def test_estimated_solar_needs_approval_and_is_marked():
    d, cfg = day.sample(), Config(lat=PLACE[0], lon=PLACE[1])
    with pytest.raises(DataError, match="uppskattad"):
        day.build_inputs(d, cfg, False)
    inp, src, notes, _ = day.build_inputs(d, cfg, True)
    assert src["solar"] == "estimated" and src["traffic"] == "synthetic" and src["price"] == "synthetic"
    assert 0 < inp["ghi"].max() < 150 and inp["ghi"][0] == 0       # overcast midwinter day
    inp, src, _, _ = day.build_inputs(d, cfg.model_copy(update=dict(solar_area_m2=0)), False)
    assert src["solar"] == "not_used"


def clear(d, hours):
    for name in ("cloud", "temperature"):
        for h in hours:
            d.series[f"snow.{name}"].points[h].value = None
    return d


def test_long_weather_gap_stops_the_run():
    d = clear(day.sample(), (8, 9, 10))
    assert not day.coverage(d)["weather_fillable"]
    with pytest.raises(DataError, match="Molnighet \\(21 av 24"):
        day.build_inputs(d, Config(lat=PLACE[0], lon=PLACE[1]), True)


def test_short_weather_gap_needs_approval_and_is_named():
    """Seen in real use: the hour between the latest analysis and the first forecast."""
    d, cfg = clear(day.sample(), (8,)), Config(lat=PLACE[0], lon=PLACE[1])
    c = day.coverage(d)
    gap = ["2026-12-25T08:00:00Z"]
    assert c["weather_fillable"] and c["weather_gaps"] == gap and c["have"]["cloud"] == 23
    with pytest.raises(DataError, match="uppskattad"):
        day.build_inputs(d, cfg, False, gap)
    # B-06: approving solar, or other hours, is not approving the gap.
    for approved in ([], ["2026-12-25T09:00:00Z"], gap + ["2026-12-25T09:00:00Z"]):
        with pytest.raises(DataError, match="Godkänn"):
            day.build_inputs(d, cfg, True, approved)
    inp, src, notes, _ = day.build_inputs(d, cfg, True, gap)
    assert "estimated" in src["cloud"] and "estimated" in src["temperature"]
    assert inp["temp"][9] == pytest.approx((inp["temp"][8] + inp["temp"][10]) / 2)
    assert any("2026-12-25T08:00:00Z" in n and "framräknad" in n for n in notes)
    assert d.series["snow.cloud"].points[8].value is None       # the source is not changed


def test_gap_hours_are_counted_once_per_hour():
    d = day.sample()
    d.series["snow.cloud"].points[8].value = None
    d.series["snow.temperature"].points[10].value = None
    assert day.coverage(d)["weather_gaps"] == ["2026-12-25T08:00:00Z", "2026-12-25T10:00:00Z"]


def test_api_needs_the_gap_approval_and_records_it():
    s = web.post("/api/day/sample").json()
    assert s["weather_gaps"] == []
    clear(next(reversed(api.DATA.items.values())), (8,))
    q = dict(data_id=s["id"], config={}, estimate_solar=True)
    r = web.post("/api/day/run", json=q)
    assert r.status_code == 422 and "Godkänn" in r.json()["detail"]
    gap = ["2026-12-25T08:00:00Z"]
    assert web.post("/api/day/run", json=q | dict(approved_gaps=gap)).json()["manifest"]["approvals"] == dict(estimate_solar=True, filled_weather_hours=gap)
    assert web.post("/api/day/run", json=q | dict(estimate_solar=False, config=dict(solar_area_m2=0))).status_code == 200


@pytest.mark.parametrize("values,want", [
    ([1, None, 3], [1, 2, 3]), ([0, None, None, 3], [0, 1, 2, 3]), ([0, None, None, None, 4], [0, None, None, None, 4]),
    ([None, 1, 2], [None, 1, 2]), ([1, 2, None], [1, 2, None]), ([None] * 4, [None] * 4)])
def test_only_short_inner_gaps_are_bridged(values, want):
    assert day.bridge(values)[0] == want


def test_price_gaps_are_never_filled():
    d = day.sample()
    del d.series["price"].points[40]
    with pytest.raises(DataError, match="Elpris \\(95 av 96"):
        day.build_inputs(d, Config(lat=PLACE[0], lon=PLACE[1], solar_area_m2=0), True)


def test_weather_is_not_reused_for_another_day():
    d = day.sample()
    d.day = date(2026, 6, 1)
    del d.series["price"]
    assert day.coverage(d)["have"] == dict(price=0, temperature=0, cloud=0)


# ---- API ----

web = TestClient(api.app, client=("127.0.0.1", 5000), base_url="http://127.0.0.1:8000", headers={"X-NodeLab-Session": "0" * 32})


def today():
    return datetime.now(price.STOCKHOLM).date().isoformat()


def test_api_sample_run_and_export_with_raw_data():
    s = web.post("/api/day/sample").json()
    q = dict(data_id=s["id"], config={}, estimate_solar=True)
    assert web.post("/api/day/run", json=q | dict(estimate_solar=False)).status_code == 422
    r = web.post("/api/day/run", json=q).json()
    m = r["manifest"]
    assert m["frozen_sample"] and m["sources"]["traffic"] == "synthetic" and len(r["minutes"]["load"]) == 1440
    assert m["series"]["price"]["sha256"].startswith("ca4a20f834")
    z = zipfile.ZipFile(io.BytesIO(web.get(f"/api/run/{r['id']}/export.zip").content))
    assert z.read("raw/price.json") == (day.SAMPLES / "price_SE3_2026-12-25.json").read_bytes()
    assert {"inputs.json", "manifest.json", "raw/snow.json"} <= set(z.namelist())


def test_api_sources_down_is_a_status_and_offline_year_still_runs(monkeypatch, tmp_path):
    def down(req):
        raise httpx.ConnectError("x", request=req)
    monkeypatch.setattr(api, "CLIENT", Client(tmp_path, httpx.MockTransport(down)))
    r = web.post("/api/day/fetch", json=dict(lat=63.18, lon=14.64, zone="SE2", day=today()))
    assert r.status_code == 200
    d = r.json()
    assert {d["status"][k]["status"] for k in ("price", "mesan", "snow")} == {"error"}
    bad = web.post("/api/day/run", json=dict(data_id=d["id"], config=dict(lat=63.18, lon=14.64), estimate_solar=True))
    assert bad.status_code == 422 and "Elpris" in bad.json()["detail"]
    assert web.post("/api/run?seeds=1", json={}).status_code == 200


def test_api_rejects_other_days_places_and_missing_zone(monkeypatch):
    monkeypatch.setattr(api, "CLIENT", None)       # any network use would crash
    ok = dict(lat=63.18, lon=14.64, zone="SE2", day=today())
    assert web.post("/api/day/fetch", json=ok | dict(day="2021-06-01")).status_code == 422
    assert web.post("/api/day/fetch", json=ok | dict(lat=59.91, lon=10.75)).status_code == 422
    assert web.post("/api/day/fetch", json={k: v for k, v in ok.items() if k != "zone"}).status_code == 422


# ---- review findings B-03 and B-04 ----

def files(rid):
    z = zipfile.ZipFile(io.BytesIO(web.get(f"/api/run/{rid}/export.zip").content))
    return {n: z.read(n) for n in z.namelist()}


def test_b03_later_runs_do_not_change_an_earlier_export():
    s = web.post("/api/day/sample").json()["id"]

    def go(area):
        return web.post("/api/day/run", json=dict(data_id=s, config=dict(solar_area_m2=area), estimate_solar=True)).json()["id"]
    first = go(0)
    before = files(first)
    second = go(1000)
    assert files(first) == before
    assert "solar" not in json.loads(before["inputs.json"]) and "solar" in json.loads(files(second)["inputs.json"])
    third = files(go(0))
    assert "solar" not in json.loads(third["inputs.json"]) and "solar" not in json.loads(third["manifest.json"])["series"]


def test_b03_engine_inputs_are_exact_and_reproduce_the_run():
    d, cfg = day.sample(), Config(lat=PLACE[0], lon=PLACE[1], zone="SE3", year=2026)
    inp, _, _, derived = day.build_inputs(d, cfg, True)
    e = json.loads(day.snapshot(d, inp, derived)["engine_inputs.json"])
    again = dict(price=np.array(e["price_sek_per_kwh"]), temp=np.array(e["temperature_c"]), ghi=np.array(e["irradiance_w_per_m2"]),
                 cars=np.array(e["cars_per_hour"]), trucks=np.array(e["trucks_per_hour"]))
    assert all(np.array_equal(again[k], inp[k]) for k in again)
    assert (e["start"], e["end"], e["price_step_minutes"]) == ("2026-12-24T23:00:00Z", "2026-12-25T23:00:00Z", 15)
    a, b = simulate(cfg, inp), simulate(cfg, again)
    assert a.cost == b.cost and all(np.array_equal(a.series[k], b.series[k]) for k in a.series)


def test_b04_price_must_start_on_the_grid():
    raw = make_prices(day.SAMPLE_DAY)[4:]
    a = price.day_bounds(day.SAMPLE_DAY)[0]
    off = dict(SEK_per_kWh=1.0, time_start=(a + timedelta(minutes=7)).isoformat(), time_end=(a + timedelta(minutes=22)).isoformat())
    with pytest.raises(DataError, match="hel kvart"):
        price.parse_prices([off] + raw, day.SAMPLE_DAY, "SE3")
    half = dict(off, time_start=(a + timedelta(minutes=30)).isoformat(), time_end=(a + timedelta(minutes=90)).isoformat())
    with pytest.raises(DataError, match="hel kvart"):
        price.parse_prices([half], day.SAMPLE_DAY, "SE3")


@pytest.mark.parametrize("bad", ["NaN", "1.0", float("nan"), float("inf"), None, True, [1]])
def test_b04_price_must_be_a_finite_number(bad):
    raw = make_prices(day.SAMPLE_DAY)
    raw[3]["SEK_per_kWh"] = bad
    with pytest.raises(DataError):
        price.parse_prices(raw, day.SAMPLE_DAY, "SE3")


@pytest.mark.parametrize("bad", ["NaN", float("nan"), float("-inf"), "4", {}])
def test_b04_weather_must_be_a_finite_number(bad):
    raw = load("snow_norrkoping.json")
    raw["timeSeries"][2]["data"]["air_temperature"] = bad
    with pytest.raises(DataError):
        smhi.parse_snow(raw, PLACE)
    s = load("strang_norrkoping.json")
    s[2]["value"] = bad
    with pytest.raises(DataError):
        smhi.parse_strang(s, PLACE)


@pytest.mark.parametrize("raw", [None, [], {}, "x", {"timeSeries": None}, {"geometry": {"coordinates": [1, 2]}, "timeSeries": [3]}])
def test_b04_wrong_shapes_are_data_errors(raw):
    for f in (smhi.parse_mesan, smhi.parse_snow, smhi.parse_strang, smhi.parse_station):
        with pytest.raises(DataError):
            f(raw, PLACE)
    with pytest.raises(DataError):
        price.parse_prices(raw, day.SAMPLE_DAY, "SE3")


def test_b04_bad_forecast_is_a_status_is_not_cached_and_does_not_block_price(monkeypatch, tmp_path):
    d0 = datetime.now(price.STOCKHOLM).date()

    def handler(req):
        u = str(req.url)
        if "snow1g" in u:
            raw = load("snow_norrkoping.json")
            del raw["timeSeries"][0]["intervalParametersStartTime"]
            return httpx.Response(200, json=raw)
        if "mesan2g" in u:
            return httpx.Response(200, json=load("mesan_norrkoping.json"))
        d = d0 if u == price.price_url(d0, "SE3") else d0 - timedelta(days=1)
        return httpx.Response(200, json=make_prices(d))
    monkeypatch.setattr(api, "CLIENT", Client(tmp_path, httpx.MockTransport(handler)))
    r = web.post("/api/day/fetch", json=dict(lat=PLACE[0], lon=PLACE[1], zone="SE3", day=d0.isoformat()))
    assert r.status_code == 200
    j = r.json()
    assert {k: v["status"] for k, v in j["status"].items() if k != "traffic"} == dict(price="ok", price_before="ok", mesan="ok", snow="error")
    assert len(list(tmp_path.iterdir())) == 3
    c = dict(lat=PLACE[0], lon=PLACE[1], solar_area_m2=0)
    ok = web.post("/api/day/run", json=dict(data_id=j["id"], config=c))
    assert ok.status_code == 200
    assert json.loads(files(ok.json()["id"])["engine_inputs.json"])["price_history"]["sek_per_kwh"] == [1.0] * len(price.quarters(price.parse_prices(make_prices(d0 - timedelta(days=1)), d0 - timedelta(days=1), "SE3"), d0 - timedelta(days=1)))
