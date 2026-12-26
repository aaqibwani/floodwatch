# Production operations

## Required configuration

Set `APP_CONTACT`, `SECURITY_CONTACT`, `TRUSTED_HOSTS`, `PRODUCTION_MODE=true`, and enable `FORCE_HTTPS=true` when TLS terminates at a trusted reverse proxy.

## Monitoring

Monitor `/healthz` for service availability, `/readyz` for required local configuration, and `/api/health` for the independently reported river feed state. Alert when `river_source_live` is false, `data_quality.parser_ok` is false, or the fresh station count drops. Compare `source_updated_at` with individual station observation times when diagnosing a coverage drop. Run `python scripts/smoke_test.py --require-live` and `python -m scripts.source_check` from the repository root after each deployment.

## Data integrity

The scheduled source check verifies station coverage, status parsing, and whether River Watch returned current observations. The dashboard checks for readings every three minutes while open. The API can serve a clearly marked snapshot during an upstream failure. If the source changes, validate the replacement's station IDs, timestamps, units and gauge datums before setting `RIVER_SOURCE_URL` and `RIVER_DETAIL_URL`.

## Incident response

If the source parser fails, leave the fallback/stale banner visible, stop promotional notifications, verify the official source manually, and deploy a tested parser correction.
