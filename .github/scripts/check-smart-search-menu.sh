#!/usr/bin/env bash
set -euo pipefail

export PGHOST=database PGUSER=odoo

for _ in {1..30}; do
  if pg_isready --quiet --dbname=postgres; then
    break
  fi
  sleep 1
done
pg_isready --dbname=postgres

install_addon() {
  odoo-bin --db_host="$PGHOST" --db_user="$PGUSER" --database="$1" \
    --data-dir=/tmp/smart-search-menu --without-demo --workers=0 --max-cron-threads=0 \
    --no-http --stop-after-init --init="$2"
}

check_query() {
  local database="$1" expected="$2" query="$3" actual
  actual=$(psql -XAt --no-password --set=ON_ERROR_STOP=1 --dbname="$database" --command "$query")
  if [[ "$actual" != "$expected" ]]; then
    printf '%s expected [%s], found [%s] for %s\n' "$database" "$expected" "$actual" "$query" >&2
    exit 1
  fi
}

bridge_state="SELECT state FROM ir_module_module WHERE name = 'house_standard_smart_searches'"
install_addon smart_search_house_only house_standard
check_query smart_search_house_only uninstalled "$bridge_state"
check_query smart_search_house_only uninstalled \
  "SELECT state FROM ir_module_module WHERE name = 'base_name_search_improved'"

install_addon smart_search_oca_only base_name_search_improved
check_query smart_search_oca_only uninstalled "$bridge_state"
check_query smart_search_oca_only uninstalled \
  "SELECT state FROM ir_module_module WHERE name = 'house_standard'"

install_addon smart_search_house_only base_name_search_improved
check_query smart_search_house_only installed "$bridge_state"
check_query smart_search_house_only 1 "
  SELECT count(*)
  FROM ir_model_data AS menu_xmlid
  JOIN ir_ui_menu AS menu ON menu.id = menu_xmlid.res_id
  JOIN ir_model_data AS parent_xmlid ON parent_xmlid.res_id = menu.parent_id
  WHERE menu_xmlid.module = 'base_name_search_improved'
    AND menu_xmlid.name = 'menu_improved_name_search'
    AND menu_xmlid.model = 'ir.ui.menu'
    AND parent_xmlid.module = 'base'
    AND parent_xmlid.name = 'menu_custom'
    AND parent_xmlid.model = 'ir.ui.menu'"
printf 'Smart Searches bridge installed only with both dependencies and moved the existing menu.\n'
