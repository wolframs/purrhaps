#!/usr/bin/env bash
# Only ship the standalone build, the offline examples and their notices.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p dist
stage=$(mktemp -d "$PWD/dist/.demo.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
name=rattle-cats-linux-x86_64
out="$stage/$name"
mkdir -p "$out/examples" "$out/notices/rattle"
install -m755 build/rattle-cats "$out/rattle-cats"
cp LICENSE "$out/"
cp dogs/demo.md "$out/README.md"
cp examples/rattle/{cat,supper}.prr examples/{hello,rattle_cats}.prr "$out/examples/"
"$out/rattle-cats" --source > "$out/examples/demo.prr"
cmp "$out/examples/demo.prr" rattle/src/demo.prr
(
    cd build/upstream/rattle
    cp LICENSE NOTICE "$out/notices/rattle/"
    find library -path '*/third_party/*' -type f \
        \( -iname 'licen?e*' -o -iname 'unlicense*' -o -iname 'copyright*' -o -iname 'notice*' -o -iname 'copying*' \) \
        -exec cp --parents -t "$out/notices/rattle/" {} +
)
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
    -C "$stage" -czf "$stage/$name.tar.gz" "$name"
mv "$stage/$name.tar.gz" dist/
cd dist
sha256sum "$name.tar.gz" > "$name.tar.gz.sha256"
cat "$name.tar.gz.sha256"
