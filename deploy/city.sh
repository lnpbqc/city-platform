#!/usr/bin/env bash
set -euo pipefail
action="${1:-status}"
if (($#)); then shift; fi
case "$action" in start|stop|restart|status|logs) ;; *) echo 'Usage: bash deploy/city.sh start|stop|restart|status|logs [tile oem building backend web]' >&2; exit 2;; esac
for component in "$@"; do
  case "$component" in tile|oem|building|backend|web) ;; *) echo "Unknown component: $component" >&2; exit 2;; esac
done
source "${CITY_DEPLOY_ENV:-$HOME/.config/city/deploy.env}"
case "$CITY_MANAGER" in systemd|supervisor) ;; *) echo 'Invalid CITY_MANAGER in deploy.env' >&2; exit 2;; esac
selected=("$@")
if ((${#selected[@]} == 0)); then selected=(tile oem building backend web); fi

invoke() {
  local operation="$1" component="$2" service="city-$2"
  if [[ "$CITY_MANAGER" == systemd ]]; then
    [[ "$component" != web ]] || service=caddy
    case "$operation" in
      status) sudo systemctl status "$service" --no-pager ;;
      logs) sudo journalctl -u "$service" -n 80 --no-pager ;;
      *) sudo systemctl "$operation" "$service" ;;
    esac
  else
    local config="$CITY_DEPLOY_DIR/supervisord.conf" state
    case "$operation" in
      logs) tail -n 80 "$CITY_DEPLOY_DIR/logs/$service.log" ;;
      start|stop)
        # Supervisor treats an already-running/stopped program as an error.
        state="$(supervisorctl -c "$config" status "$service" 2>&1)" || {
          [[ "$state" == "$service "* && "$state" != *ERROR* ]] || { echo "$state" >&2; return 1; }
        }
        if [[ "$operation" == start && "$state" == *' RUNNING '* ]]; then return; fi
        if [[ "$operation" == stop && ( "$state" == *' STOPPED '* || "$state" == *' EXITED '* || "$state" == *' FATAL '* ) ]]; then return; fi
        supervisorctl -c "$config" "$operation" "$service" ;;
      status) supervisorctl -c "$config" status "$service" ;;
    esac
  fi
}

run_order() {
  local operation="$1" component chosen
  shift
  for component in "$@"; do
    for chosen in "${selected[@]}"; do
      if [[ "$chosen" == "$component" ]]; then invoke "$operation" "$component"; break; fi
    done
  done
}
case "$action" in
  restart) run_order stop web backend building oem tile; run_order start tile oem building backend web ;;
  stop) run_order stop web backend building oem tile ;;
  status|logs)
    failed=0
    for component in "${selected[@]}"; do invoke "$action" "$component" || failed=1; done
    exit "$failed" ;;
  start) run_order start tile oem building backend web ;;
esac
