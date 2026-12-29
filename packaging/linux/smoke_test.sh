#!/bin/sh
# Tries the AppImage in a container without Python: once without a screen, and once on a screen of X11.
#
#     packaging/linux/smoke_test.sh [<image of another Debian or Ubuntu>]
set -eu
cd "$(dirname "$0")/../.."

docker build --quiet --tag moodle-dl-smoke ${1:+--build-arg "SYSTEM=$1"} - <packaging/linux/smoke.Dockerfile
test_package='uv run --frozen --python 3.13 --only-group packaging python packaging/smoke_test.py dist/*.AppImage'
# The AppImage mounts itself, which only a user with a name may do. The sandbox of the browser needs rights that a
# container usually lacks.
docker run --rm --device /dev/fuse --cap-add SYS_ADMIN --security-opt apparmor=unconfined \
    --user "$(id -u):$(id -g)" --volume /etc/passwd:/etc/passwd:ro \
    --volume "$PWD:/repo:ro" --workdir /repo --env HOME=/tmp \
    --env UV_PROJECT_ENVIRONMENT=/tmp/venv --env UV_PYTHON_INSTALL_DIR=/tmp/python \
    --env PYTHONDONTWRITEBYTECODE=1 --env QTWEBENGINE_DISABLE_SANDBOX=1 --env QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu \
    moodle-dl-smoke sh -euc "QT_QPA_PLATFORM=offscreen $test_package; QT_QPA_PLATFORM=xcb xvfb-run -a $test_package"
