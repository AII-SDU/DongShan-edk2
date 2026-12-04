# SRA1-20：202611 启动耗时优化

当前保留的组合为 **202308 NVMe 修复基准（BDS 10 秒）与 202611 NVMe 定向 v4**。
最终配置和包校验值见 [发布记录](sra1-20-release.md)。下文按日期保留各轮实验，
其中 v5 已退出候选，紧凑 v2b 为失败实验。

以同一台 SG2042（BMC 标识 SR0-2208A0）上的本地 `edk2-stable202308-264`
NVMe 修复版 `7e9f503` 为基准。应用改动的分支为 `edk2-stable202611`。
主口径为串口首条有效输出至首次出现 `GNU GRUB`，不含 GRUB 自身倒计时。
旧版三次冷启动中位数为 17.063298 秒，减少 10% 的目标为 **≤ 15.356968 秒**。
旧版使用 DTB，新版保持 ACPI。两者均选中原 GRUB 默认的 openEuler 6.6.127，
根盘为 `nvme0n1p2`。每次正常关机，确认 Off 后等待 5 秒再上电。

| 固件 | 有效冷启动 | 首条串口 → GRUB（秒） | OpenSBI → GRUB（秒） | 上电请求 → GRUB（秒） |
| --- | ---: | ---: | ---: | ---: |
| 202308 NVMe 修复版 | 3/3 | 17.063298 | 11.232942 | 25.077187 |
| 202611 SecO2-DxeCoreO2 | 3/3 | 32.247290 | 26.020137 | 40.222472 |
| 202611 快启 v1 | 3/3 | 20.968932 | 14.741670 | 28.982094 |
| 202611 NVMe 定向 v4 | 3/3 | **14.497754** | 8.270538 | 22.548064 |

[202308 实机报告](../Build/baseline/edk2-stable202308-264/20261127-sra1-nvme-timer/evidence/NVME-BOOT.md)
· [202611 优化前报告](../Build/sra1-20-bmc-test/20261127/runs/sg2042-202611-3x-20261127-01/samples/report.md)
· [三次分阶段诊断](../Build/sra1-20-fast-boot/20261127/sg2042-202611-profile-20261127-01/samples/report.md)
· [快启 v1 对比与串口验证](../Build/sra1-20-fast-boot/20261127/sg2042-202611-fast-ready-v1-01/COMPARISON.md)
· [v4 冷启动对比与逐轮数据](../Build/sra1-20-fast-boot/20261127/sg2042-202611-fast-nvme-v4-01/COMPARISON.md)

实机诊断显示，PCIe 根桥构造中的固定等待占 8.000 秒，固件菜单倒计时占 10.008 秒。
另有 PCIe 枚举约 3.20 秒、全量 ConnectAll 约 2.54 秒、SEC 解压约 0.12 秒。
候选 v1 优先缩短前两项，保留全量 PCIe 枚举、设备连接、启动项刷新和恢复路径。

- `SRA1_FAST_BOOT=TRUE` 时由 PCI 枚举钩子在访问交换芯片及其两个 NVMe 下游端口时检查设备是否就绪。
  各端口共享原 8 秒预算，配置空间返回 CRS、全 1 或读取失败时才轮询。
  钩子无法安装时继续使用原 8 秒固定等待。
- 默认固件菜单等待降到 1 秒。若沿用的有效值恰为旧默认 10 秒，本次启动采用 1 秒；
  不改写已保存的设置，其余设置值照常生效。F2、Esc 和 Shell 入口仍保留。
- 仅替换 `PciHostBridgeDxe`、`BdsDxe`、`PcdDxe` 三个 DXE 文件。
  SEC 和 DXE Core 沿用已实机验证的局部 `-O2`，PCI Bus 和 NVMe 驱动保持原样。
  FD 的变量区和刷写包的前级引导、设备树、分区布局核对一致。

2026 年 11 月 27 日，v1 通过 3 次冷启动，较优化前减少 11.278358 秒，
仍比目标多 5.611964 秒。BMC 任务 17 双路写入成功；冷启动均确认两块 NVMe、
原 GRUB 默认项、相同根盘读写挂载和 ACPI 启用。第 2 次在 Linux 阶段出现一次
soft lockup，最终到达登录提示；该告警发生在 GRUB 计时点之后。

紧凑版 v2 在 v1 基础上以 `SRA1_COMPACT_FV=TRUE` 将 FVMAIN_COMPACT 由
`0x800000` 缩到 `0x140000` 字节，去掉尾部填充。变量区仍为三个 64 KiB 区，
紧随固件卷；SEC、NOR 驱动和 PCD 默认地址同步使用新布局，SEC 栈和临时内存地址不变。
DXE 驱动及应用没有删减，前级引导代码和设备树保持一致。由于变量区物理位置移动，
作为独立布局测试；不能把旧布局的变量区绝对地址用于保存、恢复或更新。

[紧凑版 FD](../Build/sra1-20-fast-boot/20261127/202611-fast-compact-v2b/SRA1-20.fd)
· [紧凑版 BMC 升级包](../Build/sra1-20-fast-boot/20261127/202611-fast-compact-v2b/202611-fast-compact-v2b/obmc-bios.tar.gz)
· [紧凑版产物清单](../Build/sra1-20-fast-boot/20261127/202611-fast-compact-v2b/manifest.json)

2026 年 11 月 28 日，紧凑版经 BMC 任务 18 双路写入。ZSBL 读取 FD 的串口间隔从
5.778 秒降到了 1.015 秒，但固件更早进入 PCIe 枚举，结果在 8 秒就绪窗口耗尽时
没有发现启动盘，进入 UEFI Shell。本版没有有效启动样本，不用于部署。
[失败日志](../Build/sra1-20-fast-boot/20261127/sg2042-202611-fast-compact-v2b-01/samples/)
已归档。通过 BMC 任务 19 恢复 v1，重启和一次冷启动均回到原 GRUB/OpenEuler。

NVMe 定向版 v3 启用 `SRA1_NVME_BOOT_PATH=TRUE`，沿用 v1 的 FD 布局。
在已有首选启动项明确指向存储根桥下的 NVMe 且加载器可读时，仅连接该启动路径和控制台，
将网卡所在的 PCIe segment 4 延后。没有合适的启动项、存在 BootNext、固件 UI/恢复请求、
额外 Driver####/SysPrep####，或无法读到加载器时继续全量发现；首选项加载失败时
再连接全设备并重试一次。固件菜单的 1 秒设置在此实验中对应 400 ms 等待，
继续处理 F2/Esc 热键；GRUB 菜单未改动。

[定向版 FD](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v3/SRA1-20.fd)
· [定向版 BMC 升级包](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v3/202611-fast-nvme-v3/obmc-bios.tar.gz)
· [源代码差异（edk2）](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v3/edk2.patch)
· [源代码差异（平台）](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v3/platform.patch)

v3 刷写后的一次重启正常进入原来的 GRUB 和 openEuler，保留 ACPI、两块 NVMe
及 Linux 中的四个网卡 PCI 功能，但串口显示本次未命中定向路径。BMC 在采样前
发生任务记录重置，任务 20 与在线刷写日志不能再复核，因此没有将该次重启
或续跑作为冷启动样本。原始双路写入和串口证据仍保存在
[v3 刷写记录](../Build/sra1-20-fast-boot/20261127/sg2042-202611-fast-nvme-v3-01/samples/)。

v4 在不改 BootOrder 的前提下支持短 `HD(...)` 路径：只连接存储根桥下的
NVMe 控制器，按 GPT 分区 GUID 和分区号确认唯一匹配，再验证 EFI 加载器。
匹配失败或不能读取加载器时继续全量发现；响应维护热键时也会连接全设备。
此版仍保留原 FD 布局、ACPI 和 SEC/DXE Core 的局部 `-O2`。
串口记录选择定向路径或全量发现的原因。

2026 年 11 月 28 日，v4 经 BMC 任务 0 双路刷写。刷写后的第一次重启没有
可用 BootOrder 条目，走全量发现并成功登录。随后 3 次冷启动均命中 NVMe
定向路径，选中原 GRUB 默认项，Linux 启用 ACPI，两块 NVMe 可见，原根分区读写
挂载，均到达登录；Linux 的 `igb` 驱动也绑定了网卡的 4 个 PCIe 功能。

三次「首条串口 → GRUB」分别为 **31.642570、14.482865、14.497754 秒**，
中位数较旧版减少 **15.035%**，低于目标 0.859214 秒。三个样本全部纳入统计。
首轮在 PCI 资源分配完成后、串口控制台复位前出现 **17.533 秒**输出间隔，
后两轮同一段均为 **0.368 秒**。目前只定位到控制台准备区间，尚不能确定是
显示、USB、变量写入还是连接控制台。维护热键的全量发现分支已实现，尚未实机
验证；此结果只代表三次筛选的中位数达标。

[v4 FD](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v4/SRA1-20.fd)
· [v4 BMC 升级包](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v4/202611-fast-nvme-v4/obmc-bios.tar.gz)
· [v4 构建清单](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v4/manifest.json)
· [源代码差异（edk2）](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v4/edk2.patch)
· [源代码差异（平台）](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v4/platform.patch)

2026 年 11 月 30 日，v5 恢复 202611 原始的 UEFI BDS 菜单默认等待 **10 秒**。
8 秒是 DXE 中 PCIe 根桥原有的等待，与菜单倒计时无关。v5 删除 v4 的 400 毫秒
特例和平台缩短倒计时的覆盖逻辑，按原版以 1 秒为计时步长，并沿用原版读取已保存
`Timeout` 设置的行为。NVMe 定向路径、PCIe 就绪检测及 ACPI 保持启用。

[v5 FD](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v5-bds-default/SRA1-20.fd)
· [v5 BMC 升级包](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v5-bds-default/202611-fast-nvme-v5-bds-default/obmc-bios.tar.gz)
· [v5 构建清单](../Build/sra1-20-fast-boot/20261127/202611-fast-nvme-v5-bds-default/manifest.json)

v5 的实机数据保留在下方历史批次。后续对比只使用 v4；v5 退出候选。

| 候选 v1 产物 | 文件 |
| --- | --- |
| UEFI FD | [SRA1-20.fd](../Build/sra1-20-fast-boot/20261127/202611-fast-ready-v1/SRA1-20.fd) |
| BMC 升级包 | [obmc-bios.tar.gz](../Build/sra1-20-fast-boot/20261127/202611-fast-ready-v1/202611-fast-ready-v1/obmc-bios.tar.gz) |
| 校验与记录 | [SHA256SUMS](../Build/sra1-20-fast-boot/20261127/202611-fast-ready-v1/SHA256SUMS)、[源码补丁](../Build/sra1-20-fast-boot/20261127/202611-fast-ready-v1/platform.patch)、[构建报告](../Build/sra1-20-fast-boot/20261127/202611-fast-ready-v1/build-report.txt) |

测试包从本机已验证的 SEC/DXE Core 隔离产物重组。常规构建仍默认关闭
`SRA1_FAST_BOOT`，可以显式启用。当前源码已恢复归档 v4 的 BDS 逻辑。
在 README 的构建环境下，编译 v4 的设备连接和等待策略：

```sh
build -a RISCV64 -t GCC5 -b RELEASE -D ACPI_ENABLE \
  -D SRA1_FAST_BOOT=TRUE -D SRA1_NVME_BOOT_PATH=TRUE \
  -p Platform/Sophgo/SG2042Pkg/SRA1-20/SRA1-20.dsc
```

该命令默认将各模块编为 `-O0`，不会自动复现实测包中局部 `-O2` 的 SEC/DXE Core。
实测包的 FFS 重组依赖已归档的 GCC 实验输入；Build 下的原包和补丁为二进制对应证据。
当前提交核对 v4 归档中的所有改动文件内容一致，不以新构建替换原实测包。

首次刷写后的重启只校验功能。三次冷启动用于筛选，每次需到达 openEuler 登录提示；
[正式验收流程](sra1-20-bmc-boot-test.md)要求两版分别取得至少 20 个有效样本。

## 2026 年 11 月 30 日：每版五次冷启动

批次由串口机 `192.168.63.87` 后台顺序执行，首轮编号 `sg2042-matrix-5x-20261130-01`，
续测编号 `sg2042-matrix-5x-20261130-02`。
沿用同一台 SRA1-20、同一个默认 GRUB 启动项和根盘。每版先双路刷写并验证首次启动，
再做五次「正常关机 → 确认 Off → 等 5 秒 → 上电」。逐轮记录串口、GRUB 时间、
两块 NVMe、根分区读写挂载、ACPI/DTB 和登录状态。刷写后的首次启动、之前的三次样本
均不计入本批次。慢样本保留。首轮冷启动在第二块 NVMe 的端口等待 6.010 秒后
仍读回 `FFFFFFFF`，但原根盘和登录正常，首串口到 GRUB 为 22.875331 秒。
续测核对原刷写任务及固件校验值，沿用旧版板上固件从第 2 次继续。只缺第二块 NVMe
且通过其余功能检查的轮次仍计时，并单列功能异常；其他功能或控制异常停止测试。

| 顺序 | 固件 | 此轮用于比较的变化 |
| ---: | --- | --- |
| 1 | `202308-264-sra1-nvme-timer` | 旧版 NVMe 修复基准（DTB、BDS 默认 0 秒） |
| 2 | `202611-SecO2-DxeCoreO2` | 新版快启前对照（ACPI） |
| 3 | `202611-fast-ready-v1` | PCIe 就绪检测，BDS 等待 1 秒 |
| 4 | `202611-fast-nvme-v3` | NVMe 定向连接 |
| 5 | `202611-fast-nvme-v4` | 支持短 HD 路径，BDS 等待约 400 毫秒 |
| 6 | `202611-fast-nvme-v5-bds-default` | 保留 v4 定向连接，恢复 BDS 默认 10 秒 |

全局 `-O2`、紧凑 v2b 和未修复 NVMe 的旧版已知不能正常进入系统，无有效时间；
`202611-boot-profile` 仅用于分阶段诊断。早期 GCC 隔离构建另见
[GCC 优化记录](sra1-20-gcc-optimization-test.md)，本轮以 `SecO2-DxeCoreO2` 为快启前对照。

第 2 批次完成旧版 5 次和 202611 快启前对照 2 次。对照版第 3 次的正常关机请求返回
HTTP 200，但 120 秒内未达到 Off，请求未进入本轮上电步骤，所以没有新增启动计时。
2026 年 12 月 1 日，批次 `sg2042-matrix-5x-20261130-03` 核对电源状态和原刷写记录后，
保留原 7 个样本，从对照版第 3 次正常关机继续。关机串口独立归档，不参与启动计时。

第 3 批次累计完成 24 次。v3 五次均识别两块 NVMe，首串口到 GRUB 中位数 14.482621 秒，
本轮较旧版缩短 15.12%。v4 第 5 次正常关机请求返回 HTTP 200，但 120 秒仍为 On，
关机串口无输出。批次 `sg2042-matrix-5x-20261130-04` 核对原刷写后沿用板上 v4，
接着补测该轮，然后测 v5。

第 4 批次补齐 v4 的 5 次冷启动，均识别两块 NVMe；中位数 14.492605 秒，缩短 15.07%，
最慢一次 30.191352 秒。v5 双路写入及刷写后自动启动验证均通过，但首次正式冷启动
正常关机、确认 Off 并等待 5 秒再次上电后，600 秒内 UART 未收到任何数据，未计入样本。
复查确认主机为 Off、BMC 刷写任务未变；第 5 批次先验证一次正常上电，再续测 v5。

此批次报告位于串口机 `~/con_small_pc/logs/sg2042-matrix-5x-20261130-05/samples/MATRIX.md`。
本地同步副本：[每版五次冷启动报告](../Build/sra1-20-boot-matrix/20261130/sg2042-matrix-5x-20261130-05/MATRIX.md)。
查看已完成轮次与本轮达标线：

```sh
ssh -o BatchMode=yes aii-works@192.168.63.87 'cat ~/con_small_pc/logs/sg2042-matrix-5x-20261130-05/samples/MATRIX.md'
```

串口机上的 `monitor-2min.log` 每 120 秒记录一次刷写和取样进度。巡检只读，测试停止后自动退出。

主指标为「串口首条有效输出 → 首次 `GNU GRUB`」，含 UEFI BDS 倒计时，
不含 GRUB 倒计时。相对改善按本批旧版五次中位数计算，达标线为该中位数的 90%。
五次用于阶段比较，正式验收仍需扩大样本。

## 2026 年 12 月 1 日：旧版 BDS 10 秒对比 202611 v4

本地 `edk2-stable202308-264` 更新到 `01af80a`，平台提交为 `6ad6cf258`。
在原 NVMe 修复基准 `7e9f503` 上只把 `PcdPlatformBootTimeOut` 从 0 改为 10 秒。
继续使用原 DTB、50 MHz 计时设置、PCIe 初始化等待和 NVMe 修复。
[构建报告](../Build/baseline/edk2-stable202308-264/20261201-sra1-nvme-bds10/build-report-RELEASE.txt#L187)
确认 BdsDxe 获得 10 秒默认值。刷写包验证通过，BMC 镜像中 UEFI 分区外的字节与原基准一致。

候选使用之前已测试的 202611 NVMe 定向 v4 原包（ACPI、约 400 毫秒菜单等待）。
批次 `sg2042-bds10-v4-5x-20261201-01` 只刷写这两份包，并分别重新采 5 次冷启动。
维持同一台机器、原 GRUB 默认项、NVMe 根盘及 Off 后 5 秒再上电的条件。
结束时保留 v4。历史 0 秒基准与 v5 的样本继续归档。

[本轮清单](../Build/sra1-20-boot-matrix/20261201/sg2042-bds10-v4-5x-20261201-01/stage/manifest.json)
· [本轮报告](../Build/sra1-20-boot-matrix/20261201/sg2042-bds10-v4-5x-20261201-01/MATRIX.md)。
报告仍以首条串口输出至第一次出现 `GNU GRUB` 为主口径。两版的菜单等待设置不同，
改善百分比包含这部分差异。10% 目标线使用本轮旧版 10 秒设置的五次中位数重新计算。

该批次于北京时间 2026 年 12 月 1 日 15:07:09 完成，退出码 0。
两版分别完成 5/5 次冷启动，10 次均识别两块 NVMe、从原根分区读写挂载并进入 openEuler 登录。
每次日志均包含四个网卡 PCIe 功能，未记录 GRUB 后 soft lockup。v4 五次均命中 NVMe 定向路径。
两个版本的归档包 SHA-256、双路 BIOS Flash 写入证据及逐轮串口计时已复核。

| 版本 | 首条串口 → GRUB 中位数（秒） | 最短～最长（秒） | 上电请求 → GRUB 中位数（秒） |
| --- | ---: | ---: | ---: |
| 202308 NVMe 修复基准，BDS 10 秒 | 26.798958 | 26.797617～26.800024 | 34.832450 |
| 202611 NVMe 定向 v4 | 14.482885 | 14.481555～14.498175 | 22.547479 |

主指标中位数缩短 12.316073 秒，即 **45.957283%**，达到本轮 10% 的目标线 24.119062 秒。
按上电请求至 GRUB 的口径，中位数缩短 35.268754%。本轮 v4 未出现前次批次的约 30 秒慢样本。
结果包含旧版 10 秒与 v4 约 0.4 秒菜单等待的设置差异。
本轮为每版 5 次的阶段比较；自动报告的正式验收状态仍为 `insufficient`，
因为原正式验收规则要求每版至少 20 次样本。测试结束时保留 v4。

2026 年 12 月 2 日，按指定版本号生成用于区分 BMC Running image 的新包：
[202308-264](../Build/sra1-20-bios-versioned/20261202/202308-264/obmc-bios.tar.gz)
和 [202611（v4）](../Build/sra1-20-bios-versioned/20261202/202611/obmc-bios.tar.gz)。
同步更新 MANIFEST 与镜像头部的版本字段并重新签名。新包的各固件分区、布局及长度与本轮实测包一致，
逐字节核对 image-bmc 第 16 字节之后没有变化，全部包签名验证通过。
仅生成并本地校验新包，尚未刷写；原五次冷启动日志与原始包的 SHA-256 记录保持原样。
[版本变更说明与校验值](../Build/sra1-20-bios-versioned/20261202/README.md)。
