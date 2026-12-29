#!/usr/bin/env bash
# Start or stop real database servers for tests/test_live_databases.py.
#
#   bash ci/live-db.sh start   # writes runtime/build/live-db/env.sh
#   . runtime/build/live-db/env.sh && python3 -m unittest tests.test_live_databases -v
#   bash ci/live-db.sh stop
#
# Runs the vendors' official Docker images with host networking: PostgreSQL,
# MySQL, MariaDB, MongoDB and Redis. Each server requires TLS with a
# certificate from a CA generated for this run. The certificate names only
# "localhost", so connecting to 127.0.0.1 tests hostname verification, and a
# second, unrelated CA tests rejection of an untrusted certificate. Passwords
# are random per run and exist only in env.sh. Nothing here is a production
# configuration.
set -euo pipefail
cd "$(dirname "$0")/.."
dir="$PWD/runtime/build/live-db"
names=(vanta-pg vanta-mysql vanta-mariadb vanta-mongo vanta-redis)
PG_PORT=55432 MYSQL_PORT=53306 MARIADB_PORT=53307 MONGO_PORT=57017 REDIS_PORT=56379
# The images run their servers as uid 999 and refuse world-readable keys.
SERVER_UID=999

stop() {
  for n in "${names[@]}"; do docker rm -f "$n" >/dev/null 2>&1 || true; done
}

wait_for() {  # name, command...
  local name=$1; shift
  for _ in $(seq 1 90); do
    if "$@" >/dev/null 2>&1; then echo "$name ready"; return 0; fi
    sleep 2
  done
  echo "$name did not become ready" >&2
  docker logs --tail 40 "vanta-$name" >&2 || true
  return 1
}

start() {
  stop
  command -v docker >/dev/null || { echo "docker is required" >&2; exit 1; }
  mkdir -p "$dir"
  local certs="$dir/certs" password
  local sudo=""; [ "$(id -u)" -ne 0 ] && sudo="sudo"
  $sudo rm -rf "${certs:?}"; mkdir -p "$certs"
  password="$(openssl rand -hex 16)"

  # Trusted CA, and a server certificate valid for "localhost" only.
  # Extensions satisfy strict X.509 verification (Python 3.13 and later).
  local ca_ext=(-addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign"
                -addext "subjectKeyIdentifier=hash")
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=Vanta test CA" "${ca_ext[@]}" \
    -keyout "$certs/ca.key" -out "$certs/ca.crt" 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -subj "/CN=localhost" \
    -keyout "$certs/server.key" -out "$certs/server.csr" 2>/dev/null
  printf '%s\n' "subjectAltName=DNS:localhost" "extendedKeyUsage=serverAuth" \
    "keyUsage=critical,digitalSignature,keyEncipherment" "basicConstraints=critical,CA:FALSE" \
    "subjectKeyIdentifier=hash" "authorityKeyIdentifier=keyid" > "$certs/ext.cnf"
  openssl x509 -req -in "$certs/server.csr" -CA "$certs/ca.crt" -CAkey "$certs/ca.key" \
    -CAcreateserial -days 2 -extfile "$certs/ext.cnf" -out "$certs/server.crt" 2>/dev/null
  cat "$certs/server.key" "$certs/server.crt" > "$certs/server.pem"
  # An unrelated CA the clients must not accept.
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=Untrusted CA" "${ca_ext[@]}" \
    -keyout "$certs/rogue.key" -out "$certs/rogue.crt" 2>/dev/null

  # Server configuration files.
  cat > "$certs/mongo-init.js" <<EOF
db.getSiblingDB("vanta").createUser({user: "vanta", pwd: "$password",
  roles: [{role: "readWrite", db: "vanta"}]});
EOF
  # Redis: no default user; "vanta" may only GETRANGE and SET app:* keys.
  cat > "$certs/redis.conf" <<EOF
port 0
tls-port $REDIS_PORT
tls-cert-file /certs/server.crt
tls-key-file /certs/server.key
tls-ca-cert-file /certs/ca.crt
tls-auth-clients no
user default off
user vanta on >$password ~app:* +getrange +set +ping +hello +auth +client|setinfo
EOF
  $sudo chown -R "$SERVER_UID:$SERVER_UID" "$certs"
  $sudo chmod 600 "$certs"/*.key "$certs/server.pem"
  $sudo chmod 644 "$certs"/*.crt "$certs"/*.js "$certs"/*.conf

  local mount=(-v "$certs:/certs:ro")
  docker run -d --name vanta-pg --network host "${mount[@]}" \
    -e POSTGRES_USER=vanta -e POSTGRES_PASSWORD="$password" -e POSTGRES_DB=vanta \
    -e POSTGRES_INITDB_ARGS="--auth-host=scram-sha-256 --auth-local=scram-sha-256" \
    postgres:17 -c port=$PG_PORT -c ssl=on \
    -c ssl_cert_file=/certs/server.crt -c ssl_key_file=/certs/server.key >/dev/null
  docker run -d --name vanta-mysql --network host "${mount[@]}" \
    -e MYSQL_ROOT_PASSWORD="$password" -e MYSQL_DATABASE=vanta \
    -e MYSQL_USER=vanta -e MYSQL_PASSWORD="$password" \
    mysql:8.4 --port=$MYSQL_PORT --mysqlx=OFF --require-secure-transport=ON \
    --ssl-ca=/certs/ca.crt --ssl-cert=/certs/server.crt --ssl-key=/certs/server.key >/dev/null
  docker run -d --name vanta-mariadb --network host "${mount[@]}" \
    -e MARIADB_ROOT_PASSWORD="$password" -e MARIADB_DATABASE=vanta \
    -e MARIADB_USER=vanta -e MARIADB_PASSWORD="$password" \
    mariadb:11.4 --port=$MARIADB_PORT --require-secure-transport=ON \
    --ssl-ca=/certs/ca.crt --ssl-cert=/certs/server.crt --ssl-key=/certs/server.key >/dev/null
  docker run -d --name vanta-mongo --network host "${mount[@]}" \
    -v "$certs/mongo-init.js:/docker-entrypoint-initdb.d/init.js:ro" \
    -e MONGO_INITDB_ROOT_USERNAME=root -e MONGO_INITDB_ROOT_PASSWORD="$password" \
    mongo:8.0 --port $MONGO_PORT --tlsMode requireTLS \
    --tlsCertificateKeyFile /certs/server.pem --tlsCAFile /certs/ca.crt \
    --tlsAllowConnectionsWithoutCertificates >/dev/null
  docker run -d --name vanta-redis --network host "${mount[@]}" \
    redis:7.4 redis-server /certs/redis.conf >/dev/null

  wait_for pg docker exec -e PGPASSWORD="$password" vanta-pg \
    psql "host=localhost port=$PG_PORT dbname=vanta user=vanta sslmode=require" -c "SELECT 1"
  wait_for mysql docker exec vanta-mysql mysql -h127.0.0.1 -P$MYSQL_PORT -uvanta -p"$password" \
    --ssl-mode=REQUIRED -e "SELECT 1" vanta
  wait_for mariadb docker exec vanta-mariadb mariadb -h127.0.0.1 -P$MARIADB_PORT -uvanta -p"$password" \
    --ssl -e "SELECT 1" vanta
  wait_for mongo docker exec vanta-mongo mongosh --quiet --port $MONGO_PORT --tls \
    --tlsCAFile /certs/ca.crt --host localhost -u vanta -p "$password" \
    --authenticationDatabase vanta --eval "db.runCommand({ping: 1})"
  wait_for redis docker exec vanta-redis redis-cli --tls --cacert /certs/ca.crt -h localhost \
    -p $REDIS_PORT --user vanta --pass "$password" --no-auth-warning ping

  cat > "$dir/env.sh" <<EOF
export VANTA_LIVE_DB=1
export VANTA_LIVE_PASSWORD=$password
export VANTA_LIVE_CA=$certs/ca.crt
export VANTA_LIVE_ROGUE_CA=$certs/rogue.crt
export VANTA_LIVE_PG_PORT=$PG_PORT
export VANTA_LIVE_MYSQL_PORT=$MYSQL_PORT
export VANTA_LIVE_MARIADB_PORT=$MARIADB_PORT
export VANTA_LIVE_MONGO_PORT=$MONGO_PORT
export VANTA_LIVE_REDIS_PORT=$REDIS_PORT
EOF
  echo "wrote $dir/env.sh"
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  *) echo "usage: $0 start|stop" >&2; exit 2 ;;
esac
