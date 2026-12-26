# Production operations

## Required configuration

Set `APP_CONTACT`, `SECURITY_CONTACT`, `TRUSTED_HOSTS`, `PRODUCTION_MODE=true`, and enable `FORCE_HTTPS=true` when TLS terminates at a trusted reverse proxy.

## Monitoring

Monitor `/healthz`, `/readyz`, and `/api/health`. Alert when `river_source_live` is false, `data_quality.parser_ok` is false, or readings are stale. Run `python scripts/smoke_test.py` after each deployment.

## Data integrity

The scheduled GitHub Actions source check verifies station count and official status parsing. The app serves a marked fallback snapshot when the upstream source is unavailable.

## Incident response

If the source parser fails, leave the fallback/stale banner visible, stop promotional notifications, verify the official source manually, and deploy a tested parser correction.
