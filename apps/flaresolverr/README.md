# flaresolverr

[FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) with Chromium and libbrotli1 upgraded from debian security.

## rationale

upstream's newest image (v3.5.2, built 2026-09-12) ships Chromium 152.0.7977.82 and libbrotli1 1.0.9-2+b6.
both have flaws that are exploited in the wild, and upstream has not published a fixed image:

- CVE-2026-87491, fixed in Chromium 153.0.8010.36
- CVE-2026-111497, fixed in libbrotli1 1.0.9-2+deb12u1

## what changes

the image starts from the pinned upstream image and

- upgrades `chromium`, `chromium-common`, `chromium-driver` and `libbrotli1` from debian bookworm security
- replaces `/app/chromedriver`, the only driver FlareSolverr uses, with the driver from the upgraded package
- fails the build if Chromium or libbrotli1 is older than the fixed version, or if browser and driver differ

user, entrypoint, command, port and configuration are upstream's. nothing else is upgraded.

## usage

```bash
docker run -d -p 8191:8191 ghcr.io/shaddydc/flaresolverr:latest
```

## maintenance

the upstream image is pinned by digest and kept current via renovate bot.
the debian packages are not pinned (debian security removes old versions), so the image only picks up
a newer Chromium when it is rebuilt. nothing rebuilds it on a schedule yet: the build runs on changes
under `apps/` only, and it reuses cached layers. until a scheduled no-cache rebuild exists, a newer
debian Chromium needs a change to the Dockerfile (for example raising `CHROMIUM_MIN_VERSION`, which
also invalidates the cached package layer).

drop this image once upstream publishes one with a fixed Chromium.
