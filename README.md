# FloodWatch J&K — Dark Monitoring Dashboard MVP

A Docker-ready flood-monitoring MVP for Jammu & Kashmir. The interface follows the approved dark operations-dashboard mockup and uses the existing live J&K river/rainfall adapters.

## What changed in this version

- Replaced the earlier public landing-page layout with the dark monitoring-dashboard layout.
- Added a self-contained vector river map. It does not depend on Leaflet, external map tiles, or CDN stylesheets, preventing the oversized/broken map tiles seen in the previous build.
- Integrated the animated river cross-section directly into the selected-station panel.
- Water is clipped inside the basin; brown terrain remains land around and beneath the channel.
- Warning, danger, highest-flood, and current-level markings move or position themselves from each station's actual units and thresholds.
- Preserved feet-based gauges and absolute-metre reduced-level stations without converting or comparing incompatible units.
- Added clickable station markers, risk filters, station search, alert cards, rainfall summaries, station history, live refresh, source-health states, and responsive layouts.
- Forecast and reservoir-release areas are explicitly labelled as unconnected instead of displaying invented values.

## Run with Docker

```bash
unzip floodwatch-jk-dark-mvp.zip
cd floodwatch-jk-dark-mvp
cp .env.example .env
docker compose up --build -d
```

Open:

```text
http://localhost:8080
```

Check status and logs:

```bash
docker compose ps
docker compose logs -f
curl http://localhost:8080/healthz
curl http://localhost:8080/api/health
```

Stop:

```bash
docker compose down
```

## Updating an existing deployment

From the directory containing the new archive:

```bash
docker compose down
cd ..
rm -rf floodwatch-jk-dark-mvp
unzip floodwatch-jk-dark-mvp.zip
cd floodwatch-jk-dark-mvp
cp .env.example .env
docker compose up --build -d
```

To use another host port, set this in `.env`:

```env
HOST_PORT=8090
```

## Live and fixture modes

The default is live mode:

```env
DATA_MODE=live
```

For a deterministic offline demonstration:

```env
DATA_MODE=fixture
```

Then rebuild/restart:

```bash
docker compose up --build -d
```

## API routes

- `GET /api/dashboard`
- `GET /api/dashboard?refresh=1`
- `GET /api/stations/{station_id}`
- `GET /api/stations/{station_id}?refresh=1`
- `GET /api/health`
- `GET /healthz`

## Front-end integration point

The station riverbed is updated from the selected station detail response. For manual demonstrations, the browser exposes:

```javascript
window.FloodWatch.setRiverLevel(level, oneHourChange)
```

The normal production path is:

1. Fetch `/api/dashboard`.
2. Select a station.
3. Fetch `/api/stations/{id}`.
4. Render its current value, unit, warning, danger, HFL, history, and hourly trend.

## Data limitations

- The current official source primarily covers the Kashmir division gauge network; this is not yet complete UT-wide coverage.
- Reservoir-release data is not included in the connected source and is shown as unavailable.
- A forecast card is included as an integration placeholder for an official CWC or Google Flood Forecasting adapter.
- The bundled fallback snapshot is a resilience mechanism and is clearly identified when used.
- Public river readings do not replace evacuation orders or district-administration instructions.

## Verification

The package includes parser and API tests:

```bash
DATA_MODE=fixture python -m unittest discover -s tests -v
```

The current build passes 11 tests and has no external front-end runtime dependency.
