# Fallback for running the checks without a native GStreamer: the Ubuntu packages
# of CI's `stock` job (.github/workflows/ci.yml), without the Rust plugins, running
# scripts/check. scripts/check-linux builds and runs it. The docs' samples call curl,
# which the runners have.
FROM ubuntu:24.04

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /usr/local/bin/

RUN apt-get update -yq \
    && DEBIAN_FRONTEND=noninteractive apt-get install -yq --no-install-recommends \
        curl \
        python3 \
        python3-gi \
        python3-gst-1.0 \
        gstreamer1.0-plugins-base \
        gstreamer1.0-plugins-good \
        gstreamer1.0-plugins-bad \
        gstreamer1.0-plugins-ugly \
        gstreamer1.0-nice \
        gstreamer1.0-tools \
    && rm -rf /var/lib/apt/lists/*

# Run as the user of the checkout scripts/check-linux mounts (its UID and GID), so what the
# checks write into it (caches, the docs' site) is that user's, not root's.
ARG UID=1000
ARG GID=1000
RUN userdel --remove ubuntu \
    && groupadd --non-unique --gid "$GID" mixtape \
    && useradd --non-unique --create-home --uid "$UID" --gid "$GID" mixtape \
    && install -d -o mixtape -g mixtape /opt/venv /src
USER mixtape

# Keep the venv out of /src, which scripts/check-linux mounts from the host.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy

# The dependencies in a layer of their own, rebuilt only when the lock changes: scripts/check
# then installs just the project.
WORKDIR /src
COPY --chown=mixtape:mixtape pyproject.toml uv.lock /src/
RUN uv venv --system-site-packages --python /usr/bin/python3 /opt/venv \
    && uv sync --locked --no-install-project

COPY --chown=mixtape:mixtape . /src
CMD ["scripts/check"]
