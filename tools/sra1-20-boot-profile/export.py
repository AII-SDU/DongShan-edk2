#!/usr/bin/env python3
"""Export the timing image by replacing four files in the working SRA1-20 image."""

import argparse
import hashlib
import json
import lzma
import re
import struct
import subprocess
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / ".local"
REFERENCE = ROOT / "Build/sra1-20-o2-disk-regression/SecO2-DxeCoreO2"
PAIR = LOCAL / "gcc-optimization-sra1-20-20261112"
BUILD = Path("Build/SRA1-20/RELEASE_GCC5")
SEC = "125E1236-9D4F-457B-BF7E-6311C88A1621"
DXE_CORE = "D6A2CB7F-6A18-4E2F-B43B-9920A733700A"
PAYLOAD = "9E21FD93-9C72-4C15-8C4B-E77F1DB2D792"
LZMA = "EE4E5898-3914-4259-9D6E-DC7BD79403CF"
DRIVERS = {
    "PciHostBridgeDxe": "128FB770-5E79-4176-9E51-9BB268A17DD1",
    "FlashFvbDxe": "777E2D5F-C4B8-4737-B957-73942528BFFB",
    "BdsDxe": "6D33944A-EC75-4855-A54D-809C75241F6C",
}
MARKERS = {
    "SecMainRiscV64": ("sec_entry", "sec_decompress", "sec_load_dxe"),
    "PciHostBridgeDxe": ("pcie_wait", "pcie_root_setup"),
    "FlashFvbDxe": ("nor_variable_read",),
    "BdsDxe": (
        "bds_entry", "pci_enumeration", "bds_wait", "connect_all", "boot_option_check",
        "boot_option_cleanup", "boot_option_refresh", "boot_option_load", "start_image_return",
    ),
}


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def tool(name, *args):
    subprocess.run([ROOT / "edk2/BaseTools/Source/C/bin" / name, *args], check=True)


def check_fv(data):
    assert data[40:44] == b"_FVH" and struct.unpack_from("<Q", data, 32)[0] == len(data)
    hsize, = struct.unpack_from("<H", data, 48)
    assert hsize % 2 == 0 and sum(struct.unpack_from(f"<{hsize // 2}H", data)) % 65536 == 0
    return hsize


def ffs_at(fv, offset):
    size = int.from_bytes(fv[offset + 20:offset + 23], "little")
    assert offset % 8 == 0 and 24 <= size <= len(fv) - offset and not (fv[offset + 19] & 1)
    return fv[offset:offset + size]


def compact_ffs(fv, guid):
    return ffs_at(fv, fv.index(UUID(guid).bytes_le))


def dxe_entries(fv):
    offset = check_fv(fv)
    assert struct.unpack_from("<H", fv, 52)[0] == 0
    entries = {}
    while offset + 24 <= len(fv) and fv[offset:offset + 24] != b"\xff" * 24:
        entry = ffs_at(fv, offset)
        if entry[18] != 0xf0:
            guid = str(UUID(bytes_le=entry[:16])).upper()
            assert guid not in entries
            entries[guid] = entry
        offset = (offset + len(entry) + 7) & ~7
    assert all(x == 0xff for x in fv[offset:])
    return entries


def decode(entry):
    section = entry[24:]
    assert section[3] == 0x02 and section[4:20] == UUID(LZMA).bytes_le
    size = int.from_bytes(section[:3], "little")
    offset, attrs = struct.unpack_from("<HH", section, 20)
    assert size == len(section) and 24 <= offset < size and attrs & 1
    compressed = section[offset:size]
    data = lzma.decompress(compressed, format=lzma.FORMAT_ALONE)
    pos = 0
    volumes = []
    while pos < len(data):
        size = int.from_bytes(data[pos:pos + 3], "little")
        assert 4 <= size <= len(data) - pos
        if data[pos + 3] == 0x17:
            volumes.append(data[pos + 4:pos + size])
        pos = (pos + size + 3) & ~3
    assert pos == len(data)
    volume, = volumes
    check_fv(volume)
    return volume, len(compressed)


def pack_dxe(fv):
    section, aligned, compressed, guided = (fv.with_suffix(s) for s in (".sec", ".align", ".lzma", ".guided"))
    entry = fv.with_name(f"{PAYLOAD}.ffs")
    tool("GenSec", "-s", "EFI_SECTION_FIRMWARE_VOLUME_IMAGE", "-o", section, fv)
    tool("GenSec", "--sectionalign", "16", "-o", aligned, section)
    tool("LzmaCompress", "-e", "-o", compressed, aligned)
    tool("GenSec", "-s", "EFI_SECTION_GUID_DEFINED", "-g", LZMA, "-r", "PROCESSING_REQUIRED",
         "-o", guided, compressed)
    tool("GenFfs", "-t", "EFI_FV_FILETYPE_FIRMWARE_VOLUME_IMAGE", "-g", PAYLOAD, "-o", entry, "-i", guided)
    return entry


def flags(build):
    arch = build / "RISCV64"
    result = {}
    for path in arch.rglob("GNUmakefile"):
        line = re.search(r"^CC_FLAGS = (.*)$", path.read_text(), re.M)
        if line:
            result[str(path.relative_to(arch))] = line[1]
    return result


def replace_ffs(config, guid, build_fv):
    pattern = rf"^EFI_FILE_NAME\s*=\s*(.*[/\\]{re.escape(guid)}\.ffs)$"
    match, = list(re.finditer(pattern, config, re.M | re.I))
    old = Path(match[1])
    new = build_fv / old.parent.name / old.name
    assert new.is_file(), new
    return config[:match.start(1)] + str(new) + config[match.end(1):], new


def make_fv(out, label, config, template):
    inf, addr, image = (out / f"{label}.{ext}" for ext in ("inf", "addr", "Fv"))
    inf.write_text(config)
    addr.write_bytes(template)
    tool("GenFv", "-a", addr, "-o", image, "-i", inf)
    check_fv(image.read_bytes())
    return image


def check_markers(ffs, module):
    assert b"SRA1PERF v1 " in ffs, module
    for marker in MARKERS[module]:
        assert marker.encode() + b"\0" in ffs, (module, marker)


def fd_location(package):
    pos = 0x600000
    entries = []
    while struct.unpack_from("<I", package, pos)[0] == 0x55AA55AA:
        _, name, offset, size = struct.unpack_from("<I32sII", package, pos)
        assert offset + size <= len(package)
        entries.append((name.rstrip(b"\0"), offset, size))
        pos += 56
    assert len(entries) == 14
    (_, offset, size), = [e for e in entries if e[0] == b"SRA1-20.fd"]
    assert offset == 0x2040000 and size == 8585216
    return offset, size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=LOCAL / "sra1-20-boot-profile")
    parser.add_argument("--out", type=Path, default=ROOT / "Build/sra1-20-boot-profile")
    args = parser.parse_args()
    work = args.work.resolve()
    repack = work / "repack"
    repack.mkdir(parents=True, exist_ok=True)

    branch = subprocess.check_output(["git", "branch", "--show-current"], cwd=ROOT, text=True).strip()
    assert branch == "edk2-stable202611"
    reference = json.loads((REFERENCE / "manifest.json").read_text())
    ref_fd = (REFERENCE / "SRA1-20.fd").read_bytes()
    ref_pkg = (REFERENCE / "firmware.bin").read_bytes()
    assert sha(ref_fd) == reference["files"]["SRA1-20.fd"]["sha256"]
    assert sha(ref_pkg) == reference["files"]["firmware.bin"]["sha256"]
    offset, size = fd_location(ref_pkg)
    assert len(ref_pkg) == 42401792 and ref_pkg[offset:offset + size] == ref_fd
    compact_size = 0x800000
    ref_compact = ref_fd[:compact_size]
    check_fv(ref_compact)
    ref_dxe, ref_lzma_size = decode(compact_ffs(ref_compact, PAYLOAD))

    old = PAIR / "O0" / BUILD
    opt = PAIR / "O2" / BUILD
    profile0 = work / "O0" / BUILD
    profile2 = work / "O2" / BUILD
    for prior, donor in ((old, profile0), (opt, profile2)):
        prior_flags = flags(prior)
        assert len(prior_flags) == 191 and flags(donor) == prior_flags, (prior, donor)
    oldfv = old / "FV"
    address = (oldfv / "Ffs/FvAddress.inf").read_bytes()
    dxe_inf = (oldfv / "DXEFV.inf").read_text()
    dxe_inf, _ = replace_ffs(dxe_inf, DXE_CORE, opt / "FV/Ffs")
    block_line = re.search(r"^EFI_BLOCK_SIZE\s*=\s*(0x[0-9a-fA-F]+)$", dxe_inf, re.M)
    block = int(block_line[1], 16)
    assert len(ref_dxe) % block == 0 and "EFI_NUM_BLOCKS" not in dxe_inf
    dxe_inf = dxe_inf.replace(block_line[0], f"{block_line[0]}\nEFI_NUM_BLOCKS = {len(ref_dxe) // block:#x}")
    assert make_fv(repack, "DXEFV-reference", dxe_inf, address).read_bytes() == ref_dxe

    donor_files = {}
    donor0 = dxe_entries((profile0 / "FV/DXEFV.Fv").read_bytes())
    for module, guid in DRIVERS.items():
        dxe_inf, _ = replace_ffs(dxe_inf, guid, profile0 / "FV/Ffs")
        donor_files[guid] = donor0[guid]
        check_markers(donor_files[guid], module)
    dxe = make_fv(repack, "DXEFV", dxe_inf, address)
    new_dxe = dxe.read_bytes()
    hsize = check_fv(ref_dxe)
    assert len(new_dxe) == len(ref_dxe) and new_dxe[:hsize] == ref_dxe[:hsize]
    before, after = map(dxe_entries, (ref_dxe, new_dxe))
    assert len(before) == 86 and list(before) == list(after)
    assert {g for g in before if before[g] != after[g]} == set(donor_files)
    assert all(after[g] == data for g, data in donor_files.items())
    payload = pack_dxe(dxe)
    assert decode(payload.read_bytes())[0] == new_dxe

    compact_inf = (oldfv / "FVMAIN_COMPACT.inf").read_text()
    compact_inf, _ = replace_ffs(compact_inf, SEC, profile2 / "FV/Ffs")
    sec = compact_ffs((profile2 / "FV/FVMAIN_COMPACT.Fv").read_bytes(), SEC)
    check_markers(sec, "SecMainRiscV64")
    payload_line, = [line for line in compact_inf.splitlines() if PAYLOAD.lower() in line.lower()]
    compact_inf = compact_inf.replace(payload_line, f"EFI_FILE_NAME = {payload}")
    compact = make_fv(repack, "FVMAIN_COMPACT", compact_inf, address).read_bytes()
    assert len(compact) == compact_size
    assert compact_ffs(compact, SEC) == sec != compact_ffs(ref_compact, SEC)
    packed = payload.read_bytes()
    assert compact_ffs(compact, PAYLOAD) == packed[:23] + bytes([packed[23] ^ 0xff]) + packed[24:]
    _, lzma_size = decode(compact_ffs(compact, PAYLOAD))
    fd = compact + ref_fd[compact_size:]
    package = ref_pkg[:offset] + fd + ref_pkg[offset + size:]
    assert package[:offset] == ref_pkg[:offset] and package[offset + compact_size:] == ref_pkg[offset + compact_size:]

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    files = {"SRA1-20.fd": fd, "firmware.bin": package}
    for name, data in files.items():
        (out / name).write_bytes(data)
    (out / "SHA256SUMS").write_text("".join(f"{sha(data)}  {name}\n" for name, data in files.items()))
    manifest = {
        "board": "Sophgo SG2042 SRA1-20",
        "branch": branch,
        "profile_format": "SRA1PERF v1",
        "timer_hz": 50000000,
        "reference": REFERENCE.name,
        "reference_firmware_sha256": sha(ref_pkg),
        "hardware_test": "pending",
        "sec": {"optimization": "-O2", "sha256": sha(sec)},
        "dxe_changed": {
            m: {"guid": g, "optimization": "-O0", "sha256": sha(after[g])}
            for m, g in DRIVERS.items()
        },
        "dxe_unchanged_count": len(before) - len(DRIVERS),
        "dxe_core_unchanged_sha256": sha(after[DXE_CORE]),
        "lzma_payload_bytes": lzma_size,
        "reference_lzma_payload_bytes": ref_lzma_size,
        "files": {name: {"bytes": len(data), "sha256": sha(data)} for name, data in files.items()},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
