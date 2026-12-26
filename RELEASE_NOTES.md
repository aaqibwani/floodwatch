# FloodWatch 2.1.0

## Fixed

- Corrected live River Watch status parsing. `Below Warning Level` is now mapped to green/normal before the generic warning rule is evaluated.
- Moved highest-flood, danger and warning labels to the left of the river cross-section.
- Added collision avoidance, leader lines and label backgrounds so close metre-based thresholds remain readable.
- Kept the live/current reading on the right side of the basin.
- Added versioned CSS and JavaScript URLs to prevent older browser assets remaining after deployment.

## Changed

- Removed the public Production Controls panel and its navigation entry.
- Retained production safeguards internally and documented them in `OPERATIONS.md` and `VALIDATION.md`.
- Set Gunicorn to one threaded worker by default so in-memory cache and rate-limit state are consistent for the MVP deployment profile.

## Production controls

- Non-root read-only container with dropped capabilities.
- Gunicorn worker recycling and health checks.
- Trusted-host validation, optional HTTPS enforcement, secure headers and rate limiting.
- Source retries, caching, stale fallback and parser-quality diagnostics.
- CI tests, dependency audit, Docker build and scheduled live-source parsing check.
- Caddy HTTPS configuration for self-hosting and Render deployment manifest.
