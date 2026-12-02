#!/usr/bin/env bash
set -euo pipefail

addons_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
odoo=(
  /odoo/odoo-bin
  --db_host=database
  --db_user=odoo
  --database=house_signup
  --db-filter='^house_signup$'
  --addons-path="$addons_root,/opt/extra_addons,/opt/launchplane/addons,/odoo/addons,/odoo/odoo/addons"
  --data-dir=/tmp/house-signup
  --without-demo
  --workers=0
  --max-cron-threads=0
)

for _ in {1..30}; do
  if pg_isready --quiet --host=database --username=odoo; then
    break
  fi
  sleep 1
done
pg_isready --host=database --username=odoo

"${odoo[@]}" --no-http --stop-after-init --init=house_standard
"${odoo[@]}" --no-http --stop-after-init --init=website_sale
"${odoo[@]}" --http-interface=127.0.0.1 --http-port=8069 &
server_pid=$!
trap 'kill "$server_pid" 2>/dev/null || true; wait "$server_pid" 2>/dev/null || true' EXIT

login_status=$(curl --silent --show-error --retry 20 --retry-delay 1 --retry-connrefused \
  --max-time 30 --output /dev/null --write-out '%{http_code}' http://127.0.0.1:8069/web/login)
if [[ "$login_status" != 200 ]]; then
  printf 'Fixture login returned HTTP %s; expected 200.\n' "$login_status" >&2
  exit 1
fi

signup_status=$(curl --silent --show-error --max-time 30 --output /dev/null \
  --write-out '%{http_code}' http://127.0.0.1:8069/web/signup)
printf 'Late Website Sale install: /web/signup returned HTTP %s; expected 404.\n' "$signup_status"
[[ "$signup_status" == 404 ]]
