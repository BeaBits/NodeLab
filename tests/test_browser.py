"""Browser regressions. Skipped unless Playwright and Chrome are installed."""
import http.server
import json
import threading
import time
import zipfile

import pytest

sync = pytest.importorskip("playwright.sync_api")
import uvicorn  # noqa: E402

from nodelab import api  # noqa: E402


@pytest.fixture(scope="module")
def url():
    s = uvicorn.Server(uvicorn.Config(api.app, port=0, log_level="error"))
    threading.Thread(target=s.run, daemon=True).start()
    while not s.started:
        time.sleep(.05)
    yield f"http://127.0.0.1:{s.servers[0].sockets[0].getsockname()[1]}"
    s.should_exit = True


@pytest.fixture(scope="module")
def browser():
    with sync.sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome", args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
        except sync.Error:
            pytest.skip("Chrome is not installed")
        yield b
        b.close()


@pytest.fixture
def page(browser, url):
    g = browser.new_page(viewport=dict(width=1366, height=768))
    g.errors = []
    g.on("pageerror", lambda e: g.errors.append(str(e)))
    g.log = []
    g.on("console", lambda m: g.log.append(m.text))
    g.on("requestfailed", lambda r: g.log.append(f"failed {r.url} {r.failure}"))
    g.on("response", lambda r: g.log.append(f"{r.status} {r.headers.get('content-type')} {r.url}"))
    g.sent = []

    def fetch(route):
        q = json.loads(route.request.post_data)
        g.sent.append(q)
        reply = lambda: route.fulfill(json=dict(id="x", day=q["day"], zone=q["zone"], lat=q["lat"], lon=q["lon"], frozen=False, status={},
                                have=dict(price=96, temperature=24 - len(g.gaps), cloud=24), weather_gaps=g.gaps, weather_fillable=bool(g.gaps), need=dict(price=96, temperature=24, cloud=24),
                                kinds={}, series={}, prices=[1] * 96))
        g.held.append(reply) if g.hold else reply()
    g.hold, g.held, g.gaps = False, [], []
    g.route("**/api/day/fetch", fetch)
    g.goto(url)
    try:
        sync.expect(g.locator("#zone")).to_be_enabled()
    except AssertionError:
        raise AssertionError(f"The page did not start: {g.errors} {g.log} {g.inner_text('#msg')}") from None
    simulated(g)                    # the start is over
    g.click(".mode >> text=Riktigt elpris")
    yield g
    assert g.errors == []
    g.close()


def go(g, town):
    g.fill("#q", town)
    g.keyboard.press("Enter")


def test_b05_zone_never_follows_to_a_new_place(page):
    g = page
    go(g, "Malmö")
    g.select_option("#zone", "SE4")
    g.click("#get")
    sync.expect(g.locator("#stat li").first).to_contain_text("SE4")
    held = []
    g.route("**/api/site?**", lambda r: held.append(r))      # the reply waits until the checks are done
    go(g, "Östersund")
    # During the lookup: no old zone, no old place text, no old data, nothing to press.
    assert g.input_value("#zone") == "" and g.is_disabled("#zone")
    assert g.is_disabled("#get") and g.is_disabled("#run")
    assert "Malmö" not in g.inner_text(".site") and "SE4" not in g.inner_text("#siteinfo")
    assert g.inner_text("#stat") == "" and "Kontrollerar" in g.inner_text("#ready")
    held[0].continue_()
    # The suggestion is only a suggestion.
    sync.expect(g.locator("#zone")).to_be_enabled()
    assert g.input_value("#zone") == "" and "förslag SE2" in g.inner_text("#zone") and g.is_disabled("#get")
    assert len(g.sent) == 1
    g.fill("#f-solar_area_m2", "0")
    assert g.is_disabled("#run")


def test_b05_late_reply_for_old_choice_is_dropped(page):
    g = page
    go(g, "Malmö")
    g.select_option("#zone", "SE4")
    g.hold = True
    g.click("#get")
    g.wait_for_timeout(200)
    g.select_option("#zone", "SE3")
    g.held[0]()
    g.wait_for_timeout(500)
    assert g.inner_text("#stat") == "" and g.is_disabled("#run") and g.is_enabled("#get")


@pytest.mark.parametrize("zone", ["SE1", "SE2", "SE3", "SE4"])
def test_b05_any_zone_can_be_chosen_near_a_border(page, zone):
    g = page
    go(g, "Gislaved")
    sync.expect(g.locator("#zhint")).to_contain_text("Nära gränsen")
    g.select_option("#zone", zone)
    g.click("#get")
    sync.expect(g.locator("#stat li").first).to_contain_text(zone)
    assert g.sent[-1]["zone"] == zone


def test_b05_failed_lookup_is_visible_and_allows_a_manual_zone(page):
    g = page
    g.route("**/api/site?**", lambda r: r.abort())
    for act in (lambda: go(g, "Umeå"), lambda: (g.click("#t-adv"), g.click("#presets >> text=Ödeshög"), g.click("#t-sim")), lambda: g.click("#froz")):
        act()
        sync.expect(g.locator("#siteinfo")).to_contain_text("kunde inte kontrolleras")
    go(g, "Umeå")
    sync.expect(g.locator("#zone")).to_be_enabled()
    assert g.input_value("#zone") == "" and "förslag" not in g.inner_text("#zone")
    g.select_option("#zone", "SE2")
    assert g.is_enabled("#get")


def test_quick_change_of_place_uses_the_last_one(page):
    g = page
    for t in ("Malmö", "Kiruna", "Umeå"):
        go(g, t)
    sync.expect(g.locator("#zone")).to_be_enabled()
    assert g.inner_text("#place") == "Umeå" and "förslag SE2" in g.inner_text("#zone")


def test_b06_solar_approval_never_approves_a_weather_gap(page):
    g = page
    go(g, "Umeå")
    g.select_option("#zone", "SE2")
    assert g.is_hidden("#fillbox") and g.is_hidden("#est")      # nothing to approve yet
    g.gaps = ["2026-12-25T01:00:00Z"]
    g.click("#get")
    sync.expect(g.locator("#est")).to_be_visible()
    g.check("#est")
    sync.expect(g.locator("#fillbox")).to_be_visible()
    assert "02:00" in g.inner_text("#fillnote") and not g.is_checked("#fill") and g.is_disabled("#run")
    g.check("#fill")
    assert g.is_enabled("#run")
    # A new fetch with another gap needs a new approval.
    g.gaps = ["2026-12-25T01:00:00Z", "2026-12-25T05:00:00Z"]
    g.click("#get")
    sync.expect(g.locator("#fillnote")).to_contain_text("06:00")
    assert not g.is_checked("#fill") and g.is_disabled("#run")
    g.check("#fill")
    go(g, "Kiruna")                 # so does another place
    sync.expect(g.locator("#zone")).to_be_enabled()
    g.select_option("#zone", "SE1")
    g.click("#get")
    sync.expect(g.locator("#fillbox")).to_be_visible()
    assert not g.is_checked("#fill") and g.is_disabled("#run") and g.is_checked("#est")
    g.fill("#f-solar_area_m2", "0")
    assert g.is_hidden("#fillbox") and g.is_enabled("#run")
    # No gap: nothing to approve.
    g.fill("#f-solar_area_m2", "1000")
    g.gaps = []
    g.click("#get")
    sync.expect(g.locator("#run")).to_be_enabled()
    assert g.is_hidden("#fillbox")


@pytest.fixture
def fresh(browser, url):
    c = browser.new_context(viewport=dict(width=1366, height=768), accept_downloads=True)
    g = c.new_page()
    g.errors = []
    g.on("pageerror", lambda e: g.errors.append(str(e)))
    g.goto(url)
    simulated(g)
    yield g
    assert g.errors == []
    c.close()


def read_export(g):
    with g.expect_download() as d:
        g.click("#exp")
    assert d.value.suggested_filename.startswith("nodelab-")
    z = zipfile.ZipFile(d.value.path())
    assert z.testzip() is None and g.inner_text("#msg").startswith("Klart.")
    return z, json.loads(z.read("manifest.json")), json.loads(z.read("results.json"))


def test_b11_results_of_a_year_can_be_downloaded(fresh):
    z, manifest, results = read_export(fresh)
    assert manifest["minutes"] == 525600 and results["improved"]["cars"]["charged"] > 0
    assert len(z.read("hourly.csv").splitlines()) == 8761


def test_b11_results_of_a_day_can_be_downloaded(fresh):
    fresh.click(".mode >> text=Riktigt elpris")
    fresh.click("#froz")
    sync.expect(fresh.locator("#est")).to_be_visible()
    fresh.check("#est")
    fresh.click("#run")
    sync.expect(fresh.locator("#syn")).to_contain_text("Syntetiskt elpris", timeout=60000)
    z, manifest, results = read_export(fresh)
    assert manifest["kind"] == "simulated_day" and results["improved"]["energy_kwh"]["load"] > 0
    assert "engine_inputs.json" in z.namelist()


def test_b10_another_local_service_learns_nothing_and_gets_nowhere(fresh, url):
    """Two real servers on 127.0.0.1 with different ports."""
    seen = []

    class Other(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path + "\n" + str(self.headers))
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<p>other")

        def log_message(self, *a):
            pass
    other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    there = f"http://127.0.0.1:{other.server_port}/"
    try:
        g = fresh
        read = "sessionStorage.getItem('nodelab-session')"
        secret = g.evaluate(read)
        assert len(secret) == 32 and g.context.cookies() == []
        g.reload()
        simulated(g)
        assert g.evaluate(read) == secret               # a reload keeps the runs
        g.evaluate("u => { const a = document.createElement('a'); a.href = u; document.body.append(a); a.click(); }", there)
        g.wait_for_url(there)
        assert g.evaluate("sessionStorage.length") == 0
        ask = """([u, m, h, mode]) => fetch(u, {method: m, headers: h, mode, credentials: 'include'})
                 .then(r => r.type === 'opaque' ? 'opaque' : r.status, () => 'blocked')"""
        header = {"X-NodeLab-Session": "0" * 32}
        before = len(api.DATA.items)
        assert g.evaluate(ask, [url + "/api/defaults", "GET", header, "cors"]) == "blocked"
        assert g.evaluate(ask, [url + "/api/day/sample", "POST", header, "cors"]) == "blocked"
        # Without the header the browser sends the call, but NodeLab refuses it.
        assert g.evaluate(ask, [url + "/api/day/sample", "POST", {}, "no-cors"]) == "opaque"
        assert len(api.DATA.items) == before
        assert seen and not [x for x in seen if secret in x or "Cookie:" in x or url.rsplit(":")[-1] in x]
    finally:
        other.shutdown()


FACTS = ("car_spots", "truck_spots", "installed_kw", "solar_area_m2", "battery_kwh", "cars_per_day")
SUN, HIGHWAY, SMALL, REMOTE = "Stor station med sol och batteri", "Stor station vid motorväg", "Liten station vid landsväg", "Avlägsen energinod"


def simulated(g):
    """Wait until the result of everything chosen so far is shown. Gives the configuration that the server used."""
    g.wait_for_function("window.nodelab?.idle()", timeout=60000)
    return g.evaluate("nodelab.runs().at(-1).manifest.config")


def pick(g, name):
    g.click(f'#stations button[title="{name}"]')


def chosen(g):
    return g.evaluate("(document.querySelector('#stations [aria-pressed=true]') || {title: 'Egen station'}).title")


def wrong(g, every=1):
    """Minutes where a drawn station differs from what the simulation says."""
    g.evaluate("document.getElementById('pp').textContent === 'Pausa' && document.getElementById('pp').click()")
    return g.evaluate("""every => { const bad = []; const n = +document.getElementById('time').max + 1;
        for (let m = 0; m < n; m += every) for (const x of nodelab.at(m)) if (JSON.stringify(x.drawn) !== JSON.stringify(x.said)) bad.push([m, x]);
        return bad; }""", every)


def test_each_station_runs_with_the_values_it_shows(fresh):
    g = fresh
    assert chosen(g) == SUN
    want = {SMALL: (4, 1, 800, 0, 0, 1500), HIGHWAY: (18, 5, 3000, 0, 0, 8000), SUN: (18, 5, 3000, 20000, 5000, 8000)}
    for name, values in want.items():
        pick(g, name)
        g.fill("#q", "")
        go(g, "Umeå" if name == HIGHWAY else "Kiruna" if name == SMALL else "Malmö")    # another place starts a new comparison
        sync.expect(g.locator("#zone")).to_have_js_property("disabled", False)
        assert tuple(simulated(g)[k] for k in FACTS) == values
        assert g.inner_text("#headA") == name and g.is_hidden("#figB") and wrong(g, 7) == []


def test_a_changed_station_can_be_restored(fresh):
    g = fresh
    g.click("button[aria-label='Öka bilplatser']")
    g.click("button[aria-label='Öka batteri']")
    c = simulated(g)
    assert (c["car_spots"], c["battery_kwh"], c["battery_kw"]) == (19, 5500, 2000)
    assert chosen(g) == SUN and g.is_visible("#figB")            # what the change is compared with
    g.click("button[aria-label='Minska bilplatser']")
    g.click("button[aria-label='Minska batteri']")
    simulated(g)
    assert g.is_hidden("#figB") and g.inner_text("#headA") == SUN


def test_before_and_after_show_the_same_vehicles_and_only_the_change(fresh):
    g = fresh
    simulated(g)
    for _ in range(4):
        g.click("button[aria-label='Öka bilplatser']")
    simulated(g)
    assert g.inner_text("#headA") == "Före · 18 bilplatser" and g.inner_text("#headB") == "Efter · 22 bilplatser"
    assert wrong(g) == []
    a, b = g.evaluate("nodelab.runs().map(r => ({id: r.vehicles, v: r.day.vehicles.filter(v => v[1] >= 0).map(v => v[0] + ':' + v[1]).sort().join(), w: r.day.summary}))")
    assert a["id"] == b["id"] and a["v"] == b["v"] and b["w"]["waited"] < a["w"]["waited"]
    assert f"{a['w']['waited']} → {b['w']['waited']}" in g.inner_text("#kpi")
    g.click("#per >> text=Året")
    assert "%" in g.inner_text("#kpi")
    g.click("#t-ana")
    assert "Bilplatser 18 → 22" in g.inner_text("#diffnote") and "inte fem olika kalenderår" in g.inner_text("#diffnote")
    assert "Lägre i alla fem" in g.inner_text("#diff")
    # Two changes are never presented as one.
    g.click("button[aria-label='Minska solceller']")
    simulated(g)
    g.click("#t-sim")
    assert g.inner_text("#headB") == "Efter · 2 ändringar"
    g.click("#undo")
    simulated(g)
    assert g.is_hidden("#figB") and g.input_value("#f-car_spots") == "18" and chosen(g) == SUN


def test_other_traffic_or_place_is_never_shown_as_before_and_after(fresh):
    g = fresh
    simulated(g)
    g.click("#t-adv")
    g.fill("#f-cars_per_day", "6000")
    simulated(g)
    assert g.is_hidden("#figB")
    g.click("#t-sim")
    go(g, "Luleå")
    g.wait_for_function("nodelab.runs()[0].sent.place === 'Luleå'")
    assert g.is_hidden("#figB")
    g.click("button[aria-label='Öka bilplatser']")
    sync.expect(g.locator("#headB")).to_contain_text("19 bilplatser", timeout=60000)
    assert g.evaluate("nodelab.runs().map(r => r.sent.place)") == ["Luleå", "Luleå"]


def test_after_can_become_the_new_starting_point(fresh):
    g = fresh
    simulated(g)
    g.click("button[aria-label='Öka batteri']")
    simulated(g)
    g.click("#keep")
    assert g.is_hidden("#figB") and wrong(g, 11) == []
    assert g.input_value("#f-battery_kwh") == "5500"
    g.click("button[aria-label='Öka batteri']")
    simulated(g)
    assert g.inner_text("#headA").startswith("Före · 5") and g.evaluate("nodelab.runs().map(r => r.sent.battery_kwh)") == [5500, 6000]


@pytest.mark.parametrize("values", [
    dict(car_spots=200, truck_spots=60, solar_area_m2=500000, battery_kwh=200000, installed_kw=50000), dict(car_spots=0), dict(truck_spots=0),
    dict(car_spots=1, truck_spots=1, solar_area_m2=1, battery_kwh=1), dict(solar_area_m2=0), dict(battery_kwh=0)])
def test_the_picture_follows_any_station(fresh, values):
    g = fresh
    for k, v in values.items():
        g.fill(f"#f-{k}", str(v))
    simulated(g)
    assert wrong(g, 13) == []
    box = g.evaluate("""() => { const o = document.querySelector('#stageA').getBoundingClientRect();
        return [...document.querySelectorAll('#stageA path, #stageA rect')].filter(e => { const r = e.getBoundingClientRect(); return r.width && (r.left < o.left - 40 || r.right > o.right + 40); }).length; }""")
    assert box == 0


def test_a_day_with_real_prices_is_animated_and_compared(fresh):
    g = fresh
    g.click(".mode >> text=Riktigt elpris")
    g.click("#froz")
    sync.expect(g.locator("#est")).to_be_visible()
    g.check("#est")
    sync.expect(g.locator("#run")).to_be_enabled()
    g.click("#run")
    sync.expect(g.locator("#syn")).to_contain_text("Syntetiskt elpris", timeout=60000)
    g.fill("#f-car_spots", "20")            # the change is then shown without a button
    sync.expect(g.locator("#headB")).to_contain_text("20 bilplatser", timeout=60000)
    assert wrong(g) == [] and g.is_hidden("#daybox") and "Syntetiskt elpris" in g.inner_text("#syn")


def test_playback_moves_and_stops(fresh):
    g = fresh
    simulated(g)
    g.evaluate("document.getElementById('pp').textContent === 'Spela' && document.getElementById('pp').click()")
    a = int(g.input_value("#time"))
    g.wait_for_timeout(1500)
    b = int(g.input_value("#time"))
    assert 3 <= (b - a) % 1440 <= 12           # five minutes per second
    g.click("#pp")
    c = g.input_value("#time")
    g.wait_for_timeout(400)
    assert g.input_value("#time") == c


def test_the_chosen_place_never_changes_the_station(fresh):
    g = fresh
    pick(g, SMALL)
    go(g, "Ödeshög")                # also a place in the thesis
    sync.expect(g.locator("#place")).to_have_text("Ödeshög")
    assert chosen(g) == SMALL
    sync.expect(g.locator("#siteinfo")).to_contain_text("Syntetisk trafik")
    g.click("#big")
    g.wait_for_timeout(1800)        # the map has stopped moving
    box = g.locator(".node").bounding_box()
    g.mouse.click(box["x"] + 60, box["y"] + 10)     # a little to the east, on land
    sync.expect(g.locator("#place")).to_contain_text("Nära ")
    assert g.inner_text("#big") == "Förstora kartan"
    c = simulated(g)
    assert c["car_spots"] == 4 and c["place"] == g.inner_text("#place")


def test_thesis_values_are_kept_under_advanced(fresh):
    g = fresh
    g.click("#t-adv")
    g.click("#presets >> text=Ödeshög")
    sync.expect(g.locator("#siteinfo")).to_contain_text("examensarbetet")
    c = simulated(g)
    assert (c["place"], c["car_spots"], c["truck_spots"], c["installed_kw"], c["cars_per_day"]) == ("Ödeshög", 22, 4, 3200, 6309)
    g.click("#t-adv")
    g.fill("#f-trucks_per_day", "100")
    assert "examensarbetet" not in g.inner_text("#siteinfo")        # no longer the thesis flows


def test_a_missing_value_is_pointed_out_and_nothing_is_run(fresh):
    g, calls = fresh, []
    g.on("request", lambda r: r.url.endswith("/api/run") and calls.append(r.url))
    g.click("#t-adv")
    g.fill("#f-price_level", "")
    sync.expect(g.locator("#msg")).to_contain_text("fyll i ett värde")
    g.click("#t-sim")
    g.click("button[aria-label='Öka bilplatser']")
    sync.expect(g.locator("#f-price_level")).to_be_visible()     # the hidden tab with the empty field is opened
    assert calls == []
    g.fill("#f-price_level", "1")
    simulated(g)
    assert len(calls) == 1


@pytest.mark.parametrize("size", [(1366, 768), (1366, 641), (1440, 900), (1920, 1080), (1280, 720)])
def test_everything_fits_in_one_window(browser, url, size):
    g = browser.new_page(viewport=dict(width=size[0], height=size[1]))
    g.goto(url)
    sync.expect(g.locator("#run")).to_be_enabled(timeout=15000)
    pick(g, REMOTE)       # the longest texts
    simulated(g)
    g.fill("#f-battery_kwh", "0")
    simulated(g)
    wrong(g, 1440)
    g.evaluate("(q => nodelab.at(q.indexOf(Math.max(...q))))(nodelab.runs()[1].day.power_shortfall)")
    assert g.evaluate("[document.documentElement.scrollHeight <= innerHeight, document.documentElement.scrollWidth <= innerWidth]") == [True, True]
    for part in ("#map", "#easy", "#kpi", "#stageA", "#stageB", "#tl", "#foot", "#act", "#msg", "#run", "#v-both", "#keep", "#undo", "#reset", "#exp", "#ideas", "#story", "#stations"):
        r = g.locator(part).bounding_box()
        assert r["y"] >= 0 and r["y"] + r["height"] <= size[1] + 1 and r["x"] + r["width"] <= size[0] + 1, part
    # The time line fills its box, so that the marker is where the pointer is.
    assert g.evaluate("(m => [m.a, m.d, m.e])(document.getElementById('chart').getScreenCTM())[0]") == pytest.approx(1, abs=.01)
    # Nothing that can be changed is hidden below the edge of the left panel.
    if size[1] >= 768 or size == (1366, 641):
        assert g.evaluate("document.getElementById('scroll').scrollHeight <= document.getElementById('scroll').clientHeight + 1")
    assert g.locator("#stageA").bounding_box()["height"] >= (200 if size[1] > 700 else 130)
    clipped = g.evaluate("[...document.querySelectorAll('#act button, #easy input, #easy label, #kpi dt, #kpi dd, #kpi small, figcaption b, figcaption span')].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent || e.id)")
    assert clipped == [] or size[0] < 1366, clipped
    g.close()


def test_remote_node_has_a_weak_grid_and_every_change_reaches_the_server(fresh):
    g = fresh
    pick(g, REMOTE)
    c = simulated(g)
    want = dict(cars_per_day=1500, trucks_per_day=120, car_spots=4, truck_spots=1, installed_kw=800, import_limit_kw=200,
                export_limit_kw=200, solar_area_m2=8000, battery_kwh=3000, battery_kw=500)
    assert {k: c[k] for k in want} == want
    from nodelab.config import Config
    d = Config().model_dump()
    assert {k for k in d if c[k] != d[k]} - set(want) <= {"lat", "lon", "place"}        # nothing else is changed
    assert "effekten räcker ej" in g.inner_text("#kpi") and wrong(g, 5) == []
    assert g.evaluate("nodelab.runs()[0].day.grid_in.every(v => v <= 200)")
    for field, value in dict(battery_kwh=0, solar_area_m2=0, import_limit_kw=600, car_spots=8).items():
        g.fill(f"#f-{field}", str(value))
        c = simulated(g)
        assert c[field] == value and {k: c[k] for k in want if k != field} == {k: v for k, v in want.items() if k != field}
        assert g.is_visible("#figB") and g.evaluate("nodelab.runs()[0].vehicles === nodelab.runs()[1].vehicles")
        g.click("#undo")
        simulated(g)
        assert chosen(g) == REMOTE


def test_winter_and_summer_can_be_compared_with_the_same_change(fresh):
    g = fresh
    pick(g, REMOTE)
    simulated(g)
    g.fill("#f-battery_kwh", "0")
    simulated(g)
    share = {}
    for rule, day, month in (("winter", "15", "januari"), ("summer", "15", "juli")):
        with g.expect_response("**/day/*"):
            g.select_option("#jump", rule)
        sync.expect(g.locator("#month")).to_have_value(str(["januari", "juli"].index(month) * 6))
        sync.expect(g.locator("#dom")).to_have_value(day)
        assert g.evaluate("document.getElementById('month').selectedOptions[0].textContent") == month
        share[rule] = g.evaluate("nodelab.runs()[0].day.summary.local_share")
    assert share["winter"] < .1 < share["summer"]
    with g.expect_response("**/day/*"):
        g.select_option("#month", label="februari")
    sync.expect(g.locator("#jump")).to_have_value("")


def test_waiting_and_charging_differ_in_shape_too(fresh):
    g = fresh
    simulated(g)
    wrong(g, 1440)
    m = g.evaluate("nodelab.runs()[0].day.queue_cars.findIndex(v => v > 1)")
    r = g.evaluate("""m => { const x = nodelab.at(m)[0].said, n = c => [...document.querySelectorAll('#stageA path[d^="' + c + '"]')].filter(e => e.getAttribute('visibility') === 'visible').length;
        return [n('M2 -7'), x.bay[0] + x.bay[1], n('M-5 -3H5'), x.q[0] + x.q[1]]; }""", m)
    assert r[0] == r[1] > 0 and r[2] == r[3] > 1


def test_each_key_figure_names_its_period(fresh):
    g = fresh
    simulated(g)
    notes = g.locator("#kpi small").all_inner_texts()
    assert all(x.startswith("dygnet") for x in notes[:5]) and notes[5].startswith("hela året")
    g.click("#per >> text=Året")
    notes = g.locator("#kpi small").all_inner_texts()
    assert all(x.startswith("året") for x in notes[:5]) and notes[5].startswith("hela året")


def test_texts_are_those_of_a_finished_product(fresh):
    g = fresh
    simulated(g)
    text = g.evaluate("""[...document.querySelectorAll('body *')].filter(e => !['SCRIPT', 'STYLE'].includes(e.tagName))
        .flatMap(e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.data).concat(e.title || '', e.ariaLabel || '', e.placeholder || '')).join(' ')""").lower()
    for word in ("påhitt", "skiss", "prototyp", "tycka till", "vad tycker", "undefined", " nan"):
        assert word not in text, word
    assert "vad händer om?" in text and "inte på lokala mätvärden" in text


@pytest.mark.parametrize("own", [True, False])
def test_a_station_without_any_grid_is_shown_clearly(fresh, own):
    g = fresh
    pick(g, REMOTE)
    g.click("#t-adv")
    g.fill("#f-export_limit_kw", "0")
    g.fill("#f-import_limit_kw", "0")
    if not own:
        g.fill("#f-solar_area_m2", "0")
        g.fill("#f-battery_kwh", "0")
    simulated(g)
    g.click("#t-sim")
    assert "inte validerad ödrift" in g.inner_text("#gridnote")
    assert wrong(g, 17) == []
    g.evaluate("nodelab.at(120)")
    assert "inget nät" in g.locator("#stageB").inner_html()          # compared with the ordinary remote node
    assert g.evaluate("nodelab.runs()[1].day.grid_in.concat(nodelab.runs()[1].day.grid_out).every(v => v === 0)")
    text = g.inner_text("#kpi") + g.inner_text("#stages")
    assert "NaN" not in text and "Infinity" not in text and "undefined" not in text
    assert "men elen räcker inte till alla" in g.inner_text("#kpi")      # 100 % is not a success here
    assert ("100 %" if own else "–") in g.inner_text("#kpi").replace("\n", " ").replace("\u00a0", " ")
    g.click("#t-ana")
    assert "räcker inte till" in g.inner_text("#lead") and "NaN" not in g.inner_text("#ana")


def runs_made(g):
    calls = []
    g.on("request", lambda r: r.url.endswith("/api/run") and calls.append(r.url))
    return calls


def test_the_first_picture_comes_by_itself_and_only_once(browser, url):
    g = browser.new_page(viewport=dict(width=1366, height=768))
    calls = runs_made(g)
    g.goto(url)
    simulated(g)
    g.wait_for_timeout(900)
    assert len(calls) == 1 and g.inner_text("#headA") == SUN
    assert "vänta" in g.inner_text("#story") and g.locator("#stations button").count() == 4
    g.close()


def test_one_click_shows_a_station_and_one_more_shows_a_change(fresh):
    """The path that was hard to find: pick the remote node and see what its battery does."""
    g = fresh
    pick(g, REMOTE)
    simulated(g)
    assert g.is_hidden("#figB") and g.inner_text("#headA") == REMOTE == chosen(g)
    g.click("#ideas >> text=Inget batteri")
    c = simulated(g)
    assert c["battery_kwh"] == 0 and "0 kWh batteri" in g.inner_text("#headB") and chosen(g) == REMOTE
    a, b = g.evaluate("nodelab.runs().map(r => r.day.summary)")
    assert f"{b['waited']} fordon vänta" in g.inner_text("#story") or f"{b['waited']} fordon" in g.inner_text("#story")
    assert wrong(g, 31) == []


@pytest.mark.parametrize("name", [SMALL, HIGHWAY, SUN, REMOTE])
def test_every_experiment_changes_only_what_it_says(fresh, name):
    g = fresh
    pick(g, name)
    simulated(g)
    first = g.evaluate("nodelab.runs()[0].sent")
    keys = {"Fler bilplatser": {"car_spots"}, "Lägg till solceller": {"solar_area_m2"}, "Dubbelt så mycket sol": {"solar_area_m2"},
            "Lägg till batteri": {"battery_kwh"}, "Dubbelt batteri": {"battery_kwh"}, "Inget batteri": {"battery_kwh"},
            "Svagare elnät": {"import_limit_kw"}, "Inget elnät": {"import_limit_kw", "export_limit_kw"}}
    names = [x for x in g.locator("#ideas button[aria-pressed]").all_inner_texts()]
    assert len(names) >= 5
    for x in names:
        g.click(f"#ideas button:text-is('{x}')")
        simulated(g)
        a, b = g.evaluate("nodelab.runs().map(r => r.sent)")
        assert a == first and {k for k in a if a[k] != b[k]} == keys[x], x
        assert g.locator("#ideas [aria-pressed=true]").inner_text() == x
        assert g.evaluate("nodelab.runs()[0].vehicles === nodelab.runs()[1].vehicles")


def test_start_again_restores_everything(fresh):
    g = fresh
    start = g.evaluate("[nodelab.runs()[0].sent, nodelab.runs()[0].day.summary]")
    pick(g, REMOTE)
    go(g, "Kiruna")
    g.click("#t-adv")
    g.fill("#f-ev_share_cars", "80")
    simulated(g)
    g.click("#t-sim")
    g.click("#ideas >> text=Fler bilplatser")
    simulated(g)
    g.click("#per >> text=Året")
    g.select_option("#jump", "winter")
    g.click("#t-met")
    g.click("#reset")
    g.wait_for_function("nodelab.runs()[0].sent.place === 'Örebro'")
    simulated(g)
    assert g.evaluate("[nodelab.runs()[0].sent, nodelab.runs()[0].day.summary]") == start
    assert g.is_visible("#sim") and g.is_hidden("#figB") and chosen(g) == SUN and g.input_value("#jump") == "all"
    assert g.locator("#per [aria-pressed=true]").inner_text() == "Dygnet"
    # Also from the current day.
    g.click(".mode >> text=Riktigt elpris")
    g.click("#reset")
    simulated(g)
    assert g.is_checked("#m-year") and g.evaluate("nodelab.runs()[0].sent") == start[0]


def test_a_change_can_be_built_upon(fresh):
    g = fresh
    g.click("#ideas >> text=Fler bilplatser")
    simulated(g)
    g.click("#keep")
    simulated(g)
    assert g.is_hidden("#figB")
    g.click("#ideas >> text=Inget batteri")
    simulated(g)
    a, b = g.evaluate("nodelab.runs().map(r => [r.sent.car_spots, r.sent.battery_kwh])")
    assert a[0] == b[0] > 18 and (a[1], b[1]) == (5000, 0)


def test_quick_clicks_give_one_comparison_with_the_last_value(fresh):
    g, calls = fresh, runs_made(fresh)
    for _ in range(6):
        g.click("button[aria-label='Öka bilplatser']")
    simulated(g)
    assert g.inner_text("#headB") == "Efter · 24 bilplatser" and len(calls) <= 2


def test_a_failed_run_can_be_tried_again(fresh):
    g = fresh
    g.route("**/api/run", lambda r: r.fulfill(status=503, json=dict(detail="Många simulerar just nu. Försök igen om en stund.")))
    g.click("#ideas >> text=Inget batteri")
    sync.expect(g.locator("#msg")).to_contain_text("Försök igen om en stund")
    sync.expect(g.locator("#run")).to_be_enabled()
    g.unroute("**/api/run")
    g.click("#run")
    simulated(g)
    assert "0 kWh batteri" in g.inner_text("#headB")


def test_a_click_is_answered_at_once(fresh):
    g = fresh
    g.route("**/api/run", lambda r: (time.sleep(.5), r.continue_()))
    g.click("#ideas >> text=Inget batteri")
    assert g.locator("#ideas [aria-pressed=true]").inner_text() == "Inget batteri"
    assert g.get_attribute("#sim", "aria-busy") == "true" and "wait" in g.get_attribute("#sim", "class")
    simulated(g)
    assert g.get_attribute("#sim", "aria-busy") == "false" and "wait" not in g.get_attribute("#sim", "class")
    g.unroute("**/api/run")


def test_everything_works_with_the_keyboard_alone(fresh):
    g = fresh

    def tab_to(test, most=70):
        for _ in range(most):
            g.keyboard.press("Tab")
            if g.evaluate(f"(e => {test})(document.activeElement)"):
                assert g.evaluate("getComputedStyle(document.activeElement).outlineStyle") != "none"      # the focus is visible
                return
        raise AssertionError(test)
    tab_to(f"e.title === '{REMOTE}'")
    g.keyboard.press("Enter")
    simulated(g)
    tab_to("e.textContent === 'Inget batteri'")
    g.keyboard.press("Enter")
    simulated(g)
    assert g.evaluate("document.activeElement.textContent") == "Inget batteri"        # and stays after the choice
    tab_to("e.id === 'keep'")
    tab_to("e.id === 'exp'")
    with g.expect_download():
        g.keyboard.press("Enter")
    tab_to("e.id === 'reset'")
    g.keyboard.press("Enter")
    simulated(g)
    assert chosen(g) == SUN


@pytest.mark.parametrize("height", [641, 768])
def test_the_current_day_never_shows_another_place_as_if_it_were_chosen(browser, url, height):
    g = browser.new_page(viewport=dict(width=1366, height=height))
    g.goto(url)
    simulated(g)
    g.click(".mode >> text=Riktigt elpris")
    assert "välj elområde" in g.inner_text("#story") and "wait" in g.get_attribute("#sim", "class")
    g.click("#froz")
    sync.expect(g.locator("#est")).to_be_visible()
    box = g.locator("#estbox").bounding_box()            # what must be approved is in view
    assert box["y"] > 0 and box["y"] + box["height"] <= height
    assert "tillåt uppskattad sol" in g.inner_text("#story")
    g.check("#est")
    g.click("#run")
    simulated(g)
    assert "wait" not in g.get_attribute("#sim", "class") and "Norrköping" in g.inner_text("#place") and "vänta" in g.inner_text("#story")
    g.close()


def test_text_in_the_picture_can_be_read_in_a_low_window(browser, url):
    g = browser.new_page(viewport=dict(width=1366, height=641))
    g.goto(url)
    simulated(g)
    g.click("#ideas >> text=Inget batteri")
    simulated(g)
    assert g.evaluate("[...document.querySelectorAll('#stages svg text')].filter(e => e.textContent).every(e => e.getBoundingClientRect().height >= 14)")
    g.close()


ACTIONS = ["Simulera", "Visa före", "Visa efter", "Visa båda", "Utgå från efter", "Ångra ändringen", "Börja om", "Ladda ner"]


def usable(g):
    return g.locator("#act button:not([aria-disabled=true])").all_inner_texts()


def test_all_actions_are_always_in_view_and_say_why_they_wait(fresh):
    g = fresh
    for tab in ("sim", "ana", "adv", "met"):
        g.click(f"#t-{tab}")
        assert g.locator("#act button").all_inner_texts() == ACTIONS
        assert all(b.is_visible() for b in g.locator("#act button").all())
    g.click("#t-sim")
    assert usable(g) == ["Simulera", "Börja om", "Ladda ner"]
    for name, why in (("v-after", "Vad händer om?"), ("keep", "Vad händer om?"), ("undo", "Vad händer om?")):
        g.click(f"#{name}", force=True)
        assert why in g.inner_text("#msg") and g.is_hidden("#figB")
        assert "hint" in g.get_attribute("#msg", "class") and "point" in g.get_attribute("#ideas", "class")
    g.click("#ideas >> text=Inget batteri")
    simulated(g)
    assert "jämföra före och efter" in g.inner_text("#msg") and "hint" not in g.get_attribute("#msg", "class")
    assert usable(g) == ACTIONS and g.locator("#act button").all_inner_texts() == ACTIONS


def test_before_after_and_both_can_be_shown(fresh):
    g = fresh
    g.click("#ideas >> text=Inget batteri")
    simulated(g)
    seen = lambda: (g.is_visible("#figA"), g.is_visible("#figB"), g.locator("#act [aria-pressed=true]").all_inner_texts())
    assert seen() == (True, True, ["Visa båda"])
    g.click("#v-before")
    assert seen() == (True, False, ["Visa före"])
    g.click("#v-after")
    assert seen() == (False, True, ["Visa efter"]) and "0 kWh batteri" in g.inner_text("#headB")
    g.click("#ideas >> text=Fler bilplatser")          # another change while only the result is shown
    simulated(g)
    assert seen() == (False, True, ["Visa efter"]) and "bilplatser" in g.inner_text("#headB")
    g.click("#v-both")
    assert seen() == (True, True, ["Visa båda"]) and wrong(g, 31) == []
    g.click("#v-after")
    g.click("#undo")
    simulated(g)
    assert g.is_visible("#figA") and g.is_hidden("#figB") and wrong(g, 31) == []


def test_undo_goes_back_without_a_new_run(fresh):
    g = fresh
    g.click("#ideas >> text=Inget elnät")
    simulated(g)
    calls = runs_made(g)
    g.click("#undo")
    simulated(g)
    assert g.is_hidden("#figB") and g.input_value("#f-import_limit_kw") != "0" and chosen(g) == SUN and calls == []
    assert "borttagen" in g.inner_text("#msg") and "Utgå från efter" not in usable(g)


def test_simulate_runs_once_and_plays_the_day_from_the_start(fresh):
    g, calls = fresh, runs_made(fresh)
    g.click("#ideas >> text=Inget batteri")
    simulated(g)
    g.click("#t-ana")
    g.evaluate("for (let i = 0; i < 5; i++) document.getElementById('run').click()")
    simulated(g)
    assert len(calls) == 2 and g.is_visible("#sim") and int(g.input_value("#time")) < 400 and sum(g.evaluate("nodelab.at(+document.getElementById('time').value + 6)")[0]["said"]["bay"]) > 0
    assert "0 kWh batteri" in g.inner_text("#headB")         # the comparison is kept


def test_a_new_start_during_a_run_is_never_shown_as_a_change(fresh):
    g = fresh
    g.route("**/api/run", lambda r: (time.sleep(.6), r.continue_()))
    g.click("#ideas >> text=Inget batteri")
    g.wait_for_function("document.getElementById('sim').getAttribute('aria-busy') === 'true'")
    g.wait_for_timeout(100)
    pick(g, REMOTE)
    simulated(g)
    assert g.is_hidden("#figB") and g.inner_text("#headA") == REMOTE == chosen(g)
    g.click("#ideas >> text=Inget batteri")
    g.wait_for_timeout(100)
    g.click("#reset")
    simulated(g)
    assert g.is_hidden("#figB") and g.inner_text("#headA") == SUN == chosen(g)
    g.unroute("**/api/run")


def test_a_failed_change_can_be_undone(fresh):
    g = fresh
    g.route("**/api/run", lambda r: r.fulfill(status=503, json=dict(detail="Många simulerar just nu.")))
    g.click("#ideas >> text=Inget batteri")
    sync.expect(g.locator("#msg")).to_contain_text("Många simulerar")
    g.click("#undo")
    simulated(g)
    assert g.input_value("#f-battery_kwh") == "5000" and g.is_hidden("#figB")
    g.unroute("**/api/run")



def test_a_wrong_value_is_named_and_can_be_undone(fresh):
    g = fresh
    g.fill("#f-battery_kwh", "-5")
    sync.expect(g.locator("#msg")).to_have_text("Batteri: minst 0.")
    g.click("#undo")
    simulated(g)
    assert g.input_value("#f-battery_kwh") == "5000"


def test_no_grid_is_named_as_one_change(fresh):
    g = fresh
    g.click("#ideas >> text=Inget elnät")
    simulated(g)
    assert g.inner_text("#headA") == "Före · med elnät" and g.inner_text("#headB") == "Efter · inget elnät"


def test_a_click_while_the_day_is_loading_is_not_lost(fresh):
    g = fresh
    g.route("**/api/run/*/day/*", lambda r: (time.sleep(.5), r.continue_()))
    with g.expect_response("**/api/run"):
        g.click("#ideas >> text=Inget batteri")
    g.wait_for_function("nodelab.runs().some(r => !r.day)")
    g.set_viewport_size(dict(width=1300, height=760))           # draws again
    pick(g, REMOTE)
    simulated(g)
    assert g.is_hidden("#figB") and g.inner_text("#headA") == REMOTE == chosen(g)
    g.unroute("**/api/run/*/day/*")


def test_the_time_line_says_which_day_and_what_time(fresh):
    g = fresh
    text = lambda: g.locator("#chart text").all_text_contents()
    with g.expect_response("**/day/*"):
        g.select_option("#jump", "winter")
    sync.expect(g.locator("#when")).to_contain_text("dygnet 15 januari")
    assert {"00:00", "03:00", "12:00", "24:00"} <= set(text())
    wrong(g, 1440)
    g.evaluate("nodelab.at(1055)")
    assert g.text_content("#now") == "17:35" == g.inner_text("#clock")


COMPARE = ["Visa före", "Visa efter", "Visa båda", "Utgå från efter", "Ladda ner"]


def is_old(g, place):
    """The last valid result is kept, but it is marked and cannot be exported or built upon."""
    sync.expect(g.locator("#old")).to_contain_text("Förra simuleringen")
    assert place in g.inner_text("#old") and "wait" in g.get_attribute("#sim", "class")
    assert not set(COMPARE) & set(usable(g)) and "Börja om" in usable(g)
    g.click("#t-ana")
    assert g.is_visible("#oldana")
    g.click("#t-sim")


def is_current(g):
    simulated(g)
    assert g.is_hidden("#old") and g.is_hidden("#oldana") and "wait" not in g.get_attribute("#sim", "class") and "Ladda ner" in usable(g)


REFUSED = dict(status=422, json=dict(detail="Värdena går inte att simulera."))


@pytest.mark.parametrize("how", ["refused", "invalid"])
def test_b12_an_old_result_is_never_taken_for_what_is_chosen(fresh, how):
    g = fresh
    g.click("#ideas >> text=Inget batteri")
    is_current(g)
    if how == "refused":
        g.route("**/api/run", lambda r: r.fulfill(**REFUSED))
        g.fill("#f-car_spots", "30")
        sync.expect(g.locator("#msg")).to_contain_text("går inte att simulera")
        assert "inte simulerat" in g.inner_text("#story")
    else:
        g.fill("#f-car_spots", "-1")
        sync.expect(g.locator("#msg")).to_contain_text("Bilplatser: minst")
        assert "Rätta det markerade värdet" in g.inner_text("#story")
    is_old(g, "Örebro")
    g.fill("#f-car_spots", "18")            # back to what was simulated: the comparison is valid again
    is_current(g)
    assert g.is_visible("#figB")
    _, manifest, _ = read_export(g)
    assert manifest["config"]["battery_kwh"] == 0 and manifest["config"]["car_spots"] == 18


@pytest.mark.parametrize("back", ["undo", "reset", "run"])
def test_b12_a_refused_station_can_be_left_in_every_way(fresh, back):
    g = fresh
    g.route("**/api/run", lambda r: r.fulfill(**REFUSED))
    pick(g, REMOTE)
    sync.expect(g.locator("#msg")).to_contain_text("går inte att simulera")
    is_old(g, "Örebro")
    g.click("#ideas >> text=Fler bilplatser")       # belongs to the old station
    assert "inte simulerad än" in g.inner_text("#msg") and g.input_value("#f-car_spots") == "4"
    g.unroute("**/api/run")
    g.click(f"#{back}")
    is_current(g)
    assert g.inner_text("#headA") == chosen(g) == (REMOTE if back == "run" else SUN) and g.is_hidden("#figB")


def test_b12_a_refused_place_can_be_undone(fresh):
    g = fresh
    g.route("**/api/run", lambda r: r.fulfill(**REFUSED))
    go(g, "Kiruna")
    sync.expect(g.locator("#msg")).to_contain_text("går inte att simulera")
    is_old(g, "Örebro")
    g.click("#undo")
    is_current(g)
    assert g.inner_text("#place") == "Örebro"


def test_b12_another_place_zone_or_date_makes_the_day_old(fresh):
    g = fresh
    g.click(".mode >> text=Riktigt elpris")

    def day():
        g.click("#froz")
        sync.expect(g.locator("#est")).to_be_visible()
        g.check("#est")
        sync.expect(g.locator("#run")).to_be_enabled()
        g.click("#run")
        sync.expect(g.locator("#syn")).to_contain_text("Syntetiskt elpris", timeout=60000)
        is_current(g)
    day()
    go(g, "Malmö")
    sync.expect(g.locator("#zone")).to_be_enabled()
    is_old(g, "Norrköping")
    day()
    g.select_option("#zone", "SE4")
    is_old(g, "Norrköping")
    day()
    g.select_option("#lday", index=1)
    is_old(g, "Norrköping")
    g.click("#undo", force=True)
    assert "Simulera det valda dygnet först" in g.inner_text("#msg")
    g.click(".mode >> text=Exempelår")
    is_current(g)


def test_p01_quick_pause_and_play_never_doubles_the_animation(fresh):
    g = fresh
    made = g.evaluate("""async () => {
        const real = requestAnimationFrame.bind(window), pp = document.getElementById('pp');
        for (let i = 0; i < 20; i++) pp.click();
        if (pp.textContent === 'Spela') pp.click();
        let made = 0, frames = 0; window.requestAnimationFrame = f => { made++; return real(f); };
        await new Promise(done => { const f = () => ++frames > 30 ? done() : real(f); real(f); });
        window.requestAnimationFrame = real; return made / frames; }""")
    assert .8 < made < 1.2
