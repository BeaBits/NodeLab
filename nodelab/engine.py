"""Minute-resolution node simulator. No I/O, no network, no knowledge of the UI.

Power is kW, energy kWh, prices SEK/kWh, time minutes. All flows are booked on the
node's common DC side, except grid import/export which are metered on the AC side.
"""
from types import SimpleNamespace
import numpy as np
from numba import njit

# capacity kWh, peak kW. Car peaks are calibrated so 10-90 % takes the time given in
# thesis table 1; the taper shape itself is an assumption (figures 8-9 are not digitised).
CARS = np.array([[77.0, 141.0], [64.8, 101.0], [82.0, 147.0]])
TRUCKS = np.array([[565.0, 1537.0], [300.0, 881.0]])
SERIES = ("load", "solar", "grid_in", "grid_out", "batt_in", "batt_out", "curtailed",
          "batt_kwh", "queue_cars", "queue_trucks", "busy_cars", "busy_trucks", "power_shortfall")


@njit(cache=True)
def curve(soc, peak):
    """Constant to 40 % SoC, then linear down to 25 % of peak at 90 %."""
    return peak if soc <= .4 else peak * max(.25, 1 - .75 * (soc - .4) / .5)


@njit(cache=True)
def allocate(need, n, blocks, block_kw):
    """Two rounds: whole blocks in order, then one more to those still short."""
    got = np.zeros(n, np.int64)
    whole = np.zeros(n, np.int64)
    for i in range(n):
        whole[i] = int(need[i] / block_kw + 1e-9)
        got[i] = min(whole[i], blocks)
        blocks -= got[i]
    for i in range(n):
        if blocks > 0 and got[i] == whole[i] and got[i] * block_kw < need[i] - 1e-9:
            got[i] += 1
            blocks -= 1
    return got, blocks


def solar_kw(ghi, temp, area_m2, system_loss, mounting_loss, reference):
    """Panel power. Reference follows thesis eq. 6-10, improved uses STC and cell temperature."""
    panels = np.floor(area_m2 / 1.75)
    m = ghi / 800.0
    if reference:
        cell = temp + m * (40 - 20)
        p = m * 283.8 * (1 - .0035 * (cell - temp))
    else:
        cell = temp + m * (45 - 20)
        p = ghi / 1000.0 * 380.0 * (1 - .0035 * (cell - 25))
    return np.maximum(p, 0) * panels / 1000 * (1 - system_loss) * (1 - mounting_loss)


MAX_VEHICLES = 500_000      # charging vehicles per run, cars and trucks together


class TooHeavy(ValueError):
    """The scenario is valid but too large to compute. The message is shown to the user."""


def rates(cfg, inputs):
    """Charging cars and trucks per hour."""
    share = min(1.0, cfg.station_distance_km / cfg.ev_range_km)
    return (inputs["cars"] * (cfg.ev_share_cars * cfg.growth_cars * share),
            inputs["trucks"] * (cfg.ev_share_trucks * cfg.growth_trucks * share))


def check_size(cfg, inputs):
    """Refuse a scenario before any memory that grows with the number of vehicles is taken."""
    n = sum(float(np.sum(r)) for r in rates(cfg, inputs))
    if not n <= MAX_VEHICLES:       # also catches NaN
        text = f"{n / 1e6:.1f} miljoner".replace(".", ",") if n >= 1e6 else f"{n / 1000:.0f} 000"
        raise TooHeavy(f"Scenariot ger ungefär {text} laddande fordon. NodeLab klarar högst 500 000 per körning. "
                       "Minska trafiken, andelen elfordon eller avståndet mellan stationerna.")


def make_arrivals(rate_per_hour, rng, reference):
    """Sorted arrival minutes. Reference rounds each hour, improved is a Poisson process."""
    if reference:
        n = np.floor(rate_per_hour + .5).astype(np.int64)
        _check_count(n)
        hours = np.repeat(np.arange(len(n)), n)
        return np.sort(hours * 60 + rng.integers(0, 60, len(hours)))
    counts = rng.poisson(np.repeat(rate_per_hour / 60, 60))
    _check_count(counts)
    return np.repeat(np.arange(len(counts)), counts)


def _check_count(n):
    """The drawn number can be a little above the expected one, never far above."""
    if n.sum() > 1.1 * MAX_VEHICLES:
        raise TooHeavy("Scenariot gav fler laddande fordon än NodeLab klarar. Minska trafiken.")


@njit(cache=True)
def _run(T, arr, soc, cap, peak, spots, spot_max, blocks0, block_kw, target,
         solar, price, avg24, pstep, imp_max, exp_max, eta_g, b_kwh, b_kw, eta_b, b0, thr, out):
    nv = arr.shape[1]
    start = np.full((2, nv), -1, np.int64)
    end = np.full((2, nv), -1, np.int64)
    head = np.zeros(2, np.int64)
    tail = np.zeros(2, np.int64)
    maxs = spots[0] + spots[1]
    act = np.zeros((2, max(1, max(spots[0], spots[1]))), np.int64)
    na = np.zeros(2, np.int64)
    need = np.zeros(max(1, maxs))
    e = b0
    unit_cost = 0.0   # opportunity value of stored energy, steers dispatch only
    e_solar = 0.0     # part of the stored energy that came from the node's own solar
    local = 0.0       # solar energy delivered to vehicles, directly or through the battery
    cost = revenue = worst = loss = bloss = 0.0
    for t in range(T):
        h = t // 60
        for k in range(2):
            while tail[k] < nv and arr[k, tail[k]] <= t:
                tail[k] += 1
            while na[k] < spots[k] and head[k] < tail[k]:
                act[k, na[k]] = head[k]
                start[k, head[k]] = t
                na[k] += 1
                head[k] += 1
        n = 0
        for k in range(2):          # cars first, then trucks; longest-charging first
            for j in range(na[k]):
                v = act[k, j]
                need[n] = min(spot_max[k], curve(soc[k, v], peak[k, v]),
                              max(0.0, target - soc[k, v]) * cap[k, v] * 60)
                n += 1
        got, left = allocate(need, n, blocks0, block_kw)
        want = 0.0
        for i in range(n):
            need[i] = min(need[i], got[i] * block_kw)
            want += need[i]
        pv, p, ref = solar[h], price[t // pstep], avg24[t // pstep]
        bout_max = min(b_kw, e * eta_b * 60)
        load = min(want, pv + bout_max + imp_max * eta_g)
        scale = load / want if want > 0 else 0.0
        bin_ = bout = gin = gout = cur = 0.0
        if pv >= load:
            s = pv - load
            bin_ = min(s, b_kw, max(0.0, (b_kwh - e) / eta_b * 60))
            gout = min((s - bin_) * eta_g, exp_max)
            cur = s - bin_ - gout / eta_g
            value_in = max(p, 0.0)          # stored solar could have been sold
        else:
            d = load - pv
            if unit_cost / eta_b <= p / eta_g:
                bout = min(d, bout_max)
                gin = (d - bout) / eta_g
            else:
                gin = min(d / eta_g, imp_max)
                bout = max(0.0, d - gin * eta_g)
            value_in = p / eta_g
        solar_in = bin_       # everything stored so far this minute is solar
        # Buy to storage on low price, within import, converter and battery limits.
        cheap = p <= thr * ref if ref > 0 else p <= 0
        if cheap and bout == 0 and gout == 0 and cur == 0:
            q = min(b_kw - bin_, max(0.0, (b_kwh - e) / eta_b * 60) - bin_,
                    (imp_max - gin) * eta_g, left * block_kw)
            if q > 0:
                if bin_ > 0:
                    value_in = (value_in * bin_ + p / eta_g * q) / (bin_ + q)
                else:
                    value_in = p / eta_g
                bin_ += q
                gin += q / eta_g
        add = bin_ * eta_b / 60
        if add > 0:
            unit_cost = (unit_cost * e + value_in * bin_ / 60) / (e + add)
        # Discharge takes solar and other energy in proportion to what is stored.
        part = min(1.0, e_solar / e) if e > 1e-9 else 0.0
        local += (min(pv, load) + bout * part) / 60
        e_solar = max(0.0, e_solar + solar_in * eta_b / 60 - bout / eta_b / 60 * part)
        e = min(b_kwh, max(0.0, e + add - bout / eta_b / 60))
        if e < 1e-9:
            unit_cost = e_solar = 0.0
        r = abs(pv + gin * eta_g + bout - load - gout / eta_g - bin_ - cur) / 60
        worst = max(worst, r)
        loss += (gin * (1 - eta_g) + gout / eta_g * (1 - eta_g)) / 60
        bloss += (bin_ * (1 - eta_b) + bout * (1 / eta_b - 1)) / 60
        cost += gin / 60 * p
        revenue += gout / 60 * p
        out[0, t], out[1, t], out[2, t], out[3, t] = load, pv, gin, gout
        out[4, t], out[5, t], out[6, t], out[7, t] = bin_, bout, cur, e
        out[8, t], out[9, t] = tail[0] - head[0], tail[1] - head[1]
        out[10, t], out[11, t], out[12, t] = na[0], na[1], want - load
        i = 0
        for k in range(2):
            m = 0
            for j in range(na[k]):
                v = act[k, j]
                soc[k, v] += need[i] * scale / 60 / cap[k, v]
                i += 1
                if soc[k, v] >= target - 1e-9:
                    end[k, v] = t + 1
                else:
                    act[k, m] = v
                    m += 1
            na[k] = m
    return start, end, head, tail, na, e, cost, revenue, worst, loss, bloss, local


def trailing_mean(price, steps=24, history=()):
    """Mean of the latest 24 hours including the current step. Never looks ahead.
    `history` holds earlier prices with the same step length."""
    c = np.concatenate([[0.0], np.cumsum(np.concatenate([history, price]))])
    i = np.arange(len(history) + 1, len(c))
    j = np.maximum(0, i - steps)
    return (c[i] - c[j]) / (i - j)


def simulate(cfg, inputs, reference=False, vehicles=None):
    """Run the whole input period. `vehicles` (tests) replaces random arrivals:
    a list of (type 0=car/1=truck, minute, start_soc, capacity_kwh, peak_kw)."""
    # Weather and traffic are hourly. Prices may be hourly or per quarter.
    T = len(inputs["ghi"]) * 60
    pstep = T // len(inputs["price"])
    if pstep * len(inputs["price"]) != T:
        raise ValueError("price does not cover the same period as the other inputs")
    groups = []
    if vehicles is None:
        check_size(cfg, inputs)
        for k, (rate, table) in enumerate(zip(rates(cfg, inputs), (CARS, TRUCKS))):
            rng = np.random.default_rng([cfg.seed, k])
            a = make_arrivals(rate, rng, reference)
            model = table[rng.integers(0, len(table), len(a))]
            groups.append((a, rng.uniform(.1, .3, len(a)), model[:, 0], model[:, 1]))
    else:
        for k in range(2):
            v = sorted((x[1:] for x in vehicles if x[0] == k), key=lambda x: x[0])
            groups.append(tuple(np.array([x[i] for x in v], float) for i in range(4)))
    nv = max(1, *(len(g[0]) for g in groups))
    arr = np.full((2, nv), T + 1, np.int64)
    soc, cap, peak = np.zeros((2, nv)), np.ones((2, nv)), np.ones((2, nv))
    for k, (a, s, c, p) in enumerate(groups):
        m = len(a)
        arr[k, :m], soc[k, :m], cap[k, :m], peak[k, :m] = a, s, c, p
    soc0 = soc.copy()
    pv = solar_kw(inputs["ghi"], inputs["temp"], cfg.solar_area_m2,
                  cfg.solar_system_loss, cfg.solar_mounting_loss, reference)
    out = np.zeros((len(SERIES), T))
    b0 = cfg.battery_kwh * cfg.battery_start_soc
    start, end, head, tail, na, e, cost, rev, worst, loss, bloss, local = _run(
        T, arr, soc, cap, peak, np.array([cfg.car_spots, cfg.truck_spots]),
        np.array([float(cfg.car_spot_max_kw), float(cfg.truck_spot_max_kw)]),
        int(cfg.installed_kw / cfg.block_kw + 1e-9), float(cfg.block_kw), float(cfg.target_soc),
        pv, inputs["price"].astype(float),
        trailing_mean(inputs["price"], 1440 // pstep, inputs.get("price_history", ())), pstep,
        float(cfg.import_limit_kw), float(cfg.export_limit_kw), float(cfg.grid_efficiency),
        float(cfg.battery_kwh), float(cfg.battery_kw), float(cfg.battery_efficiency),
        float(b0), float(cfg.buy_threshold), out)
    return SimpleNamespace(series=dict(zip(SERIES, out)), arrive=arr, start=start, end=end,
                           arrived=tail, charging=na, queued=tail - head, soc=soc, soc0=soc0,
                           cap=cap, battery_start=b0, battery_end=e, cost=cost, revenue=rev,
                           worst_residual=worst, grid_loss=loss, battery_loss=bloss, minutes=T,
                           local_to_load=local, target=cfg.target_soc)
