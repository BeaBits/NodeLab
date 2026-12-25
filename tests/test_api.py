import io
import json
import zipfile
from fastapi.testclient import TestClient
from nodelab.api import app

client = TestClient(app, client=("127.0.0.1", 5000), base_url="http://127.0.0.1:8000", headers={"X-NodeLab-Session": "0" * 32})


def test_run_day_and_export():
    r = client.post("/api/run?seeds=2", json={"solar_area_m2": 1000})
    assert r.status_code == 200
    d = r.json()
    assert len(d["daily"]["load"]) == 365
    assert set(d["manifest"]["sources"].values()) == {"synthetic"}
    day = client.get(f"/api/run/{d['id']}/day/180").json()
    assert len(day["load"]) == 1440
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/run/{d['id']}/export.zip").content))
    assert json.loads(z.read("manifest.json"))["config"]["solar_area_m2"] == 1000
    assert len(z.read("hourly.csv").splitlines()) == 8761


def test_bad_input_is_rejected():
    assert client.post("/api/run", json={"car_spots": -1}).status_code == 422
    assert client.get("/api/run/nope/day/1").status_code == 404


def test_page_is_served():
    assert "NodeLab" in client.get("/").text


def test_b07_too_heavy_scenario_gives_a_clear_answer_and_frees_the_queue():
    heavy = dict(cars_per_day=60000, ev_share_cars=1, growth_cars=5, station_distance_km=300, ev_range_km=300)
    for _ in range(7):
        r = client.post("/api/run", json=heavy)
        assert r.status_code == 422 and "högst 500 000" in r.json()["detail"]
    assert client.post("/api/run?seeds=1", json={}).status_code == 200


def test_scripts_have_a_type_that_browsers_accept():
    for f in ("app.js", "vendor/maplibre-gl.mjs", "vendor/plotly-basic.min.js"):
        assert client.get("/" + f).headers["content-type"].startswith("text/javascript")
