#!/system/bin/sh
# action.sh - Magisk Action menu (Vol- / Vol+) for ColorOS S21+ (t2s) boot & up_param controls.

MODDIR="${0%/*}"
CFG_PROP="/data/adb/coloros_t2s_config.prop"
BACKUP_DIR="/data/adb/coloros_t2s_backup"
BACKUP_BIN="$BACKUP_DIR/up_param_stock.bin"
BACKUP_SHA="$BACKUP_DIR/up_param_stock.bin.sha256"
UP_PARAM_DEV="/dev/block/by-name/up_param"
UP_PARAM_SIZE=8388608
BLACK_DIR="$MODDIR/assets/up_param_black"
COLOROS_DIR="$MODDIR/assets/up_param_coloros"
BB="/data/adb/magisk/busybox"
TIMEOUT_SEC=15

if [ -f "$MODDIR/lib/common.sh" ]; then
    . "$MODDIR/lib/common.sh"
fi

if [ -x "$BB" ]; then
    bb_tar() { "$BB" tar "$@"; }
    bb_dd() { "$BB" dd "$@"; }
    bb_sha256() { "$BB" sha256sum "$@"; }
    bb_usleep() { "$BB" usleep "$@"; }
    bb_awk() { "$BB" awk "$@"; }
    bb_mkfifo() { "$BB" mkfifo "$@"; }
else
    bb_tar() { tar "$@"; }
    bb_dd() { dd "$@"; }
    bb_sha256() { sha256sum "$@"; }
    bb_usleep() { sleep 0.2; }
    bb_awk() { awk "$@"; }
    bb_mkfifo() { mkfifo "$@"; }
fi

file_size_bytes() {
    wc -c < "$1" 2>/dev/null | tr -d ' \t\r\n'
}

file_sha256() {
    bb_sha256 "$1" 2>/dev/null | bb_awk '{print $1}'
}

dev_sha256_8m() {
    bb_dd if="$1" bs=1048576 count=8 2>/dev/null | bb_sha256 | bb_awk '{print $1}'
}

detect_gpio_keys() {
    local _dev=""
    if command -v find_input_dev >/dev/null 2>&1; then
        _dev="$(find_input_dev "gpio_keys" "/dev/input/event0")"
    fi
    if [ -z "$_dev" ] && [ -r /proc/bus/input/devices ]; then
        _dev="$(bb_awk '
            /^N: Name="gpio_keys"/ { found=1; next }
            found && /^H: Handlers=/ {
                for (i = 1; i <= NF; i++) {
                    if ($i ~ /^event[0-9]+$/) {
                        print "/dev/input/" $i
                        exit
                    }
                }
            }
            found && /^$/ { found=0 }
        ' /proc/bus/input/devices 2>/dev/null)"
    fi
    [ -n "$_dev" ] && [ -c "$_dev" ] || _dev="/dev/input/event0"
    printf '%s' "$_dev"
}

read_vol_key() {
    local _dev="$1"
    local _sec="${2:-15}"
    local _fifo="/dev/.t2s_action_fifo_$$"
    local _ge_pid="" _wd_pid="" _key="TIMEOUT" _line=""

    rm -f "$_fifo"
    if ! bb_mkfifo "$_fifo" 2>/dev/null; then
        printf 'TIMEOUT'
        return 1
    fi

    getevent -l "$_dev" > "$_fifo" 2>/dev/null &
    _ge_pid=$!
    (
        sleep "$_sec"
        kill "$_ge_pid" 2>/dev/null
    ) </dev/null >/dev/null 2>&1 &
    _wd_pid=$!

    while IFS= read -r _line; do
        case "$_line" in
            *KEY_VOLUMEDOWN*DOWN*)
                _key="DOWN"
                break
                ;;
            *KEY_VOLUMEUP*DOWN*)
                _key="UP"
                break
                ;;
        esac
    done < "$_fifo"

    kill "$_ge_pid" "$_wd_pid" 2>/dev/null || true
    wait "$_ge_pid" 2>/dev/null || true
    wait "$_wd_pid" 2>/dev/null || true
    rm -f "$_fifo"
    bb_usleep 150000 2>/dev/null || true
    printf '%s' "$_key"
}

load_config() {
    NOBOOTANIM="1"
    USAP_POOL="1"
    if [ -f "$CFG_PROP" ]; then
        while IFS='=' read -r _k _v || [ -n "$_k" ]; do
            _k="${_k%%#*}"
            _k="$(printf '%s' "$_k" | tr -d ' \t\r')"
            _v="$(printf '%s' "$_v" | tr -d ' \t\r')"
            case "$_k" in
                NOBOOTANIM) [ -n "$_v" ] && NOBOOTANIM="$_v" ;;
                USAP_POOL)  [ -n "$_v" ] && USAP_POOL="$_v" ;;
            esac
        done < "$CFG_PROP"
    fi
}

save_config() {
    local _tmp="${CFG_PROP}.tmp.$$"
    mkdir -p /data/adb
    cat <<EOF > "$_tmp"
NOBOOTANIM=$NOBOOTANIM
USAP_POOL=$USAP_POOL
EOF
    chmod 0644 "$_tmp"
    mv -f "$_tmp" "$CFG_PROP"
    if command -v resetprop >/dev/null 2>&1; then
        if [ "$NOBOOTANIM" = "1" ]; then
            resetprop -n debug.sf.nobootanimation 1 2>/dev/null || true
        else
            resetprop -n debug.sf.nobootanimation 0 2>/dev/null || true
        fi
        if [ "$USAP_POOL" = "1" ]; then
            resetprop -n dalvik.vm.usap_pool_enabled true 2>/dev/null || true
            resetprop -n persist.sys.usap_pool_enabled true 2>/dev/null || true
        else
            resetprop -n dalvik.vm.usap_pool_enabled false 2>/dev/null || true
            resetprop -n persist.sys.usap_pool_enabled false 2>/dev/null || true
        fi
    fi
}

get_up_param_state() {
    if [ ! -e "$UP_PARAM_DEV" ]; then
        printf 'UNAVAILABLE'
        return 0
    fi
    if [ -f "$BACKUP_BIN" ] && [ -f "$BACKUP_SHA" ]; then
        local _stock_sha _live_sha
        _stock_sha="$(bb_awk '{print $1; exit}' "$BACKUP_SHA" 2>/dev/null)"
        _live_sha="$(dev_sha256_8m "$UP_PARAM_DEV")"
        if [ -n "$_stock_sha" ] && [ "$_live_sha" = "$_stock_sha" ]; then
            printf 'STOCK'
            return 0
        fi
    fi
    local _logo_sz _coloros_sz _black_sz
    _logo_sz="$(bb_tar -tvf "$UP_PARAM_DEV" 2>/dev/null | bb_awk '$NF=="logo.jpg" {print $3; exit}')"
    _coloros_sz=""
    _black_sz=""
    [ -f "$COLOROS_DIR/logo.jpg" ] && _coloros_sz="$(file_size_bytes "$COLOROS_DIR/logo.jpg")"
    [ -f "$BLACK_DIR/logo.jpg" ] && _black_sz="$(file_size_bytes "$BLACK_DIR/logo.jpg")"
    if [ -n "$_coloros_sz" ] && [ "$_logo_sz" = "$_coloros_sz" ]; then
        printf 'COLOROS'
    elif [ -n "$_black_sz" ] && [ "$_logo_sz" = "$_black_sz" ]; then
        printf 'BLACK'
    else
        printf 'STOCK'
    fi
}

ensure_up_param_backup() {
    if [ ! -e "$UP_PARAM_DEV" ]; then
        echo "! Khong tim thay $UP_PARAM_DEV"
        return 1
    fi
    mkdir -p "$BACKUP_DIR"
    chmod 0700 "$BACKUP_DIR"

    if [ ! -f "$BACKUP_BIN" ] || [ ! -f "$BACKUP_SHA" ]; then
        echo "- Dang sao luu up_param goc lan dau..."
        local _tmp_bin="${BACKUP_BIN}.tmp.$$"
        local _tmp_sha="${BACKUP_SHA}.tmp.$$"
        rm -f "$_tmp_bin" "$_tmp_sha"
        bb_dd if="$UP_PARAM_DEV" of="$_tmp_bin" bs=1048576 count=8 2>/dev/null
        local _sz
        _sz="$(file_size_bytes "$_tmp_bin")"
        if [ "$_sz" != "$UP_PARAM_SIZE" ]; then
            echo "! Loi backup: kich thuoc $_sz != $UP_PARAM_SIZE bytes"
            rm -f "$_tmp_bin"
            return 1
        fi
        if ! bb_tar -tf "$_tmp_bin" >/dev/null 2>&1; then
            echo "! Loi backup: tar khong hop le"
            rm -f "$_tmp_bin"
            return 1
        fi
        local _sha
        _sha="$(file_sha256 "$_tmp_bin")"
        if [ -z "$_sha" ]; then
            echo "! Loi backup: khong tinh duoc SHA-256"
            rm -f "$_tmp_bin"
            return 1
        fi
        printf '%s  up_param_stock.bin\n' "$_sha" > "$_tmp_sha"
        sync
        chmod 0600 "$_tmp_bin" "$_tmp_sha"
        mv -f "$_tmp_bin" "$BACKUP_BIN"
        mv -f "$_tmp_sha" "$BACKUP_SHA"
        echo "  + Backup OK: $BACKUP_BIN (8 MiB, SHA-256: $_sha)"
    fi

    local _saved_sz _saved_sha _actual_sha
    _saved_sz="$(file_size_bytes "$BACKUP_BIN")"
    _saved_sha="$(bb_awk '{print $1; exit}' "$BACKUP_SHA" 2>/dev/null)"
    _actual_sha="$(file_sha256 "$BACKUP_BIN")"
    if [ "$_saved_sz" != "$UP_PARAM_SIZE" ] || [ -z "$_saved_sha" ] || [ "$_actual_sha" != "$_saved_sha" ]; then
        echo "! CANH BAO: Backup up_param_stock.bin khong khop SHA-256 hoac sai kich thuoc!"
        echo "  Expected: $_saved_sha ($_saved_sz bytes)"
        echo "  Actual  : $_actual_sha"
        return 1
    fi
    return 0
}

confirm_second_vol_up() {
    local _dev="$1"
    local _prompt="$2"
    echo ""
    echo "$_prompt"
    echo "-> Nhan [Vol+] trong ${TIMEOUT_SEC}s de XAC NHAN ghi, hoac [Vol-] / cho de HUY."
    local _ans
    _ans="$(read_vol_key "$_dev" "$TIMEOUT_SEC")"
    if [ "$_ans" = "UP" ]; then
        return 0
    fi
    echo "- Da huy thao tac ($_ans)."
    return 1
}

apply_up_param_variant() {
    local _dev="$1"
    local _variant="$2"  # COLOROS or BLACK
    ensure_up_param_backup || return 1

    local _logo_src="$BLACK_DIR/logo.jpg"
    local _title="An toan bo logo & canh bao unlock (man den)"
    if [ "$_variant" = "COLOROS" ]; then
        _logo_src="$COLOROS_DIR/logo.jpg"
        _title="Dat Splash ColorOS + an canh bao unlock"
    fi

    if [ ! -f "$_logo_src" ]; then
        echo "! Thieu file logo nguon: $_logo_src"
        return 1
    fi
    for _img in svb_orange.jpg booting_warning.jpg warning_svb.jpg; do
        if [ ! -f "$BLACK_DIR/$_img" ]; then
            echo "! Thieu file anh den mau: $BLACK_DIR/$_img"
            return 1
        fi
    done

    local _work="/dev/.t2s_upparam_$$"
    local _ext="$_work/extract"
    local _tar="$_work/up_param_mod.tar"
    local _img_out="$_work/up_param_mod.bin"
    rm -rf "$_work"
    mkdir -p "$_ext"

    if ! bb_tar -xf "$BACKUP_BIN" -C "$_ext" 2>/dev/null; then
        echo "! Giai nen up_param_stock.bin that bai!"
        rm -rf "$_work"
        return 1
    fi

    cp -f "$_logo_src" "$_ext/logo.jpg"
    for _img in svb_orange.jpg booting_warning.jpg warning_svb.jpg; do
        cp -f "$BLACK_DIR/$_img" "$_ext/$_img"
    done
    chown 1000:1000 "$_ext"/* 2>/dev/null || true
    chmod 0444 "$_ext"/* 2>/dev/null || true

    (
        cd "$_ext" || exit 1
        bb_tar -cf "$_tar" *
    )
    if [ $? -ne 0 ] || [ ! -f "$_tar" ]; then
        echo "! Dong goi tar up_param moi that bai!"
        rm -rf "$_work"
        return 1
    fi

    local _list
    _list="$(bb_tar -tf "$_tar" 2>/dev/null)" || {
        echo "! Kiem tra tar -tf that bai!"
        rm -rf "$_work"
        return 1
    }
    for _req in logo.jpg svb_orange.jpg booting_warning.jpg warning_svb.jpg download.jpg lpm.jpg low_battery_alert.jpg broken_cable.jpg; do
        if ! printf '%s\n' "$_list" | grep -qx "$_req"; then
            echo "! Thieu tep bat buoc '$_req' trong tar moi -> HUY!"
            rm -rf "$_work"
            return 1
        fi
    done

    local _tar_sz
    _tar_sz="$(file_size_bytes "$_tar")"
    if [ -z "$_tar_sz" ] || [ "$_tar_sz" -gt "$UP_PARAM_SIZE" ]; then
        echo "! Kich thuoc tar (${_tar_sz} bytes) vuot qua $UP_PARAM_SIZE bytes -> HUY!"
        rm -rf "$_work"
        return 1
    fi

    bb_dd if=/dev/zero of="$_img_out" bs=1048576 count=8 2>/dev/null
    bb_dd if="$_tar" of="$_img_out" conv=notrunc 2>/dev/null
    local _out_sz _new_sha _verify_sha
    _out_sz="$(file_size_bytes "$_img_out")"
    if [ "$_out_sz" != "$UP_PARAM_SIZE" ]; then
        echo "! Anh dem 8 MiB sai kich thuoc ($_out_sz) -> HUY!"
        rm -rf "$_work"
        return 1
    fi
    _new_sha="$(file_sha256 "$_img_out")"

    echo "- Tar moi hop le: $_tar_sz bytes (da giu nguyen download.jpg, lpm.jpg, low_battery_alert.jpg, broken_cable.jpg)."
    if ! confirm_second_vol_up "$_dev" "[XAC NHAN LAN 2] $_title vao $UP_PARAM_DEV?"; then
        rm -rf "$_work"
        return 0
    fi

    bb_dd if="$_img_out" of="$UP_PARAM_DEV" bs=1048576 count=8 conv=fsync 2>/dev/null
    sync
    _verify_sha="$(dev_sha256_8m "$UP_PARAM_DEV")"
    rm -rf "$_work"
    if [ "$_verify_sha" = "$_new_sha" ]; then
        echo "+ Cap nhat up_param [$_variant] thanh cong (SHA-256 verify OK: $_verify_sha)."
    else
        echo "! CANH BAO: Verify SHA-256 sau khi ghi khong khop ($_verify_sha != $_new_sha)!"
        return 1
    fi
}

restore_up_param() {
    local _dev="$1"
    ensure_up_param_backup || return 1

    local _stock_sha _verify_sha
    _stock_sha="$(bb_awk '{print $1; exit}' "$BACKUP_SHA" 2>/dev/null)"
    if ! confirm_second_vol_up "$_dev" "[XAC NHAN LAN 2] Khoi phuc up_param GOC vao $UP_PARAM_DEV?"; then
        return 0
    fi

    bb_dd if="$BACKUP_BIN" of="$UP_PARAM_DEV" bs=1048576 count=8 conv=fsync 2>/dev/null
    sync
    _verify_sha="$(dev_sha256_8m "$UP_PARAM_DEV")"
    if [ "$_verify_sha" = "$_stock_sha" ]; then
        echo "+ DA KHOI PHUC up_param goc thanh cong (SHA-256 verify OK: $_verify_sha)."
    else
        echo "! CANH BAO: Verify SHA-256 sau khi khoi phuc khong khop ($_verify_sha != $_stock_sha)!"
        return 1
    fi
}

print_status() {
    load_config
    local _up_state
    _up_state="$(get_up_param_state)"
    echo "===================================================="
    echo " ColorOS S21+ (t2s) Action Control Menu"
    echo "===================================================="
    if [ "$NOBOOTANIM" = "1" ]; then
        echo " [1] Boot Animation    : TAT (NOBOOTANIM=1)"
    else
        echo " [1] Boot Animation    : BAT (NOBOOTANIM=0)"
    fi
    if [ "$USAP_POOL" = "1" ]; then
        echo " [2] USAP Process Pool : BAT (USAP_POOL=1)"
    else
        echo " [2] USAP Process Pool : TAT (USAP_POOL=0)"
    fi
    echo " [3] Splash up_param   : $_up_state"
    echo "===================================================="
}

if [ "${1:-}" = "--status" ]; then
    print_status
    exit 0
fi

KEY_DEV="$(detect_gpio_keys)"
echo "- Su dung phim am luong: $KEY_DEV"
echo "- [Vol-] chuyen muc  |  [Vol+] xac nhan  |  Tu thoat sau ${TIMEOUT_SEC}s"

IDX=1
while true; do
    print_status
    load_config
    UP_STATE="$(get_up_param_state)"

    case "$IDX" in
        1)
            if [ "$NOBOOTANIM" = "1" ]; then
                LABEL="1. Bat lai Boot Animation (hien tai: TAT)"
            else
                LABEL="1. Tat Boot Animation de boot nhanh hon (hien tai: BAT)"
            fi
            ;;
        2)
            if [ "$USAP_POOL" = "1" ]; then
                LABEL="2. Tat USAP Process Pool (hien tai: BAT)"
            else
                LABEL="2. Bat USAP Process Pool (hien tai: TAT)"
            fi
            ;;
        3)
            LABEL="3. Dat Splash ColorOS (logo ColorOS + an canh bao Unlock)"
            ;;
        4)
            LABEL="4. An toan bo Splash & canh bao Unlock (man den thuan)"
            ;;
        5)
            LABEL="5. Khoi phuc Logo Samsung & canh bao Unlock goc (STOCK)"
            ;;
        6)
            LABEL="6. Thoat"
            ;;
    esac

    echo ""
    echo ">>> Muc dang chon: $LABEL"
    KEY="$(read_vol_key "$KEY_DEV" "$TIMEOUT_SEC")"
    case "$KEY" in
        DOWN)
            IDX=$((IDX + 1))
            [ "$IDX" -gt 6 ] && IDX=1
            ;;
        UP)
            case "$IDX" in
                1)
                    if [ "$NOBOOTANIM" = "1" ]; then
                        NOBOOTANIM="0"
                        echo "+ Da BAT Boot Animation (NOBOOTANIM=0). Se ap dung sau khi reboot."
                    else
                        NOBOOTANIM="1"
                        echo "+ Da TAT Boot Animation (NOBOOTANIM=1). Se ap dung sau khi reboot."
                    fi
                    save_config
                    ;;
                2)
                    if [ "$USAP_POOL" = "1" ]; then
                        USAP_POOL="0"
                        echo "+ Da TAT USAP Process Pool (USAP_POOL=0). Se ap dung sau khi reboot."
                    else
                        USAP_POOL="1"
                        echo "+ Da BAT USAP Process Pool (USAP_POOL=1). Se ap dung sau khi reboot."
                    fi
                    save_config
                    ;;
                3)
                    apply_up_param_variant "$KEY_DEV" "COLOROS" || true
                    ;;
                4)
                    apply_up_param_variant "$KEY_DEV" "BLACK" || true
                    ;;
                5)
                    restore_up_param "$KEY_DEV" || true
                    ;;
                6)
                    echo "- Thoat menu."
                    exit 0
                    ;;
            esac
            ;;
        TIMEOUT)
            echo "- Het thoi gian cho (${TIMEOUT_SEC}s), tu dong thoat an toan."
            exit 0
            ;;
    esac
done
