# Upgrade from an earlier FloodWatch build

1. Back up the current `.env` file.
2. Stop and remove the old project containers:

```bash
docker compose down --remove-orphans
```

3. Replace the application files with this release, then restore/merge `.env`. Set at minimum:

```env
APP_VERSION=2.1.0
APP_CONTACT=operations@example.com
SECURITY_CONTACT=security@example.com
PRODUCTION_MODE=true
```

4. Rebuild without the previous image cache so the corrected live-status parser is deployed:

```bash
docker compose build --no-cache
docker compose up -d
```

5. Validate:

```bash
docker compose ps
curl http://localhost:8080/healthz
curl http://localhost:8080/readyz
curl http://localhost:8080/api/health
curl http://localhost:8080/api/dashboard
```

The dashboard response should classify `Below Warning Level` stations as `normal`. Browser assets include an application-version query string; perform a hard refresh once after deployment if an old tab remains open.
