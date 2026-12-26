# FloodWatch production build

Production-oriented J&K river monitoring dashboard with live river observations, station-specific thresholds, an animated river cross-section, hourly Open-Meteo weather, fallback data, health checks, secure headers, rate limiting and automated source-parser validation.

## Critical correction

`Below Warning Level` is explicitly classified as `normal` before the generic warning rule. This prevents live normal stations from appearing yellow.

## Run

```bash
cp .env.example .env
# Configure APP_CONTACT and SECURITY_CONTACT.
docker compose up --build -d
```

Open `http://localhost:8080`. Validate with:

```bash
curl http://localhost:8080/healthz
curl http://localhost:8080/readyz
curl http://localhost:8080/api/health
python scripts/smoke_test.py
```

When deploying behind HTTPS, set `FORCE_HTTPS=true` and list the public host in `TRUSTED_HOSTS`. Render users should configure these environment variables in the service dashboard.

## Operational controls included

- Gunicorn, non-root read-only container, dropped capabilities and health check.
- Request IDs, structured logs, bounded retries/timeouts, caching and stale fallback.
- Security headers, CSP, host validation, optional HTTPS enforcement and API rate limiting.
- `/healthz`, `/readyz`, `/api/health`, `/metrics`, privacy/terms and security contact.
- CI tests, Docker build validation and scheduled live-source parser check.
- Visual status regression tests in the packaged validation report.

External approvals, authoritative data-sharing permission, emergency-contact verification and hosting-provider uptime alert configuration remain organisational responsibilities rather than code controls.

## Upgrading an existing deployment

Follow [`UPGRADE.md`](UPGRADE.md). Rebuild with `--no-cache` so the corrected status parser and versioned browser assets replace the earlier image.
