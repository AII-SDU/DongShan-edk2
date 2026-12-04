#!/usr/bin/env bash
set -eo pipefail

profile_level="${1:?Usage: bash build.sh 0|2 [work-directory]}"
case "$profile_level" in
  0|2) ;;
  *) printf '%s\n' 'Expected optimization level 0 or 2' >&2; exit 2 ;;
esac

profile_tools=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
profile_root=$(cd -- "$profile_tools/../.." && pwd)
profile_original="$profile_root/.local/edk2-stable202611-validation"
profile_work="${2:-$profile_root/.local/sra1-20-boot-profile}"
profile_work=$(cd -- "$profile_work" && pwd)
profile_build="$profile_work/O$profile_level"
test -f "$profile_work/source/edk2/MdePkg/Include/Library/Sra1BootProfile.h"
mkdir -p "$profile_build/Conf"
cp -a "$profile_original/Conf/." "$profile_build/Conf/"

export WORKSPACE="$profile_build"
export PACKAGES_PATH="$profile_work/source/edk2:$profile_work/source/edk2-platforms:$profile_root/edk2-non-osi:$profile_root/external-modules"
export EDK_TOOLS_PATH="$profile_root/edk2/BaseTools"
export CONF_PATH="$profile_build/Conf"
export GCC5_RISCV64_PREFIX="$profile_original/cross/bin/riscv64-unknown-elf-"
export PYTHON_COMMAND=python3
profile_host_tools="$profile_root/../../uefi_bios_up_test/build/host-tools"
export PATH="$profile_host_tools/acpica-R2024_12_12/generate/unix/bin:$PATH"
export CPATH="$profile_host_tools/root/usr/include${CPATH:+:$CPATH}"
export LIBRARY_PATH="$profile_original/host-lib${LIBRARY_PATH:+:$LIBRARY_PATH}"

cd "$WORKSPACE"
source "$profile_root/edk2/edksetup.sh" BaseTools > "$profile_build/edksetup.log" 2>&1
"${GCC5_RISCV64_PREFIX}gcc" --version > "$profile_build/compiler.txt"
if ! build -a RISCV64 -t GCC5 -b RELEASE -n 8 -D ACPI_ENABLE \
    -D GCC_OPTIMIZATION_LEVEL="$profile_level" \
    -p Platform/Sophgo/SG2042Pkg/SRA1-20/SRA1-20.dsc \
    -y "$profile_build/build-report.txt" > "$profile_build/build.log" 2>&1; then
  tail -n 35 "$profile_build/build.log"
  exit 1
fi
tail -n 8 "$profile_build/build.log"
