FROM ghcr.io/flaresolverr/flaresolverr:v3.5.2@sha256:c80ae007ce2ccdcd217a12426e4f039ef763ff90738c808d38810c3e59323767

# Upstream's newest image (v3.5.2, built 2026-09-12) ships Chromium 152 and
# libbrotli1 1.0.9-2+b6. Both have flaws that are exploited in the wild:
#   CVE-2026-87491   fixed in Chromium 153.0.8010.36
#   CVE-2026-111497  fixed in libbrotli1 1.0.9-2+deb12u1
# This image only upgrades those packages from Debian security. The minimum
# versions below make the build fail instead of publishing a vulnerable image.
# Renovate raises them when debian security has a newer version. That is also
# what triggers a rebuild, and it invalidates the cached package layer.
# renovate: datasource=custom.debian-bookworm-security depName=chromium versioning=deb
ARG CHROMIUM_MIN_VERSION=156.0.8078.159-1~deb12u1
# renovate: datasource=custom.debian-bookworm-security depName=libbrotli1 versioning=deb
ARG LIBBROTLI_MIN_VERSION=1.0.9-2+deb12u1

USER root

# FlareSolverr only uses the driver at /app/chromedriver (upstream moves the
# package's /usr/bin/chromedriver there), and undetected_chromedriver patches
# that file in place as the flaresolverr user. So it has to be a copy owned by
# that user, not a link, and it has to come from the same package version as
# the browser.
RUN apt-get update \
  && apt-get install -y --no-install-recommends --only-upgrade \
    chromium chromium-common chromium-driver libbrotli1 \
  && apt-get clean \
  && rm -rf /var/lib/apt/lists/* \
  && install -o flaresolverr -g flaresolverr -m 0755 /usr/bin/chromedriver /app/chromedriver \
  && rm /usr/bin/chromedriver \
  && chromium_version="$(dpkg-query -W -f '${Version}' chromium)" \
  && driver_version="$(dpkg-query -W -f '${Version}' chromium-driver)" \
  && brotli_version="$(dpkg-query -W -f '${Version}' libbrotli1)" \
  && echo "chromium ${chromium_version}, chromium-driver ${driver_version}, libbrotli1 ${brotli_version}" \
  && dpkg --compare-versions "${chromium_version}" ge "${CHROMIUM_MIN_VERSION}" \
  && dpkg --compare-versions "${brotli_version}" ge "${LIBBROTLI_MIN_VERSION}" \
  && test "${chromium_version}" = "${driver_version}" \
  && test "${chromium_version}" = "$(dpkg-query -W -f '${Version}' chromium-common)" \
  && /app/chromedriver --version | grep -F "ChromeDriver ${chromium_version%%-*} "

USER flaresolverr
