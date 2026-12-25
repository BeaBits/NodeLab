"""Reference cases R-1..R-10. Expected values are
calculated by hand, not taken from the engine."""
import numpy as np
import pytest
from nodelab.config import Config
from nodelab.engine import MAX_VEHICLES, TooHeavy, allocate, make_arrivals, simulate, solar_kw
from nodelab.results import kpis
from nodelab.synthetic import make_inputs

CLEAN = dict(solar_area_m2=0, battery_kwh=0, battery_kw=0, grid_efficiency=1, import_limit_kw=1e5,
             export_limit_kw=0, buy_threshold=0, installed_kw=5000)


def flat(hours=24, price=1.0, ghi=0.0, temp=10.0):
    a = lambda v: np.broadcast_to(np.asarray(v, float), hours).copy()
    return dict(cars=a(0), trucks=a(0), ghi=a(ghi), temp=a(temp), price=a(price))


def cfg(**k):
    return Config(**(CLEAN | k))


def test_r1_60_kw_one_minute_is_1_kwh():
    # 60 kW peak below the taper: the first minute delivers exactly 1 kWh.
    r = simulate(cfg(), flat(), vehicles=[(0, 0, .1, 100, 60)])
    assert r.series["load"][0] / 60 == pytest.approx(1.0)


def test_r2_20_to_90_percent_of_100_kwh_is_70_kwh():
    r = simulate(cfg(), flat(), vehicles=[(0, 5, .2, 100, 150)])
    assert r.series["load"].sum() / 60 == pytest.approx(70, abs=1e-6)
    assert r.end[0, 0] > 0


def test_r3_second_car_waits_ten_minutes():
    # 60 kW for 10 min = 10 kWh = 10 % of 100 kWh; target 0.4 keeps the curve flat.
    r = simulate(cfg(car_spots=1, target_soc=.4), flat(), vehicles=[(0, 0, .3, 100, 60)] * 2)
    assert (r.start[0] - r.arrive[0]).tolist() == [0, 10]


def test_r4_battery_round_trip():
    # 100 kW surplus for 1 h then 1 car. 97.5 kWh stored, 95.0625 kWh can come out.
    c = cfg(solar_area_m2=1.75 * 1000, solar_system_loss=0, solar_mounting_loss=0,
            battery_kwh=1000, battery_kw=1000, import_limit_kw=0)
    ghi = np.zeros(24)
    ghi[0] = 300
    inp = flat(ghi=ghi, temp=0.0)
    e_in = solar_kw(np.array([300.]), np.array([0.]), 1750, 0, 0, False)[0]
    r = simulate(c, inp, vehicles=[(1, 120, .1, 5000, 1000)])
    assert r.series["batt_kwh"][59] == pytest.approx(.975 * e_in)
    assert r.series["batt_out"].sum() / 60 == pytest.approx(.950625 * e_in, abs=1e-6)


@pytest.mark.parametrize("blocks,want", [(8, [3, 1, 4]), (12, [3, 2, 7])])
def test_r6_block_allocation(blocks, want):
    got, left = allocate(np.array([150., 75., 350.]), 3, blocks, 50.)
    assert got.tolist() == want and left == 0


def test_r7_stored_energy_price_is_weighted_mean():
    # 10 kWh at 0.50 then 20 kWh at 0.20 -> 0.30. Below grid price 0.31, battery is used;
    # below that, at 0.29, the grid is cheaper.
    for grid_price, uses_battery in ((.31, True), (.29, False)):
        price = np.full(24, grid_price)
        price[0], price[1] = .5, .2
        ghi = np.zeros(24)
        ghi[0], ghi[1] = 100, 200
        c = cfg(solar_area_m2=1750, solar_system_loss=0, solar_mounting_loss=0,
                battery_kwh=1e5, battery_kw=1e5, battery_efficiency=1)
        inp = flat(price=price, ghi=ghi, temp=0.0)
        # Cancel temperature dependence so energy is exactly 1:2.
        inp["temp"][:] = [25 - ghi[i] / 800 * 25 for i in range(24)]
        r = simulate(c, inp, vehicles=[(0, 180, .2, 60, 50)])
        assert (r.series["batt_out"].sum() > 0) == uses_battery


def test_r8_solar_temperature():
    a = dict(ghi=np.array([800., 800.]), temp=np.array([0., 30.]), area_m2=1.75, system_loss=0, mounting_loss=0)
    assert solar_kw(**a, reference=True) * 1000 == pytest.approx([263.934, 263.934])
    assert solar_kw(**a, reference=False) * 1000 == pytest.approx([304.0, 272.08])


def test_r9_surplus_split():
    # 100 kW solar, 60 kW load, battery takes 30 kW, the last 10 kW is exported.
    area = 1.75 * 1000
    ghi = np.full(24, 100 / 380 * 1000.)
    inp = flat(ghi=ghi, temp=25 - ghi[0] / 800 * 25)
    c = cfg(solar_area_m2=area, solar_system_loss=0, solar_mounting_loss=0,
            battery_kwh=1e4, battery_kw=30, export_limit_kw=1000)
    # 1000 panels give 100 kW at this irradiance.
    r = simulate(c, inp, vehicles=[(1, 0, .1, 5000, 60)])
    got = [r.series[k][:60].sum() / 60 for k in ("solar", "load", "batt_in", "grid_out")]
    assert got == pytest.approx([100, 60, 30, 10])


def test_r10_empty_year_is_zero():
    r = simulate(cfg(), flat(8760), vehicles=[])
    assert r.minutes == 525600
    assert all(v.sum() == 0 for v in r.series.values())


def test_arrivals_keep_rare_trucks_but_reference_rounds_them_away():
    rate = np.full(8760, .02)
    n = [len(make_arrivals(rate, np.random.default_rng(i), False)) for i in range(200)]
    assert np.mean(n) == pytest.approx(175.2, abs=4 * np.sqrt(175.2 / 200))
    assert len(make_arrivals(rate, np.random.default_rng(0), True)) == 0


def test_no_import_capacity_means_visible_shortfall():
    r = simulate(cfg(import_limit_kw=20), flat(), vehicles=[(0, 0, .2, 100, 100)])
    assert r.series["load"].max() == pytest.approx(20)
    assert r.series["power_shortfall"].max() > 0


def test_negative_price_fills_battery_from_grid():
    c = cfg(battery_kwh=100, battery_kw=50)
    r = simulate(c, flat(price=-.1), vehicles=[])
    assert r.battery_end == pytest.approx(100)
    assert r.cost < 0


@pytest.fixture(scope="module", params=[False, True])
def year(request):
    c = Config()
    return c, simulate(c, make_inputs(c), reference=request.param)


def test_year_energy_balance(year):
    c, r = year
    s = {k: v.sum() / 60 for k, v in r.series.items()}
    # Independent sum of external flows, losses and storage change.
    lhs = s["solar"] + s["grid_in"]
    rhs = (s["load"] + s["grid_out"] + s["curtailed"] + r.grid_loss + r.battery_loss
           + r.battery_end - r.battery_start)
    assert r.worst_residual < 1e-6
    assert lhs == pytest.approx(rhs, abs=1e-3)
    # What the node delivered is what the vehicles received.
    assert ((r.soc - r.soc0) * r.cap).sum() == pytest.approx(s["load"], abs=1e-3)


def test_year_limits_and_vehicle_accounting(year):
    c, r = year
    s = r.series
    assert s["load"].max() <= c.installed_kw + 1e-6
    assert s["grid_in"].max() <= c.import_limit_kw + 1e-6
    assert s["grid_out"].max() <= c.export_limit_kw + 1e-6
    assert s["batt_kwh"].min() >= 0 and s["batt_kwh"].max() <= c.battery_kwh + 1e-6
    assert s["busy_cars"].max() <= c.car_spots
    for k in range(2):
        n = r.arrived[k]
        assert n == (r.end[k, :n] >= 0).sum() + r.charging[k] + r.queued[k]
        started = r.start[k, :n][r.start[k, :n] >= 0]
        assert (np.diff(started) >= 0).all()  # FIFO


def test_same_seed_same_result():
    c = Config()
    a, b = (simulate(c, make_inputs(c)) for _ in range(2))
    assert all(np.array_equal(a.series[k], b.series[k]) for k in a.series)


@pytest.mark.parametrize("cap,peak,minutes", [(77, 141, 40), (64.8, 101, 47), (82, 147, 41)])
def test_car_charge_times_match_thesis_table_1(cap, peak, minutes):
    r = simulate(cfg(), flat(), vehicles=[(0, 0, .1, cap, peak)])
    assert r.end[0, 0] == pytest.approx(minutes, abs=1)


def test_fewer_spots_never_shorten_total_wait():
    waits = []
    for spots in (8, 12, 21):
        c = Config(car_spots=spots)
        r = simulate(c, make_inputs(c))
        n = r.arrived[0]
        s = np.where(r.start[0, :n] >= 0, r.start[0, :n], r.minutes)
        waits.append((s - r.arrive[0, :n]).sum())
    assert waits[0] > waits[1] > waits[2]


def solar_case(price, load_kw=60, minutes_of_car=10, **k):
    """100 kW solar during the first hour from 1000 panels at 25 C cell temperature."""
    ghi = np.zeros(24)
    ghi[0] = 100 / 380 * 1000
    inp = flat(price=price, ghi=ghi, temp=25.0)
    inp["temp"][0] = 25 - ghi[0] / 800 * 25
    c = cfg(**(dict(solar_area_m2=1750, solar_system_loss=0, solar_mounting_loss=0,
                    battery_efficiency=1) | k))
    return c, inp


def test_b01_grid_energy_left_in_battery_does_not_lower_local_share():
    # Review case B-01: the car uses only solar, later the battery is filled from the grid.
    price = np.ones(24)
    price[2:] = -.1
    c, inp = solar_case(price, battery_kwh=200, battery_kw=200, target_soc=.4)
    r = simulate(c, inp, vehicles=[(0, 0, .3, 100, 60)])
    k = kpis(c, r)
    assert k["energy_kwh"]["load"] == pytest.approx(10)
    assert k["energy_kwh"]["grid_in"] > 50 and r.battery_end == pytest.approx(200)
    assert k["local_share"] == pytest.approx(1)


def test_b01_export_does_not_count_and_grid_only_is_zero():
    c, inp = solar_case(1.0, export_limit_kw=1000, target_soc=.4)
    k = kpis(c, simulate(c, inp, vehicles=[(0, 120, .3, 100, 60)]))
    assert k["energy_kwh"]["grid_out"] == pytest.approx(100)
    assert k["local_share"] == pytest.approx(0)


def test_b01_mixed_battery_is_shared_in_proportion():
    # 100 kWh solar is stored, then 100 kWh is bought. The truck draws from the mix: half is solar.
    price = np.ones(24)
    price[1] = -.1
    c, inp = solar_case(price, battery_kwh=1000, battery_kw=100, export_limit_kw=0, buy_threshold=0)
    r = simulate(c, inp, vehicles=[(1, 180, .1, 200, 60)])
    k = kpis(c, r)
    assert k["energy_kwh"]["batt_in"] == pytest.approx(200)
    assert k["energy_kwh"]["batt_out"] == pytest.approx(k["energy_kwh"]["load"])
    assert k["local_share"] == pytest.approx(.5)


def test_b02_vehicle_without_power_is_reported_as_unfinished():
    # Review case B-02: 100 kWh car at 20 %, target 90 %, no installed power.
    c = cfg(installed_kw=0, car_spots=1)
    k = kpis(c, simulate(c, flat(), vehicles=[(0, 0, .2, 100, 100)]))
    assert (k["cars"]["charged"], k["cars"]["unfinished"], k["cars"]["queued"]) == (0, 1, 0)
    assert k["remaining_kwh"] == pytest.approx(70)
    assert k["local_share"] is None


def test_b02_queue_at_end_counts_as_unfinished_and_censored():
    c = cfg(car_spots=1, installed_kw=0)
    k = kpis(c, simulate(c, flat(), vehicles=[(0, 0, .2, 100, 100), (0, 60, .4, 50, 100)]))
    assert (k["cars"]["unfinished"], k["cars"]["waits_censored"]) == (2, 1)
    assert k["remaining_kwh"] == pytest.approx(70 + 25)


def test_remaining_plus_delivered_is_total_need(year):
    c, r = year
    k, need = kpis(c, r), 0.0
    for i in range(2):
        n = r.arrived[i]
        need += ((c.target_soc - r.soc0[i, :n]) * r.cap[i, :n]).sum()
    assert k["energy_kwh"]["load"] + k["remaining_kwh"] == pytest.approx(need, abs=1e-2)
    assert 0 < k["local_share"] < 1


HEAVY = dict(cars_per_day=60000, ev_share_cars=1, growth_cars=5, station_distance_km=300, ev_range_km=300)


@pytest.mark.parametrize("reference", [False, True])
def test_b07_too_heavy_scenario_is_refused_before_memory_is_taken(reference):
    import tracemalloc
    c = Config(**HEAVY)
    inp = make_inputs(c)
    tracemalloc.start()
    with pytest.raises(TooHeavy, match="109,7 miljoner"):
        simulate(c, inp, reference=reference)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 5e6


def test_b07_drawn_number_is_checked_too():
    with pytest.raises(TooHeavy):
        make_arrivals(np.full(8760, 200.), np.random.default_rng(1), False)
    # Rounding up in the reference model can exceed the expected number.
    with pytest.raises(TooHeavy):
        make_arrivals(np.full(8760, MAX_VEHICLES / 8760 + 50), np.random.default_rng(1), True)


@pytest.mark.parametrize("bad", [dict(block_kw=1e-300), dict(battery_life_years=1e-9), dict(ev_range_km=1e-9),
                                 dict(solar_sek_per_panel=1e300), dict(cars_per_day=float("nan")), dict(lat=float("inf"))])
def test_b07_extreme_numbers_are_refused(bad):
    with pytest.raises(ValueError):
        Config(**bad)


@pytest.mark.parametrize("change", [dict(car_spots=22), dict(truck_spots=8), dict(battery_kwh=15000), dict(solar_area_m2=0), dict(installed_kw=5000)])
def test_same_vehicles_arrive_whatever_the_station_looks_like(change):
    """Two runs that differ in one setting can then be compared vehicle by vehicle."""
    a = Config(car_spots=18, truck_spots=5, battery_kwh=5000)
    b = a.model_copy(update=change)
    x, y = simulate(a, make_inputs(a)), simulate(b, make_inputs(b))
    for name in ("arrive", "soc0", "cap"):
        assert np.array_equal(getattr(x, name), getattr(y, name))
