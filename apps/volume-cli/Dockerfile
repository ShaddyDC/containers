FROM alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e

# Archive and encryption tools for the cluster's volume-cli shell pod (shaddy-cluster
# k8s/apps/volume-cli). The pod runs read-only and non-root, so everything is baked in here.
# `apk upgrade` picks up fixes released since the base image; every Renovate bump of the
# base digest rebuilds the image and so refreshes the packages too.
RUN apk upgrade --no-cache && \
  apk add --no-cache 7zip age zip unzip && \
  7zz i >/dev/null && age --version && zip -v >/dev/null && unzip -v >/dev/null

# Matches the pod's runAsUser/runAsGroup; scratch space is the pod's /tmp emptyDir.
USER 1000:1000
WORKDIR /tmp
CMD ["sleep", "infinity"]
