"""Key figures and playback data must follow from what the engine reported."""
import numpy as np
import pytest
from fastapi.testclient import TestClient

from nodelab import api, results
from nodelab.config import Config
from nodelab.engine import simulate
from nodelab.synthetic import make_inputs

web = TestClient(api.app, client=("127.0.0.1", 5000), base_url="http://127.0.0.1:8000", headers={"X-NodeLab-Session": "1" * 32})
LARGE = dict(cars_per_day=8000, trucks_per_day=1000, car_spots=18, truck_spots=5, installed_kw=3000, import_limit_kw=3300, battery_kw=2000)


@pytest.mark.parametrize("change", [dict(), dict(battery_kwh=20000, solar_area_m2=40000), dict(battery_kwh=0), dict(solar_area_m2=0),
                                    dict(battery_start_soc=.6), dict(import_limit_kw=900, grid_efficiency=.8, battery_efficiency=.7)])
def test_traced_solar_equals_the_engine_total(change):
    cfg = Config(**{**LARGE, "solar_area_m2": 20000, "battery_kwh": 5000, **change})
    r = simulate(cfg, make_inputs(cfg))
    local, s = results.trace_local(cfg, r), r.series
    assert local.sum() / 60 == pytest.approx(r.local_to_load, abs=1e-3)
    assert (local >= 0).all() and (local <= s["load"] + 1e-6).all()
    f = results.flows(s, cfg.grid_efficiency)
    assert np.allclose(f["sun_load"] + f["grid_load"] + s["batt_out"], s["load"])
    assert np.allclose(f["sun_load"] + f["sun_batt"] + f["sun_grid"] + s["curtailed"], s["solar"])
    assert np.allclose(f["sun_batt"] + f["grid_batt"], s["batt_in"], atol=1e-6)
    assert np.allclose((f["grid_load"] + f["grid_batt"]) / cfg.grid_efficiency, s["grid_in"], atol=1e-6)


def test_battery_filled_from_the_grid_gives_no_self_sufficiency():
    cfg = Config(**LARGE, solar_area_m2=0, battery_kwh=5000)
    r = simulate(cfg, make_inputs(cfg))
    assert r.series["batt_out"].sum() > 0 and results.trace_local(cfg, r).sum() == 0


def test_traced_solar_by_hand():
    """60 kWh solar and 60 kWh grid energy stored without loss, then 60 kWh out: half of it is solar."""
    n = 180
    solar, load, stored, out, level = (np.zeros(n) for _ in range(5))
    solar[:60] = stored[:60] = 60
    level[:60] = np.arange(1, 61)
    level[60:120] = 60 + np.arange(1, 61)
    out[120:] = load[120:] = 60
    level[120:] = 120 - np.arange(1, 61)
    assert results._trace(solar, load, stored, out, level, 1.0).sum() / 60 == pytest.approx(30)


def test_day_data_agrees_with_the_engine_every_minute():
    c = {**LARGE, "solar_area_m2": 20000, "battery_kwh": 5000}
    run = web.post("/api/run?seeds=1", json=c).json()
    cfg = Config(**c)
    r = simulate(cfg, make_inputs(cfg))
    for day in (0, 111, 364):
        d, a = web.get(f"/api/run/{run['id']}/day/{day}").json(), day * 1440
        for k, name in enumerate(("cars", "trucks")):
            v = [(x[1], 1e9 if x[2] is None else x[2], 1e9 if x[3] is None else x[3]) for x in d["vehicles"] if x[0] == k]
            for m in range(0, 1440, 7):
                assert sum(s <= m < e for _, s, e in v) == r.series["busy_" + name][a + m]
                assert sum(x <= m < s for x, s, _ in v) == r.series["queue_" + name][a + m]
        assert d["summary"]["energy_kwh"]["load"] == pytest.approx(r.series["load"][a:a + 1440].sum() / 60, rel=1e-5)
        arrive, start = np.concatenate([r.arrive[k, :r.arrived[k]] for k in (0, 1)]), np.concatenate([r.start[k, :r.arrived[k]] for k in (0, 1)])
        new = (arrive >= a) & (arrive < a + 1440)
        assert d["summary"]["arrived"] == new.sum()
        if day < 364:
            assert d["summary"]["waited"] == (start[new] > arrive[new]).sum() and d["summary"]["wait_max_min"] == (start - arrive)[new].max()
    days = [web.get(f"/api/run/{run['id']}/day/{i}").json()["summary"]["energy_kwh"] for i in range(365)]
    k = run["improved"]
    assert sum(x["local"] for x in days) / sum(x["load"] for x in days) == pytest.approx(k["local_share"], abs=1e-5)


def test_vehicle_mark_tells_same_vehicles_from_others():
    a = web.post("/api/run?seeds=1", json=LARGE).json()
    b = web.post("/api/run?seeds=1", json={**LARGE, "car_spots": 22, "battery_kwh": 0}).json()
    c = web.post("/api/run?seeds=1", json={**LARGE, "seed": 2}).json()
    d = web.post("/api/run?seeds=1", json={**LARGE, "cars_per_day": 8001}).json()
    assert a["vehicles"] == b["vehicles"] and len({a["vehicles"], c["vehicles"], d["vehicles"]}) == 3


def test_run_in_use_is_kept_when_new_ones_are_made():
    a = web.post("/api/run?seeds=1", json=dict(solar_area_m2=0)).json()["id"]
    for i in range(5):
        assert web.get(f"/api/run/{a}/day/1").status_code == 200
        assert web.post("/api/run?seeds=1", json=dict(car_spots=10 + i)).status_code == 200
    assert web.get(f"/api/run/{a}/day/1").status_code == 200


@pytest.mark.parametrize("change", [dict(), dict(solar_area_m2=40000, battery_kwh=20000, battery_kw=2000), dict(battery_kwh=0), dict(solar_area_m2=0), dict(solar_area_m2=0, battery_kwh=0)])
def test_no_grid_at_all(change):
    """Zero import and export. Not a validated island operation, only a limit of zero."""
    c = dict(cars_per_day=1500, trucks_per_day=120, car_spots=4, truck_spots=1, installed_kw=800, battery_kw=500, solar_area_m2=8000,
             battery_kwh=3000, import_limit_kw=0, export_limit_kw=0) | change
    cfg = Config(**c)
    r = simulate(cfg, make_inputs(cfg))
    s = r.series
    # Dividing by the efficiency can leave 1e-13 kW.
    assert s["grid_in"].max() < 1e-9 and s["grid_out"].max() < 1e-9 and abs(r.cost) < 1e-6 and abs(r.revenue) < 1e-6
    assert r.worst_residual < 1e-6 and all(np.isfinite(v).all() for v in s.values())
    assert s["load"].sum() <= s["solar"].sum() + 1e-6                       # nothing is made from nothing
    assert results.trace_local(cfg, r).sum() == pytest.approx(s["load"].sum(), abs=1e-3)      # all energy is the node's own
    run = web.post("/api/run?seeds=2", json=c)
    assert run.status_code == 200
    k = run.json()["improved"]
    arrived = k["cars"]["arrived"] + k["trucks"]["arrived"]
    assert k["cars"]["charged"] + k["trucks"]["charged"] + k["cars"]["unfinished"] + k["trucks"]["unfinished"] == arrived
    if s["load"].sum() == 0:
        assert k["local_share"] is None and k["cost_per_kwh"] is None and k["cars"]["charged"] == 0
    else:
        assert k["local_share"] == pytest.approx(1, abs=1e-6)
    assert web.get(f"/api/run/{run.json()['id']}/day/14").status_code == 200
