#!/usr/bin/env python3
"""Resumable 16-thread multi-mirror HTTP Range downloader for SourceForge files."""

import concurrent.futures
import json
import os
import queue
import subprocess
import sys
import threading
import time

BASE_URL = (
    "https://downloads.sourceforge.net/project/mystic-gsi-updates/Generic/"
    "Coloros-OP5E11L1-CinnamonBun-1773378663794-AB-20260325-MysticGSI.zip"
)
OUT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "downloads",
    "coloros17",
    "Coloros-OP5E11L1-CinnamonBun-AB-20260325-MysticGSI.zip",
)
TOTAL_SIZE = 6454700774
CHUNK_SIZE = 4 * 1024 * 1024  # 4 MiB
MIRRORS = ["phoenixnap", "pilotfiber", "netactuate", "cfhcable", "deac-riga", "sinalbr", "cytranet"]
WORKERS = 28


def resolve_mirror(mirror: str) -> str:
    url = f"{BASE_URL}?use_mirror={mirror}"
    out = subprocess.check_output(
        ["curl", "-sIL", "-o", "/dev/null", "-w", "%{url_effective}", "-A", "Wget/1.21", "--max-time", "12", url],
        text=True,
    ).strip()
    return out or url


def main() -> None:
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    state_path = OUT_PATH + ".chunks.json"

    done_chunks: set[int] = set()
    if os.path.isfile(state_path) and os.path.isfile(OUT_PATH):
        try:
            done_chunks = set(json.load(open(state_path)))
        except Exception:
            done_chunks = set()

    fd = os.open(OUT_PATH, os.O_CREAT | os.O_RDWR, 0o644)
    os.ftruncate(fd, TOTAL_SIZE)

    num_chunks = (TOTAL_SIZE + CHUNK_SIZE - 1) // CHUNK_SIZE
    pending = queue.Queue()
    for idx in range(num_chunks):
        if idx not in done_chunks:
            pending.put(idx)

    print(f"Resolving {len(MIRRORS)} mirrors (total {num_chunks} chunks x 16 MiB = {TOTAL_SIZE / (1024**3):.2f} GiB)...")
    mirror_urls: dict[str, str] = {}
    url_lock = threading.Lock()
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(MIRRORS)) as ex:
        for m, u in zip(MIRRORS, ex.map(resolve_mirror, MIRRORS)):
            mirror_urls[m] = u
            print(f"  {m:12s} -> {u[:85]}")

    state_lock = threading.Lock()
    done_bytes = sum(
        min(CHUNK_SIZE, TOTAL_SIZE - i * CHUNK_SIZE) for i in done_chunks
    )
    t_start = time.time()
    bytes_this_run = 0
    stop_flag = threading.Event()

    def save_state() -> None:
        tmp = state_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(sorted(done_chunks), f)
        os.replace(tmp, state_path)

    def worker(wid: int) -> None:
        nonlocal done_bytes, bytes_this_run
        m_idx = wid % len(MIRRORS)  # spread across all 7 mirrors
        while not stop_flag.is_set():
            try:
                cidx = pending.get_nowait()
            except queue.Empty:
                return
            start = cidx * CHUNK_SIZE
            end = min(TOTAL_SIZE - 1, start + CHUNK_SIZE - 1)
            expected = end - start + 1
            ok = False
            for attempt in range(6):
                mirror = MIRRORS[(m_idx + attempt) % len(MIRRORS)]
                with url_lock:
                    url = mirror_urls[mirror]
                try:
                    data = subprocess.check_output(
                        [
                            "curl", "-sSfL", "--connect-timeout", "10", "--max-time", "180",
                            "-A", "Wget/1.21", "-r", f"{start}-{end}", url,
                        ],
                        stderr=subprocess.DEVNULL,
                    )
                    if len(data) == expected:
                        os.pwrite(fd, data, start)
                        with state_lock:
                            done_chunks.add(cidx)
                            done_bytes += expected
                            bytes_this_run += expected
                            if len(done_chunks) % 4 == 0 or len(done_chunks) == num_chunks:
                                save_state()
                        ok = True
                        break
                except Exception:
                    # Refresh mirror URL in case token expired
                    if attempt >= 2:
                        try:
                            fresh = resolve_mirror(mirror)
                            with url_lock:
                                mirror_urls[mirror] = fresh
                        except Exception:
                            pass
                    time.sleep(1)
            if not ok:
                pending.put(cidx)
                time.sleep(2)
            pending.task_done()

    def reporter() -> None:
        while not stop_flag.is_set():
            time.sleep(10)
            if stop_flag.is_set():
                break
            with state_lock:
                db = done_bytes
                br = bytes_this_run
                dc = len(done_chunks)
            dt = max(1.0, time.time() - t_start)
            spd_mb = (br / 1048576.0) / dt
            rem_mb = (TOTAL_SIZE - db) / 1048576.0
            eta_s = int(rem_mb / spd_mb) if spd_mb > 0.05 else 99999
            print(
                f"[{dc}/{num_chunks}] {db/1048576:.1f}/{TOTAL_SIZE/1048576:.1f} MiB "
                f"({100.0*db/TOTAL_SIZE:.1f}%) | {spd_mb:.2f} MB/s | ETA {eta_s}s",
                flush=True,
            )

    rep_thread = threading.Thread(target=reporter, daemon=True)
    rep_thread.start()

    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(worker, i) for i in range(WORKERS)]
        for fut in futs:
            fut.result()

    stop_flag.set()
    with state_lock:
        save_state()
    os.fsync(fd)
    os.close(fd)
    if os.path.isfile(state_path) and len(done_chunks) == num_chunks:
        os.remove(state_path)
    dt = max(1.0, time.time() - t_start)
    print(f"DONE: {TOTAL_SIZE} B in {dt:.1f}s ({(TOTAL_SIZE/1048576.0)/dt:.2f} MB/s)")


if __name__ == "__main__":
    main()
