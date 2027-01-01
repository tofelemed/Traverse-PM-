#!/bin/bash
# Packs a release for the customers' hosts: dist/pmp-<version>.tar and its checksum. It holds
# the image pmp:<version> (`make image`), the stack's files, pmpctl and the public key of the
# releases (deploy/README.md, Signature), and no source. `make sign` signs it.
set -euo pipefail
cd "$(dirname "$0")/.."

version=${1:?usage: bundle.sh <version>}
out=dist/pmp-$version
rm -rf "$out"
mkdir -p "$out/certs" "$out/config"
cd deploy
cp -p compose.yaml Caddyfile iotdb-start.sh .env.example pmpctl README.md "../$out/"
if [[ -f release-key.pub ]]; then
    cp -p release-key.pub "../$out/"
else
    echo "No deploy/release-key.pub: installations of this package cannot check the next one" >&2
fi
cp -p certs/README.md "../$out/certs/"
cp -p config/README.md "../$out/config/"
cd ../dist
cp ../docs/release-notes.md "pmp-$version/"
echo "$version" >"pmp-$version/VERSION"
docker save "pmp:$version" | gzip >"pmp-$version/image.tar.gz"
tar --owner=0 --group=0 -cf "pmp-$version.tar" "pmp-$version"
rm -rf "pmp-$version"
sha256sum "pmp-$version.tar" >"pmp-$version.tar.sha256"
ls -lh "pmp-$version.tar"
