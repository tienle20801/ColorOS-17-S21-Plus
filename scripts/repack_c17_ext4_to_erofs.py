#!/usr/bin/env python3
"""
Stream ColorOS 17 ext4 system.img -> selective CN debloat -> Linux-5.4-compatible EROFS
(-b 4096 -zlz4hc,9 -E legacy-compress) via PAX tar pipe to mkfs.erofs.
Preserves uid/gid/mode, symlinks, hardlinks, and security.selinux / security.capability xattrs.
"""

from __future__ import annotations
import io
import os
import stat
import struct
import subprocess
import tarfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
C17_DIR = os.path.join(REPO_ROOT, "downloads", "coloros17")
IN_EXT4 = os.path.join(C17_DIR, "coloros17_system_ext4.img")
OUT_EROFS = os.path.join(C17_DIR, "coloros17_system_erofs.img")

EXT4_EXTENTS_FL = 0x80000
XATTR_MAGIC = 0xEA020000

DEBLOAT_PREFIXES = (
    "my_stock/del-app/Health",
    "my_stock/del-app/OPPOStore",
    "my_stock/del-app/OplusDocumentsReader",
    "my_stock/del-app/BrowserVideo",
    "my_stock/del-app/Gamecenter",
    "my_stock/del-app/OPBreathMode",
    "my_stock/del-app/FamilyGuard",
    "my_stock/del-app/OppoTranslation",
    "my_stock/del-app/KeKeThemeSpace",
    "my_stock/del-app/FinShellWallet",
    "my_stock/del-app/SoftsimRedteaRoaming",
    "my_stock/del-app/OplusEmail",
    "my_stock/del-app/Melody",
    "my_stock/del-app/OplusQuickGame",
    "my_stock/del-app/KeKeUserCenterMember",
    "my_product/del-app/BaiduInput_U_Product_Del",
    "my_product/del-app/HeytapReader",
    "my_product/del-app/ConsumerIRApp",
    "my_product/app/SogouInput_U_Product",
    "my_product/priv-app/NewCallSdk",
    "my_product/priv-app/RemoteControl",
    "my_product/etc/aisubsystem",
    "my_stock/app/Browser",
    "my_stock/app/Instant",
    "my_stock/app/Pictorial",
    "my_stock/app/AssistantScreen",
    "my_stock/app/AIMemory",
    "my_stock/app/AIWriter",
    "my_stock/app/KeKePay",
    "my_stock/app/TasWallet",
    "my_stock/app/ChildrenSpace",
    "my_stock/app/OplusOperationManual",
    "my_stock/priv-app/HeyTapSpeechAssist",
    "my_stock/priv-app/OplusGames",
    "my_stock/priv-app/AIUnit",
    "my_stock/priv-app/KeKeMarket",
    "my_stock/priv-app/LinktoWindows",
    "my_stock/priv-app/OCar",
    "my_stock/priv-app/KeKeOplusThemeStore-CN",
    "my_stock/opex/Omoji.opex",
)


class Ext4Reader:
    def __init__(self, path: str):
        self.f = open(path, "rb")
        self.f.seek(1024)
        sb = self.f.read(1024)
        magic = struct.unpack_from("<H", sb, 0x38)[0]
        assert magic == 0xEF53, f"Bad ext4 magic: 0x{magic:04x}"
        self.inodes_cnt, self.blocks_lo = struct.unpack_from("<2I", sb, 0)
        log_bsize = struct.unpack_from("<I", sb, 0x18)[0]
        self.bsize = 1024 << log_bsize
        self.blocks_per_group = struct.unpack_from("<I", sb, 0x20)[0]
        self.inodes_per_group = struct.unpack_from("<I", sb, 0x28)[0]
        self.inode_size = struct.unpack_from("<H", sb, 0x58)[0]
        self.desc_size = struct.unpack_from("<H", sb, 0xFE)[0] or 32
        num_groups = (self.blocks_lo + self.blocks_per_group - 1) // self.blocks_per_group
        self.f.seek(self.bsize)  # BGDT starts at block 1 when bsize == 4096
        bgdt = self.f.read(num_groups * self.desc_size)
        self.inode_tables = [
            struct.unpack_from("<I", bgdt, g * self.desc_size + 8)[0]
            for g in range(num_groups)
        ]

    def close(self):
        self.f.close()

    def read_block(self, blk: int) -> bytes:
        self.f.seek(blk * self.bsize)
        return self.f.read(self.bsize)

    def read_inode_raw(self, ino: int) -> bytes:
        grp = (ino - 1) // self.inodes_per_group
        idx = (ino - 1) % self.inodes_per_group
        off = self.inode_tables[grp] * self.bsize + idx * self.inode_size
        self.f.seek(off)
        return self.f.read(self.inode_size)

    def parse_inode(self, raw: bytes) -> dict:
        i_mode, i_uid_lo, i_size_lo = struct.unpack_from("<HHI", raw, 0x00)
        i_mtime = struct.unpack_from("<I", raw, 0x10)[0]
        i_gid_lo, i_links, i_blocks_lo, i_flags = struct.unpack_from("<HHII", raw, 0x18)
        i_block = raw[0x28:0x64]
        i_file_acl_lo, i_size_hi = struct.unpack_from("<II", raw, 0x68)
        i_uid_hi, i_gid_hi = struct.unpack_from("<HH", raw, 0x78)
        i_extra_isize = struct.unpack_from("<H", raw, 0x80)[0] if len(raw) >= 0x82 else 0
        uid = i_uid_lo | (i_uid_hi << 16)
        gid = i_gid_lo | (i_gid_hi << 16)
        size = i_size_lo | ((i_size_hi << 32) if stat.S_ISREG(i_mode) else 0)
        return {
            "mode": i_mode,
            "uid": uid,
            "gid": gid,
            "size": size,
            "mtime": i_mtime,
            "links": i_links,
            "blocks_lo": i_blocks_lo,
            "flags": i_flags,
            "i_block": i_block,
            "file_acl": i_file_acl_lo,
            "extra_isize": i_extra_isize,
            "raw": raw,
        }

    def _parse_xattr_region(self, buf: bytes, entry_off: int, val_base: int, out: dict):
        pos = entry_off
        while pos + 4 <= len(buf):
            if struct.unpack_from("<I", buf, pos)[0] == 0:
                break
            if pos + 16 > len(buf):
                break
            name_len, name_idx, val_offs, val_inum, val_size, _ = struct.unpack_from("<BBHIII", buf, pos)
            name_b = buf[pos + 16:pos + 16 + name_len]
            pos += (16 + name_len + 3) & ~3
            if name_idx == 6 and val_inum == 0 and val_size > 0:
                name_str = name_b.decode("utf-8", "replace")
                val_start = val_base + val_offs
                val_b = buf[val_start:val_start + val_size]
                if name_str == "selinux":
                    val_b = val_b.rstrip(b"\x00")
                out[f"SCHILY.xattr.security.{name_str}"] = val_b.decode("utf-8", "surrogateescape")

    def read_xattrs(self, info: dict) -> dict[str, str]:
        out: dict[str, str] = {}
        raw = info["raw"]
        if info["extra_isize"] > 0:
            x_base = 128 + info["extra_isize"]
            if x_base + 4 <= len(raw) and struct.unpack_from("<I", raw, x_base)[0] == XATTR_MAGIC:
                self._parse_xattr_region(raw, x_base + 4, x_base + 4, out)
        if info["file_acl"] != 0:
            blk = self.read_block(info["file_acl"])
            if len(blk) >= 32 and struct.unpack_from("<I", blk, 0)[0] == XATTR_MAGIC:
                self._parse_xattr_region(blk, 32, 0, out)
        return out

    def _collect_extents(self, node: bytes, out: list[tuple[int, int, int, bool]]) -> None:
        eh_magic, eh_entries, _, eh_depth = struct.unpack_from("<4H", node, 0)
        assert eh_magic == 0xF30A, f"Bad extent magic: 0x{eh_magic:04x}"
        if eh_depth == 0:
            for i in range(eh_entries):
                ee_block, ee_len, ee_start_hi, ee_start_lo = struct.unpack_from("<IHHI", node, 12 + i * 12)
                unwritten = ee_len > 32768
                cnt = (ee_len - 32768) if unwritten else ee_len
                phys = (ee_start_hi << 32) | ee_start_lo
                out.append((ee_block, cnt, phys, unwritten))
        else:
            for i in range(eh_entries):
                _, ei_leaf_lo, ei_leaf_hi, _ = struct.unpack_from("<IIHH", node, 12 + i * 12)
                child = self.read_block((ei_leaf_hi << 32) | ei_leaf_lo)
                self._collect_extents(child, out)

    def iter_file_chunks(self, info: dict):
        """Yield data chunks up to info['size'] for regular files/dirs."""
        rem = info["size"]
        if rem == 0:
            return
        if info["flags"] & EXT4_EXTENTS_FL:
            extents: list[tuple[int, int, int, bool]] = []
            self._collect_extents(info["i_block"], extents)
            extents.sort(key=lambda x: x[0])
            cur_lblk = 0
            for ee_blk, cnt, phys, unwritten in extents:
                if ee_blk > cur_lblk:
                    gap_bytes = min(rem, (ee_blk - cur_lblk) * self.bsize)
                    if gap_bytes > 0:
                        yield b"\x00" * gap_bytes
                        rem -= gap_bytes
                    cur_lblk = ee_blk
                if rem <= 0:
                    break
                if unwritten or phys == 0:
                    zbytes = min(rem, cnt * self.bsize)
                    yield b"\x00" * zbytes
                    rem -= zbytes
                else:
                    self.f.seek(phys * self.bsize)
                    to_read = min(rem, cnt * self.bsize)
                    while to_read > 0:
                        chunk = self.f.read(min(to_read, 1024 * 1024))
                        if not chunk:
                            break
                        yield chunk
                        to_read -= len(chunk)
                        rem -= len(chunk)
                cur_lblk += cnt
            if rem > 0:
                yield b"\x00" * rem
        else:
            # Classic direct + single indirect fallback
            ptrs = list(struct.unpack_from("<15I", info["i_block"], 0))
            blk_list = list(ptrs[:12])
            if ptrs[12] != 0:
                ind = self.read_block(ptrs[12])
                blk_list.extend(struct.unpack_from(f"<{self.bsize // 4}I", ind, 0))
            for b in blk_list:
                if rem <= 0:
                    break
                take = min(rem, self.bsize)
                if b == 0:
                    yield b"\x00" * take
                else:
                    self.f.seek(b * self.bsize)
                    yield self.f.read(take)
                rem -= take

    def read_all(self, info: dict) -> bytes:
        return b"".join(self.iter_file_chunks(info))

    def read_dir(self, info: dict) -> list[tuple[int, str]]:
        data = self.read_all(info)
        entries = []
        pos = 0
        while pos + 8 <= len(data):
            ino, rec_len, name_len, _ = struct.unpack_from("<IHBB", data, pos)
            if rec_len < 8:
                break
            if ino != 0 and name_len > 0:
                name = data[pos + 8:pos + 8 + name_len].decode("utf-8", "surrogateescape")
                if name not in (".", ".."):
                    entries.append((ino, name))
            pos += rec_len
        return entries


def should_skip(rel_path: str) -> bool:
    if rel_path == "lost+found" or rel_path.startswith("lost+found/"):
        return True
    for pref in DEBLOAT_PREFIXES:
        if rel_path == pref or rel_path.startswith(pref + "/"):
            return True
    return False


def main():
    assert os.path.isfile(IN_EXT4), f"Missing {IN_EXT4}"
    if os.path.exists(OUT_EROFS):
        os.remove(OUT_EROFS)

    reader = Ext4Reader(IN_EXT4)
    proc = subprocess.Popen(
        ["mkfs.erofs", "-b", "4096", "-zlz4hc,9", "-E", "legacy-compress", "--tar=f", OUT_EROFS],
        stdin=subprocess.PIPE,
    )
    tf = tarfile.open(fileobj=proc.stdin, mode="w|", format=tarfile.PAX_FORMAT, encoding="utf-8", errors="surrogateescape")

    seen_inodes: dict[int, str] = {}
    stats = {"dirs": 0, "files": 0, "symlinks": 0, "hardlinks": 0, "skipped_files": 0, "skipped_bytes": 0}

    def make_tarinfo(tar_name: str, info: dict) -> tarfile.TarInfo:
        ti = tarfile.TarInfo(tar_name)
        ti.mode = stat.S_IMODE(info["mode"])
        ti.uid = info["uid"]
        ti.gid = info["gid"]
        ti.mtime = info["mtime"]
        xattrs = reader.read_xattrs(info)
        if xattrs:
            ti.pax_headers = xattrs
        return ti

    def walk_skip_stats(ino: int):
        info = reader.parse_inode(reader.read_inode_raw(ino))
        if stat.S_ISDIR(info["mode"]):
            for c_ino, _ in reader.read_dir(info):
                walk_skip_stats(c_ino)
        elif stat.S_ISREG(info["mode"]):
            stats["skipped_files"] += 1
            stats["skipped_bytes"] += info["size"]

    def walk(ino: int, rel_path: str):
        info = reader.parse_inode(reader.read_inode_raw(ino))
        mode = info["mode"]

        if rel_path and should_skip(rel_path):
            walk_skip_stats(ino)
            return

        tar_name = "." if rel_path == "" else rel_path
        ti = make_tarinfo(tar_name, info)

        if stat.S_ISDIR(mode):
            ti.type = tarfile.DIRTYPE
            tf.addfile(ti)
            stats["dirs"] += 1
            for c_ino, c_name in reader.read_dir(info):
                c_rel = c_name if not rel_path else f"{rel_path}/{c_name}"
                walk(c_ino, c_rel)
        elif stat.S_ISLNK(mode):
            ti.type = tarfile.SYMTYPE
            if info["blocks_lo"] == 0 and info["size"] <= 60:
                target_b = info["i_block"][:info["size"]]
            else:
                target_b = reader.read_all(info)
            ti.linkname = target_b.decode("utf-8", "surrogateescape")
            tf.addfile(ti)
            stats["symlinks"] += 1
        elif stat.S_ISREG(mode):
            if info["links"] > 1 and ino in seen_inodes:
                ti.type = tarfile.LNKTYPE
                ti.linkname = seen_inodes[ino]
                tf.addfile(ti)
                stats["hardlinks"] += 1
            else:
                if info["links"] > 1:
                    seen_inodes[ino] = tar_name
                ti.type = tarfile.REGTYPE
                ti.size = info["size"]
                # Stream chunks via a pipe-like BufferedReader wrapper
                class ChunkStream(io.RawIOBase):
                    def __init__(self, gen):
                        self.gen = gen
                        self.buf = b""
                    def readable(self): return True
                    def readinto(self, b):
                        while not self.buf:
                            try:
                                self.buf = next(self.gen)
                            except StopIteration:
                                return 0
                        n = min(len(b), len(self.buf))
                        b[:n] = self.buf[:n]
                        self.buf = self.buf[n:]
                        return n
                tf.addfile(ti, io.BufferedReader(ChunkStream(reader.iter_file_chunks(info)), buffer_size=65536))
                stats["files"] += 1

    print(f"Streaming {IN_EXT4} -> {OUT_EROFS} (debloating {len(DEBLOAT_PREFIXES)} CN/AI prefixes)...")
    walk(2, "")
    tf.close()
    proc.stdin.close()
    rc = proc.wait()
    reader.close()

    if rc != 0:
        raise RuntimeError(f"mkfs.erofs exited with {rc}")

    erofs_sz = os.path.getsize(OUT_EROFS)
    print(f"Done! Written {OUT_EROFS}: {erofs_sz:,} bytes ({erofs_sz / (1024**3):.2f} GiB)")
    print(f"Stats: dirs={stats['dirs']} files={stats['files']} symlinks={stats['symlinks']} hardlinks={stats['hardlinks']}")
    print(f"Debloated: {stats['skipped_files']} files, {stats['skipped_bytes'] / (1024**2):.1f} MiB ({stats['skipped_bytes'] / (1024**3):.2f} GiB) raw removed")


if __name__ == "__main__":
    main()
