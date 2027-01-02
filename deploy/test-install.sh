#!/bin/bash
# The installation and upgrade procedure of deploy/README.md, end to end (`make test-install`):
# two customers on one host, upgrades that are refused, one that fails and is taken back, and
# one that works. The later releases are made here from the image under test, and signed with a
# key made here. The first customer starts on the IoTDB version of release 0.2.0, which the
# upgrade replaces.
set -euo pipefail

bundle=$(readlink -f "${1:?usage: test-install.sh dist/pmp-<version>.tar}")
work=$(mktemp -d)
names=(test-one test-two)
old_iotdb=apache/iotdb:1.3.2-standalone@sha256:fedbedbf12b43ee857cc37dc41a1029adb9056994869373b89aea76d47db8ba8

# pmpctl must not take these; the docker compose commands below must not either.
export PMP_HTTPS_PORT=1 PMP_IMAGE=pmp:none COMPOSE_PROJECT_NAME=wrong

say() { printf '\n### %s\n' "$*"; }
fail() { printf 'FAILED: %s\n' "$*" >&2; exit 1; }
at() { (cd "$work/$1" && shift && "$@"); }
stack() { (cd "$work/$1" && unset "${!PMP_@}" "${!COMPOSE_@}" && docker compose "${@:2}"); }
pmp() { stack "$1" exec -T web pmp "${@:2}"; }
sql() { stack "$1" exec -T db psql -U pmp -d pmp -qAt -c "$2"; }
series() {
    stack "$1" exec -T iotdb bash -c \
        'start-cli.sh -h 127.0.0.1 -u root -pw "$PMP_IOTDB_PASSWORD" -e "$1"' _ "$2"
}
kept_series() {
    local found
    found=$(series test-one "SELECT v FROM root.kept.d") || true
    [[ $found == *42.5* ]] || fail "the series are gone: $found"
}
# A release must be refused, and say why.
refused() {
    local said
    ! said=$(at test-one ./pmpctl upgrade "${@:2}" 2>&1) || fail "it was accepted"
    [[ $said == *"$1"* ]] || fail "expected '$1' in: $said"
}
new_key() { openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$1" 2>/dev/null; }
sign() { openssl dgst -sha256 -sign "$1" -out "$2.sig" "$2"; }
expect() { [[ $2 == "$3" ]] || fail "$1: expected '$3', found '$2'"; }

cleanup() {
    local status=$? name
    for name in "${names[@]}"; do
        [[ -f $work/$name/.env ]] || continue
        ((status == 0)) || stack "$name" logs --tail 60 migrate web iotdb || true
        stack "$name" down --volumes --timeout 5 >/dev/null 2>&1 || true
    done
    docker image rm pmp:99.0.0 pmp:99.0.1 >/dev/null 2>&1 || true
    rm -rf "$work"
}
trap cleanup EXIT

new_key "$work/key.pem"
openssl pkey -in "$work/key.pem" -pubout -out "$work/release-key.pub"

# A later release: the same image with a migration more and another version number.
later() {
    local version=$1 body=$2 from
    from=$(tar -xOf "$bundle" --wildcards '*/VERSION')
    mkdir -p "$work/build" "$work/release"
    cat >"$work/build/9999_probe.py" <<PY
from alembic import op

revision, down_revision = "9999", "$(docker run --rm --entrypoint sh "pmp:$from" -c \
        'ls /app/migrations/versions' | sed -n 's/^\([0-9]\{4\}\)_.*/\1/p' | sort | tail -1)"
branch_labels = depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE upgrade_probe (id int)")
    $body
PY
    cat >"$work/build/Dockerfile" <<DOCKER
FROM pmp:$from
USER root
COPY --chmod=644 9999_probe.py /app/migrations/versions/
RUN sed -i 's/^Version: .*/Version: $version/' /opt/venv/lib/python3.12/site-packages/pmp-*.dist-info/METADATA
USER pmp
DOCKER
    docker build --quiet -t "pmp:$version" "$work/build"
    rm -rf "$work/release/pmp-$version"
    mkdir "$work/release/pmp-$version"
    tar -xf "$bundle" -C "$work/release/pmp-$version" --strip-components=1
    echo "$version" >"$work/release/pmp-$version/VERSION"
    cp "$work/release-key.pub" "$work/release/pmp-$version/"
    docker save "pmp:$version" | gzip -1 >"$work/release/pmp-$version/image.tar.gz"
    (cd "$work/release" && tar -cf "pmp-$version.tar" "pmp-$version" &&
        sha256sum "pmp-$version.tar" >"pmp-$version.tar.sha256" && rm -r "pmp-$version")
    sign "$work/key.pem" "$work/release/pmp-$version.tar"
}

say "Install two customers from the release"
port=28443
for name in "${names[@]}"; do
    mkdir "$work/$name"
    tar -xf "$bundle" -C "$work/$name" --strip-components=1
    cp "$work/release-key.pub" "$work/$name/"
    at "$name" ./pmpctl init --name "$name" --hostname localhost \
        --http-port "127.0.0.1:$((port - 363))" --https-port "127.0.0.1:$port"
    sed -i 's/^PMP_IOTDB_MEMORY=.*/PMP_IOTDB_MEMORY=1G/; s/^PMP_WEB_WORKERS=.*/PMP_WEB_WORKERS=1/
            s/^PMP_DB_SHARED_BUFFERS=.*/PMP_DB_SHARED_BUFFERS=64MB/' "$work/$name/.env"
    [[ $name != test-one ]] || sed -i "s|apache/iotdb:.*|$old_iotdb|" "$work/$name/compose.yaml"
    at "$name" ./pmpctl install
    curl --fail --silent --show-error --insecure --retry 10 --retry-delay 2 --retry-all-errors \
        "https://localhost:$port/healthz"
    expect "/metrics through the proxy" "$(curl --silent --insecure --output /dev/null \
        --write-out '%{http_code}' "https://localhost:$port/metrics")" 404
    port=$((port + 1000))
done
from=$(<"$work/test-one/VERSION")
expect "mode of .env" "$(stat -c %a "$work/test-one/.env")" 600

say "Web and worker have an account that owns nothing"
accounts="SELECT string_agg(DISTINCT usename, ',') FROM pg_stat_activity
    WHERE datname = 'pmp' AND pid <> pg_backend_pid()"
expect "accounts in use" "$(sql test-one "$accounts")" pmp_app
expect "tables it owns" "$(sql test-one "SELECT count(*) FROM pg_class
    WHERE relowner = 'pmp_app'::regrole")" 0
expect "the owner's password in web" \
    "$(stack test-one exec -T web env | grep -c "$(sed -n 's/^POSTGRES_PASSWORD=//p' \
        "$work/test-one/.env")" || true)" 0

say "The two know nothing of each other"
pmp test-one apikey create --name only-one --scope ingest >/dev/null
expect "keys of the first" "$(sql test-one 'SELECT count(*) FROM api_key')" 1
expect "keys of the second" "$(sql test-two 'SELECT count(*) FROM api_key')" 0
stack test-two stop

later 99.0.0 'raise RuntimeError("this release is broken")'
later 99.0.1 'pass'

say "A damaged release is refused"
cp "$work/release/pmp-99.0.1.tar" "$work/damaged.tar"
sed 's/pmp-99.0.1/damaged/' "$work/release/pmp-99.0.1.tar.sha256" >"$work/damaged.tar.sha256"
echo x >>"$work/damaged.tar"
refused "is damaged" "$work/damaged.tar"

say "A release without the vendor's signature is refused"
mv "$work/release/pmp-99.0.1.tar.sig" "$work/right.sig"
refused "is not signed" "$work/release/pmp-99.0.1.tar"
new_key "$work/other.pem"
sign "$work/other.pem" "$work/release/pmp-99.0.1.tar"
refused "is wrong" "$work/release/pmp-99.0.1.tar"
mv "$work/right.sig" "$work/release/pmp-99.0.1.tar.sig"
rm "$work/release/pmp-99.0.0.tar.sig"  # taken below as the customer's own build

say "A release that lacks a type of the database is refused, and nothing stops"
sql test-one "INSERT INTO asset_type (code, name) VALUES ('HOME_MADE', 'Not in the library')"
refused "cannot take over" "$work/release/pmp-99.0.1.tar"
expect "release" "$(pmp test-one --version | cut -d' ' -f2)" "$from"
expect "backups" "$(sql test-one 'SELECT count(*) FROM backup_run')" 0
sql test-one "DELETE FROM asset_type WHERE code = 'HOME_MADE'"

series test-one "INSERT INTO root.kept.d(timestamp, v) VALUES (1000, 42.5)" >/dev/null

say "An upgrade whose migration fails is taken back, and the newer IoTDB stays"
refused "99.0.0 does not run" "$work/release/pmp-99.0.0.tar" --unsigned-own-build
refused "did not finish" "$work/release/pmp-99.0.1.tar"
at test-one ./pmpctl rollback --yes
! grep -q "$old_iotdb" "$work/test-one/compose.yaml" || fail "the old IoTDB is back"
kept_series
expect "release" "$(pmp test-one --version | cut -d' ' -f2)" "$from"
expect "keys" "$(sql test-one 'SELECT count(*) FROM api_key')" 1

say "An upgrade that works keeps the data, and can be taken back too"
at test-one ./pmpctl upgrade "$work/release/pmp-99.0.1.tar"
expect "release" "$(pmp test-one --version | cut -d' ' -f2)" 99.0.1
expect "keys" "$(sql test-one 'SELECT count(*) FROM api_key')" 1
expect "the new table" "$(sql test-one "SELECT to_regclass('upgrade_probe')")" upgrade_probe
at test-one ./pmpctl rollback --yes
expect "release" "$(pmp test-one --version | cut -d' ' -f2)" "$from"
expect "keys" "$(sql test-one 'SELECT count(*) FROM api_key')" 1
expect "the new table" "$(sql test-one "SELECT to_regclass('upgrade_probe')")" ""
kept_series
expect "the second customer" "$(<"$work/test-two/VERSION")" "$from"

say "Passed"
