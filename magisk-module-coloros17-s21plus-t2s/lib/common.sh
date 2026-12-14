#!/system/bin/sh
# common.sh - Shared logging, input-device lookup, and process-tree helpers.

LOGFILE="${LOGFILE:-/data/local/tmp/coloros_s21plus_fix.log}"
TSP_EN="/sys/class/sec/tsp/input/enabled"
TSP_CMD="/sys/class/sec/tsp/cmd"
TSP_SCRUB="/sys/class/sec/tsp/scrub_pos"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [$1] $2" >> "$LOGFILE"
}

# Zero-fork logger for hot wake/sleep/DT2W loops.
log_fast() {
    _up="0"
    read -r _up _ < /proc/uptime 2>/dev/null || _up="0"
    echo "[up=${_up}s] [$1] $2" >> "$LOGFILE"
}

kill_children_tree() {
    local _parent _sig _line _cpid
    _parent="$1"
    _sig="${2:-TERM}"
    case "$_parent" in
        ""|*[!0-9]*) return 0 ;;
    esac
    for _line in $(grep "^PPid:[ 	]*${_parent}\$" /proc/[0-9]*/status /dev/null 2>/dev/null); do
        case "$_line" in
            /proc/*/status:*)
                _cpid="${_line#/proc/}"
                _cpid="${_cpid%%/status:*}"
                case "$_cpid" in
                    ""|*[!0-9]*) continue ;;
                esac
                if [ "$_cpid" != "$_parent" ] && [ "$_cpid" != "$$" ] && [ "$_cpid" -gt 1 ]; then
                    kill_proc_tree "$_cpid" "$_sig"
                fi
                ;;
        esac
    done
    if command -v pkill >/dev/null 2>&1; then
        pkill "-$_sig" -P "$_parent" 2>/dev/null
    fi
}

kill_proc_tree() {
    local _target _sig
    _target="$1"
    _sig="${2:-TERM}"
    case "$_target" in
        ""|*[!0-9]*) return 0 ;;
    esac
    [ "$_target" = "$$" ] && return 0
    kill_children_tree "$_target" "$_sig"
    kill "-$_sig" "$_target" 2>/dev/null
}

stop_watcher() {
    local _pidfile _oldpid _wait
    _pidfile="$1"
    [ -f "$_pidfile" ] || return 0
    read -r _oldpid < "$_pidfile" 2>/dev/null || _oldpid=""
    case "$_oldpid" in
        ""|*[!0-9]*)
            rm -f "$_pidfile"
            return 0
            ;;
    esac
    if [ "$_oldpid" != "$$" ] && [ -d "/proc/$_oldpid" ]; then
        kill_proc_tree "$_oldpid" TERM
        _wait=0
        while [ -d "/proc/$_oldpid" ] && [ "$_wait" -lt 3 ]; do
            sleep 1
            _wait=$((_wait + 1))
        done
        if [ -d "/proc/$_oldpid" ]; then
            kill_proc_tree "$_oldpid" KILL
        fi
    fi
    rm -f "$_pidfile"
}

find_input_dev() {
    local _target _fallback _name_file _dev_name _ev_dir _ev_node
    _target="$1"
    _fallback="${2:-}"
    for _name_file in /sys/class/input/event*/device/name; do
        [ -r "$_name_file" ] || continue
        read -r _dev_name < "$_name_file" 2>/dev/null || continue
        if [ "$_dev_name" = "$_target" ]; then
            _ev_dir="${_name_file%/device/name}"
            _ev_node="/dev/input/${_ev_dir##*/}"
            if [ -c "$_ev_node" ]; then
                printf '%s' "$_ev_node"
                return 0
            fi
        fi
    done
    if [ -n "$_fallback" ] && [ -c "$_fallback" ]; then
        printf '%s' "$_fallback"
    fi
}
