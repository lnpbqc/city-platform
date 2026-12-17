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

supervisor_command() {
  local seconds="$1" config="$2" operation="$3" service="$4" result=0
  timeout --kill-after=2s "${seconds}s" supervisorctl -c "$config" "$operation" "$service" || result=$?
  if ((result == 124 || result == 137)); then
    printf 'Supervisor timed out after %ss: %s %s\n' "$seconds" "$operation" "$service" >&2
  fi
  return "$result"
}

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
    local config="$CITY_DEPLOY_DIR/supervisord.conf" state state_result=0 seconds=30
    case "$operation" in
      logs) tail -n 80 "$CITY_DEPLOY_DIR/logs/$service.log" ;;
      start|stop)
        printf '[city] %s %s\n' "$operation" "$service" >&2
        # Supervisor treats an already-running/stopped program as an error.
        state="$(supervisor_command 5 "$config" status "$service" 2>&1)" || state_result=$?
        if ((state_result == 124 || state_result == 137)) ||
          { ((state_result != 0)) && [[ "$state" != "$service "* || "$state" == *ERROR* ]]; }; then
          printf '%s\n' "$state" >&2
          return "$state_result"
        fi
        if [[ "$operation" == start && "$state" == *' RUNNING '* ]]; then return; fi
        if [[ "$operation" == stop && ( "$state" == *' STOPPED '* || "$state" == *' EXITED '* || "$state" == *' FATAL '* ) ]]; then return; fi
        if [[ "$operation" == stop ]]; then
          seconds=135
          if [[ "$component" == building ]]; then seconds=45; fi
        fi
        supervisor_command "$seconds" "$config" "$operation" "$service" ;;
      status) supervisor_command 5 "$config" status "$service" ;;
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
