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
a newer Chromium when it is rebuilt. the minimum versions in the Dockerfile take care of that: renovate
raises them when debian bookworm security has a newer version for amd64 and arm64, merging that PR runs
the build, and the changed value invalidates the cached package layer. those PRs are not automerged.

if upstream moves to another debian release, change `bookworm` in `renovate.json` and the suffix of the
minimum versions.

drop this image once upstream publishes one with a fixed Chromium.
