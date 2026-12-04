# SG2042 SRA1-20：两分支交付记录

更新日期：2026-12-04。目标板为 Sophgo SG2042 SRA1-20，BMC 型号标识 `SR0-2208A0`。

## 保留配置

| 项目 | edk2-stable202308-264 | edk2-stable202611 |
| --- | --- | --- |
| 用途 | NVMe 修复后的旧版基准 | NVMe 定向 v4 |
| BMC Running image Version | `202308-264` | `202611` |
| 内核引导 | DTB | ACPI，发布 SMBIOS 2.8 |
| BDS 菜单 | 默认 10 秒 | 默认值 1 秒，单次等待 400 毫秒 |
| PCIe / NVMe | CRS 重试、Pisces 根桥资源与 MSI 修复 | 就绪检测、短 GPT HD 路径解析、按 NVMe 路径连接 |

202308 的 NVMe 修复和 BDS 10 秒已分别记录在主仓库 `7e9f503`、`01af80a`。
其固定 edk2 提交为 `1fc35139988bb7df00db1d8e55d5ec869390bbca`，
edk2-platforms 为 `6ad6cf25825aa2245f355ae0b7939a542fe181f0`。
旧版构建必须传 `-D SG2042_SRA1_20=TRUE`；只修改 PCIe enable mask 不会启用完整修复。

202611 常规构建仍默认关闭快启。启用 v4 的连接与等待策略时传入：

```sh
build -a RISCV64 -t GCC5 -b RELEASE -D ACPI_ENABLE \
  -D SRA1_FAST_BOOT=TRUE -D SRA1_NVME_BOOT_PATH=TRUE \
  -p Platform/Sophgo/SG2042Pkg/SRA1-20/SRA1-20.dsc
```

已有 `Timeout` 恰为 10 秒时，v4 只在本次启动把生效值改为 1，不改写持久化变量；
其他设置值保留。400 毫秒特例只作用于生效值为 1 的情况，不修改 GRUB 倒计时。
BootNext、维护请求、不适用的首选启动项、路径或加载器不可用时执行全量发现。
热键和首选项启动失败也保留全量连接路径。

202611 固定 edk2 提交为 `c0dfd95b7aaaa60060478535581e5479ef52fad0`，
edk2-platforms 为 `0af460b383f987c2d6fe418d94ec28beab0a9959`。

v5 已退出候选；本次 202611 提交恢复归档 v4 的所有改动文件。
实验性的紧凑 FV 保持默认关闭，本轮使用原 FD 布局。

实测 v4 包通过 FFS 重组复用已验证的 `-O2` SEC 和 DXE Core，其他设备驱动保持 `-O0`。
上述源码构建默认各模块 `-O0`，不会自动生成同一份局部优化二进制。
历史输入和原始包保存在本机 `Build/`、`.local/`，这些目录不随 Git 分发。
独立重编译所得 FD 需重新上板验证，不能将归档包的实测结果直接作为其验证结果。

## 五次冷启动结果

批次 `sg2042-bds10-v4-5x-20261201-01` 于 2026-12-01 完成。
同一机器、原 GRUB 默认项和 NVMe 根盘；每轮正常关机，确认 Off 后等 5 秒再上电。
刷写后的首次启动只检查功能，不计入样本；慢样本照常计入。

| 固件 | 有效样本 | 首串口到 GRUB 中位数 | 最慢 | 两盘与登录 |
| --- | ---: | ---: | ---: | ---: |
| 202308，BDS 10 秒 | 5/5 | 26.798958 秒 | 26.800024 秒 | 5/5 |
| 202611 v4 | 5/5 | 14.482885 秒 | 14.498175 秒 | 5/5 |

耗时中位数减少 **45.957283%**，包含两版 BDS 等待设置的差异。
v4 五次均命中 NVMe 定向路径。十次均发现两块 NVMe、原根分区读写挂载并进入登录；
均记录四个网卡 PCIe 功能，未记录 GRUB 后 soft lockup。
这是每版五次的阶段比较；原正式验收规则要求每版至少 20 次，状态仍为 `insufficient`。

原始测试报告位于本机：
`Build/sra1-20-boot-matrix/20261201/sg2042-bds10-v4-5x-20261201-01/MATRIX.md`。

## BMC 版本包

2026-12-02 从上述实测包生成新版本包，文件位于本机
`Build/sra1-20-bios-versioned/20261202/`：

| Version | 文件 | SHA-256 |
| --- | --- | --- |
| `202308-264` | `202308-264/obmc-bios.tar.gz` | `a4dd548e2234a6ad8d44051088b8536d84bbd72b3c7c36ecf08b9254bdd3ff8e` |
| `202611` | `202611/obmc-bios.tar.gz` | `f63226df55e2839d0331f3dd89fd1e10f144bfc981eabfe597f612cd363bc421` |

同步更新 MANIFEST 和 image-bmc 最前 16 字节的版本字段，并使用与原公钥匹配的密钥重新签名。
image-bmc 第 16 字节之后逐字节不变，各分区哈希、分区表和镜像长度不变。
两份新包均通过原打包工具的签名校验；新版本包尚未刷写。
原实测包 SHA-256 分别为
`aa4e763281256d7e32f61b6bc0ea2a4516ea31ec87f9e2915e7c6e3fc59144c8`
和 `76d67621c3699ef98cacd223036dddf2d3873d5c2f418198b97d1de1d3203ca9`。

版本重签工具支持独立指定原打包工具和签名密钥，输出必须为新文件：

```sh
python3 tools/pack/set-bmc-version.py /path/to/original/obmc-bios.tar.gz \
  --version 202308-264 --output /path/to/new/202308-264/obmc-bios.tar.gz \
  --pack-tool /path/to/bios-pack/firmware_tool.py --bmc-key /path/to/signing-key.pem
```

默认打包工具位置为仓库同级 `SR1-20-cp/sra1-20-bios-tool-v2/bios-pack/firmware_tool.py`。
省略 `--bmc-key` 时复用该工具的项目测试密钥，并强制核对其公钥与原包一致。
密钥不写入 Git；`version-change.json` 保存来源、校验值和逐项检查结果。

## 提交前审核

2026-12-03 完成 v4 归档文件逐个哈希比对、RELEASE/ACPI/v4 配置整固件构建、
自动测试离线验证、两份新包签名与分区不变性复核。
构建使用第三方模拟器固定提交中的源码，不依赖本机 ObjectAlloc 的未提交修复。
本次审核没有刷写或重启实机；新构建只是编译验证，保留原实测包作为测试证据。
先推送核心子模块的两个对应分支，再推送主仓库，保证 gitlink 提交可下载。
