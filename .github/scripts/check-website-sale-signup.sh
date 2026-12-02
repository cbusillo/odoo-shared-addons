#!/usr/bin/env bash
set -euo pipefail

export PGHOST=database PGUSER=odoo PGDATABASE=house_signup

odoo=(
  odoo-bin
  --db_host="$PGHOST"
  --db_user="$PGUSER"
  --database="$PGDATABASE"
  --db-filter="^$PGDATABASE$"
  --data-dir=/tmp/house-signup
  --without-demo
  --workers=0
  --max-cron-threads=0
)

for _ in {1..30}; do
  if pg_isready --quiet --dbname=postgres; then
    break
  fi
  sleep 1
done
pg_isready --dbname=postgres

require_installed_addons() {
  local expected="$1" installed
  installed=$(psql -XAt --no-password --set=ON_ERROR_STOP=1 --command "
    SELECT string_agg(name, ', ' ORDER BY name)
    FROM ir_module_module
    WHERE state = 'installed' AND name IN ('house_standard', 'website_sale')")
  if [[ "$installed" != "$expected" ]]; then
    printf 'Expected installed addons [%s], found [%s].\n' "$expected" "$installed" >&2
    exit 1
  fi
}

"${odoo[@]}" --no-http --stop-after-init --init=house_standard
require_installed_addons house_standard
"${odoo[@]}" --no-http --stop-after-init --init=website_sale
require_installed_addons 'house_standard, website_sale'
"${odoo[@]}" --http-interface=127.0.0.1 --http-port=8069 &
server_pid=$!
trap 'kill "$server_pid" 2>/dev/null || true; wait "$server_pid" 2>/dev/null || true' EXIT

login_status=$(curl --silent --show-error --retry 20 --retry-delay 1 --retry-connrefused \
  --max-time 30 --output /dev/null --write-out '%{http_code}' http://127.0.0.1:8069/web/login)
if [[ "$login_status" != 200 ]]; then
  printf 'Fixture login returned HTTP %s (expected 200).\n' "$login_status" >&2
  exit 1
fi

signup_status=$(curl --silent --show-error --max-time 30 --output /dev/null \
  --write-out '%{http_code}' http://127.0.0.1:8069/web/signup)
printf 'Late Website Sale install: /web/signup returned HTTP %s (expected 404).\n' "$signup_status"
[[ "$signup_status" == 404 ]]
