# 本地两分支对比：SG2042 SRA1-20 启动耗时降低 10%

本文保留 2026-11-11 的初始分析和当时提交号。后续已修复旧版 NVMe、将其 BDS 调整为 10 秒，
并完成 202611 v4 的实机对比；当前配置与结果见 [发布记录](sra1-20-release.md)。

分析日期：2026-11-11。按用户确认的范围，仅比较当前仓库本地的 `edk2-stable202308-264`
与 `edk2-stable202611` 分支及其固定子模块源码。
基准明确为旧分支中的 Sophgo SG2042 平台，优化对象为新分支中的 Sophgo SG2042 SRA1-20 平台。
本次未进行上板计时，也未修改固件源码。

后续按实际 GCC5 RELEASE 构建产物和执行路径进行了专项复核，详见
[SRA1-20 构建与执行路径分析](sra1-20-boot-execution-analysis.md)。
复核发现 GCC5 RISCV64 编译参数未指定优化级别，以及 IPv4/PXE 网络模块实际仍在固件中；
本文已纠正此前“网络默认已关闭”的判断。专项验证只生成隔离的目标文件，没有替换 FD。

旧分支没有独立的 SRA1-20 配置目录，比较入口为其 `SG2042_EVB_Board/SG2042.dsc`；
新分支入口为 `SG2042Pkg/SRA1-20/SRA1-20.dsc`。这是两个本地分支的平台入口对应关系，
不是将新版与其他历史构建或上游发行版比较。

## 结论

存在可落地的优化点，但现有材料不足以保证已经能快 10%。结合构建产物专项复核，
优先验证 GCC 编译优化、启动项检查和 BDS 设备连接策略优化。
本地 `edk2-stable202611` 相对本地 `edk2-stable202308-264` 多出的 10 秒菜单等待和 8 秒 PCIe 等待，需要单独核算：消除升级引入的开销，
不等于已经比旧版快 10%。PCIe 的等待有硬件兼容性依据，不能直接删掉。

本任务按“启动耗时减少至少 10%”定义：
`T_本地202611优化后_Sophgo_SG2042_SRA1-20 <= 0.90 × T_本地202308-264_Sophgo_SG2042`。
两者须在同一块目标板、相同计时范围和外设条件下测量。
例如旧分支耗时 30 秒，优化后的新版应不超过 27 秒；不能只证明比优化前的新版快 10%。

计时范围先采用 EDK2 SEC 入口到 OS loader 的 StartImage，包含其中的菜单等待；
同时单列菜单等待、PCIe 等待、设备初始化和扫描时间，以便判断各项收益。
若最终验收采用上电到 OS 可用，两版必须采用相同的前级引导和 OS 条件重新计时。

## 对比对象

| 仓库 | edk2-stable202308-264 | edk2-stable202611 |
| --- | --- | --- |
| 主仓库 | `1dabe3888ef5f1d6fc2555ebd9245936bd5bfc86` | `1114e4fdc56869347cc6e2e2327d35afa617b7be` |
| edk2 | `0355e559c6c4a7d3602120045d74e3a1e792fec6` | `42af26f57a8f109de3528e1a57d8f20d01562712` |
| edk2-platforms | `654e02779068c0a7d272af6f2dc31d22174067cf` | `5cab5f35f3ffb325f02680933c413fa33f88a1d6` |
| edk2-non-osi | `bbc2432146957b9095824e02e95021b4811343f9` | `d1ab71b196d55d3b8773bb7192723f0c952e674b` |

已核对三个核心子仓库的本地同名分支，均与主仓库 gitlink 对应的提交一致。
本文后续“旧分支”“新分支”只指上表两个本地分支。旧基准的源码和分支保持不变，
后续优化补丁只针对 `edk2-stable202611` 的 SRA1-20 路径。

可在当前工作区复核，无需切换分支：

```sh
git ls-tree edk2-stable202308-264 edk2 edk2-platforms edk2-non-osi
git ls-tree edk2-stable202611 edk2 edk2-platforms edk2-non-osi
git -C edk2-platforms diff edk2-stable202308-264:Platform/Sophgo/SG2042_EVB_Board/SG2042.dsc edk2-stable202611:Platform/Sophgo/SG2042Pkg/SRA1-20/SRA1-20.dsc
git -C edk2-platforms diff edk2-stable202308-264..edk2-stable202611 -- Silicon/Sophgo/SG2042Pkg/Library/PciHostBridgeLib/PciHostBridgeLibConstructor.c
```

## 已确认的启动差异

| 项目 | 本地 edk2-stable202308-264 | 本地 edk2-stable202611 的 SRA1-20 | 性能含义 |
| --- | --- | --- | --- |
| 菜单等待默认值 | 0 秒 | 10 秒 | 正常无人干预自动启动路径新增约 10 秒；实际由持久化 `Timeout` 变量决定 |
| PCIe 枚举前等待 | 无固定 8 秒等待 | 无条件 `gBS->Stall (8000000)` | 每次执行该构造函数增加约 8 秒，位置在启用端口判定之前 |
| 连接设备 | `ConnectAll` | 控制台前先连接部分设备，控制台后仍 `ConnectAll` | 全量连接两版共有，新版增加前置连接步骤；重复连接不一定重复初始化，必须计时 |
| 启动项检查 | 无新版清理函数 | 对每个 Boot#### 调用 `BmGetNextLoadOptionBuffer` | 新增启动镜像读取和校验，随后实际启动还会读取所选镜像 |
| 启动项刷新 | 每次 `RefreshAllBootOption` | 清理后再 `RefreshAllBootOption` | 新版清理可能带来额外变量删除、重建及 Flash 写入 |
| x64 模拟器 | 由 `X64EMU_ENABLE` 控制是否编入 | 默认编入，运行时默认启用 | 增加 FV 解压数据及镜像加载；执行开销取决于是否运行外架构镜像 |
| 图形控制台 | 通用图形控制台 | 另有 AST2600 GOP、Logo 等 | 需分别测量 GOP 初始化、连接和绘制耗时 |
| 变量存储 | RAM FVB | SPI NOR / Flash FVB | 增加 Flash 读取和持久化成本，不能为了提速退回不保存变量 |
| 固件 MMU | Sv39，PCD 为 8 | Bare，PCD 为 0 | 涉及 PCIe 一致性修复，不能仅为速度恢复旧策略 |
| 性能记录 | Null PerformanceLib | Null PerformanceLib | 已有 PERF 宏默认不产生阶段测量数据 |

关键代码：

- 旧版 `Platform/Sophgo/SG2042_EVB_Board/SG2042.dsc:408`；新版
  `edk2-platforms/Platform/Sophgo/SG2042Pkg/SRA1-20/SRA1-20.dsc:555`。
- `edk2/MdeModulePkg/Universal/BdsDxe/BdsEntry.c:751`：读取 `Timeout`，存在时覆盖 PCD。
- `edk2-platforms/Silicon/Sophgo/SG2042Pkg/Library/PciHostBridgeLib/PciHostBridgeLibConstructor.c:385`。
- `edk2-platforms/Silicon/Sophgo/SG2042Pkg/Library/PlatformBootManagerLib/PlatformBm.c:470`、`:801`、`:895`。
- `edk2/MdeModulePkg/Library/UefiBootManagerLib/BmLoadOption.c:1311`：最终通过
  `GetFileBufferByFilePath` 获取镜像，再检查 PE 头，不能把此调用视作简单的路径存在性判断。

菜单等待和 PCIe 等待位于不同阶段。在默认设置且正常自动启动的前提下，它们合计请求约 18 秒等待；
这不代表新版实测总耗时必然比旧版多 18 秒，其余阶段也有变化。

## 建议的优化顺序

### 1. 优先消除正常启动路径中的启动项镜像预读

位置：`PlatformBm.c` 的 `CheckBootOptionsStatus()`、`PlatformCleanupBootOptions()`、
`PlatformBootManagerAfterConsole()`。

当前逐项展开 Boot#### 并读取镜像，只为判断是否要清理启动项。即使本次只启动第一块 NVMe，
也可能读取其他启动盘、Shell 等镜像。实际构建仍包含 IPv4/PXE 栈；若存在可用的网络
LoadFile 启动项，展开还可能触发联网取文件。是否实际触发取决于网卡协议、启动项和执行路径，
不能仅根据打包了网络模块，就将 DHCP/PXE 等待计入每次启动。

建议把正常启动检查限制为必要的设备/路径检查，优先尝试 BootNext / BootOrder 的有效目标；
深度检查、删除失效条目及重建自动条目放到启动失败、设备变化或用户进入菜单时执行。
应保留短设备路径展开、恢复入口和实际加载时的镜像验证，不能用“句柄暂时不存在”直接删除启动项。

当前只要发现一个无效项，就可能删除所有自动创建项，再由 Refresh 重建。
优化时避免一个无关失效项导致其他有效条目反复删除、重写；新版持久化 Flash 会放大这种成本。

收益按实际预读镜像字节数、介质吞吐和变量写入次数测量，现阶段不给未经测量的秒数。
此项不要求缩短硬件等待或关闭控制台，是首选。

### 2. 正常启动按 BootOrder 连接设备，失败后回退全量连接

两版都在 `PlatformBootManagerAfterConsole()` 中无条件 `EfiBootManagerConnectAll()`，
并全量刷新启动项。新版 `BeforeConsole()` 还主动连接 PCI 根桥、USB、显示设备。

建议增加正常快速路径：初始化规定的控制台和启动目标的设备路径，启动失败后再执行原有
ConnectAll / Refresh 流程。首次启动、BootNext、进入 Setup、用户请求 USB 启动等场景必须有完整路径。
优化的是非启动设备的驱动绑定和介质扫描，不能跳过 PCI 总线必要的资源分配。

按产品要求保留 USB 键盘、BMC KVM 和恢复设备；若为无图形服务器，可单独定义该配置。
不能在尚未确认控制台需求时直接删除 USB / GOP。

此项具备从两版共有开销中取得额外收益的可能，是实现“快于旧版”而不只追平旧版的重要方向。

### 3. 分别评估模拟器执行成本与 FV 解压成本

新版 DSC 的 `PcdMauEmulationEnabled` 默认 TRUE；模拟器
`external-modules/MultiArchUefiPkg/Drivers/Emulator/Entry.c:63` 在入口读取该开关。
关闭运行时开关可以跳过后续注册和使用，但镜像仍在压缩 FV 中，也仍可能经历加载/重定位。

先比较开关前后的计时。如果产品只需原生 RISCV64 loader，且不依赖 x64 Option ROM，
再评估增加构建开关，让 DSC 和 FDF 一起裁剪模拟器及关联配置。
若必须支持外架构 Option ROM，就保留功能，考虑按需使用。
GOP 与网卡 Option ROM 的机器架构及实际依赖要先核实。

两分支 FDF 都将 DXEFV 整体 LZMA 压缩，SEC 在 `DecompressFirstFv()` 中解压。
因此运行时关闭模拟器不会缩小此阶段需要处理的数据。
应按本次固定的两分支源码、相同工具链和可对齐的功能配置重新构建，分别记录压缩体积、
解压体积和板上耗时；其他历史构建的体积不作为本次对比结论。

### 4. 单独决定是否缩短菜单等待

若产品允许，可把实际 `Timeout` 从 10 秒设为 0～1 秒；10→1 在正常无按键路径可省约 9 秒。
必须核查/更新持久化变量，单改 DSC 不保证对已有设备生效。
若现有 10 秒用于人工维护或验收要求，应保留，并把这部分从初始化性能中单列。

本地 `edk2-stable202308-264` 的源码配置已经是 0 秒，因此缩短新版菜单只是在消除配置差异。
它可以计入经双方明确认可的上电体验目标，但不能单独证明固件初始化比旧版更快。

### 5. 在硬件证据充分后优化 PCIe 等待

新增等待来自厂商提交 `598c947487d5246f1193dc7fe99eed275808affa`，注释写明交换芯片至少需要 6 秒。
建议先记录交换芯片供电/复位释放到配置空间和下游设备可访问的时刻。

可行方向包括：只对需要的板型/拓扑执行等待；在已知供电起点后让其他安全初始化工作与等待重叠；
在有效的最小时序之后检查实际就绪状态，并设置超时、稳定窗口和恢复策略。
若无法可靠判断就绪，应保留保守等待。

`PcieIsLinkUp()` 只检查 LM bit0；链路起来不等于交换芯片固件和全部下游端口已就绪。
实施时需读取目标板的链路状态报告和 CRS 能力，
不能假设所有根端口都可强制等待 DLActive 或直接依赖 CRS 可见性。
也不能把构造函数里的 8 秒无条件平移到菜单：菜单发生在枚举之后，无法补救此前漏盘。

仅把 8 秒降到注释所述 6 秒，理论上也只省 2 秒，仍需冷启动验证，不能以此承诺 10%。

### 6. 将串口和 Flash 作为实测后的次级优化

两版 RELEASE 都使用 `-DMDEPKG_NDEBUG`，不能简单宣称新版大量 DEBUG 输出必然是瓶颈。
新版 RELEASE 的打印级别还由 `0x8000004F` 收敛到 `0x80000002`。
但状态码、控制台 Print、SBI 和前级引导输出需分别统计；关闭 DEBUG 不等于关闭所有串口流量。

115200 baud、8N1 每个字节约占 86.8 微秒线速时间；如果有 10 KiB 同步阻塞输出，线速传输量约为 0.89 秒，
但缓冲、并行和 SBI 开销会改变实际节省时间。诊断阶段应少量记录时间戳，再集中输出。
DSC 使用 `!ifdef $(DEBUG_ON_SERIAL_PORT)`，只传 `FALSE` 仍会满足“已定义”，不能据此认定关闭成功。

Flash FVB 初始化读取变量区、首次格式化或变量反复重建也值得计时。
优化无变化的写入和启动项重建，保留变量持久化及故障恢复。
当前使用 NullMemoryTest，不存在可通过关闭全内存测试获取的收益。
`NETWORK_SNP_ENABLE=FALSE` 没有关闭整个网络栈，IPv4/PXE 实际仍被打包。
若产品不需要 UEFI 网络启动，可以评估 `NETWORK_ENABLE=FALSE`，同时核对 DSC/FDF 和 Shell 命令依赖。

## 如何证明达到 10%

1. 直接以本地 `edk2-stable202308-264` 中 Sophgo SG2042 平台的编译产物为基准，以本地 `edk2-stable202611`
   的 SRA1-20 编译产物为优化对象。固定同一块板、CPU/内存、PCIe 交换芯片、NVMe、USB、
   启动盘、OS、DTB/ACPI、GRUB 与串口设置。冷启动和热重启分别测量。
   记录两个固件的源提交、补丁、FD 哈希、实际 Timeout 和 BootOrder。
   如需更换前级 FIP/ZSBL/OpenSBI，作为单独实验；新版 non-osi 的这些组件是预编译文件，
   仅靠本次源码对比不能确定它们相对旧分支所配前级的耗时变化。
2. 至少记录：上电/复位、EDK2 SEC 入口、FV 解压前后、DXE 入口、PCIe 等待前后、
   BeforeConsole/AfterConsole、ConnectAll、Cleanup/Refresh、BdsWait、loader StartImage 和 ExitBootServices。
   如果考核到 OS 可用，再记录固定的用户态就绪事件。ReadyToBoot 不是 OS 已经运行。
3. 使用 `TimerLib` 的计数器记录少量阶段数据，按平台 timebase 换算；当前配置是 50 MHz，
   应与实际硬件/DTB 核对。标准 PERF 路径需要把 Null 库替换为适当的 DXE Core / DXE 库实例并启用属性，
   SEC 的手工时间戳也要保留。仅增加 PERF 宏或只改属性不会让 Null 库产生数据。
4. 对旧基准、新版原样、新版逐项优化做相同条件的重复启动，建议各做至少 20 次冷启动和 20 次热重启，
   报告中位数、P95、最大值及失败/漏盘次数。测量次数应随波动和可靠性要求增加。
   10% 的主验收统计量需事先固定，不能用新版最快一次对比旧版最慢一次。
5. 每个优化单独构建、单独测量；同时回归 NVMe 完整枚举、USB 键盘、BMC KVM、启动失败回退、
   换盘/拔盘、BootNext、Setup 和变量跨重启保存。最终再测组合收益。

验收计算：`提升比例 = (T_旧基准 - T_优化新版) / T_旧基准 × 100%`。
实际需要从新版省下的时间为 `T_新版原样 - 0.9 × T_旧基准`。
若假设新版仅比本地旧分支多了 18 秒等待、其他差异净耗时为 δ，那么需要省下
`18 秒 + δ + 0.1 × T_旧基准`；不能只找到 18 秒配置差异就宣布达标。

## 本次核查范围

已核对主仓库 gitlink、两版平台 DSC/FDF、实际启动管理库、PCIe 构造函数及链路检查、
SEC 解压入口、串口/调试配置、模拟器开关和 Flash FVB。
构建报告中的 `Time = ...ms` 是编译时间，不是驱动在板上的初始化时间。

建议第一轮验证编译优化，并实现“启动项检查延后”与“按启动目标连接、失败回退”，
保留现有硬件等待和必要控制台；配合阶段计时确定是否足够达到目标，再决定构建裁剪和 PCIe 等待优化。
本次交付为分析文档及隔离目标文件编译对比，未生成替换 FD、刷写或重启设备，没有新的启动性能实测结果。
