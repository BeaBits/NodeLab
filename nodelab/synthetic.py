"""Synthetic hourly inputs. NOT observations: every series here is generated.

The shapes are plausible assumptions so the prototype can run anywhere in Sweden
before real data is connected. They are deterministic per site, year and seed.
"""
import calendar
from zoneinfo import ZoneInfo

import numpy as np

from .data.geo import suggest_zone

CAR_PROFILE = np.array([.8, .5, .4, .4, .7, 1.6, 3.6, 5.8, 5.6, 5.0, 5.2, 5.6, 5.8, 6.0,
                        6.6, 7.8, 8.4, 7.6, 6.0, 4.8, 3.8, 3.0, 2.2, 1.4])
TRUCK_PROFILE = np.array([2.2, 2.0, 2.0, 2.2, 2.8, 3.8, 5.0, 5.6, 5.8, 5.8, 5.8, 5.6, 5.4,
                          5.4, 5.4, 5.4, 5.2, 4.8, 4.4, 4.0, 3.6, 3.2, 2.8, 2.4])
# Weekday modifiers follow thesis table 3 (Ödeshög, one week of 2022).
CAR_WEEK = np.array([22212, 21478, 22419, 23662, 24654, 18306, 21858.])
TRUCK_WEEK = np.array([5135, 5552, 5505, 5294, 4301, 1430, 2024.])
ZONE_PRICE = {"SE1": .40, "SE2": .40, "SE3": .67, "SE4": .82}  # SEK/kWh, assumed levels


def price_zone(cfg) -> str:
    """The zone the user has confirmed, else the suggestion from the approximate map."""
    return cfg.zone or suggest_zone(cfg.lat, cfg.lon)["zone"] or "SE3"


def _shape(profile, week, season, hod, wd, day):
    return profile[hod] / profile.mean() * week[wd] / week.mean() * (1 + season * np.cos(2 * np.pi * (day - 196) / 365))


def traffic_day(cfg, hours_utc):
    """Synthetic flows (vehicles/hour) for the given UTC hours, using the local clock."""
    t = [h.astimezone(ZoneInfo("Europe/Stockholm")) for h in hours_utc]
    a = [np.array(x) for x in ([x.hour for x in t], [x.weekday() for x in t], [x.timetuple().tm_yday - 1 for x in t])]
    return dict(cars=cfg.cars_per_day / 24 * _shape(CAR_PROFILE, CAR_WEEK, .18, *a),
                trucks=cfg.trucks_per_day / 24 * _shape(TRUCK_PROFILE, TRUCK_WEEK, .04, *a))


def _haurwitz(cosz):
    return np.where(cosz > .01, 1098 * cosz * np.exp(-.057 / np.maximum(cosz, .01)), 0)


def clear_sky(lat, lon, times_utc):
    """Clear-sky global horizontal irradiance, W/m2. Ignores the equation of time (max 16 min)."""
    day = np.array([t.timetuple().tm_yday for t in times_utc])
    hour = np.array([t.hour + t.minute / 60 for t in times_utc])
    decl = np.radians(23.45) * np.sin(2 * np.pi * (284 + day) / 365)
    ha, la = np.radians(15 * (hour + lon / 15 - 12)), np.radians(lat)
    return _haurwitz(np.clip(np.sin(la) * np.sin(decl) + np.cos(la) * np.cos(decl) * np.cos(ha), 0, 1))


def hours_in_year(year):
    return 8784 if calendar.isleap(year) else 8760


def _ar1(rng, n, phi, sd):
    e = rng.normal(0, sd * np.sqrt(1 - phi**2), n)
    x = np.empty(n)
    x[0] = rng.normal(0, sd)
    for i in range(1, n):
        x[i] = phi * x[i - 1] + e[i]
    return x


def make_inputs(cfg):
    n = hours_in_year(cfg.year)
    # Site inputs do not depend on the arrival seed, so seeds compare like for like.
    rng = np.random.default_rng([cfg.year, int(cfg.lat * 100), int(cfg.lon * 100)])
    h = np.arange(n)
    hod, day = h % 24, h // 24
    wd = (calendar.weekday(cfg.year, 1, 1) + day) % 7

    def flow(per_day, profile, week, season):
        s = _shape(profile, week, season, hod, wd, day)
        return per_day / 24 * s / s.mean()

    cars = flow(cfg.cars_per_day, CAR_PROFILE, CAR_WEEK, .18)
    trucks = flow(cfg.trucks_per_day, TRUCK_PROFILE, TRUCK_WEEK, .04)

    # Clear-sky horizontal irradiance (Haurwitz) times a cloud factor.
    decl = np.radians(23.45) * np.sin(2 * np.pi * (284 + day + 1) / 365)
    solar_time = hod + .5 + (cfg.lon - 15) / 15
    ha = np.radians(15 * (solar_time - 12))
    la = np.radians(cfg.lat)
    cosz = np.clip(np.sin(la) * np.sin(decl) + np.cos(la) * np.cos(decl) * np.cos(ha), 0, 1)
    clear = _haurwitz(cosz)
    cloud = np.clip(.66 + .30 * np.tanh(_ar1(rng, n, .93, 1.0)), .1, 1)
    ghi = clear * cloud

    mean_t = 8.5 - .75 * (cfg.lat - 55.5)
    amp = 8.5 + .45 * (cfg.lat - 55.5)
    temp = (mean_t - amp * np.cos(2 * np.pi * (day - 20) / 365)
            - 2.5 * np.cos(2 * np.pi * (hod - 3) / 24) + _ar1(rng, n, .98, 2.5))

    base = ZONE_PRICE[price_zone(cfg)] * cfg.price_level
    daily = 1 + .28 * np.exp(-((hod - 8) / 2.2)**2) + .34 * np.exp(-((hod - 18) / 2.6)**2) \
        - .32 * np.exp(-((hod - 3) / 3.0)**2)
    price = base * (daily * (1 + .30 * np.cos(2 * np.pi * (day - 15) / 365))
                    + _ar1(rng, n, .97, .45))
    return dict(cars=cars, trucks=trucks, ghi=ghi, temp=temp, price=np.maximum(price, -.2))
