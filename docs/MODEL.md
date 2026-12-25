# NodeLab model

What the code computes, in the order it computes it. Source: `nodelab/engine.py` (simulation), `nodelab/results.py` (key figures), `nodelab/synthetic.py` (synthetic inputs), `nodelab/config.py` (all parameters, defaults and limits). Version 1.0.0.

NodeLab has not been validated against a real charging station.

## Units and time

Power is kW, energy kWh, money SEK, time minutes. The time step is one minute. A year has 525,600 or 527,040 steps. All flows are booked on the node's common DC side, except grid import and export, which are metered on the AC side.

## Arrivals

Charging vehicles per hour = traffic flow × electric share × growth × min(1, station distance / range).

Arrivals are a Poisson process per minute. Start charge is uniform between 10 and 30 %. Vehicle models are drawn with equal probability from three cars (64.8, 77 and 82 kWh) and two trucks (300 and 565 kWh). The random seed fixes everything. Arrivals do not depend on the station, so two stations with the same seed get exactly the same vehicles.

## Queue and charging

- One queue per vehicle type, first come first served. A vehicle waits only while every spot of its type is taken. Nobody leaves the queue, so waits can become very long when the station is too small.
- Requested power is the lowest of the spot limit, the charging curve and what is left to the target charge. The curve is constant to 40 % charge, then falls linearly to 25 % of peak at 90 %. Its shape is an assumption.
- Installed power is shared in blocks (50 kW by default) in two rounds: whole blocks in order, then one more block to those still short. Cars go before trucks, longest charging first.
- If solar, battery and grid cannot cover the demand, all vehicles are reduced by the same factor. Vehicles then charge more slowly and stay longer. The difference is reported as shortfall, and the time with shortfall is a key figure.

## Solar

Panels = floor(area / 1.75 m²). With irradiance G (W/m²) and air temperature T:

`T_cell = T + G/800 × 25`, `P = G/1000 × 380 W × (1 − 0.0035 (T_cell − 25))` per panel, times (1 − system loss)(1 − mounting loss).

## Dispatch, every minute

1. Solar serves vehicles.
2. Surplus solar charges the battery, then is sold up to the export limit, and the rest is curtailed.
3. If solar is not enough, the battery is used when its stored energy is valued at no more than the current price, after losses. Otherwise electricity is bought first. The stored value is an opportunity cost that steers dispatch only.
4. The battery buys from the grid when the price is at most 50 % of the trailing 24-hour mean, and nothing is discharged, sold or curtailed.

Battery level: `Δ = in × η − out / η` with η per direction. The balance `solar + grid in × η_g + battery out = load + grid out / η_g + battery in + curtailed` is checked every minute, and the largest error is reported with each run.

## Key figures

| Figure | Definition |
|---|---|
| Self-sufficiency | Energy from the node's own solar panels that reaches vehicles, directly or through the battery, divided by all energy to vehicles |
| Vehicles that wait | Vehicles arriving in the period whose charging starts in a later minute |
| Battery to vehicles | All battery discharge, whatever its origin |
| Bought from the grid | Import on the AC side, including energy that charges the battery |
| Modelled cost per kWh | (Electricity bought − sold + yearly share of investment) / energy to vehicles |

**Solar traced through the battery.** Discharge takes solar and other energy in proportion to what is stored. The engine reports the total. `trace_local` repeats the same bookkeeping per minute from the engine's output, and tests check that both agree. Counting all discharge as local would overstate self-sufficiency, because the battery also buys from the grid.

Self-sufficiency concerns the energy that was delivered. A station without a grid shows 100 % even when most vehicles are left waiting, so read it together with waits and unfinished vehicles.

**Cost.** Investment covers installed power, battery and solar panels, divided by their lifetimes. Charging spots, grid fees, taxes, VAT, interest and maintenance are not included, so the figure does not show whether an investment is profitable. A station with more spots looks cheaper than it is.

## Before and after

Both runs share place, year, weather, price, traffic and seed. The server returns a fingerprint of all arriving vehicles, and the comparison is shown only when it is identical. The difference is then caused by the changed settings, within the model.

The analysis repeats the run with five seeds. These are alternative random draws of the same year, not five calendar years and not a forecast.

## Inputs

The example year is entirely synthetic: traffic profiles, clear-sky irradiance (Haurwitz) with random cloud, temperature and price. The current-day mode uses market spot prices and SMHI weather. Solar is then estimated from cloud cover (Kasten and Czeplak, 1980). Its frozen example uses saved SMHI weather and a synthetic price. Traffic is always synthetic.

## Differences from the thesis

NodeLab is inspired by Peter Andersson, *Modeling of an energy node* (Lund University, 2023). A reference variant follows the thesis for arrivals (rounded to whole vehicles per hour) and the solar formula, in which air temperature cancels out. Dispatch and economics follow NodeLab's rules in both. Wind, hydrogen and optimisation are not implemented.

## Ready-made stations

| Station | Cars, trucks passing per day | Spots | Power | Grid limit | Solar | Battery |
|---|---|---|---|---|---|---|
| Small, country road | 1,500, 120 | 4 + 1 | 800 kW | 900 kW | – | – |
| Large, motorway | 8,000, 1,000 | 18 + 5 | 3,000 kW | 3,300 kW | – | – |
| Large with solar and battery | 8,000, 1,000 | 18 + 5 | 3,000 kW | 3,300 kW | 20,000 m² | 5,000 kWh, 2,000 kW |
| Remote energy node | 1,500, 120 | 4 + 1 | 800 kW | 200 kW, also for export | 8,000 m² | 3,000 kWh, 500 kW |

All values are assumed. The grid limit of the remote node is an example of a weak connection and says nothing about the grid at the chosen place. The node aims for self-sufficiency but is not independent of the grid.

Any station can be run with a grid limit of zero for both import and export. Vehicles then get only what solar and battery can give, and unfinished vehicles are reported. This is a simulated limit, not a validated island operation: frequency, voltage, start-up power and reserves are not modelled.

## Changing and extending

| To change | Edit |
|---|---|
| A parameter, default or limit | `nodelab/config.py`, and its field in `nodelab/web/app.js` |
| A ready-made station (all values are assumptions) | `STATIONS` in `nodelab/web/app.js` |
| Synthetic traffic, weather or price | `nodelab/synthetic.py` |
| A data source | `nodelab/data/` |
| Key figures and playback data | `nodelab/results.py` |
| The drawing of the node | `nodelab/web/stage.js`, which has no calculations of its own |

Run `python -m pytest` afterwards. Hand-calculated reference cases are in `tests/test_engine.py` and `tests/test_results.py`.
