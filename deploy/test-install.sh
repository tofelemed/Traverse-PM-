#!/bin/bash
# The installation and upgrade procedure of deploy/README.md, end to end (`make test-install`):
# two customers on one host, an upgrade that is refused, one that fails and is taken back, and
# one that works. The later releases are made here from the image under test.
set -euo pipefail

bundle=$(readlink -f "${1:?usage: test-install.sh dist/pmp-<version>.tar}")
work=$(mktemp -d)
names=(test-one test-two)

# pmpctl must not take these; the docker compose commands below must not either.
export PMP_HTTPS_PORT=1 PMP_IMAGE=pmp:none COMPOSE_PROJECT_NAME=wrong

say() { printf '\n### %s\n' "$*"; }
fail() { printf 'FAILED: %s\n' "$*" >&2; exit 1; }
at() { (cd "$work/$1" && shift && "$@"); }
stack() { (cd "$work/$1" && unset "${!PMP_@}" "${!COMPOSE_@}" && docker compose "${@:2}"); }
pmp() { stack "$1" exec -T web pmp "${@:2}"; }
sql() { stack "$1" exec -T db psql -U pmp -d pmp -qAt -c "$2"; }
expect() { [[ $2 == "$3" ]] || fail "$1: expected '$3', found '$2'"; }

cleanup() {
    local status=$? name
    for name in "${names[@]}"; do
        [[ -f $work/$name/.env ]] || continue
        ((status == 0)) || stack "$name" logs --tail 60 web || true
        stack "$name" down --volumes --timeout 5 >/dev/null 2>&1 || true
    done
    docker image rm pmp:99.0.0 pmp:99.0.1 >/dev/null 2>&1 || true
    rm -rf "$work"
}
trap cleanup EXIT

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
    docker save "pmp:$version" | gzip -1 >"$work/release/pmp-$version/image.tar.gz"
    (cd "$work/release" && tar -cf "pmp-$version.tar" "pmp-$version" &&
        sha256sum "pmp-$version.tar" >"pmp-$version.tar.sha256" && rm -r "pmp-$version")
}

say "Install two customers from the release"
port=28443
for name in "${names[@]}"; do
    mkdir "$work/$name"
    tar -xf "$bundle" -C "$work/$name" --strip-components=1
    at "$name" ./pmpctl init --name "$name" --hostname localhost \
        --http-port "127.0.0.1:$((port - 363))" --https-port "127.0.0.1:$port"
    sed -i 's/^PMP_IOTDB_MEMORY=.*/PMP_IOTDB_MEMORY=1G/; s/^PMP_WEB_WORKERS=.*/PMP_WEB_WORKERS=1/
            s/^PMP_DB_SHARED_BUFFERS=.*/PMP_DB_SHARED_BUFFERS=64MB/' "$work/$name/.env"
    at "$name" ./pmpctl install
    curl --fail --silent --show-error --insecure --retry 10 --retry-delay 2 --retry-all-errors \
        "https://localhost:$port/healthz"
    port=$((port + 1000))
done
from=$(<"$work/test-one/VERSION")
expect "mode of .env" "$(stat -c %a "$work/test-one/.env")" 600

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
! at test-one ./pmpctl upgrade "$work/damaged.tar" || fail "a damaged release was accepted"

say "A release that lacks a type of the database is refused, and nothing stops"
sql test-one "INSERT INTO asset_type (code, name) VALUES ('HOME_MADE', 'Not in the library')"
! at test-one ./pmpctl upgrade "$work/release/pmp-99.0.1.tar" || fail "it was accepted"
expect "release" "$(pmp test-one --version | cut -d' ' -f2)" "$from"
expect "backups" "$(sql test-one 'SELECT count(*) FROM backup_run')" 0
sql test-one "DELETE FROM asset_type WHERE code = 'HOME_MADE'"

say "An upgrade whose migration fails is taken back"
! at test-one ./pmpctl upgrade "$work/release/pmp-99.0.0.tar" || fail "it was accepted"
! at test-one ./pmpctl upgrade "$work/release/pmp-99.0.1.tar" || fail "a half-done one goes on"
at test-one ./pmpctl rollback --yes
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
expect "the second customer" "$(<"$work/test-two/VERSION")" "$from"

say "Passed"
