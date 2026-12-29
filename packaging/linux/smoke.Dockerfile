# A desktop with the oldest system that the package supports, without Python and ffmpeg.
ARG SYSTEM=ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f
FROM $SYSTEM
COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/local/bin/uv
# Newer systems have another name for libasound2, but not for what depends on it.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ca-certificates libasound2-dev fontconfig fonts-dejavu-core fuse3 libcom-err2 libegl1 libgbm1 libgl1 libgpg-error0 libwayland-server0 libx11-xcb1 \
    libxcb-dri3-0 xauth xvfb \
    && ! command -v python3 && ! command -v ffmpeg
