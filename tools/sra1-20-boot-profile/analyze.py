#!/usr/bin/env python3
"""Report the durations recorded in a SRA1-20 UART or SOL capture."""

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

PREFIX = "SRA1PERF v1 "
HEX = r"[0-9a-f]{1,16}"
RECORD = re.compile(rf"([a-z_]+) ({HEX}) ({HEX})((?: [a-z_]+={HEX})*)\s*$", re.I)
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
EARLY_DXE = {"pcie_wait", "pcie_root_setup", "nor_variable_read"}
RANK_STAGES = {
    "sec_decompress", "pcie_wait", "pcie_root_setup", "nor_variable_read",
    "pci_enumeration", "usb_hc_connect", "display_connect", "console_connect",
    "boot_logo", "connect_all", "boot_option_cleanup", "boot_option_refresh",
    "register_keys", "bds_wait", "boot_option_prepare", "boot_option_load",
}
EXPECTED = (
    "sec_entry", "sec_decompress", "sec_load_dxe", "pcie_wait",
    "pcie_root_setup", "nor_variable_read", "bds_entry", "pci_enumeration",
    "console_connect", "connect_all", "boot_option_check", "boot_option_cleanup",
    "boot_option_refresh", "bds_wait", "boot_option_load", "start_image",
)


@dataclass
class Record:
    name: str
    begin: int
    end: int
    fields: dict

    @property
    def ticks(self):
        return self.end - self.begin


def read_runs(lines):
    runs = []
    records = []
    bad = []
    for number, line in enumerate(lines, 1):
        _, found, payload = ANSI.sub("", line).partition(PREFIX)
        if not found:
            continue
        match = RECORD.fullmatch(payload)
        if not match:
            bad.append(number)
            continue
        stage, begin, end, raw_fields = match.groups()
        begin, end = int(begin, 16), int(end, 16)
        fields = {k: int(v, 16) for k, v in (f.split("=") for f in raw_fields.split())}
        if end < begin or (stage == "sec_entry" and fields.get("hz", 0) == 0):
            bad.append(number)
            continue
        if stage == "sec_entry" and records:
            runs.append(records)
            records = []
        records.append(Record(stage, begin, end, fields))
    if records:
        runs.append(records)
    return runs, bad


def covered(intervals, begin, end):
    ticks = 0
    last = begin
    for start, stop in sorted(intervals):
        start, stop = max(last, start), min(end, stop)
        if stop > start:
            ticks += stop - start
            last = stop
    return ticks


def report(records, fallback_hz):
    initial = next((r for r in records if r.name == "sec_entry"), None)
    hz = initial.fields["hz"] if initial else fallback_hz
    print(f"Timer: {hz:,} Hz")
    if not initial:
        print("No SEC entry marker; using fallback rate, capture may start mid-boot.")

    def ms(ticks):
        return ticks * 1000 / hz

    def describe(record):
        details = []
        for key, val in record.fields.items():
            if key == "hz":
                continue
            if key == "read_ticks":
                details.append(f"read_path_ms={ms(val):.3f}")
            elif key == "timeout_s" and val == 0xffff:
                details.append("timeout=wait_for_key")
            elif key in {"status", "option", "enable_mask"}:
                details.append(f"{key}=0x{val:x}")
            else:
                details.append(f"{key}={val}")
        return " ".join(details)

    zero = initial.begin if initial else min(r.begin for r in records)
    print(f"{'Stage':26} {'From start (ms)':>16} {'Duration (ms)':>15}  Details")
    for r in sorted(records, key=lambda row: (row.begin, -row.end)):
        print(f"{r.name:26} {ms(r.begin - zero):16.3f} {ms(r.ticks):15.3f}  {describe(r)}".rstrip())

    by_name = {r.name: r for r in records}
    if "sec_load_dxe" in by_name and "bds_entry" in by_name:
        start, end = by_name["sec_load_dxe"].begin, by_name["bds_entry"].begin
        if end >= start:
            known = covered([(r.begin, r.end) for r in records if r.name in EARLY_DXE], start, end)
            print(f"SEC DXE-load entry -> BDS entry: {ms(end - start):.3f} ms "
                  f"(not covered by PCIe wait/setup or NOR read: {ms(end - start - known):.3f} ms)")
    attempts = [r for r in records if r.name == "start_image"]
    if initial and attempts:
        for r in attempts:
            print(f"SEC entry -> StartImage attempt 0x{r.fields.get('option', 0):x}: "
                  f"{ms(r.begin - initial.begin):.3f} ms")
        print("Confirm the selected OS loader and boot result from the rest of the console log.")
    elif not attempts:
        print("No StartImage marker; boot may have stopped, taken another path, or log ended early.")
    missing = [name for name in EXPECTED if name not in by_name]
    if missing:
        print("Markers absent on the usual boot path: " + ", ".join(missing))
    candidates = sorted((r for r in records if r.name in RANK_STAGES and r.ticks > 0),
                        key=lambda r: r.ticks, reverse=True)[:5]
    if candidates:
        print("Longest measured operations (nested details omitted from ranking): "
              + "; ".join(f"{r.name} {ms(r.ticks):.3f} ms" for r in candidates))
    print("Parent spans overlap child spans; do not sum the rows.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+", help="UART/SOL log files; use - for standard input")
    parser.add_argument("--fallback-hz", type=int, default=50000000,
                        help="Timer frequency for a log missing its SEC entry marker")
    args = parser.parse_args()
    if args.fallback_hz <= 0:
        parser.error("--fallback-hz must be positive")
    result = 0
    for name in args.logs:
        try:
            data = sys.stdin.read() if name == "-" else Path(name).read_text(errors="replace")
        except OSError as error:
            print(f"{name}: {error}", file=sys.stderr)
            result = 1
            continue
        runs, bad = read_runs(data.splitlines())
        if bad:
            print(f"{name}: ignored malformed timing records on lines {', '.join(map(str, bad))}",
                  file=sys.stderr)
        if not runs:
            print(f"{name}: no valid {PREFIX.strip()} timing records", file=sys.stderr)
            result = 1
        for index, run in enumerate(runs, 1):
            print(f"\n{name} — boot {index}/{len(runs)}")
            report(run, args.fallback_hz)
    return result


if __name__ == "__main__":
    sys.exit(main())
