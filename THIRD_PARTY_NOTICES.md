# Third-party notices

The source code of EifelRP and of this edition is released under the [MIT License](LICENSE). Maps, voices, radio stations and other services belong to their owners and have their own terms.

## Original project

[EifelRP](https://github.com/stralec/EifelRP) by stralec, MIT License, "Copyright (c) 2026 EifelRP Contributors". This edition is based on v0.3.0.

## Included files

| What | Source | License |
| :--- | :--- | :--- |
| English GPS voices (`frontend/audio/gps/female`, `male`) | From the original project, made with [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) | Apache 2.0 (model) |
| German GPS voices (`frontend/audio/gps/de_female`, `de_male`) | Made with [Piper](https://github.com/rhasspy/piper) and the voices [`de_DE-kerstin-medium`](https://huggingface.co/rhasspy/piper-voices/tree/main/de/de_DE/kerstin/medium) and [`de_DE-thorsten-medium`](https://huggingface.co/rhasspy/piper-voices/tree/main/de/de_DE/thorsten/medium) | Recordings are CC0 according to the model cards |
| Map in the screenshots (`docs`) | © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, via OpenFreeMap | ODbL (map data) |

Piper itself is not included.

## Installed at the first start

| What | Source | License |
| :--- | :--- | :--- |
| `pywebview` and the packages it needs | [PyPI](https://pypi.org/project/pywebview/), only for the phone window | BSD 3-Clause (`pywebview`) |

## Online services

EifelRP contacts these services while it runs. They see your IP address, like any website you open.

| Service | When | Terms |
| :--- | :--- | :--- |
| [OpenFreeMap](https://openfreemap.org/) | Loads the road map, which is then stored in `data` | Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors |
| Aerial images of [LVermGeo Rheinland-Pfalz](https://www.lvermgeo.rlp.de/) | Satellite view | © GeoBasis-DE / LVermGeoRP, [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0) |
| [Photon](https://photon.komoot.io/) and [Nominatim](https://nominatim.openstreetmap.org/) | Searching radio stations by town. They receive the text you type | Data © OpenStreetMap contributors |
| [Radio Browser](https://www.radio-browser.info/) | Searching stations. It receives the search text or the position to search around | Open community directory |
| Radio stations | While you listen. The unmodified public stream comes straight from the station | Belongs to the station |
| [GitHub](https://github.com/) | Once at each start, to read the number of the latest release | – |

If you own content listed here and something is wrong, please [open an issue](https://github.com/wurstkuchl-dev/EifelRP/issues).
