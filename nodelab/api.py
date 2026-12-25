"""Thin local HTTP layer: starts runs, returns results. No model calculations here."""
import csv
import io
import json
import mimetypes
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import numpy as np
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, server
from .config import Config
from .data import day as daydata
from .data.client import Client
from .data.geo import in_sweden, suggest_zone
from .data.price import STOCKHOLM
from .data.series import DataError
from .engine import TooHeavy, simulate
from .results import daily, kpis, period, trace_local, vehicle_mark
from .synthetic import make_inputs, price_zone

# Windows takes file types from the registry, which can call modules plain text. Browsers then refuse them.
for ending in (".js", ".mjs"):
    mimetypes.add_type("text/javascript", ending)

app = FastAPI(title="NodeLab", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=2000)
app.middleware("http")(server.guard)        # added last, so it runs first
RUNS = server.Store(3, 6)
DATA = server.Store(3, 60)
JOBS, FETCHES = server.Jobs(), server.Rate(30)
CLIENT = Client()


@app.exception_handler(TooHeavy)
def too_heavy(_, e):
    return JSONResponse({"detail": str(e)}, 422)


def _kept(cfg, r):
    """What is needed after a run: exact hourly sums, compact minutes and vehicle times for playback."""
    r.series["local"] = trace_local(cfg, r)
    flows = [k for k in r.series if k not in ("batt_kwh", "queue_cars", "queue_trucks", "busy_cars", "busy_trucks")]
    h = {k: v.reshape(-1, 60) for k, v in r.series.items()}
    cols = [h[k].sum(1) / 60 for k in flows] + [h["batt_kwh"][:, -1], h["queue_cars"].max(1), h["queue_trucks"].max(1)]
    names = ["hour"] + [f"{k}_kwh" for k in flows] + ["battery_end_kwh", "max_queue_cars", "max_queue_trucks"]
    vehicles = [tuple(x[k, :n].astype(np.int32) for x in (r.arrive, r.start, r.end)) for k, n in enumerate(map(int, r.arrived))]
    return SimpleNamespace(minutes=r.minutes, vehicles=vehicles, eta=cfg.grid_efficiency, series={k: v.astype(np.float32) for k, v in r.series.items()},
                           hourly_names=names, hourly=np.round(np.column_stack(cols), 4))


SOURCES = {k: "synthetic" for k in ("traffic", "solar", "temperature", "price")}
WARNINGS = ["Trafik, väder och elpris är syntetiska. Trafiken är antagen och bygger inte på lokala mätvärden. Resultatet beskriver ingen verklig plats.",
            "Elområdet är ett förslag från en ungefärlig karta om du inte har valt det själv.",
            "Laddkurvornas form är ett antagande.",
            "Jämförelsen visar två modellvarianter som skiljer sig i både ankomster och solformel. "
            "Varianten efter examensarbetet är en tolkning, inte en exakt reproduktion. "
            "Styrning och ekonomi följer NodeLabs regler i båda.",
            "Skatter, nätavgifter, ränta och underhåll ingår inte."]


@app.get("/api/version")
def version():
    """Lets a second start tell this program from an older one on the same port."""
    return {"nodelab": __version__}


@app.get("/api/defaults")
def defaults():
    return Config().model_dump()


@app.get("/api/site")
def site(lat: float, lon: float):
    return suggest_zone(lat, lon)


def _limited_hours(r):
    """Time when solar, battery and grid together could not give the power that vehicles asked for."""
    return float((r.series["power_shortfall"] > .5).sum() / 60)


def _spread(cfg, inputs, first, first_run, seeds):
    runs, limited = [first], [_limited_hours(first_run)]
    for i in range(1, seeds):
        c = cfg.model_copy(update={"seed": cfg.seed + i})
        r = simulate(c, inputs)
        runs.append(kpis(c, r))
        limited.append(_limited_hours(r))
    pick = {"cars_wait_p95": lambda k: k["cars"]["wait_p95_min"],
            "cars_wait_max": lambda k: k["cars"]["wait_max_min"],
            "trucks_wait_p95": lambda k: k["trucks"]["wait_p95_min"],
            "peak_import_kw": lambda k: k["peak_import_kw"],
            "cost_per_kwh": lambda k: k["cost_per_kwh"] or 0}
    return {n: [min(map(f, runs)), max(map(f, runs))] for n, f in pick.items()}, [
        dict(waited_share=(k["cars"]["waited_share"] * k["cars"]["arrived"] + k["trucks"]["waited_share"] * k["trucks"]["arrived"])
             / max(1, k["cars"]["arrived"] + k["trucks"]["arrived"]),
             wait_max_min=max(k["cars"]["wait_max_min"], k["trucks"]["wait_max_min"]), local_share=k["local_share"],
             grid_in_kwh=k["energy_kwh"]["grid_in"], load_kwh=k["energy_kwh"]["load"], limited_h=h,
             unfinished=k["cars"]["unfinished"] + k["trucks"]["unfinished"], cost_per_kwh=k["cost_per_kwh"]) for k, h in zip(runs, limited)]


@app.post("/api/run")
def run(req: Request, cfg: Config, seeds: int = 5):
    if not 1 <= seeds <= 20:
        raise HTTPException(422, "seeds must be 1-20")
    with JOBS.run():
        return _run_year(req.state.session, cfg, seeds)


def _run_year(session, cfg, seeds):
    t0 = time.perf_counter()
    inputs = make_inputs(cfg)
    main = simulate(cfg, inputs)
    result = {"improved": kpis(cfg, main)}
    result["reference"] = kpis(cfg, simulate(cfg, inputs, reference=True))
    result["spread"], result["replicates"] = _spread(cfg, inputs, result["improved"], main, seeds)
    manifest = dict(model_version=__version__, mode="improved", config=cfg.model_dump(),
                    seeds=[cfg.seed + i for i in range(seeds)], sources=SOURCES,
                    price_zone=price_zone(cfg), zone_confirmed=cfg.zone is not None,
                    minutes=main.minutes, warnings=WARNINGS)
    rid = RUNS.add(session, (_kept(cfg, main), manifest, result, None))
    return dict(id=rid, vehicles=vehicle_mark(main), kind="year", manifest=manifest, daily=daily(main),
                seconds=round(time.perf_counter() - t0, 2), **result)


class DayQuery(BaseModel):
    lat: float
    lon: float
    zone: Literal["SE1", "SE2", "SE3", "SE4"]      # always chosen by the user, never guessed
    day: date


def _describe(d, session):
    c = daydata.coverage(d)
    return dict(id=DATA.add(session, d), day=d.day.isoformat(), zone=d.zone, lat=d.place[0], lon=d.place[1],
                frozen=d.frozen, status=d.status, have=c["have"], need=c["need"],
                weather_gaps=c["weather_gaps"], weather_fillable=c["weather_fillable"], kinds=c["kinds"],
                series={k: s.as_dict(points=False) for k, s in d.series.items()},
                prices=c["price"])


@app.post("/api/day/fetch")
def fetch_day(req: Request, q: DayQuery):
    """Runs only when the user presses the button."""
    today = datetime.now(STOCKHOLM).date()
    if not today <= q.day <= today + timedelta(days=1):
        raise HTTPException(422, "Aktuella data finns för i dag och i morgon. Historiska dygn stöds inte ännu.")
    if not in_sweden(q.lat, q.lon):
        raise HTTPException(422, "Platsen ligger utanför Sverige.")
    FETCHES.check()
    return _describe(daydata.fetch(CLIENT, (q.lat, q.lon), q.zone, q.day), req.state.session)


@app.post("/api/day/sample")
def sample_day(req: Request, zone: Literal["SE1", "SE2", "SE3", "SE4"] = "SE3"):
    return _describe(daydata.sample(zone), req.state.session)


class DayRun(BaseModel):
    data_id: str
    config: Config
    estimate_solar: bool = False
    approved_gaps: list[str] = Field(default=[], max_length=25)     # separate from the solar approval


@app.post("/api/day/run")
def run_day(req: Request, q: DayRun):
    with JOBS.run():
        return _run_day(req.state.session, q)


def _run_day(session, q):
    d = DATA.get(session, q.data_id)
    if d is None:
        raise HTTPException(404, "Dygnets data finns inte kvar. Hämta dem igen.")
    t0 = time.perf_counter()
    cfg = q.config
    if d.frozen:
        cfg = cfg.model_copy(update=dict(lat=d.place[0], lon=d.place[1], place="Norrköping"))
    elif max(abs(cfg.lat - d.place[0]), abs(cfg.lon - d.place[1])) > 1e-4:
        raise HTTPException(409, "Platsen är ändrad sedan data hämtades. Hämta data igen.")
    cfg = cfg.model_copy(update=dict(zone=d.zone, year=d.day.year, price_level=1.0))
    try:
        inputs, sources, notes, derived = daydata.build_inputs(d, cfg, q.estimate_solar, q.approved_gaps)
    except DataError as e:
        raise HTTPException(422, str(e)) from e
    main = simulate(cfg, inputs)
    k = kpis(cfg, main)
    spread, replicates = _spread(cfg, inputs, k, main, 5)
    result = dict(improved=k, reference=None, spread=spread, replicates=replicates)
    manifest = dict(model_version=__version__, mode="improved", kind="simulated_day", day=d.day.isoformat(),
                    frozen_sample=d.frozen, config=cfg.model_dump(), seeds=[cfg.seed + i for i in range(5)],
                    sources=sources, price_zone=d.zone, zone_confirmed=True,
                    approvals=dict(estimate_solar=q.estimate_solar, filled_weather_hours=q.approved_gaps), minutes=main.minutes, warnings=notes,
                    status=d.status, series={n: s.as_dict(points=False) for n, s in (d.series | derived).items()})
    manifest = json.loads(json.dumps(manifest))      # own copy, detached from shared data
    rid = RUNS.add(session, (_kept(cfg, main), manifest, result, daydata.snapshot(d, inputs, derived)))
    return dict(id=rid, vehicles=vehicle_mark(main), kind="day", manifest=manifest, seconds=round(time.perf_counter() - t0, 2),
                minutes={n: np.round(v, 1).tolist() for n, v in main.series.items()}, **result)


def _get(req, rid):
    r = RUNS.get(req.state.session, rid)
    if r is None:
        raise HTTPException(404, "Körningen finns inte kvar. Kör simuleringen igen.")
    return r


@app.get("/api/run/{rid}/day/{day}")
def one_day(req: Request, rid: str, day: int):
    r, manifest = _get(req, rid)[:2]
    if manifest.get("kind") == "simulated_day" and day == 0:     # 23, 24 or 25 hours
        return period(r, 0, r.minutes, r.eta)
    if not 0 <= day < r.minutes // 1440:
        raise HTTPException(422, "Dagen ligger utanför perioden.")
    return period(r, day * 1440, (day + 1) * 1440, r.eta)


@app.get("/api/run/{rid}/export.zip")
def export(req: Request, rid: str):
    r, manifest, result, files = _get(req, rid)
    text = io.StringIO()
    w = csv.writer(text)
    w.writerow(r.hourly_names)
    for i, row in enumerate(r.hourly.tolist()):
        w.writerow([i] + row)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        z.writestr("results.json", json.dumps(result, ensure_ascii=False, indent=2))
        z.writestr("hourly.csv", text.getvalue())
        for name, content in (files or {}).items():     # fixed when the run was made
            z.writestr(name, content)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="nodelab-{rid}.zip"'})


app.mount("/", StaticFiles(directory=Path(__file__).parent / "web", html=True), name="web")
