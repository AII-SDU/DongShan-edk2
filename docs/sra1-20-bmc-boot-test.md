# SG2042 启动对比：BMC 升级包与取样

本文记录最初的三包测试流程；最终选用的 202308 BDS 10 秒与 202611 v4 见
[发布记录](sra1-20-release.md)和[后续五次测试](sra1-20-fast-boot.md)。最初未修复的旧包不再作为有效基准。

执行主机为 `aii-works@192.168.63.87`。目标为 `SR0-2208A0`，BMC 地址 `192.168.63.229`。
升级任务、串口与电源操作沿用小主机上的 `/home/aii-works/con_small_pc/FIRMWARE_BOOT_TEST.md`。

本地包位于 [Build/sra1-20-bmc-test/20261127](../Build/sra1-20-bmc-test/20261127/)。按本轮目的选包：

| 标签 | 用途 | UEFI 来源 |
| --- | --- | --- |
| `baseline-202308-264` | 10% 验收的旧分支基准 | 本地 `edk2-stable202308-264` 的 2026 年 10 月 28 日 Pisces SG2042 RELEASE FD |
| `202611-SecO2-DxeCoreO2` | 无插桩的 202611 GCC 优化版，可用于正式对比 | 之前确认能启动的 `SecO2-DxeCoreO2` FD |
| `202611-boot-profile` | 定位阶段耗时 | 同优化配置的 `SRA1PERF v1` 诊断 FD |

三个包均来自 `SR1-20-cp` 的 `bios-pack/replace-sra1-20.sh`。
底包与目标机于 2026 年 11 月 26 日成功刷写的原厂包 SHA-256 一致。
三个包保留了底包的 FIP、ZSBL、OpenSBI、设备树、公钥和 MANIFEST，归档中都显示版本 `1.4.3`。
打包时原样放入对应 FD；旧基准的 `SRA1-20.fd` 分区从 `0x830000` 缩至 `0x7a0000`，只连带更新分区表的长度字段。
三份包均已离线检查签名、分区边界、原 FD 和非 UEFI 字节。用户此前确认旧分支曾启动到 GRUB，需核对当时固件的 SHA-256。
2026 年 11 月 27 日，本目录的旧基准包在 `SR0-2208A0` 上双路刷写成功（任务 `8`），但随后进入 UEFI Shell，未出现可用的 `FSx:` 或 GRUB，未取得有效样本。
用 [清单](../Build/sra1-20-bmc-test/20261127/manifest.json) 和 [SHA256SUMS](../Build/sra1-20-bmc-test/20261127/SHA256SUMS) 区分构建。

测试 BMC 升级包时直接选这里的 `obmc-bios.tar.gz`。仓库 RELEASE 导出的裸 `firmware.bin` 采用另一版 ZSBL 和 OpenSBI，混用会改变整段启动计时条件。

## 自动执行

自动化入口为 [boot_suite.py](../tools/sra1-20-boot-suite/boot_suite.py)，继续使用小主机现有的 `bios_update.py`、`boot_capture.py`、`boot_time.py` 和 `usb_serial.py`。
主流程：校验归档 → 更新一次 → 跟踪同一 Redfish 任务 → 匹配本次双路 Flash 日志 → 等待 OS 登录 → 每轮正常关机、确认 Off、上电、记录 GRUB 耗时并等到登录。
每份固件只刷一次；同一次刷写后的重启仅用于功能确认，不计入启动样本。

**部署与预检状态（2026 年 11 月 27 日）**：三份包和脚本已传到小主机的 `/home/aii-works/con_small_pc/firmware/boot-suite-20261127-sg2042-ab-01`，两种模式的 `plan` 均已通过。该目录的 `bmc_known_hosts` 来自已经与物理串口比对的 BMC RSA 公钥。已验证 BMC SSH 认证、`date` 和 `journalctl` 读取；未刷写或执行关机/上电。

**在小主机建立 BMC 日志连接**。登录小主机，在本次目录下用其 `bmc_known_hosts` 核验身份，再输入 BMC 密码。测试会复用该 SSH 控制连接读取 `journalctl`：

```bash
suite_home="$HOME/con_small_pc"
cd "$suite_home/firmware/boot-suite-20261127-sg2042-ab-01"
suite_bmc_socket="/run/user/$(id -u)/sg2042-bmc-boot-suite-01.sock"
ssh -M -S "$suite_bmc_socket" -fN -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile="$PWD/bmc_known_hosts" root@192.168.63.229
ssh -S "$suite_bmc_socket" -o BatchMode=yes root@192.168.63.229 date +%s
```

测试完成后可用 `ssh -S "$suite_bmc_socket" -O exit root@192.168.63.229` 关闭该连接。Redfish 密码另由脚本启动时隐藏输入一次，不写入归档。

固件或脚本变更后，从仓库根目录传输新一轮的包和脚本，并在小主机复核 SHA-256。用新 ID 避免覆盖。目标 BMC 未变化时，新目录可沿用上述经核验的 `bmc_known_hosts`：

```bash
bash tools/sra1-20-boot-suite/stage.sh sg2042-ab-01
ssh -t aii-works@192.168.63.87
```

登录小主机后，先执行离线 `plan`。进入维护窗口后，每版先试采一轮：

```bash
python3 boot_suite.py plan --manifest manifest.json
python3 boot_suite.py run --manifest manifest.json --insecure --apply --samples 1 \
  --ssh-control-path "$suite_bmc_socket" \
  --output-dir "$suite_home/logs/sg2042-ab-smoke-01" \
  --config-note "记录本次实际启动盘、启动项、UEFI 设置与外设"
```

上面 `--insecure` 沿用当前自签名配置；如有 BMC CA，可换成 `--ca-file`。如登录提示不同，用 `--login-marker` 指定实际标记。
同机正式对比使用新输出目录，去掉 `--samples 1`，默认两版各 20 个样本；每次确认关机后固定等待 5 秒再上电。
自动判定以**串口首条有效输出 → GRUB**的中位数减少至少 10% 为准，并同时报告 **OpenSBI → GRUB** 的改善率。
少于各 20 个有效样本的试跑会显示 `insufficient`，不判定正式达标。
如某版暂时无法启动，可用 `--variant 202611-SecO2-DxeCoreO2 --samples 3` 单独采集优化版。单版报告只汇总耗时，并保留 `insufficient` 状态。
2026 年 11 月 27 日已完成优化版 3 次实机冷启动，中位数分别为 32.247290 秒（首条串口输出 → GRUB）和 26.020137 秒（OpenSBI → GRUB）。三次均进入 openEuler 登录界面。
[优化版报告](../Build/sra1-20-bmc-test/20261127/runs/sg2042-202611-3x-20261127-01/samples/report.md)和[旧版阻塞证据](../Build/sra1-20-bmc-test/20261127/runs/sg2042-ab-3x-20261127-01/samples/baseline-202308-264/update/)已归档。
使用 `--mode profile` 可单独运行诊断版，默认三轮；输出每轮的 `stages.txt`，不纳入验收。脚本不在末尾自动恢复旧版，主机保留最后应用的固件。

每次运行会生成 `run.json`、`report.json`、`report.md`，每版独立保存更新任务、刷写 journal、自动重启和取样的串口原始数据、时间戳及控制记录。
离线重算报告：`python3 boot_suite.py report /path/to/run-directory`。
从工作站可用 `scp -r aii-works@192.168.63.87:/home/aii-works/con_small_pc/logs/sg2042-ab-smoke-01 ./` 取回证据。

离线集成测试使用小主机的 `boot_time.py` 解析器，通过管道模拟 UART、BMC 上传和电源操作：

```bash
SRA1_BOOT_HELPERS=/path/to/con_small_pc \
  python3 -m unittest discover -s tools/sra1-20-boot-suite -p 'test_*.py' -v
```

测试不连接 BMC，不操作真实电源。运行位置默认为小主机 `/home/aii-works/con_small_pc`，其他位置通过环境变量指定。

如果上传响应不明确、没有双路刷写成功证据、GRUB 或登录等待超时，自动流程停止并保留当时的固件和电源状态。
不要立即重跑 `run`。如有任务 URI，先按小主机文档，用原 `update/update.json` 继续 `bios_update.py watch`；
否则用 `check` 和对应时间的 BMC journal 核对。确认任务与主机状态后，再用新的输出目录开始后续测试。

## 传到小主机

从仓库根目录执行，先把 `firmware_tag` 改为本轮要测的标签。远端目录已存在时先对照 SHA-256，避免无意覆盖同名包。

```bash
firmware_tag=baseline-202308-264
firmware_run_dir="$PWD/Build/sra1-20-bmc-test/20261127"
firmware_target="aii-works@192.168.63.87"
firmware_remote_dir="/home/aii-works/con_small_pc/firmware/$firmware_tag"

(
  cd "$firmware_run_dir" &&
  sha256sum -c SHA256SUMS
) &&
ssh "$firmware_target" "mkdir -- '$firmware_remote_dir'" &&
scp "$firmware_run_dir/$firmware_tag/obmc-bios.tar.gz" "$firmware_target:$firmware_remote_dir/" &&
ssh "$firmware_target" "sha256sum -- '$firmware_remote_dir/obmc-bios.tar.gz'"
```

确认远端归档的 SHA-256 与本地一致，再按小主机文档用同一 `firmware_tag` 开始升级和测试。

## 如何取样

先逐个确认 BMC 任务完成、两路 Flash 成功并进入系统。原厂包保留作恢复和参考。
旧基准若无法启动，保留失败日志，先查兼容性；原厂样本不能替代旧分支基准。
旧基准和无插桩 202611 版使用相同的磁盘、启动顺序、外设和串口配置。两者的 UEFI 变量区布局不同，每次换版本后应记录有效设置及实际启动项，再开始对照取样。

每份包单独归档。每轮按正常关机到 BMC 报告 `Off` 后再上电的口径采集，先确认系统登录，再开始下一轮。先各采一次验证流程，再增加重复次数。
同口径分别计算「串口首条有效输出 → GRUB」和「OpenSBI → GRUB」的中位数。提升比例为
`(旧基准中位数 - 优化版中位数) / 旧基准中位数 × 100%`。
文档里的原厂 BIOS 样本单独列作参考。诊断版的 `console.bin` 用
`python3 tools/sra1-20-boot-profile/analyze.py console.bin` 解析阶段；诊断版数据不纳入 10% 验收。
