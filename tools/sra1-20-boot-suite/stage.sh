#!/usr/bin/env bash
set -euo pipefail

suite_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
suite_root=$(cd -- "$suite_dir/../.." && pwd)
suite_id=${1:-$(date +%Y%m%d-%H%M%S)}
if [[ ! "$suite_id" =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$ ]]; then
  printf '%s\n' '测试 ID 只能由字母、数字、下划线和连字符组成。' >&2
  exit 2
fi

suite_bundle=${2:-"$suite_root/Build/sra1-20-bmc-test/20261127"}
suite_host=aii-works@192.168.63.87
suite_remote="/home/aii-works/con_small_pc/firmware/boot-suite-$suite_id"
suite_ssh_options=(-o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=yes)

python3 "$suite_dir/boot_suite.py" plan --manifest "$suite_bundle/manifest.json"
python3 "$suite_dir/boot_suite.py" plan --manifest "$suite_bundle/manifest.json" --mode profile
ssh "${suite_ssh_options[@]}" "$suite_host" "umask 077 && mkdir -- '$suite_remote'"
scp "${suite_ssh_options[@]}" -r \
  "$suite_dir/boot_suite.py" "$suite_root/tools/sra1-20-boot-profile/analyze.py" "$suite_bundle/manifest.json" \
  "$suite_bundle/baseline-202308-264" "$suite_bundle/202611-SecO2-DxeCoreO2" "$suite_bundle/202611-boot-profile" \
  "$suite_host:$suite_remote/"
ssh "${suite_ssh_options[@]}" "$suite_host" \
  "cd '$suite_remote' && python3 boot_suite.py plan --manifest manifest.json && python3 boot_suite.py plan --manifest manifest.json --mode profile"
printf '已传输并校验：%s:%s\n' "$suite_host" "$suite_remote"
