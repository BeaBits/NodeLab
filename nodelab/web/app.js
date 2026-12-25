import * as maplibregl from './vendor/maplibre-gl.mjs';
import {Stage, COL} from './stage.js';
const $ = id => document.getElementById(id);
const sv = (v, d = 0) => Number(v).toLocaleString('sv-SE', {maximumFractionDigits: d, minimumFractionDigits: d});
const C = {load: '#161d26', solar: '#e0a200', grid: COL.grid, bat: COL.bat};
// key, label, unit, scale between shown and sent value
const STATION_FIELDS = [['car_spots', 'Bilplatser', 'st', 1, 1], ['truck_spots', 'Lastbilsplatser', 'st', 1, 1], ['installed_kw', 'Laddeffekt', 'kW', 1, 200], ['solar_area_m2', 'Solceller', 'm²', 1, 1000], ['battery_kwh', 'Batteri', 'kWh', 1, 500], ['import_limit_kw', 'Elnät, högst', 'kW', 1, 50]];
const GROUPS = [
  ['Laddning och batteri', false, [['car_spot_max_kw', 'Högsta effekt per bil', 'kW'], ['truck_spot_max_kw', 'Högsta effekt per lastbil', 'kW'], ['battery_kw', 'Batteri, effekt', 'kW']]],
  ['Trafik', false, [['cars_per_day', 'Bilar per dygn', 'st'], ['trucks_per_day', 'Lastbilar per dygn', 'st'], ['ev_share_cars', 'Andel elbilar', '%', 100], ['ev_share_trucks', 'Andel ellastbilar', '%', 100], ['station_distance_km', 'Avstånd mellan stationer', 'km'], ['ev_range_km', 'Räckvidd', 'km']]],
  ['Elnät och pris', false, [['export_limit_kw', 'Högsta försäljning', 'kW'], ['price_level', 'Prisnivå', 'x']]],
  ['Förluster, investering och slump', false, [['growth_cars', 'Trafikökning, bil', 'x'], ['growth_trucks', 'Trafikökning, lastbil', 'x'], ['block_kw', 'Effektblock', 'kW'], ['target_soc', 'Ladda till', '%', 100], ['grid_efficiency', 'Verkningsgrad, nät', '%', 100], ['battery_efficiency', 'Verkningsgrad, batteri', '%', 100], ['buy_threshold', 'Köp till batteri under', '%', 100], ['solar_system_loss', 'Systemförlust, sol', '%', 100], ['solar_mounting_loss', 'Monteringsförlust, sol', '%', 100], ['battery_sek_per_kwh', 'Batteripris', 'kr/kWh'], ['converter_sek_per_kw', 'Omvandlarpris', 'kr/kW'], ['solar_sek_per_panel', 'Pris per solpanel', 'kr'], ['seed', 'Slumpfrö', '']]],
];
const FIELDS = [...STATION_FIELDS, ...GROUPS.flatMap(g => g[2])];
// Ready-made stations. All values are assumptions. Everything not listed here keeps its default.
// The battery power is set even where the capacity is zero, so that adding capacity has an effect.
const LARGE = {cars_per_day: 8000, trucks_per_day: 1000, car_spots: 18, truck_spots: 5, installed_kw: 3000, import_limit_kw: 3300, battery_kw: 2000};
const STATIONS = [
  ['Liten station vid landsväg', 'Liten vid landsväg', '4 bilar, 1 lastbil', {cars_per_day: 1500, trucks_per_day: 120, car_spots: 4, truck_spots: 1, installed_kw: 800, import_limit_kw: 900, solar_area_m2: 0, battery_kwh: 0, battery_kw: 500}],
  ['Stor station vid motorväg', 'Stor vid motorväg', '18 bilar, 5 lastbilar', {...LARGE, solar_area_m2: 0, battery_kwh: 0}],
  ['Stor station med sol och batteri', 'Stor med sol och batteri', '18 bilar, 5 lastbilar', {...LARGE, solar_area_m2: 20000, battery_kwh: 5000}],
  // Same traffic and spots as the small station. The weak grid connection is assumed, not taken from the map.
  ['Avlägsen energinod', 'Avlägsen energinod', 'Sol, batteri, svagt nät', {cars_per_day: 1500, trucks_per_day: 120, car_spots: 4, truck_spots: 1, installed_kw: 800, import_limit_kw: 200, export_limit_kw: 200, solar_area_m2: 8000, battery_kwh: 3000, battery_kw: 500}],
];
let base, station = -1, cfg, before, after, places, dayNo = 0, dayReq = 0, live = null, liveReq = 0;
const KIND = {observed: 'Uppmätt', model_analysis: 'Modellanalys', forecast: 'Prognos', market_price: 'Marknadspris', estimated: 'Uppskattat', synthetic: 'Syntetiskt', missing: 'Saknas', not_used: 'Används inte'};
const isDay = () => $('m-day').checked;

// Separates this tab's runs. Kept for this port only and sent as a header, never as a cookie,
// because cookies reach other local programs.
const SESSION = (() => {
  const make = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
  try {
    if (!sessionStorage.getItem('nodelab-session')) sessionStorage.setItem('nodelab-session', make());
    return sessionStorage.getItem('nodelab-session');
  } catch { return make(); }
})();
const request = (url, opt = {}) => fetch(url, url.startsWith('api/') ? {...opt, headers: {...opt.headers, 'X-NodeLab-Session': SESSION}} : opt);

async function api(url, opt) {
  const r = await request(url, opt).catch(() => { throw Error('NodeLab svarar inte. Kontrollera att programmet är igång och försök igen.'); });
  if (!r.ok) {
    const e = await r.json().catch(() => ({}));
    const d = e.detail;
    throw Error(typeof d === 'string' ? d : Array.isArray(d) ? 'Kontrollera värdet för ' + d.map(x => (FIELDS.find(f => f[0] === x.loc.at(-1)) || [, x.loc.at(-1)])[1]).join(', ') : 'Servern svarade med fel ' + r.status);
  }
  return r.json();
}

const fail = e => { $('msg').textContent = e.message; };

/* ---- form ---- */
function buildForm() {
  $('fields').innerHTML = GROUPS.map(([n, , fs]) => `<section><h2>${n}${n === 'Trafik' ? ' (syntetisk)' : ''}</h2>${n === 'Trafik' ? '<p class="note">Antagna värden. De följer inte med platsen.</p>' : ''}${fs.map(([k, l, u]) =>
    `<label class="f" id="l-${k}"><span>${l}</span><input id="f-${k}" type="number" form="form" step="any" min="0" required><small>${u}</small></label>`).join('')}</section>`).join('');
  $('easy').innerHTML = STATION_FIELDS.map(([k, l, u, , step]) => `<div class="f q" id="l-${k}"><label for="f-${k}">${l}</label><button type="button" data-k="${k}" data-d="${-step}" aria-label="Minska ${l.toLowerCase()}">−</button><input id="f-${k}" type="number" step="any" min="0" required><button type="button" data-k="${k}" data-d="${step}" aria-label="Öka ${l.toLowerCase()}">+</button><small>${u}</small></div>`).join('');
  $('easy').onclick = e => {
    const {k, d} = e.target.dataset;
    if (!k) return;
    $('f-' + k).value = Math.max(0, (+$('f-' + k).value || 0) + +d);
    $('f-' + k).dispatchEvent(new Event('input', {bubbles: true}));
  };
  $('stations').replaceChildren(...STATIONS.map(([n, short, about], i) => { const b = document.createElement('button'), s = document.createElement('small'); b.type = 'button'; b.title = n; b.textContent = short; s.textContent = about; b.append(s); b.onclick = () => useStation(i); return b; }));
  fill({...base, ...STATIONS[2][3]});
  document.querySelector('main').addEventListener('input', e => { if (e.target.id.startsWith('f-')) changed(); });
  // The browser cannot point at a wrong value in a hidden tab.
  $('fields').addEventListener('invalid', () => tab('adv'), true);
}
const shownValue = (k, v) => { const [, , , s = 1] = FIELDS.find(f => f[0] === k); return +(v * s).toFixed(4); };
function fill(c) { for (const [k] of FIELDS) $('f-' + k).value = shownValue(k, c[k]); mark(); }
function useStation(i) { thesis = ''; fill({...base, ...STATIONS[i][3]}); startOver = ++starts; changed(); auto(0); }
// A station is only named when every setting matches it.
function mark() {
  station = STATIONS.findIndex(([, , , v]) => FIELDS.every(([k]) => +$('f-' + k).value === shownValue(k, k in v ? v[k] : base[k])));
  // The pressed station is the one that changes are compared with.
  const from = before && !startOver ? STATIONS.findIndex(x => x[0] === before.station) : station;
  [...$('stations').children].forEach((b, i) => b.setAttribute('aria-pressed', i === from));
}
function changed() {
  // Edited flows are no longer the ones worked out from the thesis.
  if (thesis && (+$('f-cars_per_day').value !== THESIS[thesis][2] || +$('f-trucks_per_day').value !== THESIS[thesis][3])) thesis = '';
  mark(); siteText(); ready(); preview(); auto(); if (live) drawStatus();
}
function readForm() {
  const c = {...cfg};
  for (const [k, , , s = 1] of FIELDS) c[k] = +(+$('f-' + k).value / s).toFixed(8);
  return c;
}

/* ---- map ---- */
const [geo, plc, def] = await Promise.all([api('data/map.json'), api('data/places.json'), api('api/defaults')]).catch(e => { $('msg').textContent = e.message; $('ready').hidden = true; throw e; });
places = plc; cfg = def; base = {...def};
const src = d => ({type: 'geojson', data: d});
const cities = {type: 'FeatureCollection', features: places.filter(p => p[3] > 15000).map(p => ({type: 'Feature', properties: {n: p[0], p: p[3]}, geometry: {type: 'Point', coordinates: [p[2], p[1]]}}))};
maplibregl.setWorkerUrl(new URL('./vendor/maplibre-gl-worker.mjs', import.meta.url).href);
let map = null, marker = null;
const el = document.createElement('div'); el.className = 'node'; 
try {
map = new maplibregl.Map({
  container: 'map', center: [15.21, 59.27], zoom: 5, minZoom: 3, maxZoom: 11, dragRotate: false, attributionControl: false,
  maxBounds: [[-12, 49], [46, 74.5]],
  style: {version: 8, sources: {o: src(geo.other), s: src(geo.sweden), l: src(geo.lakes), r: src(geo.roads), c: src(cities)}, layers: [
    {id: 'bg', type: 'background', paint: {'background-color': '#cfe0f2'}},
    {id: 'other', type: 'fill', source: 'o', paint: {'fill-color': '#e6eaef'}},
    {id: 'sweden', type: 'fill', source: 's', paint: {'fill-color': '#ffffff'}},
    {id: 'coast', type: 'line', source: 's', paint: {'line-color': '#93a5ba', 'line-width': 1}},
    {id: 'lakes', type: 'fill', source: 'l', paint: {'fill-color': '#cfe0f2'}},
    {id: 'roads', type: 'line', source: 'r', filter: ['==', ['get', 'n'], ''], minzoom: 5, paint: {'line-color': '#d5dcdc', 'line-width': 1}},
    {id: 'eroads', type: 'line', source: 'r', filter: ['!=', ['get', 'n'], ''], paint: {'line-color': '#7fa0cf', 'line-width': ['interpolate', ['linear'], ['zoom'], 4, 1, 8, 3]}},
    {id: 'dots', type: 'circle', source: 'c', filter: ['>', ['get', 'p'], ['step', ['zoom'], 90000, 5, 40000, 7, 0]], paint: {'circle-radius': 3, 'circle-color': '#5a696b'}},
    {id: 'ername', type: 'symbol', source: 'r', minzoom: 5, filter: ['!=', ['get', 'n'], ''], layout: {'symbol-placement': 'line', 'text-field': ['get', 'n'], 'text-size': 12, 'text-font': ['sans-serif'], 'symbol-spacing': 260}, paint: {'text-color': '#0b5cff', 'text-halo-color': '#fff', 'text-halo-width': 2}},
    {id: 'names', type: 'symbol', source: 'c', filter: ['>', ['get', 'p'], ['step', ['zoom'], 90000, 5, 40000, 7, 0]], layout: {'text-field': ['get', 'n'], 'text-size': 13, 'text-font': ['sans-serif'], 'text-anchor': 'left', 'text-offset': [.6, 0], 'symbol-sort-key': ['-', 0, ['get', 'p']]}, paint: {'text-color': '#1d2a2c', 'text-halo-color': '#fff', 'text-halo-width': 1.5}},
  ]}});
map.addControl(new maplibregl.NavigationControl({showCompass: false}), 'bottom-right');
map.addControl(new maplibregl.ScaleControl(), 'bottom-left');
marker = new maplibregl.Marker({element: el}).setLngLat([cfg.lon, cfg.lat]).addTo(map);
map.on('error', e => console.error(e.error));
map.on('click', e => {
  if (!map.queryRenderedFeatures(e.point, {layers: ['sweden']}).length) { $('msg').textContent = 'Välj en plats på land i Sverige.'; return; }
  const {lat, lng} = e.lngLat;
  const d = p => (p[1] - lat) ** 2 + ((p[2] - lng) * Math.cos(lat * Math.PI / 180)) ** 2;
  const near = places.reduce((a, b) => d(b) < d(a) ? b : a);
  setPlace('Nära ' + near[0], lat, lng); bigMap(false);
});
map.getCanvas().setAttribute('aria-label', 'Karta. Piltangenterna flyttar kartan. Sök ort för att välja plats med tangentbord.');
} catch (e) {      // no WebGL: everything except the map still works
  console.warn(e); map = marker = null;
  $('map').className = 'none'; $('map').textContent = 'Kartan kan inte visas i den här webbläsaren. Sök en ort i stället.';
}
// The zone belongs to one place. A new place clears it at once, and nothing can be fetched
// until the lookup is done and the user has chosen a zone again. Never throws.
let placeReq = 0, siteReady = false, thesis = '', siteFacts = '';
const siteText = () => { $('siteinfo').textContent = siteFacts + (thesis ? 'Trafik från examensarbetet.' : 'Syntetisk trafik.'); };
async function setPlace(name, lat, lon, fly) {
  const n = ++placeReq;
  siteReady = false; clearTimeout(soon); soon = 0; if (name !== thesis) thesis = '';
  Object.assign(cfg, {place: name, lat: +lat.toFixed(4), lon: +lon.toFixed(4)});
  $('place').textContent = name; $('q').value = ''; $('msg').textContent = '';
  const where = '';
  $('siteinfo').title = `${sv(lat, 2)}° N, ${sv(lon, 2)}° O. Trafiken är antagen och bygger inte på lokala mätvärden.`;
  $('siteinfo').textContent = where + 'Kontrollerar platsen.';
  $('zone').replaceChildren(new Option('Kontrollerar platsen', '')); $('zone').disabled = true; $('zhint').textContent = '';
  dropLive();
  marker?.setLngLat([lon, lat]);
  if (fly) map?.flyTo({center: [lon, lat], zoom: 7.5, duration: matchMedia('(prefers-reduced-motion:reduce)').matches ? 0 : 1400});
  let s = null;
  try { s = await api(`api/site?lat=${cfg.lat}&lon=${cfg.lon}`); } catch (e) { if (n === placeReq) fail(e); }
  if (n !== placeReq) return false;        // a newer place was chosen
  siteReady = true; $('zone').disabled = false;
  zones(s || {zone: null, failed: true});
  siteFacts = where + (!s ? 'Platsen kunde inte kontrolleras, så inget elområde föreslås. ' : s.zone ? `Troligen ${s.zone}. ` : 'Platsen verkar ligga utanför Sverige. ');
  siteText();
  ready(); auto();
  return true;
}
// Flows back-calculated from thesis table 10 (future, 30 km), with the node sizes given there.
const THESIS = {'Ekeröd': [55.90, 13.72, 4761, 675, 21, 3, 2200], 'Ödeshög': [58.2295, 14.6529, 6309, 2147, 22, 4, 3200], 'Norrfjärden': [65.418, 21.5015, 6500, 1239, 20, 3, 3200]};
$('presets').replaceChildren(...Object.keys(THESIS).map(n => { const b = document.createElement('button'); b.type = 'button'; b.textContent = n; b.onclick = () => preset(n); return b; }));
function preset(n) {
  const t = THESIS[n];
  fill(base); thesis = n;
  ['cars_per_day', 'trucks_per_day', 'car_spots', 'truck_spots', 'installed_kw'].forEach((k, i) => { $('f-' + k).value = t[i + 2]; });
  $('f-import_limit_kw').value = Math.ceil(t[6] / .95 / 100) * 100;
  changed();
  setPlace(n, t[0], t[1], true);
}

/* ---- current day ---- */
function zones(s) {
  $('zone').replaceChildren(new Option(s.zone ? `Välj, förslag ${s.zone}` : 'Välj', ''), ...['SE1', 'SE2', 'SE3', 'SE4'].map(z => new Option(z, z)));
  $('zhint').textContent = s.failed ? 'Inget förslag. Elområdet står på elräkningen.' : s.near_border ? `Nära gränsen mot ${s.other}. Elområdet står på elräkningen.` : 'Förslaget kommer från en ungefärlig karta.';
}
// The approval to fill weather belongs to one fetch and never carries over to the next.
function dropLive() { liveReq++; live = null; $('fill').checked = false; $('stat').replaceChildren(); fetching = false; $('froz').disabled = false; ready(); }
// Data may only be used for exactly the place, zone and day that are selected now.
const near = (a, b) => Math.abs(a - b) < 1e-6;
const matches = d => siteReady && near(d.lat, cfg.lat) && near(d.lon, cfg.lon) && d.zone === $('zone').value && (d.frozen || d.day === $('lday').value);
const solar = () => +$('f-solar_area_m2').value > 0;
// What is missing before a run, in the order the person can act on it.
function ready() {
  const r = $('ready');
  document.querySelector('.run').hidden = !isDay(); r.hidden = !isDay(); $('ok').hidden = !isDay() || !live; $('estbox').hidden = !solar();
  const gaps = live && live.weather_fillable && solar() ? live.weather_gaps : [];
  $('fillbox').hidden = !gaps.length;
  $('fillnote').textContent = gaps.length ? `Saknas kl. ${gaps.map(t => new Date(t).toLocaleTimeString('sv-SE', {timeZone: 'Europe/Stockholm', hour: '2-digit', minute: '2-digit'})).join(', ')}. Värdena räknas fram från timmarna intill och är inte uppmätta.` : '';
  $('l-price_level').classList.toggle('hide', isDay());
  let s = siteReady ? '' : 'Kontrollerar platsen.', cls = '';
  if (isDay()) {
    const full = k => live.have[k] === live.need[k];
    if (!siteReady) s = 'Kontrollerar platsen.';
    else if (!live || !matches(live)) s = $('zone').value ? 'Nästa steg: hämta pris och väder.' : 'Nästa steg: välj elområde.';
    else if (!full('price')) [s, cls] = ['Elpris saknas för dygnet, så det går inte att simulera.', 'stop'];
    else if (solar() && !live.weather_fillable && !(full('temperature') && full('cloud'))) [s, cls] = ['Väder saknas. Sätt solceller till 0 för att simulera utan sol.', 'stop'];
    else if (solar() && !$('est').checked) [s, cls] = ['Nästa steg: tillåt uppskattad sol, eller sätt solceller till 0.', 'stop'];
    else if (gaps.length && !$('fill').checked) [s, cls] = ['Nästa steg: godkänn att väder som saknas räknas fram, eller sätt solceller till 0.', 'stop'];
  }
  r.className = s ? cls : 'go'; r.textContent = s || 'Allt som behövs finns.';
  block = s;
  $('get').disabled = fetching || !siteReady || !$('zone').value;
  state();
}
function buildDays() {
  const f = d => d.toLocaleDateString('sv-SE', {timeZone: 'Europe/Stockholm'}), a = new Date(), b = new Date(+a + 864e5), was = $('lday').selectedIndex;
  $('lday').replaceChildren(new Option('I dag, ' + f(a), f(a)), new Option('I morgon, ' + f(b), f(b)));
  $('lday').selectedIndex = Math.max(0, was);
}
function drawStatus() {
  const name = {price: 'Elpris', price_before: 'Gårdagens elpris', mesan: 'Väder, senaste dygnet', snow: 'Väder, prognos', traffic: 'Trafik'};
  const li = (t, m, bad) => { const e = document.createElement('li'), b = document.createElement('b'); b.textContent = t; e.className = bad ? 'bad' : ''; e.append(b, m); return e; };
  const n = (k, u) => `${live.have[k]} av ${live.need[k]} ${u}`, skip = !solar();
  $('stat').replaceChildren(li(`${live.frozen ? 'Fryst exempel, Norrköping' : 'Hämtat för'} ${live.day}, ${live.zone}`, `Pris ${n('price', 'kvartar')}. ` + (skip ? 'Väder behövs inte utan solceller.' : `Temperatur ${n('temperature', 'timmar')}, molnighet ${n('cloud', 'timmar')}.`)),
    ...Object.entries(live.status).map(([k, s]) => li(`${name[k]}: ${KIND[s.kind]}`, s.message || s.provider, s.status !== 'ok' && !(skip && (k === 'mesan' || k === 'snow')) && k !== 'price_before')));
}
async function getLive(req, frozen) {
  const n = ++liveReq; fetching = true; live = null; $('fill').checked = false; $('stat').replaceChildren(); ready(); $('get').disabled = $('froz').disabled = true; $('msg').textContent = frozen ? 'Läser exemplet.' : 'Hämtar från SMHI och Elpriset just nu.se.';
  try {
    const d = await req();
    if (n !== liveReq) return;
    if (!matches(d)) throw Error('Svaret gäller en annan plats, ett annat elområde eller ett annat dygn. Hämta igen.');
    live = d; drawStatus(); $('msg').textContent = '';
  } catch (e) { if (n === liveReq) fail(e); } finally { if (n === liveReq) { fetching = false; $('froz').disabled = false; ready(); } }
}
let busy = false, fetching = false;
const post = (u, b) => api(u, {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(b)});
$('get').onclick = () => {
  if (!siteReady || !$('zone').value) { $('msg').textContent = 'Välj elområde först.'; return; }
  getLive(() => post('api/day/fetch', {lat: cfg.lat, lon: cfg.lon, zone: $('zone').value, day: $('lday').value}));
};
$('froz').onclick = async () => { if (!await setPlace('Norrköping', 58.5812, 16.158, true)) return; $('zone').value = 'SE3'; getLive(() => api('api/day/sample?zone=SE3', {method: 'POST'}), true); };
$('zone').onchange = $('lday').onchange = dropLive;
$('est').onchange = $('fill').onchange = () => { ready(); };
document.querySelector('.mode').onchange = () => { $('live').hidden = !isDay(); if (isDay()) $('live').scrollIntoView({block: 'nearest'}); $('msg').textContent = ''; ready(); auto(); };

/* ---- search ---- */
let hits = [], sel = 0;
function drawHits() {
  $('hits').hidden = !hits.length; $('q').setAttribute('aria-expanded', !!hits.length);
  hits.length ? $('q').setAttribute('aria-activedescendant', 'hit' + sel) : $('q').removeAttribute('aria-activedescendant');
  $('hits').replaceChildren(...hits.map((p, i) => { const li = document.createElement('li'); li.role = 'option'; li.id = 'hit' + i; li.setAttribute('aria-selected', i === sel); li.textContent = p[0]; li.onmousedown = e => { e.preventDefault(); choose(i); }; return li; }));
}
const choose = i => { const p = hits[i]; if (!p) return; hits = []; drawHits(); setPlace(p[0], p[1], p[2], true); };
$('q').oninput = () => { const q = $('q').value.trim().toLowerCase(); sel = 0; hits = q ? places.filter(p => p[0].toLowerCase().startsWith(q)).slice(0, 7) : []; drawHits(); if (q.length > 1 && !hits.length) { $('hits').hidden = false; const li = document.createElement('li'); li.textContent = 'Ingen ort hittades. Klicka på kartan i stället.'; $('hits').replaceChildren(li); } };
$('q').onkeydown = e => {
  if (e.key === 'ArrowDown') sel = Math.min(sel + 1, hits.length - 1); else if (e.key === 'ArrowUp') sel = Math.max(sel - 1, 0);
  else if (e.key === 'Enter') { e.preventDefault(); choose(sel); return; } else if (e.key === 'Escape') hits = []; else return;
  e.preventDefault(); drawHits();
};
$('q').onblur = () => { hits = []; drawHits(); };

/* ---- run ---- */
// Before and after may only differ in the station. Everything here decides vehicles, weather or price.
const SAME = ['lat', 'lon', 'zone', 'year', 'cars_per_day', 'trucks_per_day', 'ev_share_cars', 'ev_share_trucks', 'growth_cars', 'growth_trucks', 'station_distance_km', 'ev_range_km', 'price_level', 'seed'];
const last = () => after || before;
const comparable = (c, day, data) => before && (before.kind === 'day') === day && before.data === data && SAME.every(k => before.sent[k] === c[k]);
const changes = (a, b) => FIELDS.filter(([k]) => a[k] !== b[k]);
// Everything is shown at once: at the start, and after every new station, place or value.
// A chosen station is a new starting point. A changed value is compared with it.
// Each new starting point has its own number, so that a run under way is never mistaken for it.
let startOver = 0, starts = 0, soon = 0, failed = false, block = '', view = 'both';
// The mode that is chosen but not simulated yet: the picture is then about something else.
const other = () => !!before && isDay() !== (before.kind === 'day');
// Says at once that a choice was noticed, and when the picture is not about what is chosen.
function state() {
  const waiting = busy || !!soon, old = !waiting && stale();
  $('sim').classList.toggle('wait', waiting || old); $('sim').setAttribute('aria-busy', waiting); $('ana').classList.toggle('wait', waiting || old);
  // The last valid result is kept, but it always says that it is not about what is chosen now.
  $('old').hidden = $('oldana').hidden = !old;
  if (old) {
    $('old').textContent = $('oldana').textContent = `Förra simuleringen: ${last().station}, ${title(last())}`;
    $('story').textContent = block || (!$('form').checkValidity() ? 'Rätta det markerade värdet, eller tryck på Ångra ändringen.' : failed ? 'Det du har valt är inte simulerat. Tryck på Simulera för att försöka igen.' : 'Allt är klart. Tryck på Simulera.');
  }
  else if (loaded()) $('story').textContent = story();
  actions();
}
// The result shown is about another mode, place, day, station or value than what is chosen now.
const stale = () => !!before && (other() || !!startOver || !!block || (isDay() && before.data !== live?.id) || !$('form').checkValidity() || !equal(last().sent, readForm()));
const NOCHANGE = 'Inget att jämföra än. Välj något under Vad händer om?';
// All actions are always in view. One that cannot be used now says why, also when it is pressed.
function actions() {
  const can = (id, why, help) => { $(id).setAttribute('aria-disabled', !!why); $(id).title = why || help; };
  $('act').classList.toggle('busy', busy);
  const wait = busy || soon ? 'Vänta tills simuleringen är klar.' : !before ? 'NodeLab startar.' : '';
  const first = wait || (stale() ? 'Resultatet gäller förra simuleringen. Simulera det du har valt först.' : '');
  const none = first || (after ? '' : NOCHANGE);
  can('run', busy ? 'Simulerar redan.' : block, 'Räknar på det du har valt och spelar upp dygnet från första fordonet');
  can('v-before', none, 'Visar bara stationen före ändringen');
  can('v-after', none, 'Visar bara stationen efter ändringen');
  can('v-both', none, 'Visar före och efter bredvid varandra');
  can('keep', none, 'Efter blir ditt nya före. Nästa ändring jämförs med det');
  can('undo', wait || (other() || (isDay() && before.data !== live?.id) ? 'Simulera det valda dygnet först.' : after || startOver || edited() ? '' : NOCHANGE), 'Tar bort ändringen och går tillbaka till före');
  can('exp', first, 'Sparar resultatet och alla antaganden som en zip-fil');
  for (const v of ['before', 'after', 'both']) $('v-' + v).setAttribute('aria-pressed', !!after && view === v);
}
const edited = () => !!before && (!$('form').checkValidity() || !equal(before.sent, readForm()));
$('act').addEventListener('click', e => {
  const b = e.target.closest('[aria-disabled=true]');
  if (!b) { $('msg').classList.remove('hint'); return; }
  e.preventDefault(); e.stopPropagation(); $('msg').textContent = b.title; $('msg').classList.add('hint');
  if (b.title !== NOCHANGE) return;
  tab('sim'); $('ideas').classList.remove('point'); void $('ideas').offsetWidth; $('ideas').classList.add('point');       // shows where to go
}, true);
function look(v) { view = v; $('msg').textContent = ''; tab('sim'); layout(); }
for (const v of ['before', 'after', 'both']) $('v-' + v).onclick = () => look(v);
// Names the field and what it accepts.
function wrongValue() {
  const e = [...$('form').elements].find(x => x.willValidate && !x.validity.valid), f = FIELDS.find(x => 'f-' + x[0] === e?.id), v = e?.validity;
  return `${f ? f[1] : 'Ett fält'}: ` + (!e || v.badInput || v.valueMissing ? 'fyll i ett värde.' : v.rangeUnderflow ? `minst ${sv(+e.min)}.` : v.rangeOverflow ? `högst ${sv(+e.max)}.` : 'värdet går inte att använda.');
}
const equal = (a, b) => Object.keys(b).every(k => a[k] === b[k]);
function auto(wait = 450) {
  clearTimeout(soon); soon = 0; state();
  if (isDay() && !(before?.kind === 'day' && before.data === live?.id)) return;      // the first run of a day needs approvals
  soon = setTimeout(() => {
    soon = 0; state();
    if (busy) return auto();
    if (!siteReady || block) return;
    if (!$('form').checkValidity()) { $('msg').textContent = wrongValue(); return; }
    const c = readForm();
    if (before && !startOver && (before.kind === 'day') === isDay()) {
      if (equal(last().sent, c)) { if (failed || !$('msg').textContent) $('msg').textContent = 'Klart.'; failed = false; state(); return; }
      if (after && equal(before.sent, c)) { failed = false; after = null; refresh(); return; }
    }
    $('form').requestSubmit();
  }, wait);
  if (before) state();
}
// Ready-made experiments. Each one changes the starting point in one respect.
const IDEAS = [
  ['Fler bilplatser', c => ({car_spots: c.car_spots + Math.max(2, Math.round(c.car_spots / 4))})],
  ['Lägg till solceller', c => c.solar_area_m2 ? null : {solar_area_m2: c.installed_kw < 2000 ? 8000 : 20000}],
  ['Dubbelt så mycket sol', c => c.solar_area_m2 ? {solar_area_m2: Math.min(500000, 2 * c.solar_area_m2)} : null],
  ['Lägg till batteri', c => c.battery_kwh ? null : {battery_kwh: c.installed_kw < 2000 ? 3000 : 5000}],
  ['Dubbelt batteri', c => c.battery_kwh ? {battery_kwh: Math.min(200000, 2 * c.battery_kwh)} : null],
  ['Inget batteri', c => c.battery_kwh ? {battery_kwh: 0} : null],
  ['Svagare elnät', c => c.import_limit_kw ? {import_limit_kw: Math.round(c.import_limit_kw / 2)} : null],
  ['Inget elnät', c => c.import_limit_kw ? {import_limit_kw: 0, export_limit_kw: 0} : null],
];
function ideas() {
  const box = $('ideas'), now = last()?.sent, add = (s, on, f) => { const b = document.createElement('button'); b.type = 'button'; b.textContent = s; b.setAttribute('aria-pressed', on); b.onclick = () => { if (startOver) { $('msg').textContent = 'Den valda stationen är inte simulerad än.'; return; } for (const o of box.querySelectorAll('button')) o.setAttribute('aria-pressed', o === b); f(); }; box.append(b); };
  const focus = box.contains(document.activeElement) && document.activeElement.textContent;
  box.replaceChildren($('askh')); 
  if (!before) return;
  for (const [s, f] of IDEAS) { const x = f(before.sent); if (x) add(s, !!after && equal(now, {...before.sent, ...x}), () => { fill({...before.sent, ...x}); changed(); auto(0); }); }
  if (focus) [...box.children].find(b => b.textContent === focus)?.focus({preventScroll: true});
}
// What happened during the shown day, in one sentence. Only counts, no causes.
function story() {
  const [a, b] = runs().map(r => r.day.summary), n = v => v === 1 ? '1 fordon' : `${sv(v)} fordon`;
  if (!b) return a.waited ? `Av ${n(a.arrived)} under dygnet får ${sv(a.waited)} vänta, som längst ${dur(a.wait_max_min).join('').replace(' min', ' minuter')}.` : `Ingen av ${n(a.arrived)} behöver vänta under dygnet.`;
  const self = [a, b].map(x => x.local_share == null ? null : Math.round(x.local_share * 100));
  return (a.waited === b.waited ? `Efter ändringen får lika många vänta: ${n(b.waited)}.` : `Efter ändringen får ${n(b.waited)} vänta i stället för ${sv(a.waited)}.`)
    + (self[0] != null && self[1] != null && self[0] !== self[1] ? ` Självförsörjningen går från ${self[0]} till ${self[1]} %.` : '');
}
$('keep').onclick = () => { before = after; after = null; fill(before.sent); tab('sim'); refresh(); $('msg').textContent = 'Nästa ändring jämförs med det här.'; };
$('undo').onclick = async () => {
  const {place, lat, lon} = before.sent;
  failed = false; startOver = 0; fill(before.sent); tab('sim'); changed();
  if (place !== cfg.place || lat !== cfg.lat || lon !== cfg.lon) await setPlace(place, lat, lon, true);
  auto(0); $('msg').textContent = 'Ändringen är borttagen.';
};
$('reset').onclick = () => {
  clearTimeout(soon); play(false); thesis = ''; failed = false; after = null; per = 'day'; t = 960; $('jump').value = 'all'; $('fart').value = 3; $('fart').oninput();
  for (const b of $('per').children) b.setAttribute('aria-pressed', b.dataset.p === 'day');
  $('m-year').checked = true; $('est').checked = false; $('live').hidden = true;
  fill({...base, ...STATIONS[2][3]}); startOver = ++starts; mark(); tab('sim');
  setPlace('Örebro', 59.2741, 15.2066, true);
};
$('form').onsubmit = async e => {
  e?.preventDefault();
  if (busy) return;
  clearTimeout(soon); soon = 0; play(false); busy = true; state(); ready(); $('msg').textContent = 'Simulerar'; $('msg').classList.remove('hint');
  const from = startOver, asked = !!e?.submitter;       // asked: the button was pressed
  try {
    const was = before?.kind, sent = readForm(), day = isDay(), used = live, name = station < 0 ? 'Egen station' : STATIONS[station][0];
    const r = day ? await post('api/day/run', {data_id: used.id, config: sent, estimate_solar: $('est').checked, approved_gaps: $('fill').checked && solar() ? used.weather_gaps : []}) : await post('api/run', sent);
    Object.assign(r, {sent, station: name, data: day ? used.id : null, prices: used?.prices});
    delete r.minutes;
    // Compare only when the server says that exactly the same vehicles arrived.
    if (!from && comparable(sent, day, r.data) && r.vehicles === before.vehicles && changes(before.sent, sent).length) after = r; else { before = r; after = null; }
    if (startOver === from) startOver = 0;
    failed = false; if (!after) view = 'both';
    await loadDay(day ? 0 : !after && ($('jump').value || was !== 'year') || dayNo >= r.daily.load.length ? findDay(r, $('jump').value || 'all') : dayNo);
    $('msg').textContent = after ? 'Klart. Nu kan du jämföra före och efter.' : 'Klart. Ändra något för att jämföra.';
    if (asked) { tab('sim'); t = Math.max(0, r.day.busy_cars.findIndex((v, i) => v + r.day.busy_trucks[i] > 0) - 5); paint(0, true); }
    show(); unseen = $('sim').hidden; play(!unseen && !still.matches);
  } catch (err) { failed = true; $('msg').textContent = err.message; if (!before) $('story').textContent = 'NodeLab kunde inte starta simuleringen.'; } finally { busy = false; ready(); state(); }
};
let unseen = false;
function refresh() { if (!after) view = 'both'; layout(); show(); mark(); state(); }

/* ---- simulation tab ---- */
const still = matchMedia('(prefers-reduced-motion:reduce)');
const stages = [new Stage($('stageA')), new Stage($('stageB'))], SPEED = [1, 2, 3, 5, 8, 12, 20, 30];
let playing = false, frame = 0, t = 960, prev = 0, shown = -1, cur = null, per = 'day';
const runs = () => [before, after].filter(Boolean);
// A new result is known a moment before its day has arrived.
const loaded = () => !!before && runs().every(r => r.day);
const rsent = () => before ? runs().map(r => r.sent) : [readForm()];
const dayLen = () => before?.day ? before.day.load.length : 1440;
async function loadDay(d) {
  const n = ++dayReq, rs = runs(), data = await Promise.all(rs.map(r => api(`api/run/${r.id}/day/${d}`)));
  if (n !== dayReq) return;
  dayNo = d; rs.forEach((r, i) => { r.day = data[i]; });
  if (before.kind === 'year') showDate(d);
  layout(); kpi();
}
// Before a run the picture shows the station as it is set, without any values.
let waiting = 0;
function preview() { if (!before) { clearTimeout(waiting); waiting = setTimeout(() => { if (!before) layout(); }, 60); } }
function layout() {
  $('figA').hidden = !!after && view === 'after'; $('figB').hidden = !after || view === 'before'; $('stages').className = after && view === 'both' ? 'two' : '';
  const one = after && changes(before.sent, after.sent), v = (r, [k, l, u, s = 1]) => `${sv(r.sent[k] * s, (r.sent[k] * s) % 1 ? 2 : 0)} ${/platser/.test(l) ? l.toLowerCase() : `${u} ${l.toLowerCase()}`}`;
  $('headA').textContent = !before ? 'Så ser stationen ut' : !after ? before.station : one.length === 1 ? `Före · ${v(before, one[0])}` : 'Före';
  if (after) $('headB').textContent = one.length === 1 ? `Efter · ${v(after, one[0])}` : `Efter · ${one.length} ändringar`;
  $('gridnote').textContent = rsent().some(c => c.import_limit_kw <= 0) ? 'Simulerad nollgräns, inte validerad ödrift' : 'Nätgränsen är antagen';
  if (one && after.sent.import_limit_kw + after.sent.export_limit_kw === 0 && one.every(f => /^(im|ex)port_limit_kw$/.test(f[0])) && one.length === 2) { $('headA').textContent = 'Före · med elnät'; $('headB').textContent = 'Efter · inget elnät'; }
  if (!before) $('sayA').textContent = 'Simulerar';
  ideas(); if (loaded()) state();
  const rs = before ? runs() : [{sent: readForm()}];
  rs.forEach((r, i) => { const b = $(i ? 'figB' : 'figA').querySelector('.box'); if (b.clientWidth) { stages[i].configure(r.sent, b.clientWidth, b.clientHeight); if (r.day) stages[i].load(r.day); } });
  $('pp').disabled = $('time').disabled = !before; $('daybox').hidden = before?.kind === 'day'; $('time').max = dayLen() - 1;
  t = Math.min(t, dayLen() - 1); chart(); shown = -1; paint(0, true);
}
function clock(i) {
  if (before?.kind !== 'day') return String(i / 60 | 0).padStart(2, '0') + ':' + String(i % 60).padStart(2, '0');
  return new Date(Date.parse(before.manifest.series.price.first) + i * 6e4).toLocaleTimeString('sv-SE', {timeZone: 'Europe/Stockholm', hour: '2-digit', minute: '2-digit'});
}
function paint(dt, jump) {
  if (!loaded()) return;
  const m = Math.min(dayLen() - 1, t | 0);
  runs().forEach((r, i) => { if (!$(i ? 'figB' : 'figA').hidden) stages[i].draw(m, dt, SPEED[$('fart').value], jump); });
  if (m === shown) return;
  shown = m; $('clock').textContent = clock(m); $('time').value = m; $('time').setAttribute('aria-valuetext', clock(m));
  cur?.setAttribute('transform', `translate(${44 + m / dayLen() * cur.w} 0)`); if ($('now')) $('now').textContent = clock(m);
  for (const e of $('chart').querySelectorAll('.hour')) e.setAttribute('visibility', Math.abs(e.getAttribute('x') - 44 - m / dayLen() * cur.w) < 46 ? 'hidden' : 'visible');
  runs().forEach((r, i) => {
    const d = r.day, q = d.queue_cars[m] + d.queue_trucks[m];
    $(i ? 'sayB' : 'sayA').textContent = `Bil ${d.busy_cars[m]}/${r.sent.car_spots} · Lastbil ${d.busy_trucks[m]}/${r.sent.truck_spots} · ${q ? sv(q) + ' väntar' : 'Ingen väntar'}${d.power_shortfall[m] >= 1 ? ` · ${sv(d.power_shortfall[m])} kW saknas` : ''}`;
  });
}
function step(now) {
  const dt = Math.min(.05, (now - prev) / 1000); prev = now;
  if (playing) { t += dt * SPEED[$('fart').value]; let jump = false; if (t >= dayLen()) { t = 0; jump = true; } paint(dt, jump); frame = requestAnimationFrame(step); }
}
function play(on) {
  on = !!(on && before); $('pp').textContent = on ? 'Pausa' : 'Spela';
  // Never more than one loop, however quickly it is paused and started.
  if (on !== playing) { cancelAnimationFrame(frame); if (on) { prev = performance.now(); frame = requestAnimationFrame(step); } }
  playing = on;
}
$('pp').onclick = () => play(!playing);
$('time').oninput = () => { t = +$('time').value; paint(0, true); };
$('fart').oninput = () => { const s = SPEED[$('fart').value]; $('fart').setAttribute('aria-valuetext', `1 sekund visar ${s} ${s > 1 ? 'minuter' : 'minut'}`); $('fart').title = $('fart').getAttribute('aria-valuetext'); };
// Day and month as words, so that the date reads the same whatever language the browser has.
const MONTHS = Array.from({length: 12}, (_, i) => new Date(Date.UTC(2021, i, 1)).toLocaleDateString('sv-SE', {month: 'long', timeZone: 'UTC'}));
$('month').replaceChildren(...MONTHS.map((m, i) => new Option(m, i)));
const daysIn = m => new Date(Date.UTC(before?.manifest.config.year || 2021, m + 1, 0)).getUTCDate();
function showDate(d) {
  const x = new Date(Date.UTC(before.manifest.config.year, 0, 1 + d)), n = daysIn(x.getUTCMonth());
  $('month').value = x.getUTCMonth(); $('dom').replaceChildren(...Array.from({length: n}, (_, i) => new Option(i + 1, i + 1))); $('dom').value = x.getUTCDate();
}
const goDay = (m, d) => loadDay(Math.round((Date.UTC(before.manifest.config.year, m, Math.min(d, daysIn(m))) - Date.UTC(before.manifest.config.year, 0, 1)) / 864e5)).catch(fail);
$('month').onchange = $('dom').onchange = () => { if (before) { $('jump').value = ''; goDay(+$('month').value, +$('dom').value || 1); } };
$('jump').onchange = () => { if (before?.daily && $('jump').value) loadDay(findDay(before, $('jump').value)).catch(fail); };
// 'all' is the day when the parts that the station has are busiest at the same time.
function findDay(r, rule) {
  if (rule === 'winter') return 14;                  // 15 January
  if (rule === 'summer') return r.daily.load.length - 365 + 195;      // 15 July, also in a leap year
  const x = (rule === 'all' ? ['max_queue', 'solar', 'batt_out'] : [rule]).map(k => { const m = Math.max(...r.daily[k]); return m > 0 ? r.daily[k].map(v => v / m) : null; }).filter(Boolean);
  const s = r.daily.load.map((_, i) => Math.min(1, ...x.map(a => a[i])));
  return x.length ? s.indexOf(Math.max(...s)) : 0;
}

// Long waits in a unit that can be grasped.
const dur = m => m >= 2880 ? [sv(m / 1440), ' dygn'] : m >= 600 ? [sv(m / 60), ' h'] : [sv(m), ' min'];
const tooSmall = k => { const left = k.cars.unfinished + k.trucks.unfinished, all = k.cars.arrived + k.trucks.arrived; return left > Math.max(5, all * .002) || (all > 0 && !k.energy_kwh.load); };
// Six key figures. Day values come from the shown day, year values from the main run.
function figures(r, year) {
  const s = r.day.summary, k = r.improved, e = year ? k.energy_kwh : s.energy_kwh, all = k.cars.arrived + k.trucks.arrived;
  return {self: year ? k.local_share : s.local_share, wait: year ? (k.cars.waited_share * k.cars.arrived + k.trucks.waited_share * k.trucks.arrived) / Math.max(1, all) : s.waited, n: year ? all : s.arrived,
    limited: year ? r.replicates[0].limited_h : s.limited_min / 60, long: year ? Math.max(k.cars.wait_max_min, k.trucks.wait_max_min) : s.wait_max_min, sun: e.solar, bat: e.batt_out, buy: e.grid_in, load: e.load, cost: k.cost_per_kwh};
}
function kpi() {
  if (!loaded()) { $('kpi').innerHTML = [['Självförsörjning', COL.sun], ['Fordon som väntar', COL.queue], ['Solproduktion', COL.sun], ['Batteri till fordon', COL.bat], ['Köpt från elnätet', COL.grid], ['Modellerad kostnad', '#8a94a1']].map(([l, c]) => `<div style="--c:${c}"><dt>${l}</dt><dd>–</dd></div>`).join(''); return; }
  const whole = before.kind === 'day', year = per === 'year' && !whole, f = runs().map(r => figures(r, year)), big = Math.max(...f.flatMap(x => [x.sun, x.bat, x.buy])) >= 1000;
  const en = v => big ? sv(v / 1000, v < 99950 ? 1 : 0) : sv(v), u = big ? 'MWh' : 'kWh';
  const pair = (g, unit) => { const [a, b] = f.map(g); const e = `<u>${unit}</u>`; return b === undefined || a === b ? a + e : `${a} → <em>${b}${e}</em>`; };
  $('per').hidden = whole; const p = year ? 'året' : 'dygnet';
  $('kpi').innerHTML = [
    ['Självförsörjning', COL.sun, pair(x => x.self == null ? '–' : sv(x.self * 100), ' %'), runs().some(r => tooSmall(r.improved)) ? `${p}, men elen räcker inte till alla` : `${p}, från egen sol`],
    ['Fordon som väntar', COL.queue, pair(x => year ? sv(x.wait * 100, 1) : sv(x.wait), year ? ' %' : ''), `${p}, längst ${pair(x => dur(x.long).join(''), '')}`],
    ['Solproduktion', COL.sun, pair(x => en(x.sun), ' ' + u), p],
    ['Batteri till fordon', COL.bat, pair(x => en(x.bat), ' ' + u), `${p}, ` + pair(x => sv(x.load ? x.bat / x.load * 100 : 0), ' %') + ' av elen'],
    ['Köpt från elnätet', COL.grid, pair(x => en(x.buy), ' ' + u), f.some(x => x.limited > 0) ? `${p}, effekten räcker ej ${pair(x => sv(x.limited, year ? 0 : 1), ' h')}` : p],
    ['Modellerad kostnad', '#8a94a1', pair(x => x.cost == null ? '–' : sv(x.cost, 2), ' kr'), (whole ? 'dygnet' : '<b>hela året</b>') + ', per kWh'],
  ].map(([l, c, v, s]) => `<div style="--c:${c}"><dt>${l}</dt><dd>${v}<small>${s}</small></dd></div>`).join('');
}
$('per').onclick = e => { const p = e.target.dataset.p; if (!p) return; per = p; for (const b of $('per').children) b.setAttribute('aria-pressed', b === e.target); kpi(); };

// The day in one picture: power to vehicles by source, and waiting vehicles.
function chart() {
  const S = $('chart'), W = S.clientWidth || 800, H = S.clientHeight || 112, w = W - 78, B = H - 22, T = 28, L = 44; S.replaceChildren(); cur = null;
  const add = (n, a, s) => { const x = document.createElementNS('http://www.w3.org/2000/svg', n); for (const k in a) x.setAttribute(k, a[k]); if (s != null) x.textContent = s; S.append(x); return x; };
  S.setAttribute('viewBox', `0 0 ${W} ${H}`);
  const N = dayLen(), rs = runs();
  add('path', {d: `M${L} ${B}H${L + w}`, stroke: '#aeb8c5'});
  for (let m = 0; m <= N; m += 180) add('text', {class: 'hour', x: L + m / N * w, y: H - 6, 'text-anchor': 'middle'}, m === N ? '24:00' : clock(m));
  if (!loaded()) { $('key').textContent = ''; return; }
  const d = last().day, Q = r => r.day.queue_cars.map((v, i) => v + r.day.queue_trucks[i]), n = Math.ceil(N / 10), av = a => Array.from({length: n}, (_, i) => { const p = a.slice(i * 10, i * 10 + 10); return p.reduce((x, y) => x + y, 0) / p.length; });
  // One day from midnight to midnight, and which one.
  const date = before.kind === 'day' ? new Date(Date.parse(before.manifest.series.price.first)) : new Date(Date.UTC(before.manifest.config.year, 0, 1 + dayNo));
  add('text', {id: 'when', x: L, y: 14}, `El till fordonen och kö under dygnet ${date.toLocaleDateString('sv-SE', {day: 'numeric', month: 'long', timeZone: before.kind === 'day' ? 'Europe/Stockholm' : 'UTC'})}`);
  const load = av(d.load), mx = Math.max(100, ...load), X = i => L + Math.min(1, i * 10 / N) * w, Y = v => B - v / mx * (B - T); let low = Array(n).fill(0);
  for (const [k, c] of [['grid_load', COL.grid], ['batt_out', COL.bat], ['sun_load', COL.sun]]) {
    const up = av(d[k]).map((v, i) => v + low[i]); let p = `M${L} ${B}`;
    up.forEach((v, i) => { p += `L${X(i).toFixed(1)} ${Y(v).toFixed(1)}L${X(i + 1).toFixed(1)} ${Y(v).toFixed(1)}`; });
    for (let i = n - 1; i >= 0; i--) p += `L${X(i + 1).toFixed(1)} ${Y(low[i]).toFixed(1)}L${X(i).toFixed(1)} ${Y(low[i]).toFixed(1)}`;
    add('path', {d: p + 'Z', fill: c, opacity: .85}); low = up;
  }
  const qs = rs.map(Q), top = Math.max(4, ...qs.flatMap(q => [q.reduce((a, b) => Math.max(a, b), 0)])), YQ = v => B - v / top * (B - T);
  qs.forEach((q, i) => { let p = '', o = null; q.forEach((v, m) => { if (v !== o) { p += `${p ? 'H' : 'M'}${(L + m / N * w).toFixed(1)}${p ? 'V' : ' '}${YQ(v).toFixed(1)}`; o = v; } }); const old = after && !i;
    add('path', {d: p + `H${L + w}`, fill: 'none', stroke: '#fff', 'stroke-width': 4, opacity: .7}); add('path', {d: p + `H${L + w}`, fill: 'none', stroke: old ? '#c96a2b' : COL.queue, 'stroke-width': 2, 'stroke-dasharray': old ? '3 3' : ''}); });
  add('text', {x: L - 5, y: T + 4, 'text-anchor': 'end'}, sv(mx)); add('text', {x: L - 5, y: B, 'text-anchor': 'end'}, 'kW'); add('text', {x: L + w + 5, y: T + 4}, sv(top)); add('text', {x: L + w + 5, y: B}, 'kö');
  cur = add('g', {}); cur.w = w;            // the marker carries the time
  cur.append(add('path', {d: `M0 ${T - 6}V${B + 3}`, stroke: '#161d26', 'stroke-width': 2}), add('rect', {x: -24, y: B + 2, width: 48, height: 19, rx: 4, fill: '#161d26'}), add('text', {id: 'now', y: H - 6, 'text-anchor': 'middle'}, ''));
  $('key').innerHTML = [rsent().some(c => c.solar_area_m2 > 0) && [COL.sun, 'Sol'], rsent().some(c => c.battery_kwh > 0) && [COL.bat, 'Batteri'], [COL.grid, 'Elnät'], [COL.queue, after ? 'Kö (före streckad)' : 'Kö']].filter(Boolean).map(([c, s]) => `<span><i style="--c:${c}"></i>${s}</span>`).join('');
}

/* ---- analysis and method ---- */
const LAY = {margin: {l: 46, r: 12, t: 46, b: 34}, font: {family: 'Inter, Segoe UI, system-ui', size: 12, color: '#5a696b'}, paper_bgcolor: '#0000', plot_bgcolor: '#0000', legend: {orientation: 'h', y: 1.02, yanchor: 'bottom', x: 0}, hovermode: 'x unified', xaxis: {gridcolor: '#0000', fixedrange: true}, yaxis: {gridcolor: '#e8eded', fixedrange: true, rangemode: 'tozero'}};
const CFG = {displayModeBar: false, responsive: true};
const dates = n => Array.from({length: n}, (_, i) => new Date(Date.UTC(last().manifest.config.year, 0, 1 + i)).toISOString().slice(0, 10));
// Mean of up to seven days around each day.
const week = a => a.map((_, i) => { const w = a.slice(Math.max(0, i - 3), i + 4); return w.reduce((s, v) => s + v, 0) / w.length / 1000; });
const title = r => { const m = r.manifest; return `${m.config.place}, ${r.kind === 'day' ? m.day + ', ' + m.price_zone : 'exempelår ' + m.config.year}`; };
function show() {
  const r = last(), k = r.improved, day = r.kind === 'day', w = Math.max(k.cars.wait_max_min, k.trucks.wait_max_min);
  const left = k.cars.unfinished + k.trucks.unfinished, all = k.cars.arrived + k.trucks.arrived, open = k.cars.waits_censored + k.trucks.waits_censored, short = tooSmall(k);
  kpi(); $('noana').hidden = true; $('anabox').hidden = false;
  $('for').textContent = `${after ? 'Efter ändringen. ' : ''}${r.station}. ${title(r)}`;
  $('lead').textContent = short ? `Stationen räcker inte till: ${sv(left)} av ${sv(all)} fordon är inte färdigladdade vid periodens slut.` : !w && all ? 'Inget fordon behövde vänta i huvudkörningen.' : `Längsta väntan är ${open ? 'minst ' : ''}${dur(w).join('').replace(' min', ' minuter')}, för ${k.trucks.wait_max_min > k.cars.wait_max_min ? 'lastbil' : 'bil'}.`;
  $('syn').textContent = day ? `${r.manifest.frozen_sample ? 'Fryst exempel. Syntetiskt elpris och syntetisk trafik.' : 'Verkligt elpris, syntetisk trafik.'} Simulerat scenario.` : 'Syntetiska data';
  compare(); difference();
  $('exp').onclick = () => download(`api/run/${r.id}/export.zip`, `nodelab-${r.id}.zip`);
  const m = r.manifest, nm = {traffic: 'Trafik', solar: 'Sol', temperature: 'Temperatur', price: 'Elpris', cloud: 'Molnighet'};
  $('dlead').textContent = day ? 'Ett simulerat dygn med aktuella förutsättningar.' : 'Alla indata är syntetiska.';
  $('srcs').innerHTML = Object.entries(m.sources).map(([a, v]) => `<tr><td>${nm[a]}</td><td>${v.split('+').map(x => KIND[x]).join(' och ').replace(/ och (.)/, (_, c) => ' och ' + c.toLowerCase())}</td></tr>`).join('');
  $('warn').replaceChildren(...['Resultaten är inte jämförda med någon verklig laddstation.', ...m.warnings].map(s => Object.assign(document.createElement('li'), {textContent: s})));
  $('meta').textContent = `Modell ${m.model_version}, slumpfrön ${m.seeds.join(', ')}. Största avvikelse i energibalansen för en minut: ${k.worst_balance_error_kwh.toExponential(1).replace('.', ',')} kWh.`;
  $('yearbox').hidden = day; $('pricebox').hidden = !day; if (!$('ana').hidden) plots();
}
function plots() {
  const r = last();
  if (!r) return;
  if (r.kind === 'day') {
    const q = r.prices, n = q.length, v = [0, 4, 8, 12, 16, 20];
    Plotly.react('price', [{x: Array.from({length: n + 1}, (_, i) => i / 4), y: [...q, q[n - 1]], line: {color: C.grid, width: 2, shape: 'hv'}, hovertemplate: '%{y:.2f} kr/kWh<extra></extra>'}], {...LAY, separators: ', ', margin: {...LAY.margin, l: 62}, yaxis: {...LAY.yaxis, ticksuffix: ' kr'}, xaxis: {...LAY.xaxis, range: [0, n / 4], tickvals: v, ticktext: v.map(h => clock(h * 60))}}, CFG);
    return;
  }
  const x = dates(r.daily.load.length), s = (n, key, c) => ({x, y: week(r.daily[key]), name: n, line: {color: c, width: 1.5}, hovertemplate: '%{y:.1f} MWh'});
  Plotly.react('year', [s('Laddning', 'load', C.load), s('Sol', 'solar', C.solar), s('Inköp', 'grid_in', C.grid), s('Batteri', 'batt_out', C.bat)], {...LAY, separators: ', ', yaxis: {...LAY.yaxis, ticksuffix: ' MWh'}, xaxis: {...LAY.xaxis, tickformat: '%-d/%-m', type: 'date'}, margin: {...LAY.margin, l: 62}}, CFG);
  if (!$('year').wired) { $('year').wired = 1; $('year').on('plotly_click', ev => { $('jump').value = ''; loadDay(ev.points[0].pointIndex).then(() => tab('sim')).catch(fail); }); }
}
// Whole period, five random seeds. Each seed is compared with itself, so only the change differs.
function difference() {
  $('diffbox').hidden = !after;
  if (!after) return;
  const ch = changes(before.sent, after.sent).map(([k, l, u, s = 1]) => `${l} ${sv(before.sent[k] * s, (before.sent[k] * s) % 1 ? 2 : 0)} → ${sv(after.sent[k] * s, (after.sent[k] * s) % 1 ? 2 : 0)} ${u}`.trim());
  $('diffnote').textContent = `${ch.join('. ')}. ${ch.length > 1 ? 'Skillnaden gäller ändringarna tillsammans.' : 'Allt annat är lika, även fordonen.'} Tabellen visar lägsta och högsta värdet i fem slumpfrön: alternativa slumpningar av samma ${before.kind === 'day' ? 'dygn' : 'år'}, inte fem olika ${before.kind === 'day' ? 'dygn' : 'kalenderår'}.`;
  const range = (x, p, u) => { if (x.some(v => v == null)) return '–'; const a = sv(Math.min(...x), p), b = sv(Math.max(...x), p); return `${a === b ? a : a + '–' + b} ${u}`; };
  const word = (x, y, p) => { const z = x.map((v, i) => y[i] - v); return z.every(v => Math.abs(v) < 1e-9) ? ['Samma', 0] : z.every(v => Math.abs(v) < .5 / 10 ** p) ? ['Samma, avrundat', 0] : z.every((v, i) => Math.abs(v) < .005 * Math.abs(x[i])) ? ['Nästan samma', 0] : z.every(v => v < 0) ? ['Lägre i alla fem', 1] : z.every(v => v > 0) ? ['Högre i alla fem', 1] : ['Åt olika håll, ingen säker skillnad', 0]; };
  const rows = [['Självförsörjning', 'local_share', 100, 1, '%'], ['Andel som får vänta', 'waited_share', 100, 1, '%'], ['Längsta väntan', 'wait_max_min', 1, 0, 'min'], ['Levererad laddenergi', 'load_kwh', .001, before.kind === 'day' ? 1 : 0, 'MWh'], ['Tid då eleffekten inte räckte', 'limited_h', 1, before.kind === 'day' ? 1 : 0, 'h'], ['Ej färdigladdade vid slutet', 'unfinished', 1, 0, 'st'], ['Köpt från elnätet', 'grid_in_kwh', .001, before.kind === 'day' ? 1 : 0, 'MWh'], ['Modellerad kostnad', 'cost_per_kwh', 1, 2, 'kr/kWh']];
  $('diff').innerHTML = '<thead><tr><th></th><th>Före</th><th>Efter</th><th>Skillnad</th></tr></thead><tbody>' + rows.map(([n, k, s, p, u]) => { const [x, y] = [before, after].map(r => r.replicates.map(q => q[k] == null ? null : q[k] * s)), [v, on] = word(x, y, p); return `<tr><td>${n}</td><td>${range(x, p, u)}</td><td>${range(y, p, u)}</td><td class="${on ? 'y' : ''}">${v}</td></tr>`; }).join('') + '</tbody>';
}
async function download(url, name) {
  try {
    const r = await request(url).catch(() => { throw Error('NodeLab svarar inte.'); });
    if (!r.ok) throw Error('Resultatet finns inte kvar. Kör simuleringen igen.');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(await r.blob()); a.download = name; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    $('msg').textContent = 'Klart. Filen ligger bland dina hämtade filer.';
  } catch (e) { $('msg').textContent = e.message; }
}
const ROWS = [['Laddade bilar', k => sv(k.cars.charged)], ['Laddade lastbilar', k => sv(k.trucks.charged)], ['Längsta väntan, bil', k => dur(k.cars.wait_max_min).join('')], ['Längsta väntan, lastbil', k => dur(k.trucks.wait_max_min).join('')], ['Levererad energi', k => sv(k.energy_kwh.load / 1000, last().kind === 'day' ? 1 : 0) + ' MWh'], ['Solenergi', k => sv(k.energy_kwh.solar / 1000, last().kind === 'day' ? 1 : 0) + ' MWh'], ['Inköpt el', k => sv(k.energy_kwh.grid_in / 1000, last().kind === 'day' ? 1 : 0) + ' MWh'], ['Såld el', k => sv(k.energy_kwh.grid_out / 1000, last().kind === 'day' ? 1 : 0) + ' MWh'], ['Självförsörjning', k => k.local_share == null ? '–' : sv(k.local_share * 100, 1) + ' %'], ['El från batteriet', k => sv(k.energy_kwh.batt_out / 1000, last().kind === 'day' ? 1 : 0) + ' MWh'], ['Högsta inköpseffekt', k => sv(k.peak_import_kw) + ' kW'], ['Ej färdigladdade vid slutet', k => sv(k.cars.unfinished + k.trucks.unfinished)], ['Kostnad per kWh', k => k.cost_per_kwh == null ? '–' : sv(k.cost_per_kwh, 2) + ' kr'], ['Investering', k => sv(k.investment_total_sek / 1e6, 1) + ' Mkr']];
function compare() {
  const r = last(), cols = after ? [['Före', before.improved], ['Efter', after.improved]] : [['Vår modell', r.improved]];
  if (r.reference) cols.push([after ? 'Tolkat examensarbete, efter' : 'Tolkat examensarbete', r.reference]);
  $('cmpnote').hidden = !r.reference;
  $('cmp').innerHTML = `<thead><tr><th></th>${cols.map(c => `<th>${c[0]}</th>`).join('')}</tr></thead>` + ROWS.map(([n, f]) => `<tr><td>${n}</td>${cols.map(c => `<td>${f(c[1])}</td>`).join('')}</tr>`).join('');
}

/* ---- tabs, map size and window ---- */
function bigMap(on) { document.body.classList.toggle('bigmap', on); $('big').textContent = on ? 'Klar' : 'Förstora kartan'; $('big').setAttribute('aria-pressed', on); map?.resize(); }
$('big').onclick = () => bigMap(!document.body.classList.contains('bigmap'));
function tab(n) {
  document.body.dataset.tab = n; bigMap(false);
  for (const b of $('tabs').children) { const on = b.dataset.t === n; b.setAttribute('aria-selected', on); b.tabIndex = on ? 0 : -1; $(b.dataset.t).hidden = !on; }
  if (n !== 'sim') play(false); else { layout(); if (unseen) { unseen = false; play(!still.matches); } }
  if (n === 'ana') plots();
}
$('tabs').onclick = e => { if (e.target.dataset.t) tab(e.target.dataset.t); };
$('tabs').onkeydown = e => {
  const b = [...$('tabs').children], i = b.indexOf(document.activeElement), j = {ArrowRight: (i + 1) % 4, ArrowLeft: (i + 3) % 4, Home: 0, End: 3}[e.key];
  if (j === undefined) return;
  e.preventDefault(); tab(b[j].dataset.t); b[j].focus();
};
let sized = '';
new ResizeObserver(() => { const s = `${$('stages').clientWidth}x${$('stages').clientHeight}`; if (s !== sized && !$('sim').hidden) { sized = s; layout(); } }).observe($('stages'));

buildForm(); buildDays(); $('lday').onfocus = buildDays; $('fart').oninput(); kpi();
document.querySelector('.mode').onchange();      // the choice may have been made while loading
layout(); setPlace('Örebro', 59.2741, 15.2066);
// Read by the tests: what is drawn now, next to what the simulation says.
window.nodelab = {runs, idle: () => !!before && !busy && !soon && !failed && !startOver && siteReady && (isDay() || equal(last().sent, readForm())), at(m) { t = m; paint(0, true); return runs().map((r, i) => ({drawn: stages[i].count(m), said: {bay: [r.day.busy_cars[m], r.day.busy_trucks[m]], q: [r.day.queue_cars[m], r.day.queue_trucks[m]]}})); }};
