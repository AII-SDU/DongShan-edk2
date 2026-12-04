# edk2-stable202611：SG2042 SRA1-20 构建与启动执行路径分析

日期：2026-11-11。分析对象是当前本地 `edk2-stable202611` 的 Sophgo SG2042 SRA1-20。
性能验收基准仍是本地 `edk2-stable202308-264` 的 Sophgo SG2042 平台，
目标为相同板卡、外设、功能及计时范围下，优化新版耗时不超过旧基准的 90%。
两分支提交和平台入口对应关系见 [分支对比报告](boot-time-comparison.md)。

本次核对源码、生成的 GNUmakefile、原始编译命令、RISC-V 反汇编和实际 FV 文件。
另外从原始命令隔离重编译了若干 C 文件，保留了编译告警；没有修改固件源码、覆盖原构建产物或上板操作。
以下体积和代码生成结果可以本地复核，启动耗时收益仍需板上测量。

2026-11-12 后续进展：[GCC O0/O2 第一轮测试](sra1-20-gcc-optimization-test.md)
已完成同配置整固件构建及产物核查，上板耗时待测。本文保留初次分析时的源码状态和数据。

## 1. 最值得优先做的改变

| 优先级 | 优化对象 | 已确认的执行或构建开销 | 建议 |
| --- | --- | --- | --- |
| P0 | GCC5 RELEASE 代码生成 | SEC、LZMA、DXE Core、BDS、BaseMemoryLib 的实际 C 编译参数均没有 `-O` | 先验证 `-O2`，以 `-Os` 作对照；解决优化构建告警后再做整镜像验证 |
| P0 | BDS 镜像预读 | 每次清理启动项时读所有 Boot#### 的候选镜像，释放后实际启动又读取所选镜像 | 正常路径直接尝试 BootNext/BootOrder，深度检查放到失败、设备变化或维护路径 |
| P1 | 全设备连接 | 控制台前已连接部分设备，之后仍 ConnectAll 和全量刷新 | 正常路径连接必要控制台和目标设备；保留完整失败回退 |
| P1 | DXEFV 的内容和布局 | SEC 一次性解压整个 DXEFV，包含 Shell、模拟器及未关闭的 IPv4/PXE 栈 | 按产品功能裁剪；需要保留的维护应用可评估独立、按需解压的 FV |
| P1 | SPI NOR 读变量区 | 192 KiB 按 PageSize 拆读，每次重复发命令和地址，FIFO 逐字节搬运 | 验证连续读、较大事务及控制器支持的 FIFO 访问方式 |
| P2 | 非目标介质、GOP、日志 | SD/USB/SATA 初始化、显示及同步输出取决于实际外设和连接路径 | 逐设备计时后延后非必要工作；保留维护和恢复能力 |
| 单列 | 8 秒 PCIe 等待、10 秒菜单默认等待 | 存在确定的等待请求，但与编译和 CPU 执行开销不同 | PCIe 按供电/复位及拓扑证据优化；菜单按产品策略处理 |

优先级依据是证据充分程度、覆盖的执行阶段和实施依赖，不代表已经测得各项耗时排序。
编译优化、模块裁剪和连接策略的收益会重叠，应逐项测量后再测试组合。

## 2. 实际启动链：SEC → DXE → BDS

```text
前级引导加载固件并传入 DTB
  → SecStartup
      串口、HOB、DTB 内存/平台信息、库构造函数
      DecompressFirstFv：整体解压 DXEFV
      加载/重定位 DxeCore
  → DXE Core
      驱动发现、依赖调度、加载/重定位、库构造函数、入口执行
      APRIORI 中的 SPI/NOR/FlashFVB 初始化和变量区读取
      PCI Host Bridge 库构造函数中的 8 秒等待
  → BDS
      BeforeConsole：PCI 根桥、USB、显示和控制台准备
      AfterConsole：Logo → ConnectAll → CleanupBootOptions → RefreshAllBootOption
      默认菜单等待
      BootNext / BootOrder：加载并 StartImage(OS loader)
```

依据：

- `edk2-platforms/Silicon/Sophgo/SG2042Pkg/Sec/SecMain.c:54`，解压调用在 `:105`。
- `edk2/EmbeddedPkg/Library/PrePiLib/PrePiLib.c:59`、`:224`。
- `edk2/MdeModulePkg/Core/Dxe/Dispatcher/Dispatcher.c:454`、`:518`。
- `edk2-platforms/Silicon/Sophgo/SG2042Pkg/Library/PlatformBootManagerLib/PlatformBm.c:801`、`:895`。

这里没有独立 PEI Core；`MemoryPeimInitialization` 等名称不能作为 DDR training 或全内存测试的证据。
SEC 的内存代码主要解析 DTB 并建立 HOB，DXE 使用 NullMemoryTest。
不能通过“跳过这里的 DDR training/全内存测试”获取提速。

应区分三个层次：文件被打包、驱动被加载并执行入口、驱动绑定设备并初始化硬件。
应用被放进 FV 不等于每次执行应用入口；驱动入口也可能只注册 DriverBinding，硬件成本在 ConnectController 时才发生。
APRIORI 同时引用正常 INF 清单中的驱动用于排序，不代表该驱动执行两遍。

## 3. P0：当前 RELEASE 实际未启用 GCC 编译优化

### 证据和覆盖范围

`edk2/BaseTools/Conf/tools_def.template:1032` 的 `GCC5_RISCV_ALL_CC_FLAGS` 没有优化级别；
`:1043` 的 RISCV64 定义沿用它；`:1661` 的 GCC5 规则也只追加 `-save-temps`。
其他架构通用 flags 中出现 `-Os`，并不会使 RISCV64 继承这一选项。

SRA1-20 DSC 的 `:114` 仅为 RELEASE 加上 `-DMDEPKG_NDEBUG`。
关闭 DEBUG/ASSERT 与启用编译优化是不同的设置。

实际核对 `.local/edk2-stable202611-validation/Build/SRA1-20/RELEASE_GCC5/RISCV64/`
中的 191 份模块/库 GNUmakefile，其 `CC_FLAGS` 都没有显式 `-O`。
又用构建日志中的真实编译命令确认了 LZMA、SEC、DXE Core、BDS 和公共内存库。
没有优化选项时 GCC 默认为 `-O0`。

这份构建使用 EDK2 的 `GCC5` 工具链标签，实际编译器为 xPack GCC 15.2.0。
本地 wrapper 没有偷偷加入优化选项，实际命令后面的 `-mabi=lp64` 覆盖 wrapper 前面的 `lp64d` 默认值。
实验应保持现有 ISA/ABI，不要顺带更改。

`LzmaDec_DecodeReal_3` 的未优化反汇编有 288 字节栈帧、大量局部变量栈读写。
这类解码循环、CopyMem/ZeroMem、PE 加载/重定位、协议和设备路径遍历都会受到未优化代码的影响。
`-g` 和 `-save-temps` 本身主要影响编译产物/构建过程，不能把删除它们当成运行时优化。

### 隔离重编译结果

复用现有构建日志中的原始命令，将 `.obj`、依赖和临时文件输出隔离，只改变优化级别。
没有改变源代码、ISA、ABI、DEBUG 开关或链接策略。
统计各目标文件所有 `.text*` 段之和，不包含调试段、只读数据和最终 PE/FFS 对齐。

| 源文件 | 原构建/重编译 `-O0` | `-O2` | `-Os` |
| --- | ---: | ---: | ---: |
| LzmaDec.c | 15,298 B | 6,402 B | 5,558 B |
| BaseMemoryLib/CopyMem.c | 964 B | 400 B | 408 B |
| BaseMemoryLib/SetMem.c | 374 B | 212 B | 188 B |

`-O2` 对 LZMA 的文本段缩减 58.15%，CopyMem 缩减 58.51%。
优化后函数存在内联/合并，不能只比较同名函数的符号长度推算循环执行次数。
这些数据证明代码生成存在明显优化空间，不等于启动时间降低相同比例，也不能证明 `-Os` 比 `-O2` 执行更快。

`PlatformBm.c` 的 `-O2` 和 `-Os` 编译均被现有 `-Werror` 阻止：
`GetOption()` 的 `OptionNumber` 在 `PlatformBm.c:721` 触发 `-Wmaybe-uninitialized`。
当前循环中变量在找到匹配项时赋值，否则返回未分配值；这是需要检查并消除的编译诊断，不能据此直接认定已发生未初始化读取。
可用未分配哨兵初始化变量并简化返回流程，再做完整优化构建；不要通过全局关闭 `-Werror` 掩盖其他问题。

建议先做平台范围的候选配置，例如将 SRA1-20 `[BuildOptions]` 中现有 RELEASE 规则调整为：

```ini
GCC:RELEASE_*_RISCV64_CC_FLAGS = -O2 -DMDEPKG_NDEBUG
```

保留现有 NDEBUG 和其他 flags，并复核生成的每个关键模块 GNUmakefile 和真实编译命令。
然后比较整镜像 `-O2` 与 `-Os`，必要时仅对解压/内存/加载热路径使用 `-O2`。
LTO、激进 ISA 调优或手写汇编放在这一轮之后单独验证。

旧分支的 GCC5 RISCV64 tools_def 和平台 RELEASE BuildOptions 同样没有设置 `-O`。
因此这是两版共存的优化机会，不能称作新版独有退化；旧版部署产物是否曾额外传参还需其构建命令确认。

复现与记录：

```sh
python3 .local/boot-execution-analysis/compare-optimization.py
```

结果在 `.local/boot-execution-analysis/optimization-results.json`，同目录保留逐文件命令、符号表和告警。

## 4. P1：减少 SEC 必须解压的内容

`SRA1-20.fdf:251` 将整个 DXEFV 放在 LZMA GUIDED section 中。
SEC 进入 DXE 前就整体解压，所以即使不进入 Shell/Setup，相关数据仍进入解压输出。
实际已验证的 GCC5 RELEASE、ACPI_ENABLE 构建：

| 内容 | 实际大小 |
| --- | ---: |
| DXEFV 总大小 | 6,225,920 B，即 0x5F0000 |
| DXEFV 已用大小 | 6,163,256 B，即 0x5E0B38 |
| Shell FFS | 1,290,326 B |
| EmulatorDxe FFS | 979,090 B |
| IPv4/PXE 等 10 个网络 FFS 合计 | 641,932 B |

后三项合计 2,911,348 B，占当前 FV 已用大小约 47.2%。
FFS 大小包含封装和段对齐，不是纯机器码大小；更不是可直接套用的启动时间占比。
前述编译优化也会改变这些大小，不能把两种收益简单叠加。

### 网络配置修正

此前分支报告把 `NETWORK_SNP_ENABLE=FALSE` 当成了整个网络栈关闭，这是错误的。
SRA1-20 仅显式关闭通用 SNP、IPv6、TLS、HTTP Boot 和 iSCSI。
`NetworkPkg/NetworkDefines.dsc.inc:33`、`:54`、`:141` 仍默认打开 NETWORK_ENABLE、IPv4 和 PXE。
实际 FV 内存在 DpcDxe、VlanConfigDxe、MnpDxe、ArpDxe、Dhcp4Dxe、Ip4Dxe、Udp4Dxe、Mtftp4Dxe、TcpDxe、UefiPxeBcDxe。

如产品只要求本地磁盘启动，可用 `NETWORK_ENABLE=FALSE` 做单独构建，核对 DSC/FDF 和 Guid.xref 确认裁剪结果。
Shell 的 Network1CommandsLib 还被单独链接，应一并核对功能依赖。
这会减小 SEC 解压及 DXE 加载/入口工作；只有实际绑定网卡或尝试网络启动时，才可能额外避免网络操作。
不能宣称每次启动已经执行 DHCP/PXE。

### 模拟器与维护应用

运行时 `PcdMauEmulationEnabled=FALSE` 使 Emulator 的 DriverEntry 提前返回，但镜像仍在压缩 FV 中，
仍有加载/重定位及入口前库构造函数成本。要减少这一部分，需构建级同时裁剪 DSC/FDF。
先确认产品是否依赖 x64 loader、外架构 Option ROM；不能只看到当前 OS 为 RISC-V 就认定模拟器可删。

如果维护必须保留 Shell/Setup，可评估把它们放进独立、按需解压的 FV。
需要一起适配 FV 发现、FvFile 启动项、热键、失败回退和恢复流程。
仅拆成多个在 SEC/DXE 仍会全部立即解压的 FV，不会得到按需加载收益。
尝试让启动核心 FV 不压缩时，还必须计入前级加载字节数、Flash 容量和布局约束。

## 5. P0/P1：删除正常 BDS 路径上的多余 I/O 与扫描

### 启动项检查实际读取整个镜像

`PlatformBm.c:470` 的 `CheckBootOptionsStatus()` 遍历所有 Boot####，在 `:494` 调用
`BmGetNextLoadOptionBuffer()`，成功后马上 FreePool。
后者在 `edk2/MdeModulePkg/Library/UefiBootManagerLib/BmLoadOption.c:1342`
通过 `GetFileBufferByFilePath` 获取文件并检查 PE 头，包含路径展开和必要的设备连接。
这不是一次廉价的变量查询或仅检查文件存在。

实际启动时还要加载所选 loader，因此正常路径多出了对全部候选镜像的预读。
若含网络 LoadFile 目标，还可能发起网络加载。
发现任意无效项时，清理函数还会删除所有自动创建项，随后全量刷新再重建；
SPI 持久化变量使这类写入成本比 RAM FVB 更值得关注。

建议正常路径直接尝试 BootNext/BootOrder；深度清理放到启动失败、设备变化或维护菜单。
实际 LoadImage 时的格式和认证检查仍需保留，不能用未连接设备的句柄缺失判断启动项永久失效。
单个无效条目不应导致其他有效自动启动项反复删除和重建。

### 全量连接在选择目标前已执行

`PlatformBm.c:801` 的 BeforeConsole 连接 PCI 根桥、USB 和显示。
`:911` 又执行 ConnectAll，`:916` 清理，`:921` 全量刷新。
所以设置 BootNext 本身不会绕过这里的全量工作。
重复 ConnectController 可能返回已启动，不能把它当成全部硬件重复初始化。

应保留必要 PCI 枚举/资源分配、规定的控制台，随后展开并连接目标设备路径。
只有失败、请求更换设备或进入菜单时才进行全量连接/发现。
必须保留短设备路径展开、BootNext、USB/BMC KVM、恢复盘和热键的可用路径。
模拟器、网络和磁盘驱动的裁剪与这一策略相互影响，需组合回归。

## 6. P1：SPI NOR 读路径有明确的事务和搬运开销

`FlashFvbDxe.c:1203` 读取变量、FTW working、FTW spare 大小，当前 DSC 各为 64 KiB。
`:1248` 将合计 192 KiB 从 NOR 读入 RAM，SPI/NOR/FlashFVB 又被放在 APRIORI 中，属于启动前段的必要工作。

调用链为：

```text
FlashFvbConfigureFlashInstance
  → NorFlashProtocol->ReadData
    → SpiNorReadData：按 Nor->Info->PageSize 拆分
      → SpifmcRead：命令/地址 → FIFO 轮询 → 字节搬运
```

`edk2-platforms/Silicon/Sophgo/Drivers/NorFlashDxe/NorFlashDxe.c:285`
按编程页大小拆分 READ。以 256 字节页为例，192 KiB 产生 768 次命令事务。
SPI NOR 的 Page Program 页限制通常不等于连续 READ 的边界限制；
可以按目标 Flash 和控制器实际支持的传输长度批量读，减少重复命令、地址、FIFO 设置与函数调用。

`SG2042Pkg/Drivers/SpifmcDxe/SpiFlashMasterController.c:181` 已有按 Length 流式取 FIFO 的结构，
但当前 FIFO 深度为 8，每字节调用 MmioRead8，轮询次数也多。
应先验证控制器允许的事务长度、跨边界规则和 FIFO 访问宽度，再评估批量搬运或 DMA。
不能凭 RAM 的对齐优化直接替换 MMIO 访问宽度，也不要直接提高 SPI 时钟或开启 quad/fast 模式。

实现时必须保留并检查小于 FIFO 深度读的 workaround（`:213` 会扩展 Length）、尾部缓冲区边界和超时。
`SpifmcWaitInt():21` 及 FIFO 等待当前可能无限轮询，末尾 EFI_TIMEOUT 不可达。
给它们加入实际时间截止期限主要改善故障路径和启动时间长尾，不代表正常启动会自动更快。
不得通过跳过持久化变量或 FTW 恢复语义换取速度。

## 7. P2：非启动设备、公共库和日志

### SD 是按卡存在触发的开销

`MmcDriverBindingStart()` 在 `Mmc.c:343` 立即调用 CheckCardsCallback；
卡存在时才 InitializeMmcDevice，经过 SdNotifyState → SdInit → SdPhyInit/SdHwInit。
`SdHci.c:537`、`:546`、`:550` 合计有 70.4 ms 固定等待；复位和 PHY 就绪还各有最多约 1 秒的轮询等待。
MMC/SD 操作条件查询有 100 次、每次 10 ms 的重试上限，实际就绪会提前返回。

因此，如果已插着一张本次不使用的 SD 卡，ConnectAll 可能仍付出初始化和介质扫描成本。
可以把非目标 SD 连接延后，或在不需要 SD 恢复的产品构建中裁剪。
空卡槽的检测函数只检查状态，不应把上述固定等待直接算成每次无卡启动开销。
板卡要求的上电时序不能凭静态分析直接缩短。

SATA/SCSI、UHCI/EHCI、USBMouse、UDF 等同理，先用实际外设和恢复要求确定取舍；
NVMe、FAT/分区、必要 USB 键盘和 BMC KVM 的依赖必须保留。

### 公共内存库已有 64 位路径

DSC 采用 BaseMemoryLib C 实现，但 `CopyMem.c:47`、`SetMem.c:46` 已有对齐的 64 位搬运/填充，
不能将其描述成全部逐字节操作。先启用编译优化，再用计时确认是否值得换 RISC-V 专用实现。
进一步优化必须保留重叠拷贝、反向拷贝、未对齐和尾部语义，不能假设可用标准 RVV 指令。

### 图形与输出要测实际路径

BeforeConsole 主动连接显示设备，AfterConsole 调用 BootLogoEnableLogo。
若只需要串口，可以定义相应产品配置；保留图形维护时，则把 GOP 初始化、图形连接和绘制分别计时。
两分支 RELEASE 都已定义 MDEPKG_NDEBUG，不能把删除源码中所有 DEBUG 当作当前主要收益。
状态码、Print、SBI 输出仍可能同步阻塞。115200 8N1 的 10 KiB 线速传输约 0.89 秒，
是否真正阻塞启动需结合缓冲和串口实现确认。

当前 MMU PCD 是 Bare，这不直接等于缓存关闭。
相关策略涉及 PCIe 一致性修复，不建议在没有硬件验证时为速度恢复旧分支的 Sv39 配置。

PCIe 的 8 秒 Stall 位于库构造函数中，会阻塞当前 DXE 调度队列。
代码执行层面的改法是：确认交换芯片供电/复位起点，将不依赖 PCIe 的安全初始化安排在就绪期限前，
只在首次访问 PCIe 设备前等待剩余时间，或用就绪协议和依赖关系约束后续调度。
实现需要调整初始化顺序，而不是只把 Stall 移到别处。必须验证下游设备实际可访问，单纯 LinkUp 不够；
菜单发生在枚举之后，不能用菜单时间补偿枚举前缺少的硬件等待。

## 8. 怎样验证能否快于旧基准 10%

建议先建立原样新版本分段数据，再按以下顺序做独立变体：

1. `-O2` / `-Os`：处理构建告警，完成整固件编译、基本启动与异常处理回归。
2. BDS 不预读所有镜像：正常启动不做深度清理，保留失败和维护路径。
3. 按目标连接：单独测量 ConnectAll、刷新及各介质初始化。
4. 按功能裁剪网络、模拟器和维护应用；同时测 SEC 解压和驱动加载。
5. 批量 NOR 读取；核对变量内容、持久化及 FTW 恢复。
6. 有供电/复位与交换芯片就绪证据后，再调整 PCIe 等待。

至少记录以下边界：

| 阶段 | 记录位置 | 用途 |
| --- | --- | --- |
| SEC | 入口、DecompressFirstFv 前后、交接 DXE | 分离前级、平台 HOB、解压和 DxeCore 加载 |
| DXE | CoreLoadImage / CoreStartImage 前后，带模块 GUID | 分离镜像加载、构造函数与驱动入口 |
| NOR | FlashFVB 读前后、事务数和总字节 | 确认批量读取收益 |
| PCIe | 8 秒等待前后，实际复位/就绪时间 | 确认可重叠的安全时间窗口 |
| BDS | BeforeConsole、GOP/Logo、ConnectAll、Cleanup、Refresh | 找到设备初始化和额外 I/O |
| 启动项 | 每个候选项读取字节、介质、耗时；loader StartImage | 区分预读成本和实际启动 |

建议先在 RAM 中保存少量原始计数，阶段结束后集中输出。
当前 PerformanceLib 映射为 Null，仅增加 PERF 宏不会得到数据；若采用标准性能库，需要同时调整库实例和属性。
TimerLib 使用 RiscVReadTimer，PCD timebase 为 50 MHz，应与真实硬件和 DTB 核对。
还需注意 `BaseRiscV64CpuTimerLib/CpuTimerLib.c:152` 当前将 EndValue 设置为 `32 - 1`；
使用依赖计数器范围的性能工具前应核查这一实现。短间隔可直接记录并相减原始计数，再按已核实频率换算。

最终以同板同外设重复测量旧基准、原样新版、优化新版，冷启动和热重启分别统计中位数、P95 与失败率。
`T_优化新版 <= 0.90 × T_旧基准` 才满足原目标。
默认菜单等待从旧版 0 秒变为新版 10 秒，PCIe 又新增 8 秒请求等待；消除这两项差异只是在回收升级成本，
仍需要从代码执行、I/O、解压和设备初始化中取得额外收益。

## 9. 本次构建证据

- 来源：`.local/edk2-stable202611-validation/build-SRA1-20.log` 及相应 `build.sh`。
- 平台：`Platform/Sophgo/SG2042Pkg/SRA1-20/SRA1-20.dsc`，RISCV64 / RELEASE / GCC5，ACPI_ENABLE。
- 实际编译器：xPack GCC 15.2.0；关键 C 编译命令含 rv64gc、lp64，没有显式优化级别。
- FV：`.local/edk2-stable202611-validation/Build/SRA1-20/RELEASE_GCC5/FV/` 的 `DXEFV.Fv`、`DXEFV.Fv.txt` 和 `Guid.xref`。
- 被分析的原 FD：8,585,216 B；SHA-256：`974fceb530e53842420f0cb1c4b8a521788ef8d17191efdae0ac1b35ba8dec83`。
- 隔离编译记录：`.local/boot-execution-analysis/`；未生成可替换原 FD 的优化固件。

构建报告中的编译耗时、主机上重编译的速度、目标文件缩小比例都不是板上的启动耗时。
