# Third-party material

| Material | Files | Terms |
|---|---|---|
| SMHI open data | `nodelab/samples/` (`mesan`, `snow`, `strang`, `smhi_*`) | [CC BY 4.0](https://www.smhi.se/data/om-smhis-data/villkor-for-anvandning). Source: SMHI. The files are unchanged. |
| Natural Earth | `nodelab/web/data/map.json` | Public domain, simplified |
| GeoNames, through all-the-cities | `nodelab/web/data/places.json` | CC BY 4.0. Selected places, one added by hand. |
| entsoe-py price areas | `nodelab/data/zones.json` | MIT, simplified. See `nodelab/data/zones-LICENSE.txt`. |
| MapLibre GL JS | `nodelab/web/vendor/` | BSD 3-Clause. See `maplibre-LICENSE.txt`. |
| Plotly.js | `nodelab/web/vendor/` | MIT. See `plotly-LICENSE.txt`. |

The prices in `nodelab/samples/` are synthetic. Python packages are installed from PyPI under their own licenses and are not included.

When you use the current-day mode, NodeLab fetches prices from Elpriset just nu.se and weather from SMHI. Name them as sources if you publish results.
