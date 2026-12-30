#!/bin/bash
# Starts IoTDB in the production stack with two things its image does not offer as settings:
# a memory limit (by default it takes up to 80 % of the host) and a password for `root` other
# than the published default. The password is set once, when the data volume is new.
set -eu

password=${PMP_IOTDB_PASSWORD:?set PMP_IOTDB_PASSWORD in deploy/.env}
if [[ ! $password =~ ^[A-Za-z0-9_.-]{4,32}$ ]]; then
    echo "PMP_IOTDB_PASSWORD: 4 to 32 letters, digits, '_', '.' or '-'" >&2
    exit 1
fi

sed -i "s/^MEMORY_SIZE=.*/MEMORY_SIZE=${DATANODE_MEMORY:-4G}/" /iotdb/conf/datanode-env.sh
sed -i "s/^MEMORY_SIZE=.*/MEMORY_SIZE=${CONFIGNODE_MEMORY:-1G}/" /iotdb/conf/confignode-env.sh

signs_in() {
    curl --silent --max-time 5 --user "root:$password" -H 'Content-Type: application/json' \
        --data '{"sql":"show version"}' http://127.0.0.1:18080/rest/v2/query | grep -q '"1\.'
}

# Through IoTDB's own client: the REST service goes on accepting a password it has seen
# (cache_expire_in_seconds, 8 hours), so the default one must never be sent to it.
set_password() {
    until curl --silent --max-time 5 --output /dev/null http://127.0.0.1:18080/ping; do sleep 1; done
    for _ in $(seq 20); do
        if signs_in; then return; fi
        start-cli.sh -h 127.0.0.1 -u root -pw root \
            -e "alter user root set password '$password'" >/dev/null 2>&1 || true
        sleep 1
    done
    echo "Cannot sign in as root: was the volume made with another PMP_IOTDB_PASSWORD?" >&2
}

set_password &
exec entrypoint.sh all
