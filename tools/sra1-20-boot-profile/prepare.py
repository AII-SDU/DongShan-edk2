#!/usr/bin/env python3
"""Stage SRA1-20-only timing instrumentation without editing the source trees."""

import argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SG = Path("edk2-platforms/Silicon/Sophgo/SG2042Pkg")
MDEMOD = Path("edk2/MdeModulePkg")
HEADER = "#include <Library/Sra1BootProfile.h>\n"
EDITS = {}


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Expected exactly one match for {old!r}, found {text.count(old)}")
    return text.replace(old, new)


def add(path, include, function, changes):
    source = (ROOT / path).read_text()
    source = replace(source, include + "\n", include + "\n" + HEADER)
    left = source.index("\n" + function + " (\n")
    right = source.index("\n}\n", left)
    body = source[left:right]
    for old, new in changes:
        body = replace(body, old, new)
    EDITS[path] = source[:left] + body + source[right:]


def serial(path):
    source = (ROOT / path).read_text()
    EDITS[path] = replace(source, "[LibraryClasses]\n", "[LibraryClasses]\n  SerialPortLib\n")


def before(old, new):
    return old, new + old


def after(old, new):
    return old, old + new


def span(stage, statement, fields=None):
    indent = statement[:len(statement) - len(statement.lstrip())]
    return (
        statement,
        indent + "ProfileBegin = SRA1_NOW ();\n" + statement +
        (f'\n{indent}SRA1_FIELDS ("{stage}", ProfileBegin, SRA1_NOW (), {fields});'
         if fields else f'\n{indent}SRA1_SPAN ("{stage}", ProfileBegin, SRA1_NOW ());')
    )


def instrument():
    sec = SG / "Sec/SecMain.c"
    pci = SG / "Library/PciHostBridgeLib"
    flash = SG / "Drivers/FlashFvbDxe"
    platform = SG / "Library/PlatformBootManagerLib"
    bds = MDEMOD / "Universal/BdsDxe"
    bm = MDEMOD / "Library/UefiBootManagerLib"
    for path in [
        pci / "PciHostBridgeLib.inf", flash / "FlashFvbDxe.inf",
        platform / "PlatformBootManagerLib.inf", bds / "BdsDxe.inf",
        bm / "UefiBootManagerLib.inf",
    ]:
        serial(path)

    add(sec, '#include "SecMain.h"', "SecStartup", [
        after("  UINT32                      StackSize;\n",
              "  UINT64                      ProfileEntry;\n"
              "  UINT64                      ProfileBegin;\n"),
        before("  SerialPortInitialize ();\n", "  ProfileEntry = SRA1_NOW ();\n"),
        after("  SerialPortInitialize ();\n",
              '  SRA1_FIELDS ("sec_entry", ProfileEntry, ProfileEntry, {"hz", 50000000});\n'),
        span("sec_decompress", "  Status = DecompressFirstFv ();", '{"status", Status}'),
        before("  Status = LoadDxeCoreFromFv (NULL, 0);",
               '  ProfileBegin = SRA1_NOW ();\n'
               '  SRA1_SPAN ("sec_load_dxe", ProfileBegin, ProfileBegin);\n'),
    ])

    add(pci / "PciHostBridgeLibConstructor.c", "#include <Library/UefiBootServicesTableLib.h>",
        "MangoPcieHostBridgeLibConstructor", [
            after("  UINT8   PcieEnableMask;\n",
                  "  UINT64  ProfileWaitBegin;\n"
                  "  UINT64  ProfileWaitEnd;\n"
                  "  UINT64  ProfileSetupEnd;\n"
                  "  EFI_STATUS  ProfileStallStatus;\n"),
            before("  // Keep the fixed guard if the platform readiness hook is unavailable.\n",
                   "  ProfileWaitBegin = SRA1_NOW ();\n"
                   "  ProfileStallStatus = EFI_SUCCESS;\n"),
            ("    gBS->Stall (8000000);", "    ProfileStallStatus = gBS->Stall (8000000);"),
            after("  if (!FastBoot) {\n    ProfileStallStatus = gBS->Stall (8000000);\n  }\n",
                  "  ProfileWaitEnd = SRA1_NOW ();\n"),
            before("  return EFI_SUCCESS;",
                   '  ProfileSetupEnd = SRA1_NOW ();\n'
                   '  SRA1_FIELDS ("pcie_wait", ProfileWaitBegin, ProfileWaitEnd, {"request_us", FastBoot ? 0 : 8000000}, {"status", ProfileStallStatus});\n'
                   '  SRA1_FIELDS ("pcie_root_setup", ProfileWaitEnd, ProfileSetupEnd, {"enable_mask", PcieEnableMask});\n\n'),
        ])

    add(flash / "FlashFvbDxe.c", '#include "FlashFvbDxe.h"', "FlashFvbConfigureFlashInstance", [
        after("  EFI_STATUS Status;\n", "  UINT64     ProfileBegin;\n"),
        before("  Status = FlashInstance->NorFlashProtocol->ReadData",
               "  ProfileBegin = SRA1_NOW ();\n"),
        after("                                                (UINT8 *)FlashInstance->RegionBaseAddress);\n",
              '  SRA1_FIELDS ("nor_variable_read", ProfileBegin, SRA1_NOW (), {"bytes", FlashInstance->FvbSize}, {"status", Status});\n'),
    ])

    path = platform / "PlatformBm.c"
    add(path, '#include "PlatformBm.h"', "CheckBootOptionsStatus", [
        after("  VOID                            *FileBuffer;\n",
              "  UINT64                          ProfileCheck;\n"
              "  UINT64                          ProfileRead;\n"
              "  UINT64                          ProfileReadTicks = 0;\n"
              "  UINT64                          ProfileBytes = 0;\n"
              "  UINTN                           ProfileFound = 0;\n"),
        before("  InvalidFound = FALSE;\n", "  ProfileCheck = SRA1_NOW ();\n"),
        before("    FileBuffer = BmGetNextLoadOptionBuffer ",
               "    ProfileRead = SRA1_NOW ();\n"),
        before("    if (FileBuffer != NULL) {\n",
               "    ProfileReadTicks += SRA1_NOW () - ProfileRead;\n"),
        after("    if (FileBuffer != NULL) {\n",
              "      ProfileBytes += FileSize;\n"
              "      ProfileFound++;\n"),
        after("  EfiBootManagerFreeLoadOptions (BootOptions, BootOptionCount);\n",
              '  SRA1_FIELDS ("boot_option_check", ProfileCheck, SRA1_NOW (),\n'
              '    {"read_ticks", ProfileReadTicks}, {"attempts", BootOptionCount},\n'
              '    {"found", ProfileFound}, {"bytes", ProfileBytes});\n'),
    ])

    def in_platform(function, changes):
        source = EDITS[path]
        left = source.index("\n" + function + " (\n")
        right = source.index("\n}\n", left)
        body = source[left:right]
        for old, new in changes:
            body = replace(body, old, new)
        EDITS[path] = source[:left] + body + source[right:]

    in_platform("PlatformBootManagerBeforeConsole", [
        after("  )\n{\n", "  UINT64  ProfileBegin;\n\n"),
        span("pci_enumeration", "  FilterAndProcess (&gEfiPciRootBridgeIoProtocolGuid, ShouldConnectRoot, Connect);"),
        span("usb_hc_connect", "  FilterAndProcess (&gEfiUsb2HcProtocolGuid, NULL, Connect);"),
        span("display_connect", "  FilterAndProcess (&gEfiPciIoProtocolGuid, IsPciDisplay, Connect);"),
    ])
    in_platform("PlatformBootManagerAfterConsole", [
        after("  UINTN                         FirmwareVerLength;\n",
              "  UINT64                        ProfileBegin;\n"),
        span("boot_logo", "  Status = BootLogoEnableLogo ();", '{"status", Status}'),
        span("connect_all", "    EfiBootManagerConnectAll ();"),
        span("boot_option_cleanup", "    PlatformCleanupBootOptions ();"),
        span("boot_option_refresh", "    EfiBootManagerRefreshAllBootOption ();"),
        span("register_keys", "  PlatformRegisterKeys ();"),
    ])

    add(bds / "BdsEntry.c", "#include <Library/VariablePolicyHelperLib.h>", "BdsEntry", [
        after("  BOOLEAN                         PlatformDefaultBootOptionValid;\n",
              "  UINT64                          ProfileBegin;\n"
              "  UINT16                          ProfileTimeout;\n"),
        before("  HotkeyTriggered = NULL;\n",
               '  ProfileBegin = SRA1_NOW ();\n'
               '  SRA1_SPAN ("bds_entry", ProfileBegin, ProfileBegin);\n\n'),
        span("bds_before_console", "  PlatformBootManagerBeforeConsole ();"),
        after('  PERF_INMODULE_BEGIN ("EfiBootManagerConnectAllDefaultConsoles");\n',
              "  ProfileBegin = SRA1_NOW ();\n"),
        before('  PERF_INMODULE_END ("EfiBootManagerConnectAllDefaultConsoles");\n',
               '  SRA1_SPAN ("console_connect", ProfileBegin, SRA1_NOW ());\n'),
        span("bds_after_console", "  PlatformBootManagerAfterConsole ();"),
        ("    BdsWait (HotkeyTriggered);",
         "    ProfileTimeout = PcdGet16 (PcdPlatformBootTimeOut);\n"
         "    ProfileBegin = SRA1_NOW ();\n"
         "    BdsWait (HotkeyTriggered);\n"
         '    SRA1_FIELDS ("bds_wait", ProfileBegin, SRA1_NOW (), {"timeout_s", ProfileTimeout});'),
    ])

    add(bm / "BmBoot.c", '#include "InternalBm.h"', "EfiBootManagerBoot", [
        after("  EFI_EVENT                  LegacyBootEvent;\n",
              "  UINT64                     ProfileBegin;\n"
              "  UINT64                     ProfileLoad;\n"
              "  UINT64                     ProfileReadEnd;\n"
              "  UINT64                     ProfileFileBytes;\n"),
        before("  OptionNumber = BmFindBootOptionInVariable (BootOption);\n",
               "  ProfileBegin = SRA1_NOW ();\n"),
        after("  ImageHandle       = NULL;\n",
              '  SRA1_FIELDS ("boot_option_prepare", ProfileBegin, SRA1_NOW (), {"option", OptionNumber});\n'),
        before("    EfiBootManagerConnectDevicePath (BootOption->FilePath, NULL);\n",
               "    ProfileLoad = SRA1_NOW ();\n"),
        after("    FileBuffer = BmGetNextLoadOptionBuffer (LoadOptionTypeBoot, BootOption->FilePath, &FilePath, &FileSize);\n",
              "    ProfileReadEnd = SRA1_NOW ();\n"
              "    ProfileFileBytes = (FileBuffer != NULL) ? FileSize : 0;\n"),
        before("    if (FileBuffer != NULL) {\n      FreePool (FileBuffer);\n",
               '    SRA1_FIELDS ("boot_option_load", ProfileLoad, SRA1_NOW (), {"option", OptionNumber},\n'
               '      {"read_ticks", ProfileReadEnd - ProfileLoad}, {"bytes", ProfileFileBytes}, {"status", Status});\n\n'),
        before("  Status = gBS->StartImage (ImageHandle, &BootOption->ExitDataSize, &BootOption->ExitData);\n",
               '  ProfileBegin = SRA1_NOW ();\n'
               '  SRA1_FIELDS ("start_image", ProfileBegin, ProfileBegin, {"option", OptionNumber});\n'
               '  ProfileBegin = SRA1_NOW ();\n'),
        after("  Status = gBS->StartImage (ImageHandle, &BootOption->ExitDataSize, &BootOption->ExitData);\n",
              '  SRA1_FIELDS ("start_image_return", ProfileBegin, SRA1_NOW (), {"option", OptionNumber}, {"status", Status});\n'),
    ])
    EDITS[Path("edk2/MdePkg/Include/Library/Sra1BootProfile.h")] = (HERE / "Sra1BootProfile.h").read_text()


def stage(source, dest, edits):
    dest.mkdir()
    for name in sorted({p.name for p in source.iterdir()} | {p.parts[0] for p in edits}):
        src = source / name
        out = dest / name
        exact = Path(name)
        nested = {Path(*p.parts[1:]): content for p, content in edits.items()
                  if p.parts[0] == name and len(p.parts) > 1}
        if exact in edits:
            newline = "\r\n" if src.exists() and b"\r\n" in src.read_bytes() else "\n"
            with out.open("w", newline=newline) as stream:
                stream.write(edits[exact])
        elif nested:
            stage(src, out, nested)
        else:
            out.symlink_to(src, target_is_directory=src.is_dir())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("overlay", type=Path, help="New directory for the staged source trees")
    out = parser.parse_args().overlay.resolve()
    if out.exists():
        parser.error(f"{out} already exists; use a new staging directory")
    instrument()
    out.mkdir(parents=True)
    for tree in ("edk2", "edk2-platforms"):
        stage(ROOT / tree, out / tree,
              {Path(*path.parts[1:]): data for path, data in EDITS.items() if path.parts[0] == tree})


if __name__ == "__main__":
    main()
