#!/system/bin/sh
# tsp_power_daemon.sh - Single-instance TSP LPM early-wake sync & zero-fork DT2W getevent daemon.

start_tsp_lpm_watcher() {
    local _pidfile _pid
    _pidfile="/dev/coloros_t2s_tsp_lpm.pid"
    [ -w "$TSP_EN" ] || return 0

    stop_watcher "$_pidfile"

    if dumpsys display 2>/dev/null | grep -m1 'mActualState=' | grep -qE 'OFF|DOZE'; then
        [ -w "$TSP_CMD" ] && echo "aot_enable,1" > "$TSP_CMD" 2>/dev/null
        echo 0 > "$TSP_EN" 2>/dev/null
    else
        echo 1 > "$TSP_EN" 2>/dev/null
    fi

    (
        _selfpid=""
        if read -r _selfpid _ < /proc/self/stat 2>/dev/null; then
            case "$_selfpid" in
                ""|*[!0-9]*) _selfpid="" ;;
            esac
        fi
        trap '
            trap - TERM INT
            [ -n "$_selfpid" ] && [ "$_selfpid" != "$$" ] && kill_children_tree "$_selfpid" TERM
            exit 0
        ' TERM INT
        while true; do
            logcat -b system -v raw -T 1 -s PowerManagerService:I InputManager:I OplusDisplayState:D DisplayDeviceRepository:I *:S 2>/dev/null | while IFS= read -r line; do
                case "$line" in
                    *"displayInteractive:true"*|*"Waking up from "*|*"setScreenState = true"*|*'Display device changed state: "Built-in Screen", ON'*)
                        echo 1 > /dev/t2s_als_wake 2>/dev/null || true
                        read -r cur_en < "$TSP_EN" 2>/dev/null || cur_en=""
                        if [ "$cur_en" != "1" ]; then
                            echo 1 > "$TSP_EN" 2>/dev/null
                            log_fast "tsp-lpm" "Early wake/ON -> TSP enabled=1"
                        fi
                        ;;
                    *'Display device changed state: "Built-in Screen", OFF'*|*'Display device changed state: "Built-in Screen", DOZE'*)
                        /data/adb/magisk/busybox usleep 20000 2>/dev/null || usleep 20000 2>/dev/null || true
                        read -r cur_en < "$TSP_EN" 2>/dev/null || cur_en=""
                        if [ "$cur_en" != "0" ]; then
                            [ -w "$TSP_CMD" ] && echo "aot_enable,1" > "$TSP_CMD" 2>/dev/null
                            echo 0 > "$TSP_EN" 2>/dev/null
                            log_fast "tsp-lpm" "OFF/DOZE -> TSP enabled=0 (LPM/DT2W)"
                        fi
                        ;;
                esac
            done
            sleep 2
        done
    ) </dev/null >/dev/null 2>&1 &
    _pid=$!
    echo "$_pid" > "$_pidfile"
    log "service" "Started event-driven TSP LPM watcher (PowerManagerService early-wake, pid=$_pid)"
}

start_dt2w_daemon() {
    local _pidfile _tsp_dev _pid
    _pidfile="/dev/coloros_t2s_dt2w.pid"
    _tsp_dev="$(find_input_dev "sec_touchscreen" "/dev/input/event8")"

    stop_watcher "$_pidfile"
    if [ -z "$_tsp_dev" ] || [ ! -c "$_tsp_dev" ] || [ ! -r "$TSP_EN" ] || [ ! -r "$TSP_SCRUB" ]; then
        log "service" "Skipped DT2W getevent listener (TSP_DEV=${_tsp_dev:-none})"
        return 0
    fi

    (
        _selfpid=""
        if read -r _selfpid _ < /proc/self/stat 2>/dev/null; then
            case "$_selfpid" in
                ""|*[!0-9]*) _selfpid="" ;;
            esac
        fi
        trap '
            trap - TERM INT
            [ -n "$_selfpid" ] && [ "$_selfpid" != "$$" ] && kill_children_tree "$_selfpid" TERM
            exit 0
        ' TERM INT
        last_wake=0
        while true; do
            getevent "$_tsp_dev" 2>/dev/null | while IFS= read -r line; do
                case "$line" in
                    "0001 01c7 00000001"*|*" 0001 01c7 00000001"*|*EV_KEY*01c7*DOWN*)
                        read -r cur_en < "$TSP_EN" 2>/dev/null || cur_en=""
                        [ "$cur_en" = "0" ] || continue
                        read -r scrub < "$TSP_SCRUB" 2>/dev/null || scrub=""
                        scrub="${scrub#"${scrub%%[! 	]*}"}"
                        case "$scrub" in
                            "11 "*|"11	"*|11)
                                if read -r up _ < /proc/uptime 2>/dev/null; then
                                    now="${up%%.*}"
                                else
                                    now=0
                                fi
                                case "$now" in
                                    ""|*[!0-9]*) now=0 ;;
                                esac
                                if [ "$last_wake" -eq 0 ] || [ $((now - last_wake)) -ge 1 ]; then
                                    last_wake="$now"
                                    echo 1 > "$TSP_EN" 2>/dev/null
                                    if [ -x /system/bin/cmd ]; then
                                        /system/bin/cmd input keyevent 224 >/dev/null 2>&1 &
                                    else
                                        /system/bin/input keyevent 224 >/dev/null 2>&1 &
                                    fi
                                    log_fast "dt2w" "scrub_pos='$scrub' -> TSP=1 + keyevent 224"
                                fi
                                ;;
                            "225 "*|"225	"*|225)
                                # SCAN UNBLOCK on LPM enter/exit -> ignore
                                ;;
                        esac
                        ;;
                esac
            done
            sleep 2
        done
    ) </dev/null >/dev/null 2>&1 &
    _pid=$!
    echo "$_pid" > "$_pidfile"
    log "service" "Started single-instance DT2W getevent listener on $_tsp_dev (pid=$_pid)"
}

start_usb_debug_nocharge_watcher() {
    local _pidfile _pid
    local _slate="/sys/class/power_supply/battery/batt_slate_mode"
    local _usb_state="/sys/class/android_usb/android0/state"
    _pidfile="/dev/coloros_t2s_usb_nocharge.pid"

    [ -w "$_slate" ] && [ -r "$_usb_state" ] || return 0
    stop_watcher "$_pidfile"

    (
        _last_mode=""
        while true; do
            read -r _st < "$_usb_state" 2>/dev/null || _st=""
            _want="0"
            if [ "$_st" = "CONFIGURED" ]; then
                _usb_cfg="$(getprop sys.usb.state 2>/dev/null)"
                case ",$_usb_cfg," in
                    *,adb,*) _want="1" ;;
                esac
            fi
            read -r _cur < "$_slate" 2>/dev/null || _cur=""
            if [ "$_cur" != "$_want" ]; then
                echo "$_want" > "$_slate" 2>/dev/null
                if [ "$_last_mode" != "$_want" ]; then
                    log_fast "usb-nocharge" "USB state=$_st cfg=${_usb_cfg:-none} -> batt_slate_mode=$_want"
                    _last_mode="$_want"
                fi
            fi
            if [ "$_st" = "CONFIGURED" ]; then
                sleep 3
            else
                sleep 10
            fi
        done
    ) </dev/null >/dev/null 2>&1 &
    _pid=$!
    echo "$_pid" > "$_pidfile"
    log "service" "Started persistent USB-debug no-charge watcher (batt_slate_mode=1 on ADB host, pid=$_pid)"
}
