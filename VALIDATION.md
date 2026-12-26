# Validation report

Validated on 25 July 2026 against application version 2.1.0.

## Parser and data-state checks

- Confirmed `Below Warning Level` is classified as `normal` before the generic warning rule.
- Parsed a 17-station regression fixture using the current official source wording: 17 normal, 0 warning, 0 danger, 0 extreme.
- Parsed the mixed-state fixture: Sangam normal; Pampore and Ram Munshi Bagh warning.
- Confirmed the dashboard API is configured with no-store caching and structured data-quality metadata.

## Front-end checks

Browser rendering was exercised in headless Chromium at 1920×1080, 1536×1024 and 390×844.

- No JavaScript console errors or page exceptions.
- No horizontal viewport overflow at any tested size.
- 17 station markers rendered in the validation data set.
- Marker status distribution: 15 green normal and 2 yellow warning.
- Threshold labels render on the left with collision avoidance and leader lines.
- Current/live level label renders on the right of the basin.
- Animated water remains clipped inside the river channel.
- The Production Controls panel and navigation entry are absent from the public UI.
- The rainfall/weather card contains static weather symbols and hourly values; no rain-particle animation is present.

## Build and configuration checks

- Python source compilation passed for application, tests and operational scripts.
- JavaScript syntax validation passed with Node.js.
- Docker Compose, production Compose, Render and GitHub Actions YAML parsed successfully.
- Production container is non-root, read-only, capability-dropped, health-checked and served by Gunicorn.
- Security headers, request IDs, HTTPS enforcement option, trusted-host validation, API rate limiting, retries, timeouts, fallback data, health endpoints and metrics are enabled.

## Environment limitation

The full Flask/Gunicorn test suite could not be executed in the artifact builder because outbound package installation was unavailable. The suite is included and runs in the supplied GitHub Actions workflow and Docker build environment where dependencies are installed from `requirements.txt`.
