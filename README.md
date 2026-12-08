# Irish Rail Finder

A live map of Irish Rail trains. It shows where every train is, how late it is, the next trains at any station, the shortest route between two stations, how far you can get from a station, and which stretches of track have the worst delays.

Built for the Advanced Web Mapping CA2 at TU Dublin by Eoin Kenny (C23350933).

**Live site:** https://irishrail.belgiumcentral.cloudapp.azure.com

**API docs:** https://irishrail.belgiumcentral.cloudapp.azure.com/api/docs/


## What it uses

- **PostgreSQL + PostGIS** for the spatial data
- **Django 5 + GeoDjango** for the backend
- **Django REST Framework** with `rest_framework_gis` for the GeoJSON API
- **Leaflet + OpenStreetMap** for the map
- **A Progressive Web App** (manifest + service worker), so it installs on a phone and works offline
- **Docker Compose** to run everything, deployed on an **Azure** VM with **Caddy** for HTTPS

The data comes from the [Irish Rail Realtime API](http://api.irishrail.ie/realtime/). Station photos come from Wikipedia.


## Features

- **Live:** every train on the map, refreshed every 10 seconds. The arrows point the way each train is going, coloured by type (DART, Intercity, Enterprise, Commuter), with a red ring if it's 10+ minutes late.
- **Timetable:** the next trains at any station. Your favourite stations, with notes, are listed here.
- **Journey:** the shortest route between two stations, with the stops and a timetable.
- **Reach:** every station within a set distance along the track from a chosen station, with an outline drawn around them.
- **Delays:** each stretch of track coloured by its average delay, built from readings saved once a minute.
- **Station popups:** the next trains, a photo, and buttons to plan a journey, check reach, or save the station.


## How it works

1. `load_stations` pulls every station from the Irish Rail API into PostGIS.
2. `build_network` works out the track lines between stations from real trains' stop lists, and removes shortcuts.
3. The `collector` container runs `collect_trains`. Once a minute it saves every train's delay, matched to the stretch of track it's on. Readings older than 14 days are deleted.
4. The browser loads one page (`templates/app.html`) and `static/js/app.js`. It fetches GeoJSON from the API and Leaflet draws it.
5. Live trains come from `/api/trains/live/`. Each train is snapped onto the nearest track line, and its bearing is worked out so the arrow points the right way.


## Project layout

```
config/            settings, URLs, the manifest and service worker views
stations/
  models.py        Station, Connection, TrainSnapshot, FavouriteStation
  views.py         all the API endpoints
  urls.py          the API routes
  serializers.py   GeoJSON and JSON serializers
  network.py       the rail network graph, shortest route, snapping to track
  rail_api.py      calls the Irish Rail API and parses the XML
  wikipedia.py     finds a station photo near its position
  admin.py         Django admin set-up
  management/commands/
    load_stations.py, build_network.py, collect_trains.py
  tests/test_api.py
templates/app.html the single page
static/
  js/app.js        the map and all the front end logic
  js/sw.js         the service worker
  css/styles.css   styles, including the phone layout
  icons/           app icons
  vendor/          Leaflet and the Overpass font, kept locally for offline use
data/samples/      saved API answers used by the tests
Dockerfile
docker-compose.yml       local development
docker-compose.prod.yml  the server
Caddyfile                HTTPS on the server
DEPLOY.md                step-by-step Azure deployment
```


## Models

All four are in `stations/models.py`, and all use SRID 4326.

| Model | What it stores |
| --- | --- |
| Station | Every station, as a Point |
| Connection | The track between two stations, as a LineString, with its length in metres |
| TrainSnapshot | One delay reading per train per minute, linked to its Connection |
| FavouriteStation | A saved station and note, per device |


## API

| Route | What it does |
| --- | --- |
| `GET /api/stations/` | All active stations (GeoJSON) |
| `GET /api/stations/<id>/board/?count=4` | Next trains due at a station |
| `GET /api/stations/<id>/photo/` | A Wikipedia photo near the station |
| `GET /api/connections/` | The track lines (GeoJSON) |
| `GET /api/trains/live/` | Every running train, snapped to the track (GeoJSON) |
| `GET /api/delays/track/?hours=` | Average delay per stretch of track |
| `GET /api/journey/?from_id=&to_id=` | Shortest route between two stations |
| `GET /api/reach/?station_id=&km=` | Stations within a distance along the track, plus an outline |
| `/api/favourites/` | Create, read, update and delete favourite stations (needs an `X-Device-Id` header) |

Answers from the Irish Rail API are cached for 10 seconds, so the app never calls it more than that.


## Spatial queries

- **Snapping trains to the track:** `Distance` and `ClosestPoint` find the nearest line and the spot on it (`nearest_link` in `network.py`).
- **Track length:** `Distance` between the two stations of each connection.
- **Reach outline:** `ConvexHull(Collect("location"))` over the stations reached.
- **Delays:** readings grouped by connection and averaged with `Avg`.
- Every geometry field has a GiST index.


## The PWA

- `config/urls.py` serves the manifest at `/manifest.webmanifest`, and the service worker at `/sw.js`, so it controls the whole site.
- `static/js/sw.js` saves the app files on install:
  - Network first for the page and live data, with a saved copy if offline.
  - Saved copy first for stations, track lines and map tiles.
  - Bumping `VERSION` clears the old caches.
- `static/js/app.js` registers the service worker and runs the Install button. On iPhone, the button shows the Add to Home Screen steps.

I went with a PWA rather than Cordova, so there are no Cordova plugins.


## Running it locally

You need Docker Desktop.

```
cp .env.example .env
docker compose up -d --build
docker compose exec web python manage.py load_stations
docker compose exec web python manage.py build_network
docker compose exec web python manage.py createsuperuser
```

Then open http://localhost:8000. The admin is at http://localhost:8000/admin/.

The `collector` starts by itself. The Delays tab fills up as it saves readings.


## Tests

```
docker compose exec web python manage.py test
```

There are 70 tests. They use saved API answers in `data/samples/`, so they don't call Irish Rail.


## Deployment

The app runs on an Azure for Students VM: Belgium Central, Standard B2ls_v2, Ubuntu 24.04. It runs with `docker-compose.prod.yml`, which has four containers:

- **db:** PostgreSQL + PostGIS
- **web:** Django on gunicorn
- **collector:** `collect_trains`
- **caddy:** HTTPS

Only Caddy has open ports. The database is only reachable on the private `rail_net` network.

Full steps are in [DEPLOY.md](DEPLOY.md). To update the server after a push:

```
ssh -i ~/Downloads/irish-rail-finder_key.pem azureuser@irishrail.belgiumcentral.cloudapp.azure.com
cd ~/irish-rail-finder
git pull
docker compose -f docker-compose.prod.yml up -d --build
```


## Settings

Everything is read from `.env` (see `.env.example`). The real `.env` is never committed.

| Setting | What it's for |
| --- | --- |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | The database |
| `DJANGO_SECRET_KEY` | Django's secret key |
| `DJANGO_DEBUG` | `True` locally, `False` on the server |
| `DJANGO_ALLOWED_HOSTS` | The addresses the site answers on |
| `DJANGO_SECURE_COOKIES` | `True` on the server, for HTTPS-only cookies |
| `SITE_ADDRESS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | The server's address, for Caddy and the admin login |
