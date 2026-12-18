#!/usr/bin/env bash
# Keep the entire toolchain local to this checkout, except rustup and build caches.
set -euo pipefail
cd "$(dirname "$0")/.."
commit=3237c1496bb7566637d2bacf51c67d8c984d4e56
mkdir -p build/bin
exec 9>build/bootstrap.lock
flock 9
if [[ ! -e build/upstream ]]; then
    git init -q build/upstream
    git -C build/upstream remote add origin https://github.com/anthropics/rattle.git
fi
if ! git -C build/upstream rev-parse --verify HEAD >/dev/null 2>&1; then
    git -C build/upstream fetch --depth=1 origin "$commit"
    git -C build/upstream checkout --detach "$commit"
fi
if [[ $(git -C build/upstream rev-parse HEAD) != "$commit" ]]; then
    echo "Expected anthropics/rattle at $commit in build/upstream" >&2
    exit 1
fi

if [[ ! -x build/bin/bazel ]]; then
    version=$(cat rattle/.bazelversion)
    curl --fail --location --retry 3 "https://releases.bazel.build/$version/release/bazel-$version-linux-x86_64" -o build/bin/bazel.tmp
    echo '7f775b54bbec487efaf0f49ccda1d2ed02cd34f582edfdd6aeeec76e39ef585c  build/bin/bazel.tmp' | sha256sum --check
    chmod +x build/bin/bazel.tmp
    mv build/bin/bazel.tmp build/bin/bazel
fi

if [[ ! -x build/upstream/rattle/build/rattle ]]; then
    (cd build/upstream/antt && rustup target add x86_64-unknown-linux-musl)
    (cd build/upstream/rattle && ./bootstrap.sh)
fi
