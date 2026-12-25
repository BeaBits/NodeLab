# NodeLab

**Simulate an electric vehicle charging station anywhere in Sweden, and see what happens when you change it.**

Too few chargers create queues. Too many stand unused. A weak grid connection slows everyone down. NodeLab lets you try different stations with solar panels, batteries and grid limits, and shows the effect minute by minute. No engineering background is needed.

![NodeLab: choose a place and a station, watch the simulation, remove the battery and compare before and after](docs/demo.gif)

*Recorded in the program, with synthetic data. The interface is in Swedish.*

## What it does

- Simulates a full year of arriving cars and trucks, queues, charging and power flows, one minute at a time.
- Starts from four example stations. You can change spots, power, solar panels, battery and grid limit.
- Compares before and after with exactly the same vehicles, weather and prices.
- Shows waiting times, self-sufficiency, bought electricity and modelled cost.
- Runs today's or tomorrow's spot prices and SMHI weather, if you are online.
- Exports results, settings and assumptions as a ZIP file.

## Install on Windows

NodeLab is Python source code, not a standalone Windows program. You need [Python 3.13](https://www.python.org/downloads/) (64-bit) and a modern web browser.

1. Download the ZIP and unpack it.
2. Open the folder that contains `start.py`, right-click an empty area and choose **Open in Terminal**.
3. Run these lines one at a time:

```
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install --require-hashes -r requirements.lock
.venv\Scripts\python start.py
```

NodeLab opens at http://127.0.0.1:8000. The first simulation takes longer. Stop with **Ctrl+C**. Next time, only the last line is needed.

No account or API key is needed. NodeLab runs on your own computer.

<details>
<summary>VS Code, macOS and Linux</summary>

**VS Code:** open the folder, install as above, choose `.venv` with **Python: Select Interpreter**, and press **F5**.

**macOS and Linux:**

```
python3.13 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.lock
.venv/bin/python start.py
```

Tested with Python 3.13 on Windows and Linux. macOS has not been tested.
</details>

## Data

| | Example year | Current day |
|---|---|---|
| Traffic and vehicles | Synthetic | Synthetic |
| Electricity price | Synthetic | Spot price from [Elpriset just nu.se](https://www.elprisetjustnu.se) |
| Temperature and clouds | Synthetic | [SMHI](https://www.smhi.se/data) analysis and forecast |
| Solar | Synthetic | Estimated from clouds, not measured |

The current-day mode also has a frozen example that works offline, with SMHI weather and a synthetic price. The values of the example stations are assumptions.

## Limitations

- The model has not been validated against a real charging station.
- The cost leaves out charging spots, grid fees, taxes, VAT, interest and maintenance. It does not show whether an investment is profitable.
- Nobody leaves the queue, so waits can become very long when a station is too small.
- The grid limit is a number you choose. It says nothing about the real grid at the place on the map.

## Technology

Python, NumPy, Numba and FastAPI. The browser interface is plain JavaScript with MapLibre and Plotly. The simulation is in `nodelab/engine.py`, and [docs/MODEL.md](docs/MODEL.md) describes the equations, units, assumptions and how to extend the model.

To run the tests, install `requirements-dev.lock` the same way and run `.venv\Scripts\python -m pytest`. The browser tests need Google Chrome.

## Acknowledgements

NodeLab is inspired by Peter Andersson's master's thesis [*Modeling of an energy node*](https://lup.lub.lu.se/student-papers/record/9124699) (Lund University, 2023). Special thanks to Peter Andersson for allowing his thesis to serve as a foundation for this independent project.

## License

The NodeLab code is available under the [MIT license](LICENSE). Third-party data and libraries have their own terms, listed in [THIRD-PARTY.md](THIRD-PARTY.md).
