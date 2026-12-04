# SRA1-20 启动计时诊断固件

本地分支 `edk2-stable202611`，Sophgo SG2042 SRA1-20，RISCV64 / RELEASE / GCC5。
以已确认正常启动的 `SecO2-DxeCoreO2` 为底包，新增 `SRA1PERF v1` 串口日志。
正常构建不受影响，`edk2-stable202308-264` 未改动。

[完整固件](../Build/sra1-20-boot-profile/firmware.bin) ·
[SRA1-20 FD](../Build/sra1-20-boot-profile/SRA1-20.fd) ·
[校验值](../Build/sra1-20-boot-profile/SHA256SUMS) ·
[产物清单](../Build/sra1-20-boot-profile/manifest.json)

导出的固件只更新了 SEC（仍为 `-O2`）和 DXE 卷里的
`PciHostBridgeDxe`、`FlashFvbDxe`、`BdsDxe`（仍为 `-O0`）。
另外 83 个 DXE 文件（含 `-O2` DXE Core、PCI Bus、NVMe、AHCI）、FD 变量区、完整包其他分区逐字节保持一致。
PCIe 等待值、设备连接策略、BootOrder、菜单配置及变量读写策略均沿用底包。
已核对编译参数、日志标记、固件卷校验和、DXE LZMA 往返解压和包的 SHA-256。待上板确认。

## 采集和分析

1. 按原有更新流程选择相应的诊断镜像，保持启动盘、启动顺序、UEFI 设置、外设和启动方式不变。
2. 串口使用 `115200 8N1`，也可以用现有 SOL。上电前开始保存原始输出，不按键，从冷开机录到 OS 加载器或内核首条输出。热重启单独保存；先各采一次验证，后续可以各采三次观察波动。
3. 如果盘不可见、进入 Shell 或启动失败，也保留完整日志。请在日志之外注明冷开机或热重启、启动盘类型和实际启动结果。

```sh
python3 tools/sra1-20-boot-profile/analyze.py cold.log warm.log
```

每行记录阶段名、起止 tick 和可选字段；原始数字是十六进制。
采样用 RISC-V 64 位 `time` CSR，平台配置和镜像内的六个 DTB 均声明 50 MHz。
解析器按 SEC 入口分隔每次启动，按日志中的计数频率换算毫秒，也会标出缺失的阶段和被截断的记录。
`start_image` 是固件即将调用 `StartImage` 的标记；可能指向菜单、Shell 或失败的启动项。
用后续串口输出和 `start_image_return` 确认哪次尝试进入了目标 OS。

| 日志 | 量的是什么 | 数值偏大时优先看 |
| --- | --- | --- |
| `pcie_wait`、`pcie_root_setup`、`pci_enumeration` | 固定 Stall、根端口配置、BDS 连接根桥并枚举设备 | 固定等待大：先量冷启动交换芯片就绪时间。枚举大：按根桥和设备再分解。 |
| `bds_wait` | 实际等待及生效的 `timeout_s` | 无人值守启动可以评估更短倒计时，同时核对 F2 等入口需求。 |
| `connect_all`、`usb_hc_connect`、`display_connect`、`console_connect` | 设备连接和控制台初始化 | 先确定哪个控制器或驱动耗时，再评估能否延后与启动无关的设备。 |
| `boot_option_check`、`boot_option_cleanup`、`boot_option_refresh` | 验证、清理和重新发现启动项 | `read_path_ms`、`attempts`、`found`、`bytes` 可判断验证时反复读取 EFI 文件是否值得优化。 |
| `boot_option_prepare`、`boot_option_load` | 启动项准备（可包含 ReadyToBoot 回调），以及连接路径、找文件、读文件、LoadImage | 对照预读和正式加载的用时；必要时拆分 PCIe 磁盘连接、文件系统读取和镜像加载。 |
| `nor_variable_read`、`sec_decompress` | 把 NOR 变量区读入 RAM；查找并解压 DXE 固件卷 | 大耗时才继续细分 SPI 传输或解压过程。 |

`bds_before_console`、`bds_after_console` 和 `boot_option_cleanup` 等总段包含各自子段；不可直接相加。
SEC 到 BDS 的未归因耗时也包含 DXE Core 装载、未单独插桩的驱动和日志开销。
日志在主要操作结束后输出，每次正常启动约几十行。同步串口输出会计入跨阶段墙钟时间，
而且插桩使压缩载荷略变。因此诊断版用于找瓶颈；10% 验收用关闭日志的正式固件，
与本地旧分支同板、同配置、同启动边界测量。第一条 SEC 标记之前还有前级固件运行，不包含在 SEC 到 `StartImage` 的时间内。

## 本机复现

当前 `prepare.py` 适配已提交的 v4 源码；默认关闭快启开关，用于观察完整发现路径。
历史诊断包沿用当时的源码快照与构建输入。`Build/`、`.local/` 为本机归档，不随 Git 分发。

在已配有原 GCC 实验工作区和 `SecO2-DxeCoreO2` 导出包的本地仓库执行。用新的工作目录保存插桩和构建产物：

```sh
work="$PWD/.local/sra1-20-boot-profile-rebuild"
python3 tools/sra1-20-boot-profile/prepare.py "$work/source"
bash tools/sra1-20-boot-profile/build.sh 0 "$work"
bash tools/sra1-20-boot-profile/build.sh 2 "$work"
python3 tools/sra1-20-boot-profile/export.py --work "$work" --out "$work/export"
```

两个中间构建只是供提取所需文件，最终测试用的是 `export.py` 导出的组合镜像。
