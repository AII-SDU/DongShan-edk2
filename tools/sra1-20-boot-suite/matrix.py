#!/usr/bin/env python3
"""Run and summarize the SRA1-20 firmware matrix with per-boot checks."""

import argparse
from decimal import Decimal
from pathlib import Path
import re
import shutil
from statistics import median
import sys
import time

import boot_suite as suite


VERSIONS = {
    "202308-264-sra1-nvme-timer": "202308 NVMe 修复基准",
    "202611-SecO2-DxeCoreO2": "202611 快启前对照",
    "202611-fast-ready-v1": "202611 快启 v1",
    "202611-fast-nvme-v3": "202611 NVMe 定向 v3",
    "202611-fast-nvme-v4": "202611 NVMe 定向 v4",
    "202611-fast-nvme-v5-bds-default": "202611 NVMe 定向 v5，BDS 默认 10 秒",
    "202308-264-sra1-nvme-bds10": "202308 NVMe 修复基准，BDS 默认 10 秒",
}
BASELINE = next(iter(VERSIONS))
BDS10_BASELINE = "202308-264-sra1-nvme-bds10"
V4 = "202611-fast-nvme-v4"
MATRIXES = {
    "historical": tuple(tag for tag in VERSIONS if tag != BDS10_BASELINE),
    "bds10-v4": (BDS10_BASELINE, V4),
}
POWER_METRIC = "power_on_to_grub_s"
METRICS = (*suite.METRICS, POWER_METRIC)
ROOT_UUID = b"60f850dd-20a2-433a-ba79-d1ebe4a9951b"
DEFAULT_ENTRY = b"*openEuler (6.6.127-0.0.0.0.riscv64) 24.03 (LTS)"
NVME_PCI = {b"0002:04:00.0", b"0002:05:00.0"}
ROOT_NVME = {b"0002:04:00.0"}
FAST = b"SRA1-20: existing NVMe boot path ready."
NIC = rb"pci (0004:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]): \[8086:1521\]"


def verify_console(directory, *, permit_missing_secondary=False):
    tag = directory.parent.name
    log = (directory / "console.bin").read_bytes()
    detected = set(re.findall(rb"nvme nvme\d+: pci function (\S+)", log))
    checks = {
        "原 GRUB 默认项": DEFAULT_ENTRY in log,
        "原 Linux 根参数": bool(re.search(rb"Kernel command line: [^\r\n]* root=UUID=" + ROOT_UUID, log)),
        "两块 NVMe": detected == NVME_PCI,
        "NVMe 根分区读写": bool(re.search(
            rb"EXT4-fs \(nvme\d+n1p2\): re-mounted " + ROOT_UUID + rb" r/w\.", log)),
        "DTB 或 ACPI 模式与版本一致": (b"ACPI: Interpreter disabled" if tag in (BASELINE, BDS10_BASELINE)
                                    else b"ACPI: Interpreter enabled") in log,
        "系统登录": suite.LOGIN.encode() in log,
    }
    result = {
        "checks": checks,
        "nvme_pci": sorted(p.decode("ascii") for p in detected),
        "missing_secondary": detected == ROOT_NVME and all(
            passed for name, passed in checks.items() if name != "两块 NVMe"
        ),
        "nvme_fast_path": FAST in log,
        "igb_pci_functions": len(set(re.findall(NIC, log))),
        "soft_lockups_after_grub": log.partition(b"GNU GRUB")[2].count(b"watchdog: BUG: soft lockup"),
    }
    suite.write_json(directory / "functional.json", result)
    missing = [name for name, passed in checks.items() if not passed]
    suite.require(not missing or (permit_missing_secondary and result["missing_secondary"]),
                  f"{tag}/{directory.name}: 串口缺少 {', '.join(missing)}")
    return result


def resume_first_boot(source, root, state, api):
    previous = suite.read_json(source / "run.json")
    old, *pending = previous["variants"]
    item = state["variants"][0]
    suite.require(previous["state"] == "blocked" and previous["error"].endswith("boot-01: 串口缺少 两块 NVMe")
                  and old["state"] == "sampling" and old["tag"] == item["tag"] == BASELINE
                  and previous["samples"] == state["samples"]
                  and all(v["state"] == "pending" for v in pending), "不是可续测的旧版次盘缺失记录。")
    row, = old["runs"]
    archive = source / BASELINE
    update = archive / "update"
    sample = archive / "boot-01"
    record = suite.read_json(update / "update.json")
    after = suite.read_json(update / "after.json")
    control = suite.read_json(sample / "control.json")
    summary = suite.read_json(sample / "summary.json")
    suite.require(row["number"] == 1 and row["state"] == "blocked"
                  and control["state"] == "complete" and summary["complete_boots"] == 1
                  and summary["incomplete_boots"] == 0 and summary["captures"][0]["capture_finished"],
                  "首轮没有可保留的完整串口计时。")
    boot, = summary["captures"][0]["boots"]
    suite.require("power_on" in boot["phases"] and all(boot["durations"].get(k, 0) > 0 for k in METRICS),
                  "首轮缺少计时边界。")
    started = suite.read_json(update / "flash-window.json")["bmc_since_epoch_s"]
    proof = suite.flash_proof((update / "flash.jsonl").read_text(), record["last_task"], started)
    suite.require(record["image"]["sha256"] == old["sha256"] == item["sha256"]
                  == suite.file_sha(update / "obmc-bios.tar.gz"), "原刷写与当前清单固件不同。")
    with api.bmc() as bmc:
        now = api.snapshot(bmc)
    suite.require(now["system"]["PowerState"] == "On" and now["tasks"] == after["tasks"]
                  and now["bios_inventory"]["Version"] == after["bios_inventory"]["Version"] == item["version"],
                  "刷写任务记录、固件版本或上电状态已变化；不能沿用原刷写。")
    dest = root / BASELINE
    shutil.copytree(archive, dest)
    verify_console(dest / "update")
    result = verify_console(dest / "boot-01", permit_missing_secondary=True)
    suite.require(result["missing_secondary"], "首轮异常无法复核。")
    item.update(state="sampling", task_uri=record["task_uri"], flash_proof=proof,
                runs=[{"number": 1, "state": "complete",
                       "seconds": {k: boot["durations"][k] for k in METRICS}}])
    state["resumed_from"] = str(source)
    print(f"{BASELINE}: 已复核原刷写和首轮串口；从第 2 次冷启动继续。", flush=True)


def verify_power_on_from_off(api, directory):
    directory.mkdir()
    control = directory / "control.json"
    state = {"state": "starting", "counted_as_sample": False, "started_at": suite.utc()}
    suite.write_json(control, state)
    try:
        with api.bmc() as bmc, api.console(directory) as console:
            system = bmc.get(api.boot.SYSTEM)
            suite.require(system["PowerState"] == "Off", "验证上电前主机已离开 Off。")
            action = system["Actions"]["#ComputerSystem.Reset"]
            allowed = next(p["AllowableValues"] for p in bmc.get(action["@Redfish.ActionInfo"])["Parameters"]
                           if p["Name"] == "ResetType")
            suite.require("On" in allowed, "BMC 不支持正常上电。")
            bmc.authenticate_update()
            suite.require(bmc.get(api.boot.SYSTEM)["PowerState"] == "Off", "验证上电前主机已离开 Off。")
            console.connection.reset_input_buffer()
            console.start()
            state["power_on_requested_at"] = suite.utc()
            suite.write_json(control, state)
            state["power_on_http_status"] = api.boot.reset_system(bmc, action["target"], "On")
            suite.write_json(control, state)
            console.await_login(api.args.boot_timeout)
        verify_console(directory, permit_missing_secondary=True)
        state["state"] = "complete"
    except BaseException as error:
        state.update(state="blocked", error=f"{type(error).__name__}: {error}")
        raise
    finally:
        state["finished_at"] = suite.utc()
        suite.write_json(control, state)


def resume_shutdown_timeout(source, root, state, api, *, after_power_timeout=False):
    previous = suite.read_json(source / "run.json")
    error = previous.get("error", "")
    pattern = (r"SuiteError: \d+ 秒内未取得 b'OpenSBI v'。" if after_power_timeout else
               r"TimeoutError: 正常关机等待达到 \d+ 秒，当前电源状态为 On。")
    suite.require(previous["state"] == "blocked" and re.fullmatch(pattern, error), "原批次没有匹配的关机或上电超时。")
    suite.require(all(previous[k] == state[k] for k in ("samples", "target", "bmc", "port", "off_seconds", "helper_sha256")),
                  "原批次与续测环境不同。")
    pairs = list(zip(previous["variants"], state["variants"], strict=True))
    suite.require(all((a["tag"], a["sha256"]) == (b["tag"], b["sha256"]) for a, b in pairs),
                  "固件或顺序与原批次不同。")
    active, = [i for i, (item, _) in enumerate(pairs) if item["state"] == "sampling"]
    suite.require(all(a["state"] == ("complete" if i < active else "pending")
                      for i, (a, _) in enumerate(pairs) if i != active), "原批次版本完成状态不一致。")
    old, item = pairs[active]
    interrupted = old["runs"][-1]
    failed_boot = f"boot-{interrupted['number']:02d}"
    archive = source / item["tag"]
    control = suite.read_json(archive / failed_boot / "control.json")
    suite.require(interrupted["state"] == "blocked" and control["state"] == "blocked"
                  and control.get("shutdown_http_status") in (200, 202, 204) and control.get("error") == error,
                  "原批次中断记录不完整。")
    if after_power_timeout:
        suite.require(control.get("off_confirmed_at") and control.get("power_on_http_status") in (200, 202, 204)
                      and (archive / failed_boot / "console.bin").stat().st_size == 0,
                      "未能复核上电后串口无输出。")
    else:
        suite.require("off_confirmed_at" not in control and "power_on_requested_at" not in control,
                      "未能确认停止时尚未上电；不会自动续测。")
    with api.bmc() as bmc:
        live = api.snapshot(bmc)
    expected = "Off" if after_power_timeout else "On"
    suite.require(live["system"]["PowerState"] == expected
                  and live["tasks"] == control["before"]["tasks"]
                  and live["bios_inventory"]["Version"] == item["version"],
                  "电源状态或刷写记录已变化；不会自动续测。")
    recovered = []
    verified = []
    for i, (old, item) in enumerate(pairs[:active + 1]):
        archive = source / item["tag"]
        update = archive / "update"
        record = suite.read_json(update / "update.json")
        started = suite.read_json(update / "flash-window.json")["bmc_since_epoch_s"]
        proof = suite.flash_proof((update / "flash.jsonl").read_text(), record["last_task"], started)
        suite.require(record["image"]["sha256"] == item["sha256"] == suite.file_sha(update / "obmc-bios.tar.gz")
                      and old["task_uri"] == record["task_uri"], f"{item['tag']}: 归档刷写记录不匹配。")
        if i == active:
            after = suite.read_json(update / "after.json")
            suite.require(after["tasks"] == live["tasks"], "原刷写后出现了其他更新任务。")
        rows = old["runs"][:-1] if i == active else old["runs"]
        suite.require([r["number"] for r in rows if r["state"] == "complete"] == list(range(1, len(rows) + 1))
                      and len(rows) == (interrupted['number'] - 1 if i == active else state["samples"]),
                      f"{item['tag']}: 原批次采样轮次不连续。")
        verified.append((item, archive, rows, old, proof))
    for item, archive, rows, old, proof in verified:
        dest = root / item["tag"]
        shutil.copytree(archive, dest)
        is_active = old["state"] == "sampling"
        if is_active:
            (dest / failed_boot).rename(dest / f"interrupted-{failed_boot}")
        recovered.append((item, rows, old, proof))
    for item, rows, old, proof in recovered:
        item.update(state=old["state"], task_uri=old["task_uri"], flash_proof=proof, runs=rows)
    state["resumed_from"] = str(source)
    tag = pairs[active][1]["tag"]
    if after_power_timeout:
        if "previous_shutdown_failure" in previous:
            state["previous_shutdown_failure"] = previous["previous_shutdown_failure"]
        state["previous_boot_failure"] = f"{tag}/interrupted-{failed_boot}"
        suite.write_json(root / "run.json", state)
        suite.write_report(root, state)
        print(f"{tag}: 原刷写记录一致，主机已 Off；先做一次正常上电验证。", flush=True)
        verify_power_on_from_off(api, root / tag / "recovery-power-on")
    else:
        state["previous_shutdown_failure"] = f"{tag}/interrupted-{failed_boot}"
    print(f"保留 {sum(len(rows) for _, rows, _, _ in recovered)} 次启动；"
          f"沿用板上固件，从 {tag}/{failed_boot} 继续正常关机。", flush=True)


def matrix_report(directory):
    state = suite.read_json(directory / "run.json")
    entries = state["variants"]
    samples = state["samples"]
    complete = {}
    details = []
    for item in entries:
        tag = item["tag"]
        valid = []
        for row in item["runs"]:
            if row["state"] != "complete":
                continue
            sample = directory / tag / f"boot-{row['number']:02d}"
            functional = suite.read_json(sample / "functional.json")
            functional_ok = all(functional["checks"].values())
            suite.require(functional_ok or functional.get("missing_secondary"), f"{sample}: 功能检查未通过")
            serial, = suite.read_json(sample / "summary.json")["captures"][0]["boots"]
            times = [Decimal(str(row["seconds"][key])) for key in METRICS]
            suite.require(
                all(value == Decimal(str(serial["durations"][key])) for key, value in zip(METRICS, times)),
                f"{sample}: 串口时间与样本记录不一致",
            )
            valid.append((times, functional))
            details.append(
                f"| {VERSIONS[tag]} | {row['number']} | " + " | ".join(f"{t:.6f}" for t in times) +
                f" | {'是' if functional['nvme_fast_path'] else '否'} | {functional['igb_pci_functions']} |"
                f" {functional['soft_lockups_after_grub']} | {'正常' if functional_ok else '缺第二块盘'} |"
            )
        if valid:
            proof = item.get("flash_proof", {})
            suite.require(set(proof.get("chips", {})) == set(suite.FLASH_MESSAGES.values()),
                          f"{tag}: 缺少双路刷写证据")
        complete[tag] = valid

    base = complete.get(BDS10_BASELINE, complete.get(BASELINE, []))
    reference = median([x[0][0] for x in base]) if len(base) == samples else None
    target = reference * Decimal("0.90") if reference else None
    lines = [
        "# SRA1-20 每版五次冷启动", "",
        f"批次状态：{state['state']}。以串口首条有效输出 → 首次 `GNU GRUB` 为主口径。",
        "刷写后自动重启只验证功能；每次冷启动确认 Off 后等 5 秒。"
        "慢样本照常计入。只缺第二块 NVMe、原根盘正常并且到达系统登录的轮次仍计时，单列功能异常。"
        "含功能异常的版本只对比耗时，不判定完整功能达标。五次只用于阶段比较。", "",
    ]
    if target is not None:
        lines += [f"本轮旧版中位数 {reference:.6f} 秒，缩短 10% 的达标线为 {target:.6f} 秒。", ""]
    lines += [
        "| 版本 | 到达登录 / 计划 | 两盘正常 | 首串口 → GRUB 中位数 (s) | 最慢 (s) | OpenSBI → GRUB 中位数 (s) | 上电请求 → GRUB 中位数 (s) | 相对旧版 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in entries:
        tag = item["tag"]
        valid = complete[tag]
        fields = "— | — | — | — | —"
        if valid:
            timings = [x[0] for x in valid]
            main, sbi, power = map(median, zip(*timings))
            slowest = max(row[0] for row in timings)
            delta = f"{((reference - main) / reference * 100):+.2f}%" if reference and len(valid) == samples else "—"
            fields = f"{main:.6f} | {slowest:.6f} | {sbi:.6f} | {power:.6f} | {delta}"
        functional_count = sum(all(f["checks"].values()) for _, f in valid)
        lines.append(f"| {VERSIONS[tag]} | {len(valid)}/{samples} | {functional_count} | {fields} |")
    if "error" in state:
        lines += ["", "测试停止：" + state["error"]]
    if "previous_shutdown_failure" in state:
        lines += ["", f"原正常关机超时记录：`{state['previous_shutdown_failure']}/control.json`，不计入启动时间。"]
    if "previous_boot_failure" in state:
        lines += ["", f"原上电无串口输出记录：`{state['previous_boot_failure']}/control.json`，不计入启动时间。"]
    lines += [
        "", "| 版本 | 轮次 | 首串口 → GRUB (s) | OpenSBI → GRUB (s) | 上电请求 → GRUB (s) | NVMe 快路径 | 网卡 PCIe 功能数 | GRUB 后 soft lockup | NVMe 功能 |",
        "| --- | ---: | ---: | ---: | ---: | :---: | ---: | ---: | --- |",
        *details, "",
    ]
    output = directory / "MATRIX.md"
    temporary = output.with_suffix(".tmp")
    temporary.write_text("\n".join(lines), encoding="utf-8")
    temporary.replace(output)
    return output


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "matrix-report":
        print(matrix_report(Path(sys.argv[2])))
        return 0

    # Select the matrix explicitly in its manifest; old archives remain replayable.
    selector = argparse.ArgumentParser(add_help=False)
    selector.add_argument("--manifest", type=Path)
    selection, _ = selector.parse_known_args()
    matrix_name = suite.read_json(selection.manifest).get("matrix", "historical") if selection.manifest else "historical"
    suite.require(matrix_name in MATRIXES, f"未知对比组：{matrix_name}")
    suite.TAGS["formal"] = MATRIXES[matrix_name]
    if matrix_name == "bds10-v4":
        suite.BASELINE, suite.CANDIDATE = MATRIXES[matrix_name]
    suite.METRICS = METRICS
    original_snapshot = suite.Runtime.snapshot
    original_update = suite.Runtime.update
    original_cold_boot = suite.Runtime.cold_boot
    original_report = suite.write_report
    original_run = suite.suite

    def snapshot(self, bmc):
        from requests.exceptions import ReadTimeout

        for attempt in range(3):
            try:
                return original_snapshot(self, bmc)
            except ReadTimeout:
                if attempt == 2:
                    raise
                time.sleep(2)

    def update(self, package, directory):
        proof = original_update(self, package, directory)
        verify_console(directory)
        return proof

    def cold_boot(self, directory):
        times = original_cold_boot(self, directory)
        result = verify_console(directory, permit_missing_secondary=True)
        if result["missing_secondary"]:
            print(f"{directory.parent.name}/{directory.name}: 第二块 NVMe 缺失；保留计时并记录功能异常。", flush=True)
        return times

    def write_report(directory, state):
        state["functional_failures"] = [
            f"{item['tag']}/boot-{row['number']:02d}"
            for item in state["variants"] for row in item["runs"]
            if row["state"] == "complete" and not all(suite.read_json(
                directory / item["tag"] / f"boot-{row['number']:02d}" / "functional.json"
            )["checks"].values())
        ]
        result = original_report(directory, state)
        matrix_report(directory)
        return result

    def run(args, plan, api):
        config = args.manifest.with_name("resume.json")
        if not config.is_file():
            return original_run(args, plan, api)
        instruction = suite.read_json(config)
        source = Path(instruction["source"])
        kind = instruction.get("kind", "first_boot")

        def prepare(root, state, api):
            if kind == "first_boot":
                resume_first_boot(source, root, state, api)
            else:
                suite.require(kind in ("shutdown_timeout", "power_on_timeout"), "不支持的续测类型。")
                resume_shutdown_timeout(source, root, state, api, after_power_timeout=kind == "power_on_timeout")

        return original_run(args, plan, api, prepare=prepare)

    suite.Runtime.snapshot = snapshot
    suite.Runtime.update = update
    suite.Runtime.cold_boot = cold_boot
    suite.Runtime.capture_shutdown_console = True
    suite.write_report = write_report
    suite.suite = run
    return suite.main()


if __name__ == "__main__":
    raise SystemExit(main())
