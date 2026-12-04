"""Offline integration with simulated BMC actions and a live pipe for UART bytes."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import struct
import tempfile
import termios
import threading
import time
from types import SimpleNamespace
import unittest

import boot_suite as runner

HELPER_DIR = Path(os.environ.get("SRA1_BOOT_HELPERS", "/home/aii-works/con_small_pc"))
EPOCH = 1795737600
STAMP = datetime.fromtimestamp(EPOCH, timezone.utc).isoformat()


def journal(*, partial=False):
    rows = []
    for idx, message in enumerate(runner.FLASH_MESSAGES):
        rows.append(json.dumps({
            "MESSAGE": message, "__REALTIME_TIMESTAMP": str(EPOCH * 1_000_000 + 200_000),
            "_PID": str(401 + idx if partial else 401),
            "_SYSTEMD_UNIT": "obmc-flash-host-bios@fake.service",
        }))
    return "\n".join(rows)


class PipePort:
    def __init__(self, **options):
        self.reader, self.writer = os.pipe()
        os.set_blocking(self.reader, False)
        self.sender = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        if self.sender is not None:
            self.sender.join()
        os.close(self.reader)
        os.close(self.writer)

    def fileno(self):
        return self.reader

    @property
    def in_waiting(self):
        return struct.unpack("I", fcntl.ioctl(self.reader, termios.FIONREAD, struct.pack("I", 0)))[0]

    def read(self, amount):
        return os.read(self.reader, amount)

    def reset_input_buffer(self):
        try:
            while os.read(self.reader, 65536):
                pass
        except BlockingIOError:
            pass

    def send_boot(self, *, login=True):
        parts = [b"\r\nSOPHGO ZSBL\r\n", b"Open", b"SBI v1.0\r\n", b"GNU G", b"RUB\r\n"]
        if login:
            parts += [b"openeuler-riscv64 ", b"login:"]

        def send():
            for part in parts:
                time.sleep(0.01)
                os.write(self.writer, part)

        self.sender = threading.Thread(target=send)
        self.sender.start()


def event(stream, kind, **fields):
    message = {"event": kind, "time": STAMP, "monotonic_ns": time.monotonic_ns(), **fields}
    stream.write(json.dumps(message) + "\n")
    stream.flush()


def installed_parser():
    spec = importlib.util.spec_from_file_location("fixture_boot_time", HELPER_DIR / "boot_time.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.analyze_files


class SimulatedLab(runner.Runtime):
    def __init__(self, args, fault=None):
        self.args, self.fault = args, fault
        self.calls = []
        self.count = 0
        self.power = "On"
        self.analyze = installed_parser()
        self.record_event = event
        self.boot = SimpleNamespace(
            SYSTEM="/system", reset_system=self.reset, wait_power_off=self.wait_power_off,
        )
        self.bios = SimpleNamespace(
            FAILED_STATES={"Exception"}, snapshot=self.read_snapshot, upload=self.upload, watch=self.watch,
        )
        self.serial = SimpleNamespace(Serial=self.new_port)

    def new_port(self, **options):
        self.port = PipePort(**options)
        return self.port

    @contextmanager
    def bmc(self):
        yield SimpleNamespace(get=self.get, authenticate_update=lambda: None)

    def read_snapshot(self, _bmc):
        return {"system": {"Model": runner.TARGET, "PowerState": self.power},
                "tasks": [], "bios_inventory": {"Version": "1.4.3"}}

    def get(self, path):
        if path == "/system":
            return {
                "PowerState": self.power,
                "Actions": {"#ComputerSystem.Reset": {"target": "/reset", "@Redfish.ActionInfo": "/action"}},
            }
        return {"Parameters": [{"Name": "ResetType", "AllowableValues": ["GracefulShutdown", "On"]}]}

    def upload(self, _bmc, args):
        self.count += 1
        self.calls.append("upload")
        record = {"image": {"sha256": runner.file_sha(args.image)},
                  "upload_state": "uncertain" if self.fault == "upload" else "accepted"}
        if self.fault != "upload":
            record["task_uri"] = f"/redfish/v1/TaskService/Tasks/{self.count}"
            self.port.send_boot()
        runner.write_json(args.record, record)
        return 2 if self.fault == "upload" else 0

    def watch(self, _bmc, args):
        self.calls.append("watch")
        record = runner.read_json(args.record)
        record["last_task"] = {"TaskState": "Completed", "TaskStatus": "OK",
                               "StartTime": STAMP, "EndTime": STAMP}
        runner.write_json(args.record, record)
        return 0

    def ssh(self, command, *args):
        return str(EPOCH) if command == "date" else journal(partial=self.fault == "flash")

    def reset(self, _bmc, _target, action):
        self.calls.append(action)
        self.power = "Off" if action == "GracefulShutdown" else "On"
        if action == "On":
            self.port.send_boot(login=self.fault != "login")
        return 200

    def wait_power_off(self, _bmc, _timeout):
        if self.power != "Off":
            raise AssertionError("Off must be confirmed before On")


class Integration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.args = argparse.Namespace(
            mode="formal", samples=2, port="/fake", off_seconds=0,
            config_note="offline simulation", login_marker=runner.LOGIN, helpers_dir=HELPER_DIR,
            output_dir=root / "run", boot_timeout=0.5, update_timeout=1, shutdown_timeout=1,
        )
        tags = (runner.BASELINE, runner.CANDIDATE)
        self.plan = []
        for tag in tags:
            source = root / tag
            source.write_text("fake package " + tag)
            self.plan.append({"tag": tag, "path": str(source), "role": "test",
                              "sha256": runner.file_sha(source), "version": "1.4.3"})

    def test_two_variant_repeated_boot_sequence(self):
        lab = SimulatedLab(self.args)
        report = runner.suite(self.args, self.plan, lab)
        pattern = ["upload", "watch"] + ["GracefulShutdown", "On"] * 2
        self.assertEqual(lab.calls, pattern * 2)
        self.assertEqual(report["acceptance"], "insufficient")
        for tag, row in report["variants"].items():
            self.assertEqual(row["complete"], 2)
            path = self.args.output_dir / tag / "boot-01"
            self.assertIn(b"login:", (path / "console.bin").read_bytes())
            self.assertTrue(runner.read_json(path / "summary.json")["captures"][0]["capture_finished"])

    def test_candidate_can_be_sampled_without_flashing_baseline(self):
        lab = SimulatedLab(self.args)
        report = runner.suite(self.args, self.plan[1:], lab)
        self.assertEqual(lab.calls, ["upload", "watch", "GracefulShutdown", "On", "GracefulShutdown", "On"])
        self.assertFalse((self.args.output_dir / runner.BASELINE).exists())
        self.assertEqual(report["variants"][runner.CANDIDATE]["complete"], 2)
        self.assertEqual(report["acceptance"], "insufficient")
        self.assertEqual(report["comparisons"], {})

    def assert_stops(self, fault, message, actions):
        lab = SimulatedLab(self.args, fault)
        with self.assertRaisesRegex(runner.SuiteError, message):
            runner.suite(self.args, self.plan, lab)
        self.assertEqual(lab.calls, actions)
        path = self.args.output_dir
        self.assertEqual(runner.read_json(path / "run.json")["state"], "blocked")
        self.assertEqual(runner.read_json(path / "report.json")["acceptance"], "insufficient")
        self.assertFalse((path / runner.CANDIDATE).exists())

    def test_uncertain_upload_stops_without_retry(self):
        self.assert_stops("upload", "不要重复上传", ["upload"])

    def test_flash_results_from_separate_invocations_are_rejected(self):
        self.assert_stops("flash", "唯一匹配", ["upload", "watch"])

    def test_grub_without_login_does_not_start_next_sample(self):
        self.assert_stops("login", "未取得", ["upload", "watch", "GracefulShutdown", "On"])
        path = self.args.output_dir / runner.BASELINE / "boot-01"
        self.assertIn(b"GNU GRUB", (path / "console.bin").read_bytes())
        self.assertEqual(runner.read_json(path / "control.json")["state"], "blocked")

    def test_staged_package_change_stops_before_upload(self):
        Path(self.plan[0]["path"]).write_text("changed package")
        self.assert_stops(None, "SHA-256 不匹配", [])


class Acceptance(unittest.TestCase):
    def test_exact_threshold_and_primary_metric(self):
        state = {"mode": "formal", "state": "complete", "samples": runner.MIN_FORMAL, "variants": []}
        for tag, primary in ((runner.BASELINE, 30.0), (runner.CANDIDATE, 27.0)):
            state["variants"].append({
                "tag": tag, "sha256": "fake", "state": "complete",
                "runs": [{"state": "complete", "seconds": dict(zip(runner.METRICS, (primary, 20.0)))}
                         for _ in range(runner.MIN_FORMAL)],
            })
        result = runner.summarize(state)
        self.assertEqual(result["acceptance"], "pass")
        self.assertFalse(result["comparisons"][runner.METRICS[1]]["reached_10_pct"])
        state["functional_failures"] = [runner.CANDIDATE + "/boot-01"]
        self.assertEqual(runner.summarize(state)["acceptance"], "fail")
        state["functional_failures"] = []
        state["variants"][1]["runs"].pop()
        self.assertEqual(runner.summarize(state)["acceptance"], "insufficient")


if __name__ == "__main__":
    unittest.main()
