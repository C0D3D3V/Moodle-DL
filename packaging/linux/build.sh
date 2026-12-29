#!/bin/sh
# Builds the AppImage with Docker, so that it also runs on older systems than this one.
set -eu
cd "$(dirname "$0")/../.."

in_container() {
    docker build --quiet --tag "moodle-dl-$1" - <"packaging/linux/$1.Dockerfile"
    image=$1
    shift
    # Everything outside of the repository is gone afterwards.
    docker run --rm --user "$(id -u):$(id -g)" --volume "$PWD:/repo" --workdir /repo --env HOME=/tmp \
        --env MOODLE_DL_COMMIT="$(git rev-parse HEAD)" \
        --env UV_PROJECT_ENVIRONMENT=/tmp/venv --env UV_PYTHON_INSTALL_DIR=/tmp/python --env UV_LINK_MODE=copy \
        "moodle-dl-$image" "$@"
}

[ -e build/packages/tools/linux/ffprobe ] || in_container ffmpeg python3 packaging/build_ffmpeg.py linux
in_container package uv run --frozen --python 3.13 --no-dev --all-extras --group packaging python packaging/build.py
