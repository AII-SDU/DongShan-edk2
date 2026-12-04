# SRA1-20 GCC 优化：第一轮 O0/O2 对照测试

本文为 GCC 隔离实验记录；最终选用配置见 [发布记录](sra1-20-release.md)。
正常 v4 源码构建保持设备驱动 `-O0`，不需要修改第三方模拟器子模块。
若仅为复现本节已知漏盘的全局 `-O2` 实验，可先应用已审核的告警修复：

```sh
git -C external-modules/MultiArchUefiPkg apply --unidiff-zero --check \
  ../../tools/pack/compat/MultiArchUefiPkg-object-alloc-status.patch
git -C external-modules/MultiArchUefiPkg apply --unidiff-zero \
  ../../tools/pack/compat/MultiArchUefiPkg-object-alloc-status.patch
```

已应用时无需重复执行。补丁作为实验输入保存，第三方子模块 gitlink 不变。

日期：2026-11-12。分支：本地 `edk2-stable202611`，平台：Sophgo SG2042 SRA1-20。
本轮只验证 GCC 优化级别对启动耗时的影响。
O0、O2 均已完成整固件构建和产物核查。板测反馈全局 O2 无法识别启动盘，系统无法启动。
`LzmaO2`、`SecO2-DxeO0` 和 `SecO2-DxeCoreO2` 均已成功启动。同源码 O0 的板测结果及耗时待补充。

## 2026-11-20 漏盘回归

仅调整本地 `edk2-stable202611` 的 SRA1-20。RELEASE 默认恢复为 `-O0`，
全局 `-O2` 仅用 `-D GCC_OPTIMIZATION_LEVEL=2` 显式构建。当前回归版不进入启动耗时对比。

第一轮确认正常启动的隔离固件为 [LzmaO2 完整包](../Build/sra1-20-o2-disk-regression/LzmaO2/firmware.bin)
或 [LzmaO2 FD](../Build/sra1-20-o2-disk-regression/LzmaO2/SRA1-20.fd)。
[同源码 O0 完整包](../Build/gcc-optimization-sra1-20-20261112/O0/firmware.bin)
或 [O0 FD](../Build/gcc-optimization-sra1-20-20261112/O0/SRA1-20.fd) 仍作为计算 GCC 收益的对照。

隔离版仅为 SRA1-20 增加 `-D GCC_LZMA_O2=TRUE` 选项。逐项核对 191 份实际编译参数，
只有 `LzmaDecompressLib` 最终使用 `-O2`，且该库仅被 SEC 链接。独立工作目录构建会改变调试路径和时间戳，
导出的隔离版因此使用 BaseTools `GenFv` 将优化后的 SEC 与第一轮 O0 的原始压缩 DXE 内容组合。
已验证 O0 的压缩区可逐字节重现，隔离版的压缩载荷、解压后的整个 DXEFV、FD 变量区及包内非 FD 内容均与第一轮 O0 逐字节一致。
两次构建成功，已验证 FV 头校验和和 LZMA 往返解压。用户确认 `LzmaO2` 上板正常启动，尚无启动耗时数据。
[校验值](../Build/sra1-20-o2-disk-regression/LzmaO2/SHA256SUMS) ·
[产物清单](../Build/sra1-20-o2-disk-regression/LzmaO2/manifest.json)

第二轮只扩大 SEC 的优化范围，测试 `SecO2-DxeO0`。
它直接复用漏盘版中逐字节相同的整个 `-O2` SEC 镜像，并保留 `LzmaO2` 中完全相同的 `-O0` 压缩 DXE 载荷和变量区。
PCIe、存储驱动及 BDS 均继续使用 `-O0`。产物通过 FV、解压和完整包校验，用户确认已成功启动。
[完整包](../Build/sra1-20-o2-disk-regression/SecO2-DxeO0/firmware.bin) ·
[FD](../Build/sra1-20-o2-disk-regression/SecO2-DxeO0/SRA1-20.fd) ·
[产物清单](../Build/sra1-20-o2-disk-regression/SecO2-DxeO0/manifest.json)

第三轮以已成功启动的 `SecO2-DxeO0` 为对照，测试 **`SecO2-DxeCoreO2`**。
保留同一个 `-O2` SEC 镜像，DXE 卷内只替换 DXE Core，采用第一轮全局 `-O2` 中的原始镜像，
包含其中静态链接的库。DXE 卷长度和 FFS 顺序保持一致，另外 85 个 FFS 内容逐字节一致，
包括 PCIe、存储驱动和 BDS。FD 变量区与包内其他分区保持一致。已通过固件卷、解压及完整包校验，用户确认已成功启动。
[完整包](../Build/sra1-20-o2-disk-regression/SecO2-DxeCoreO2/firmware.bin) ·
[FD](../Build/sra1-20-o2-disk-regression/SecO2-DxeCoreO2/SRA1-20.fd) ·
[校验值](../Build/sra1-20-o2-disk-regression/SecO2-DxeCoreO2/SHA256SUMS) ·
[产物清单](../Build/sra1-20-o2-disk-regression/SecO2-DxeCoreO2/manifest.json)

DXE Core 的 FFS 由 180,286 B 减至 122,942 B（约 −31.8%），LZMA 压缩载荷由 1,033,089 B
增至 1,053,995 B（约 +2.0%）。

第四轮以 `SecO2-DxeCoreO2` 为对照，测试 **`SecO2-DxeCoreO2-BdsO2`**。
只把 `BdsDxe` 换成全局 `-O2` 构建中对应的镜像，包含静态链接的 `PlatformBootManagerLib` 和 `UefiBootManagerLib`。
复核导出包后确认 SEC 和 DXE Core 不变，DXE 卷的长度、文件顺序及其余 85 个 FFS 内容保持一致。
PCIe、存储驱动继续使用 `-O0`，变量区及包内其他分区与第三轮逐字节一致。
[完整包](../Build/sra1-20-o2-disk-regression/SecO2-DxeCoreO2-BdsO2/firmware.bin) ·
[FD](../Build/sra1-20-o2-disk-regression/SecO2-DxeCoreO2-BdsO2/SRA1-20.fd) ·
[校验值](../Build/sra1-20-o2-disk-regression/SecO2-DxeCoreO2-BdsO2/SHA256SUMS) ·
[产物清单](../Build/sra1-20-o2-disk-regression/SecO2-DxeCoreO2-BdsO2/manifest.json)

`BdsDxe` 的 FFS 由 98,462 B 减至 69,790 B（约 −29.1%），LZMA 压缩载荷由 1,053,995 B
增至 1,070,064 B（约 +1.5%）。第四轮待上板。用同一块盘分别做冷启动和热重启，
确认原有启动项仍能自动启动。功能通过后，以同一开始标记和同一 OS 加载器输出对比两版耗时。

第一轮 O0/O2 的反汇编都保留了 PCIe 初始化发起的 `Stall(8000000)`，O2 定时器仍循环读取计数器。
两版九张 ACPI 表在表头声明的长度内逐字节一致。PCIe、NVMe、SATA 和分区驱动都已打入两版固件。
是否等到交换芯片实际就绪，仍需结合板上现象确认。

漏盘时记录启动盘类型及 UEFI Shell 输出，按设备路径定位这块盘：

| Shell 现象 | 优先排查 |
| --- | --- |
| `pci` 缺少 NVMe 端点或 SATA 控制器 | PCIe 链路、桥资源、配置空间访问和 MMIO 顺序 |
| `pci` 可见控制器，`map -r` 缺少对应 `BLK#` | NVMe 控制器和命名空间初始化，或 SATA/AHCI 的端口探测和 DMA |
| `map -r` 有 `BLK#`，缺少预期的 `FS#` | 分区识别与 EFI 系统分区读取 |
| `map -r` 有对应的 `FS#`，启动菜单无对应启动项 | 检查 EFI 加载器文件和 `bcfg boot dump`，再定位 BDS 清理与刷新启动项的行为 |

本机复现本轮隔离版：

```sh
bash .local/sra1-20-o2-disk-regression/build.sh O0
bash .local/sra1-20-o2-disk-regression/build.sh LzmaO2
python3 .local/sra1-20-o2-disk-regression/export.py
```

复用第一轮构建产物按顺序生成各轮隔离固件：

```sh
python3 .local/sra1-20-o2-disk-regression/export.py SecO2-DxeO0
python3 .local/sra1-20-o2-disk-regression/export.py SecO2-DxeCoreO2
python3 .local/sra1-20-o2-disk-regression/export.py SecO2-DxeCoreO2-BdsO2
```

## 固件与构建配置

| 项目 | 对照版 | 优化版 |
| --- | --- | --- |
| 编译优化 | `-O0` | `-O2` |
| 编译器 | xPack RISC-V GCC 15.2.0 | 相同 |
| 构建目标 | RISCV64 / RELEASE / GCC5，ACPI_ENABLE | 相同 |
| ISA / ABI | rv64gc / lp64 | 相同 |
| 其他源码与修复 | 本文所列修复 | 相同 |
| 平台配置 | 原有菜单等待、PCIe 等待、BDS、驱动和模拟器配置 | 相同 |

测试产物：

- [O2 firmware.bin](../Build/gcc-optimization-sra1-20-20261112/O2/firmware.bin)
- [O2 SRA1-20.fd](../Build/gcc-optimization-sra1-20-20261112/O2/SRA1-20.fd)
- [O0 firmware.bin](../Build/gcc-optimization-sra1-20-20261112/O0/firmware.bin)
- [O0 SRA1-20.fd](../Build/gcc-optimization-sra1-20-20261112/O0/SRA1-20.fd)
- [来源、构建记录及产物校验 manifest](../Build/gcc-optimization-sra1-20-20261112/manifest.json)
- [SHA256SUMS](../Build/gcc-optimization-sra1-20-20261112/SHA256SUMS)

`firmware.bin` 为已有验证包的同布局副本，只替换等长的 `SRA1-20.fd` 分区。
其余字节，包括分区表、FIP、ZSBL、OpenSBI、DTB/DTBO，均保持原包内容。
文件应按目标板已使用的更新方式选择，不能把 `.fd` 与完整 `firmware.bin` 混用。
构建机未执行刷写或重启。上板结果来自用户反馈。

## 源码改动

SRA1-20 DSC 新增 `GCC_OPTIMIZATION_LEVEL`，当前默认值为 `0`。RELEASE 使用：

```ini
GCC:RELEASE_*_RISCV64_CC_FLAGS = -O$(GCC_OPTIMIZATION_LEVEL) -DMDEPKG_NDEBUG
```

第一轮构建脚本显式传入优化级别，`-D GCC_OPTIMIZATION_LEVEL=0` 为对照版，`=2` 为全局优化版。DEBUG/NOOPT 的优化规则未调整。

开启优化后 GCC 的数据流分析暴露了以下告警。两版都包含相同修复，保留 `-Werror`：

| 位置 | 修复 | 与正常启动的关系 |
| --- | --- | --- |
| PlatformBm.c / GetOption | 将 OptionNumber 初始化为未分配哨兵 | 正常成功查找仍返回同一启动项 |
| Shell Comp.c / FileBufferInit | 初始化 Next 索引 | Shell 文件比较缓冲区初始化 |
| Shell Dmem.c / GetImageExecutionInfo | 每项先以 ImagePath 作为 ImageName 回退值 | 避免名称解析失败时使用未初始化或前一项指针 |
| HiiDatabaseDxe / GetNextStringId | 检查四处 Unicode 字符串获取调用的返回状态 | 分配失败时返回未找到，避免继续使用未定义的大小 |
| Emulator ObjectAlloc.c / ObjectAllocCreate | 在可选 OnCreate 回调循环前初始化 Status 为成功 | 无回调或空循环时也有确定状态 |

这些修复也适用于 O0；不能用未修复的原固件与修复后的 O2 直接宣称全部差异来自编译优化。
对应补丁已随产物保存为 `edk2.patch`、`edk2-platforms.patch`、`MultiArchUefiPkg.patch`。
原始 `Build/edk2-stable202611/` 和原验证工作目录中的 FD 保留。

## 已验证的构建结果

| 大小，单位 B | O0 | O2 | 变化 |
| --- | ---: | ---: | ---: |
| DXEFV 已用空间 | 6,163,352 | 4,651,928 | -24.52% |
| DXEFV 总解压空间 | 6,225,920 | 4,653,056 | -25.26% |
| LZMA 压缩载荷 | 1,033,089 | 1,180,890 | +14.31% |
| FVMAIN_COMPACT 已用空间 | 1,087,216 | 1,207,816 | +11.09% |
| SEC PE 镜像 | 53,696 | 26,624 | 缩小 |
| DXE Core PE 镜像 | 180,224 | 122,880 | 缩小 |
| BDS PE 镜像 | 98,304 | 69,632 | 缩小 |
| Emulator PE 镜像 | 978,944 | 622,592 | 缩小 |
| Shell PE 镜像 | 1,290,240 | 1,073,152 | 缩小 |
| FD 固定大小 | 8,585,216 | 8,585,216 | 相同 |
| 完整 firmware.bin 大小 | 42,401,792 | 42,401,792 | 相同 |

O2 的解压输出和主要模块变小，但压缩输入增加。
仅凭这些数据不能证明启动已经更快；CPU 执行、LZMA 解码和加载的综合变化要上板计时。
FD 和完整包受固定布局约束，文件总大小相同不代表内部代码大小相同。

已完成的核查：

- 两次整固件构建成功，最终日志没有编译告警或错误。
- 逐项核对 191 份模块/库 GNUmakefile：最终优化选项分别为 O0、O2，其余 CC_FLAGS 一致，NDEBUG 和 Werror 均保留。
- DXEFV 两版均为相同的 86 个 FFS 文件 GUID，驱动和应用没有裁剪。
- FV 头长度、签名及校验和通过。
- 两版 LZMA 内容均可解压，并与相应构建的 DXEFV 逐字节一致。
- 完整包的 14 个分区通过核对；非 FD 分区匹配预编译源组件，FD 外全部字节与原包一致。
- 原始 FD 的 SHA-256 保持 `974fceb530e53842420f0cb1c4b8a521788ef8d17191efdae0ac1b35ba8dec83`。
- 源码差异检查通过，保留源文件原有 CRLF 行尾。

文件校验值：

| 产物 | SHA-256 |
| --- | --- |
| O0/SRA1-20.fd | `46907afa543a3b1e6596931f98001cbd745bdf95b74b7c675e43c27c2e49068d` |
| O2/SRA1-20.fd | `3ea6361df940b119df6fe961246022576383bbc50bc1fd528d9660ce28ce0adb` |
| O0/firmware.bin | `a526a6380dd7bd4794923c5877b6deaabe58c798f4c167686c28b8d5de6c94b2` |
| O2/firmware.bin | `284055a988220327871fff0f5f6c58f83b967b7f63df7b61261f98d523b9f132` |

## 启动功能恢复后的计时步骤

1. 使用已确认的同一块 SRA1-20 和原有固件更新方式，先以 O0 做功能和计时对照，再测试通过启动验证的优化版。
   每次记录实际使用文件的 SHA-256。
2. 首次更新后先验证 NVMe、控制台、系统启动及变量保存；首次启动单独记录，避免将变量初始化成本混入后续稳定启动比较。
3. 两版保持相同的实际 Timeout、BootOrder/BootNext、模拟器和串口设置，核对持久化变量，不能只看 DSC 默认值。
   保持相同的外设、启动盘、OS loader、ACPI/DTB 和 OS。
4. 首轮每版至少测 5 次冷启动和 5 次热重启，分别统计；再补测一次 O0 检查是否有环境漂移。
   同时记录漏盘、启动失败和异常情况。需要正式确认收益时再扩大样本。
5. 优先使用一致的 SEC 入口到 loader StartImage 边界。
   当前 RELEASE 不一定提供这两个串口标记；若没有，首轮可统一采用外部上电/复位事件到固定 loader 输出的边界，
   将其明确标成完整路径测量。不能把“第一条可见 UEFI 输出”自动当成 SEC 入口。
6. 串口采集时使用主机单调时钟为事件计时；Linux 日志中从零开始的内核时间不包含此前的 UEFI 耗时。
   若需要分阶段定位，再给两版加入完全相同的少量计时点，单列测量开销。

收益计算为 `GCC 收益 = (T_O0 - T_优化版) / T_O0 × 100%`，冷/热启动分别报告中位数、P95 和失败次数。
可使用产物目录中的 `results-template.csv`，将优化版列标明具体配置。没有计时数据的格子保持空白。

本轮 O0 是相同新版源码的实验对照。
最终“比本地 edk2-stable202308-264 SG2042 基准快 10%”仍需要另行与旧分支实测比较，
不能把本轮 GCC 收益直接当成最终达标结果。

## 本机复现

```sh
bash .local/gcc-optimization-sra1-20-20261112/build.sh 2
bash .local/gcc-optimization-sra1-20-20261112/build.sh 0
python3 .local/gcc-optimization-sra1-20-20261112/collect.py
```

该脚本复用本机已经验证的 GCC wrapper、iASL 和主机依赖；它只构建、核查和导出文件。
完整构建日志位于 `.local/gcc-optimization-sra1-20-20261112/O0/build.log` 和 `O2/build.log`。
原有分析见 [构建与执行路径分析](sra1-20-boot-execution-analysis.md)。
