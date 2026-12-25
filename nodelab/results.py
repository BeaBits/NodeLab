"""Key figures derived from a simulation result."""
import hashlib

import numpy as np
from numba import njit

from .config import PANEL_AREA_M2


def _pct(x, q):
    return float(np.percentile(x, q)) if len(x) else 0.0


def kpis(cfg, r):
    s, years = r.series, r.minutes / 525600
    kwh = {k: float(s[k].sum() / 60) for k in
           ("load", "solar", "grid_in", "grid_out", "batt_in", "batt_out", "curtailed", "power_shortfall")}
    out = {"energy_kwh": kwh}
    for k, name in enumerate(("cars", "trucks")):
        n = int(r.arrived[k])
        started = r.start[k, :n] >= 0
        # Vehicles still queueing at year end count with the wait they have had so far.
        wait = np.where(started, r.start[k, :n], r.minutes) - r.arrive[k, :n]
        done = r.end[k, :n] >= 0
        left = np.where(done, 0, np.maximum(0, r.target - r.soc[k, :n]) * r.cap[k, :n])
        out[name] = dict(arrived=n, charged=int(done.sum()), unfinished=int((~done).sum()),
                         remaining_kwh=float(left.sum()),
                         # Waits still running at the end of the period are lower bounds.
                         waits_censored=int((~started).sum()),
                         charging=int(r.charging[k]), queued=int(r.queued[k]),
                         wait_mean_min=float(wait.mean()) if n else 0.0,
                         wait_p95_min=_pct(wait, 95), wait_max_min=float(wait.max()) if n else 0.0,
                         waited_share=float((wait > 0).mean()) if n else 0.0)
    panels = int(cfg.solar_area_m2 // PANEL_AREA_M2)
    inv = dict(converters=cfg.installed_kw * cfg.converter_sek_per_kw,
               battery=cfg.battery_kwh * cfg.battery_sek_per_kwh,
               solar=panels * cfg.solar_sek_per_panel)
    annual = (inv["converters"] / cfg.converter_life_years + inv["battery"] / cfg.battery_life_years
              + inv["solar"] / cfg.solar_life_years) * years
    net = annual + r.cost - r.revenue
    out |= dict(peak_import_kw=float(s["grid_in"].max()), peak_load_kw=float(s["load"].max()),
                investment_sek=inv, investment_total_sek=sum(inv.values()),
                capital_cost_sek=annual, grid_cost_sek=float(r.cost),
                grid_revenue_sek=float(r.revenue), net_cost_sek=float(net),
                cost_per_kwh=float(net / kwh["load"]) if kwh["load"] else None,
                local_to_load_kwh=float(r.local_to_load),
                local_share=float(r.local_to_load / kwh["load"]) if kwh["load"] else None,
                remaining_kwh=out["cars"]["remaining_kwh"] + out["trucks"]["remaining_kwh"], grid_loss_kwh=float(r.grid_loss),
                battery_loss_kwh=float(r.battery_loss),
                battery_change_kwh=float(r.battery_end - r.battery_start),
                worst_balance_error_kwh=float(r.worst_residual))
    return out


def daily(r):
    days = r.minutes // 1440
    d = {k: (r.series[k][:days * 1440].reshape(days, 1440).sum(1) / 60).round(1).tolist()
         for k in ("load", "solar", "grid_in", "grid_out", "batt_out")}
    q = r.series["queue_cars"] + r.series["queue_trucks"]
    d["max_queue"] = q[:days * 1440].reshape(days, 1440).max(1).astype(int).tolist()
    return d


@njit(cache=True)
def _trace(solar, load, stored_solar, out, level, eta):
    """Same bookkeeping as the engine's total: discharge takes solar and other energy in
    proportion to what is stored."""
    local = np.empty(len(load))
    e = e_solar = 0.0
    for t in range(len(load)):
        part = min(1.0, e_solar / e) if e > 1e-9 else 0.0
        local[t] = min(solar[t], load[t]) + out[t] * part
        e_solar = max(0.0, e_solar + stored_solar[t] * eta / 60 - out[t] / eta / 60 * part)
        e = level[t]
        if e < 1e-9:
            e_solar = 0.0
    return local


def trace_local(cfg, r):
    """Solar power that reaches vehicles each minute, directly or through the battery, in kW.
    Derived from the engine's output. The sum equals the engine's own `local_to_load`.
    The battery starts empty in the interface. Any other start level counts as not solar."""
    s = r.series
    stored = np.maximum(0, s["solar"] - np.minimum(s["solar"], s["load"]) - s["grid_out"] / cfg.grid_efficiency - s["curtailed"])
    if r.battery_start > 0:
        level0 = r.battery_start
        # One extra minute without flows puts the start level into the bookkeeping.
        pad = lambda x, v=0.0: np.concatenate([[v], x])
        return _trace(pad(s["solar"]), pad(s["load"]), pad(stored), pad(s["batt_out"]), pad(s["batt_kwh"], level0), cfg.battery_efficiency)[1:]
    return _trace(s["solar"], s["load"], stored, s["batt_out"], s["batt_kwh"], cfg.battery_efficiency)


def vehicle_mark(r):
    """Equal for two runs only when exactly the same vehicles arrive."""
    h = hashlib.sha256()
    for k in range(2):
        n = int((r.arrive[k] < r.minutes).sum())
        for x in (r.arrive, r.soc0, r.cap):
            h.update(np.ascontiguousarray(x[k, :n]).tobytes())
    return h.hexdigest()[:16]


def flows(s, eta):
    """Where the power goes, on the node's common DC side. Follows from the engine's rules:
    solar serves vehicles first, discharge only serves vehicles."""
    sun_load = np.minimum(s["solar"], s["load"])
    sun_grid = s["grid_out"] / eta
    sun_batt = np.maximum(0, s["solar"] - sun_load - sun_grid - s["curtailed"])
    grid_load = np.maximum(0, s["load"] - sun_load - s["batt_out"])
    return dict(sun_load=sun_load, sun_batt=sun_batt, sun_grid=sun_grid, grid_load=grid_load,
                grid_batt=np.maximum(0, s["batt_in"] - sun_batt))


def period(r, a, b, eta):
    """Everything the animation and the key figures of minutes a..b need."""
    s = {k: v[a:b].astype(float) for k, v in r.series.items()}
    out = {k: np.round(v, 1).tolist() for k, v in (s | flows(s, eta)).items()}
    vehicles, waits = [], []
    for k, (arrive, start, end) in enumerate(r.vehicles):
        here = (arrive < b) & ((end < 0) | (end > a))
        for x, y, z in zip(arrive[here].tolist(), start[here].tolist(), end[here].tolist()):
            vehicles.append([k, x - a, y - a if y >= 0 else None, z - a if z >= 0 else None])
        new = (arrive >= a) & (arrive < b)
        waits.append(np.where(start[new] >= 0, start[new], r.minutes) - arrive[new])
    w = np.concatenate(waits)
    total = {k: float(s[k].sum() / 60) for k in ("load", "solar", "local", "batt_in", "batt_out", "grid_in", "grid_out")}
    return out | dict(vehicles=vehicles, summary=dict(
        limited_min=int((s["power_shortfall"] > .5).sum()), arrived=len(w), waited=int((w > 0).sum()), wait_max_min=float(w.max()) if len(w) else 0.0,
        energy_kwh=total, local_share=total["local"] / total["load"] if total["load"] else None))
