#!/bin/bash
# Starts IoTDB in the production stack with two things its image does not offer as settings:
# a memory limit (by default it takes up to 80 % of the host) and a password for `root` other
# than the published default. The password is set once, when the data volume is new.
set -eu

password=${PMP_IOTDB_PASSWORD:?set PMP_IOTDB_PASSWORD in deploy/.env}
if [[ ! $password =~ ^[A-Za-z0-9_-]{4,32}$ ]]; then
    echo "PMP_IOTDB_PASSWORD: 4 to 32 letters, digits, '_' or '-'" >&2
    exit 1
fi

sed -i "s/^MEMORY_SIZE=.*/MEMORY_SIZE=${DATANODE_MEMORY:-4G}/" /iotdb/conf/datanode-env.sh
sed -i "s/^MEMORY_SIZE=.*/MEMORY_SIZE=${CONFIGNODE_MEMORY:-1G}/" /iotdb/conf/confignode-env.sh

# The password goes through standard input, here and below: every user of the host can read the
# arguments of a running program.
signs_in() {
    printf 'user = "root:%s"' "$password" |
        curl --silent --max-time 5 --config - -H 'Content-Type: application/json' \
            --data '{"sql":"show version"}' http://127.0.0.1:18080/rest/v2/query | grep -q '"1\.'
}

# Through IoTDB's own client: the REST service goes on accepting a password it has seen
# (cache_expire_in_seconds, 8 hours), so the default one must never be sent to it.
set_password() {
    until curl --silent --max-time 5 --output /dev/null http://127.0.0.1:18080/ping; do sleep 1; done
    for _ in $(seq 20); do
        if signs_in; then return; fi
        printf "alter user root set password '%s';\nexit;\n" "$password" |
            start-cli.sh -h 127.0.0.1 -u root -pw root >/dev/null 2>&1 || true
        rm -f /root/.iotdb_history*  # the client keeps what it was given
        sleep 1
    done
    echo "Cannot sign in as root: was the volume made with another PMP_IOTDB_PASSWORD?" >&2
}

set_password &
exec entrypoint.sh all
