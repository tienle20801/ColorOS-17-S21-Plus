#!/usr/bin/env bash
# backup_before_unlock.sh - Safe pre-unlock metadata & /sdcard backup script for SM-G996N on macOS.
# Defaults to --dry-run. Never modifies or deletes anything on the phone.
set -euo pipefail

SERIAL=""
DRY_RUN=1
PULL_SDCARD=0
FOLDERS="DCIM Download Documents Pictures"
OUT_BASE=""

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

usage() {
  cat <<'EOF'
Usage: backup_before_unlock.sh [OPTIONS]

Safely inspect storage usage and back up device metadata (and optionally /sdcard
folders) to macOS BEFORE unlocking the bootloader (which wipes all /data).

Options:
  --dry-run             Show backup plan and storage estimate only (DEFAULT)
  --apply               Perform the backup into ./backups/SM-G996N_<timestamp>/
  --pull-sdcard         With --apply, also pull /sdcard folders (requires enough Mac disk space)
  --folders "<list>"    Space-separated /sdcard folders (default: "DCIM Download Documents Pictures")
  --out <dir>           Custom backup base directory (default: ./backups)
  -s, --serial <id>     Target specific ADB device serial
  -h, --help            Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -s|--serial)
      [[ $# -ge 2 ]] || { echo "Error: --serial requires a value" >&2; exit 2; }
      SERIAL="$2"
      shift 2
      ;;
    --dry-run)     DRY_RUN=1; shift ;;
    --apply)       DRY_RUN=0; shift ;;
    --pull-sdcard) PULL_SDCARD=1; shift ;;
    --folders)
      [[ $# -ge 2 ]] || { echo "Error: --folders requires a value" >&2; exit 2; }
      FOLDERS="$2"
      shift 2
      ;;
    --out)
      [[ $# -ge 2 ]] || { echo "Error: --out requires a value" >&2; exit 2; }
      OUT_BASE="$2"
      shift 2
      ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

[[ -z "$OUT_BASE" ]] && OUT_BASE="$REPO_ROOT/backups"

if ! command -v adb >/dev/null 2>&1; then
  echo "Error: 'adb' not found in PATH." >&2
  exit 1
fi

ADB_CMD=(adb)
if [[ -n "$SERIAL" ]]; then
  ADB_CMD=(adb -s "$SERIAL")
else
  devices=()
  while IFS= read -r line; do
    [[ -n "$line" ]] && devices+=("$line")
  done < <(adb devices | awk 'NR>1 && $2=="device" {print $1}')

  if [[ ${#devices[@]} -eq 0 ]]; then
    echo "Error: No authorized ADB device connected." >&2
    exit 1
  elif [[ ${#devices[@]} -gt 1 ]]; then
    echo "Error: Multiple ADB devices detected. Use --serial <id>." >&2
    exit 1
  fi
  SERIAL="${devices[0]}"
  ADB_CMD=(adb -s "$SERIAL")
fi

model="$("${ADB_CMD[@]}" shell getprop ro.product.model 2>/dev/null | tr -d '\r' || echo 'SM-G996N')"
build="$("${ADB_CMD[@]}" shell getprop ro.build.version.incremental 2>/dev/null | tr -d '\r' || echo 'unknown')"
ts="$(date '+%Y%m%d_%H%M%S')"
dest_dir="$OUT_BASE/${model}_${ts}"

echo "========================================================================"
echo "Pre-Unlock Backup Planner ($model | Build: $build | Serial: $SERIAL)"
echo "Mode: $([[ $DRY_RUN -eq 1 ]] && echo 'DRY-RUN (read-only estimation)' || echo 'APPLY')"
echo "========================================================================"
echo
echo "[1] Phone Storage Usage (/sdcard):"
"${ADB_CMD[@]}" shell "df -h /storage/emulated 2>/dev/null || df -h /data 2>/dev/null" | tr -d '\r'
echo
echo "[2] Estimated Size of Selected /sdcard Folders ($FOLDERS):"
for folder in $FOLDERS; do
  size_info="$("${ADB_CMD[@]}" shell "if [ -d '/sdcard/$folder' ]; then du -sh '/sdcard/$folder' 2>/dev/null; else echo 'missing /sdcard/$folder'; fi" | tr -d '\r' || true)"
  echo "  $size_info"
done
echo
echo "[3] macOS Destination Free Space ($OUT_BASE):"
df_target="$OUT_BASE"
[[ ! -d "$df_target" ]] && df_target="$(dirname "$OUT_BASE")"
df -h "$df_target"
echo
echo "[4] Backup Target Directory:"
echo "  $dest_dir"
echo "  - metadata/: getprop.txt, partitions.txt, mounts.txt, config.gz, packages_3rd_party.txt, lshal.txt, biometric.txt"
if [[ $PULL_SDCARD -eq 1 ]]; then
  echo "  - sdcard/  : adb pull for [$FOLDERS]"
else
  echo "  - sdcard/  : SKIPPED (pass --pull-sdcard with --apply to pull user files)"
fi

if [[ $DRY_RUN -eq 1 ]]; then
  echo
  echo "DRY-RUN complete. No files were copied and no device state was modified."
  echo "To export metadata only : ./scripts/backup_before_unlock.sh --apply"
  echo "To export metadata + files: ./scripts/backup_before_unlock.sh --apply --pull-sdcard"
  exit 0
fi

mkdir -p "$dest_dir/metadata"
echo
echo "Exporting read-only device metadata..."
"${ADB_CMD[@]}" shell getprop > "$dest_dir/metadata/getprop.txt"
"${ADB_CMD[@]}" shell cat /proc/partitions > "$dest_dir/metadata/partitions.txt"
"${ADB_CMD[@]}" shell cat /proc/mounts > "$dest_dir/metadata/mounts.txt"
"${ADB_CMD[@]}" shell "ls -la /dev/block/by-name" > "$dest_dir/metadata/by_name.txt"
"${ADB_CMD[@]}" shell "pm list packages -3" > "$dest_dir/metadata/packages_3rd_party.txt"
"${ADB_CMD[@]}" shell lshal > "$dest_dir/metadata/lshal.txt" 2>/dev/null || true
"${ADB_CMD[@]}" shell dumpsys biometric > "$dest_dir/metadata/biometric.txt" 2>/dev/null || true
"${ADB_CMD[@]}" shell "zcat /proc/config.gz 2>/dev/null" > "$dest_dir/metadata/kernel_config.txt" || true

if [[ $PULL_SDCARD -eq 1 ]]; then
  mkdir -p "$dest_dir/sdcard"
  for folder in $FOLDERS; do
    exists="$("${ADB_CMD[@]}" shell "[ -d '/sdcard/$folder' ] && echo yes || echo no" | tr -d '\r')"
    if [[ "$exists" == "yes" ]]; then
      echo "Pulling /sdcard/$folder -> $dest_dir/sdcard/$folder ..."
      "${ADB_CMD[@]}" pull "/sdcard/$folder" "$dest_dir/sdcard/"
    else
      echo "Skipping missing /sdcard/$folder"
    fi
  done
fi

echo
echo "Backup finished at: $dest_dir"
