#!/usr/bin/env python3
"""Run the SG2042 BIOS update and cold-boot comparison on the serial host."""

import argparse
import base64
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from decimal import Decimal
import fcntl
import getpass
import hashlib
import json
from pathlib import Path
import select
import shlex
import shutil
import statistics
import subprocess
import sys
import threading
import time

BASELINE = "baseline-202308-264"
CANDIDATE = "202611-SecO2-DxeCoreO2"
PROFILE = "202611-boot-profile"
TAGS = {"formal": (BASELINE, CANDIDATE), "profile": (PROFILE,)}
METRICS = ("first_line_to_grub_s", "opensbi_to_grub_s")
MIN_FORMAL = 20
TARGET = "SR0-2208A0"
BMC_HOST = "192.168.63.229"
PORT = "/dev/serial/by-path/pci-0000:00:14.0-usb-0:2:1.0-port0"
BAUD = 115200
LOGIN = "openeuler-riscv64 login:"
HELPERS = ("bios_update.py", "boot_capture.py", "boot_time.py", "usb_serial.py")
FLASH_UNIT = "obmc-flash-host-bios@*.service"
FLASH_MESSAGES = {
    "Successfully updated image-host0.": "image-host0",
    "Successfully updated image-host1.": "image-host1",
}


class SuiteError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise SuiteError(message)


def utc():
    return datetime.now(timezone.utc).isoformat()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def file_sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def make_plan(manifest_path, mode, variant=None):
    manifest = read_json(manifest_path)
    require(manifest["target_documented"] == TARGET, "固件清单的目标板型号不匹配。")
    require(manifest["machine_name"] == "ast2600-sophgo", "固件清单的 MachineName 不匹配。")
    plan = []
    require(variant is None or (mode == "formal" and variant in TAGS[mode]), "只能对正式对比的基准或候选版单独采样。")
    for tag in (variant,) if variant else TAGS[mode]:
        part = manifest["packages"][tag]
        path = manifest_path.parent / tag / "obmc-bios.tar.gz"
        require(part["package"] == f"{tag}/obmc-bios.tar.gz", f"{tag} 的归档路径不匹配。")
        require(path.stat().st_size == part["package_bytes"] and file_sha(path) == part["package_sha256"],
                f"{tag} 的归档大小或 SHA-256 不匹配。")
        plan.append({
            "tag": tag, "path": str(path.resolve()), "sha256": part["package_sha256"],
            "role": part["role"], "version": manifest["manifest_version"],
        })
    require(len({entry["sha256"] for entry in plan}) == len(plan), "基准和候选包不能是同一文件。")
    return plan


def epoch_us(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(dt.tzinfo is not None, "BMC 任务时间戳缺少时区。")
    return int(dt.timestamp() * 1_000_000)


def flash_proof(raw, task, since):
    """Find both chip-write results in one service invocation during this task."""
    require(task.get("TaskState") == "Completed" and task.get("TaskStatus") == "OK",
            "本次 BIOS 更新任务未成功完成。")
    begin = max(since * 1_000_000, epoch_us(task["StartTime"]))
    # The task's timestamps have second precision.
    end = (epoch_us(task["EndTime"]) // 1_000_000 + 1) * 1_000_000
    sessions = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        message = event.get("MESSAGE")
        if not isinstance(message, str) or message not in FLASH_MESSAGES:
            continue
        chip = FLASH_MESSAGES[message]
        stamp = int(event.get("__REALTIME_TIMESTAMP", 0))
        invocation = event.get("_SYSTEMD_INVOCATION_ID") or event.get("_PID")
        if invocation and begin <= stamp < end:
            key = (event.get("_SYSTEMD_UNIT", ""), invocation)
            sessions.setdefault(key, {})[chip] = stamp
    matched = [(key, hits) for key, hits in sessions.items() if hits.keys() == set(FLASH_MESSAGES.values())]
    require(len(matched) == 1, "未能从本次任务窗口中唯一匹配同一次刷写的 host0 和 host1 成功记录。")
    (unit, invocation), chips = matched[0]
    return {"unit": unit, "invocation": invocation, "chips": chips}


class SerialLog:
    """Keep a continuous exclusive serial capture until GRUB and login have appeared."""

    def __init__(self, api, directory, args):
        self.api, self.directory, self.args = api, directory, args
        self.progress = 0
        self.markers = (b"OpenSBI v", b"GNU GRUB", args.login_marker.encode("utf-8"))
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.thread = None
        self.error = None
        self.total = 0

    @contextmanager
    def open(self, connection=None):
        if connection is None:
            connection = self.api.serial.Serial(
                port=None, baudrate=BAUD, bytesize=8, parity="N", stopbits=1,
                timeout=0.2, exclusive=True,
            )
            connection.dtr = False
            connection.rts = False
            connection.port = self.args.port
            connection_scope = connection
        else:
            connection_scope = nullcontext(connection)
        with connection_scope, (self.directory / "console.bin").open("xb") as raw, (
            self.directory / "events.jsonl"
        ).open("x", encoding="utf-8") as events:
            self.connection, self.raw, self.events = connection, raw, events
            self.event("capture_started", port=self.args.port, baud=BAUD, data_bits=8, parity="N", stop_bits=1)
            try:
                yield self
            finally:
                self.stop.set()
                if self.thread is not None:
                    self.thread.join()
                self.event("capture_finished", received=self.total, sent=0)

    def event(self, kind, **fields):
        self.api.record_event(self.events, kind, **fields)

    def start(self):
        self.thread = threading.Thread(target=self.receive, name="boot-uart")
        self.thread.start()

    def receive(self):
        tail = b""
        try:
            while not self.stop.is_set():
                if not select.select([self.connection], [], [], 0.2)[0]:
                    continue
                data = self.connection.read(min(self.connection.in_waiting or 1, 65536))
                if not data:
                    continue
                self.event("receive", data_b64=base64.b64encode(data).decode("ascii"))
                self.raw.write(data)
                self.raw.flush()
                self.total += len(data)
                buf = tail + data
                while self.progress < len(self.markers):
                    marker = self.markers[self.progress]
                    index = buf.find(marker)
                    if index == -1:
                        tail = buf[-(len(marker) - 1):] if len(marker) > 1 else b""
                        break
                    self.progress += 1
                    buf = buf[index + len(marker):]
                if self.progress == len(self.markers):
                    return
        except Exception as error:
            self.error = error
        finally:
            self.ready.set()

    def await_login(self, timeout):
        self.ready.wait(timeout)
        if self.error is not None:
            raise SuiteError(f"串口采集失败：{self.error}") from self.error
        if self.progress != len(self.markers):
            raise SuiteError(f"{timeout} 秒内未取得 {self.markers[self.progress]!r}。")


class Runtime:
    capture_shutdown_console = False

    def __init__(self, args):
        self.args = args
        sys.path.insert(0, str(args.helpers_dir.resolve()))
        import bios_update
        import boot_capture
        import boot_time
        import usb_serial

        self.bios, self.boot, self.analyze = bios_update, boot_capture, boot_time.analyze_files
        self.serial, self.record_event = usb_serial.serial, usb_serial.record_serial_event
        self.password = getpass.getpass(f"BMC {BMC_HOST} 密码：")

    @contextmanager
    def bmc(self):
        bmc = self.bios.BMC(argparse.Namespace(
            bmc=BMC_HOST, user=self.args.user, insecure=self.args.insecure,
            ca_file=self.args.ca_file,
        ), password=self.password)
        try:
            yield bmc
        finally:
            bmc.close()

    def ssh(self, *command):
        options = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5"]
        if self.args.ssh_control_path:
            options.extend(["-S", str(self.args.ssh_control_path)])
        return subprocess.run(
            ["ssh", *options, f"{self.args.ssh_user}@{BMC_HOST}", shlex.join(command)],
            check=True, capture_output=True, text=True, timeout=30,
        ).stdout

    def console(self, directory):
        return SerialLog(self, directory, self.args).open()

    @contextmanager
    def shutdown_log(self, directory, connection):
        if self.capture_shutdown_console:
            capture = directory / "shutdown"
            capture.mkdir()
            with SerialLog(self, capture, self.args).open(connection) as console:
                console.connection.reset_input_buffer()
                console.start()
                yield
        else:
            yield

    def snapshot(self, bmc):
        snap = self.bios.snapshot(bmc)
        require(snap["system"]["Model"] == TARGET, "BMC 返回的系统型号不是 SR0-2208A0。")
        terminal = self.bios.FAILED_STATES | {"Completed"}
        require(all(task.get("TaskState") in terminal for task in snap["tasks"]),
                "BMC 仍有未完成任务；请先核对任务和刷写状态。")
        return snap

    def update(self, package, directory):
        record = directory / "update.json"
        before = int(self.ssh("date", "+%s").strip())
        write_json(directory / "flash-window.json", {"bmc_since_epoch_s": before})
        with self.bmc() as bmc:
            write_json(directory / "before.json", self.snapshot(bmc))
        with self.console(directory) as console:
            # Open and drain stale UART bytes before the update can reboot the host.
            console.connection.reset_input_buffer()
            console.start()
            with self.bmc() as bmc:
                code = self.bios.upload(bmc, argparse.Namespace(image=package, record=record))
            require(code == 0, f"上传没有得到明确成功响应；核对 {record}，不要重复上传。")
            with self.bmc() as bmc:
                code = self.bios.watch(bmc, argparse.Namespace(
                    record=record, timeout=self.args.update_timeout, interval=10,
                ))
            require(code == 0, f"更新未明确成功；保留并查询 {record}。")
            task = read_json(record)["last_task"]
            raw = self.ssh("journalctl", "--no-pager", "-o", "json", "--since", f"@{before}", "-u", FLASH_UNIT)
            (directory / "flash.jsonl").write_text(raw, encoding="utf-8")
            proof = flash_proof(raw, task, before)
            console.await_login(self.args.boot_timeout)
        with self.bmc() as bmc:
            after = self.snapshot(bmc)
            write_json(directory / "after.json", after)
            require(after["system"]["PowerState"] == "On", "更新后的主机未处于 On 状态。")
        return proof

    def cold_boot(self, directory):
        system_uri = self.boot.SYSTEM
        control = directory / "control.json"
        state = {"state": "starting", "started_at": utc()}
        write_json(control, state)
        try:
            with self.bmc() as bmc, self.console(directory) as console:
                before = self.snapshot(bmc)
                state["before"] = before
                require(before["system"]["PowerState"] == "On", "本轮起始主机状态不是 On。")
                system = bmc.get(system_uri)
                action = system["Actions"]["#ComputerSystem.Reset"]
                target = action["target"]
                allowed = next(p["AllowableValues"] for p in bmc.get(action["@Redfish.ActionInfo"])["Parameters"]
                               if p["Name"] == "ResetType")
                require({"GracefulShutdown", "On"} <= set(allowed), "BMC 不支持正常关机和上电。")
                bmc.authenticate_update()
                with self.shutdown_log(directory, console.connection):
                    state["shutdown_requested_at"] = utc()
                    write_json(control, state)
                    state["shutdown_http_status"] = self.boot.reset_system(bmc, target, "GracefulShutdown")
                    write_json(control, state)
                    self.boot.wait_power_off(bmc, self.args.shutdown_timeout)
                    state["off_confirmed_at"] = utc()
                    write_json(control, state)
                time.sleep(self.args.off_seconds)
                require(bmc.get(system_uri)["PowerState"] == "Off", "上电前主机已离开 Off 状态。")
                console.connection.reset_input_buffer()
                state["power_on_requested_at"] = utc()
                write_json(control, state)
                started = time.monotonic_ns()
                status = self.boot.reset_system(bmc, target, "On")
                after = time.monotonic_ns()
                console.event("power_on", time=state["power_on_requested_at"], monotonic_ns=started,
                              source="redfish_reset_on_request", http_status=status,
                              response_monotonic_ns=after, request_round_trip_s=(after - started) / 1e9)
                console.start()
                state["power_on_http_status"] = status
                write_json(control, state)
                console.await_login(self.args.boot_timeout)
            summary = self.analyze([directory / "events.jsonl"], interval="boot_to_grub")
            write_json(directory / "summary.json", summary)
            require(summary["complete_boots"] == 1 and summary["incomplete_boots"] == 0
                    and summary["captures"][0]["capture_finished"], "本轮应恰好有一条完整启动记录。")
            boot, = summary["captures"][0]["boots"]
            require("power_on" in boot["phases"] and all(boot["durations"].get(key, 0) > 0 for key in METRICS),
                    "本轮上电事件或两个有效计时区间缺失。")
            state.update(state="complete", login_marker=self.args.login_marker, finished_at=utc())
            return {key: boot["durations"][key] for key in METRICS}
        except BaseException as error:
            state["state"] = "blocked"
            state["error"] = f"{type(error).__name__}: {error}"
            raise
        finally:
            write_json(control, state)


def summarize(state):
    result = {"mode": state["mode"], "state": state["state"], "variants": {}, "comparisons": {},
              "primary_metric": METRICS[0], "minimum_formal_samples_per_variant": MIN_FORMAL}
    result["functional_failures"] = state.get("functional_failures", [])
    for item in state["variants"]:
        rows = [row["seconds"] for row in item["runs"] if row["state"] == "complete"]
        aggregate = {}
        for key in METRICS:
            values = [row[key] for row in rows]
            if values:
                aggregate[key] = {
                    "min": min(values), "max": max(values),
                    "mean": round(statistics.mean(values), 6), "median": statistics.median(values),
                }
        result["variants"][item["tag"]] = {
            "sha256": item["sha256"], "state": item["state"], "task_uri": item.get("task_uri"),
            "complete": len(rows), "planned": state["samples"],
            "failed": sum(row["state"] == "blocked" for row in item["runs"]),
            "aggregate_seconds": aggregate,
        }
    result["acceptance"] = "diagnostic" if state["mode"] == "profile" else "insufficient"
    if state["mode"] == "formal" and {BASELINE, CANDIDATE} <= result["variants"].keys():
        baseline, candidate = (result["variants"][k] for k in (BASELINE, CANDIDATE))
        for key in METRICS:
            if key not in baseline["aggregate_seconds"] or key not in candidate["aggregate_seconds"]:
                continue
            before = Decimal(str(baseline["aggregate_seconds"][key]["median"]))
            after = Decimal(str(candidate["aggregate_seconds"][key]["median"]))
            improvement = (before - after) / before * 100
            result["comparisons"][key] = {
                "baseline_median_s": float(before), "candidate_median_s": float(after),
                "improvement_pct": float(round(improvement, 6)), "reached_10_pct": improvement >= 10,
            }
        if state["state"] == "complete" and all(
            v["complete"] == state["samples"] >= MIN_FORMAL for v in (baseline, candidate)
        ):
            result["acceptance"] = (
                "pass" if result["comparisons"][METRICS[0]]["reached_10_pct"]
                and not result["functional_failures"] else "fail"
            )
    return result


def write_report(directory, state):
    report = summarize(state)
    write_json(directory / "report.json", report)
    lines = ["# SG2042 boot comparison", "", f"Acceptance: **{report['acceptance']}**", "",
             "| Variant | Valid / Planned | Failed | First output → GRUB median (s) | OpenSBI → GRUB median (s) |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for tag, row in report["variants"].items():
        medians = [row["aggregate_seconds"].get(key, {}).get("median") for key in METRICS]
        fields = " | ".join(f"{val:.6f}" if val is not None else "—" for val in medians)
        lines.append(f"| {tag} | {row['complete']}/{row['planned']} | {row['failed']} | {fields} |")
    for key, metric in report["comparisons"].items():
        lines += ["", f"- {key}: {metric['improvement_pct']:+.3f}%"]
    if "error" in state:
        lines += ["", "Stopped: " + state["error"]]
    if report["functional_failures"]:
        lines += ["", "Functional checks failed: " + ", ".join(report["functional_failures"])]
    (directory / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def suite(args, plan, api, *, prepare=None):
    root = args.output_dir.resolve()
    root.mkdir(parents=True, exist_ok=False, mode=0o700)
    state = {
        "mode": args.mode, "state": "running", "created_at": utc(),
        "target": TARGET, "bmc": BMC_HOST, "samples": args.samples, "port": args.port,
        "baud": BAUD, "off_seconds": args.off_seconds, "login_marker": args.login_marker,
        "config_note": args.config_note, "helper_sha256": {name: file_sha(args.helpers_dir / name) for name in HELPERS},
        "variants": [{**entry, "state": "pending", "runs": []} for entry in plan],
    }
    state_path = root / "run.json"

    def checkpoint():
        write_json(state_path, state)
        write_report(root, state)

    current = None
    try:
        if prepare is not None:
            prepare(root, state, api)
        checkpoint()
        for item in state["variants"]:
            current = item
            target = root / item["tag"]
            if item["state"] == "complete":
                require(len(item["runs"]) == args.samples and all(row["state"] == "complete" for row in item["runs"]),
                        f"{item['tag']}: 已完成版本缺少完整采样。")
                continue
            if item["state"] == "pending":
                print(f"{item['tag']}: 核对包并更新一次。", flush=True)
                update = target / "update"
                update.mkdir(parents=True)
                image = update / "obmc-bios.tar.gz"
                shutil.copyfile(item["path"], image)
                require(file_sha(image) == item["sha256"], "实际待上传的文件 SHA-256 不匹配。")
                item["state"] = "updating"
                checkpoint()
                proof = api.update(image, update)
                record = read_json(update / "update.json")
                require(record["image"]["sha256"] == item["sha256"], "更新记录的固件 SHA-256 不匹配。")
                after = read_json(update / "after.json")
                require(after["bios_inventory"]["Version"] == item["version"], "BMC 报告的 BIOS 版本不匹配。")
                item.update(state="sampling", task_uri=record["task_uri"], flash_proof=proof)
                checkpoint()
            require(item["state"] == "sampling", "缺少已刷写的固件状态。")
            for n in range(len(item["runs"]) + 1, args.samples + 1):
                row = {"number": n, "state": "running"}
                item["runs"].append(row)
                current = row
                directory = target / f"boot-{n:02d}"
                directory.mkdir()
                print(f"{item['tag']}: 正常关机和上电采样 {n}/{args.samples}。", flush=True)
                checkpoint()
                row.update(state="complete", seconds=api.cold_boot(directory))
                if args.mode == "profile":
                    analyzer = args.profile_analyzer
                    with (directory / "stages.txt").open("w", encoding="utf-8") as stream:
                        ret = subprocess.run([sys.executable, analyzer, directory / "console.bin"],
                                             stdout=stream, stderr=subprocess.STDOUT)
                    require(ret.returncode == 0, "未取得有效的 SRA1PERF 日志；检查 stages.txt。")
                checkpoint()
            item["state"] = "complete"
            checkpoint()
        state["state"] = "complete"
    except BaseException as error:
        if current is not None:
            current["state"] = "blocked"
        state.update(state="blocked", error=f"{type(error).__name__}: {error}")
        raise
    finally:
        state["finished_at"] = utc()
        checkpoint()
        print(f"本次测试证据：{root}", flush=True)
    return summarize(state)


@contextmanager
def lab_lock(helper_dir):
    with (helper_dir / ".sg2042-boot-suite.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise SuiteError("小主机上已有一轮 SG2042 测试在运行。") from error
        yield


def positive(value):
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("数值必须大于零。")
    return parsed


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="command", required=True)
    for name in ("plan", "run"):
        command = commands.add_parser(name)
        command.add_argument("--manifest", type=Path, required=True)
        command.add_argument("--mode", choices=TAGS, default="formal")
        command.add_argument("--variant", choices=TAGS["formal"], help="只采指定版本，单独报告耗时，不判定对比结果")
        if name == "plan":
            continue
        command.add_argument("--apply", action="store_true", help="实际刷写 BIOS 并循环关机/上电")
        command.add_argument("--output-dir", type=Path, required=True)
        command.add_argument("--config-note", required=True, help="记录启动盘、配置和外设等固定条件")
        command.add_argument("--samples", type=positive)
        command.add_argument("--helpers-dir", type=Path, default=Path("/home/aii-works/con_small_pc"))
        command.add_argument("--profile-analyzer", type=Path, default=Path(__file__).with_name("analyze.py"))
        command.add_argument("--user", default="root", help="BMC Redfish 账号")
        command.add_argument("--ssh-user", default="root", help="已配免交互认证、用于读取 BMC journal 的账号")
        command.add_argument("--ssh-control-path", type=Path, help="可复用事先建立的 BMC SSH 控制连接")
        tls = command.add_mutually_exclusive_group()
        tls.add_argument("--insecure", action="store_true")
        tls.add_argument("--ca-file")
        command.add_argument("--port", default=PORT)
        command.add_argument("--login-marker", default=LOGIN)
        command.add_argument("--off-seconds", type=positive, default=5)
        command.add_argument("--shutdown-timeout", type=positive, default=120)
        command.add_argument("--boot-timeout", type=positive, default=600)
        command.add_argument("--update-timeout", type=positive, default=1800)
    report = commands.add_parser("report")
    report.add_argument("run_directory", type=Path)
    return p


def main():
    args = parser().parse_args()
    try:
        if args.command == "report":
            result = write_report(args.run_directory, read_json(args.run_directory / "run.json"))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        plan = make_plan(args.manifest.resolve(strict=True), args.mode, args.variant)
        if args.command == "plan":
            print(json.dumps({"target": TARGET, "mode": args.mode, "plan": plan}, ensure_ascii=False, indent=2))
            return 0
        require(args.apply, "此操作会刷写 BIOS 并关机/上电。实际执行必须显式传入 --apply；可先运行 plan。")
        require(bool(args.config_note.strip()) and bool(args.login_marker.strip()), "配置说明与登录标记不能为空。")
        require(not args.output_dir.exists(), "输出目录须为新目录。")
        require(all((args.helpers_dir / name).is_file() for name in HELPERS), "小主机的四个原有辅助脚本不齐全。")
        require(Path(args.port).exists(), f"找不到串口：{args.port}")
        require(not args.ssh_user.startswith("-") and "@" not in args.ssh_user, "--ssh-user 需要是账号。")
        if args.mode == "profile":
            require(args.profile_analyzer.is_file(), "找不到 SRA1PERF 解析器。")
        args.samples = args.samples or (MIN_FORMAL if args.mode == "formal" else 3)
        with lab_lock(args.helpers_dir):
            report = suite(args, plan, Runtime(args))
        return 2 if report["acceptance"] == "fail" else 0
    except KeyboardInterrupt:
        print("测试中断。请先核对最近一次刷写与电源记录。", file=sys.stderr)
        return 2
    except Exception as error:
        print(f"测试停止：{error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr.rstrip(), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
