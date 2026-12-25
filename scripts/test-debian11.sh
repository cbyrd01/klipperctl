#!/usr/bin/env bash
# Installs the wheel and runs the unit tests on Debian 11, with its own Python 3.9 and pip.
# That is the oldest system the package supports, and what many Klipper hosts still run.
# Needs Docker. CI runs it on arm64.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

dist=$(mktemp -d)
trap 'rm -rf "$dist"' EXIT
uv build --wheel --out-dir "$dist"
uv export --quiet --locked --no-default-groups --group test --extra tui --no-emit-project \
    --output-file "$dist/requirements.txt"

docker run --rm \
    --volume "$dist:/dist:ro" \
    --volume "$PWD/tests:/src/tests:ro" \
    --volume "$PWD/docs:/src/docs:ro" \
    --volume "$PWD/pyproject.toml:/src/pyproject.toml:ro" \
    --workdir /src \
    debian:bullseye-slim bash -euxc '
        # Debian removed the bullseye security packages from its mirrors. Python 3.9.2 and
        # pip 20.3.4 are in the main archive.
        sed -i /debian-security/d /etc/apt/sources.list
        apt-get update -qq
        apt-get install -yqq --no-install-recommends python3-venv >/dev/null
        python3 -m venv /venv
        /venv/bin/python --version
        /venv/bin/pip --version
        # The wheel alone first, so the distribution pip resolves the dependencies itself.
        /venv/bin/pip install --quiet "$(echo /dist/*.whl)[tui]"
        /venv/bin/klipperctl --version
        /venv/bin/python -c "import klipperctl.tui.app"
        /venv/bin/pip install --quiet --require-hashes -r /dist/requirements.txt
        /venv/bin/python -m pytest -p no:cacheprovider tests/unit
    '
