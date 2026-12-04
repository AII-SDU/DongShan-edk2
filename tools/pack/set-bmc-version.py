#!/usr/bin/env python3
"""Change SG2042 BMC package version metadata and preserve all firmware partitions."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import tarfile
import tempfile


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", "-o", type=Path, required=True)
    parser.add_argument("--bmc-key", type=Path)
    parser.add_argument("--pack-tool", type=Path, default=(
        root.parent / "SR1-20-cp/sra1-20-bios-tool-v2/bios-pack/firmware_tool.py"))
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location("sra1_pack", args.pack_tool)
    pack = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pack)
    version = pack.valid_version(args.version)
    source = args.package.resolve(strict=True)
    output = args.output.absolute()
    record = output.with_name("version-change.json")
    if output.exists() or output.is_symlink() or record.exists():
        parser.error("Output or version-change.json already exists; choose a new directory.")
    output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".bios-version-", dir=output.parent) as temp:
        work = Path(temp)
        members, signed, fields, source_status = pack.unpack_verified_bmc(source, work)
        if not signed:
            raise pack.PackError("Expected the signed package used by the SRA1-20 test.")
        image = work / "image-bmc"
        original = pack.parse_image(image)
        if original["version"] != fields["version"]:
            raise pack.PackError("Original MANIFEST and image versions differ.")
        before = image.read_bytes()
        before_manifest = (work / "MANIFEST").read_bytes()
        before_members = {m.name: (work / m.name).read_bytes()
                          for m in members if m.name != "image-bmc"}

        if args.bmc_key:
            key = args.bmc_key.resolve(strict=True)
        else:
            key = work / "project-test-key.pem"
            pack.project_test_key(key)
        source_public = pack.run_openssl([
            "pkey", "-pubin", "-in", str(work / "publickey"), "-outform", "DER"
        ], "Cannot read original public key")
        signing_public = pack.run_openssl([
            "pkey", "-in", str(key), "-pubout", "-outform", "DER"
        ], "Cannot read signing public key")
        if source_public != signing_public:
            raise pack.PackError("Signing key does not match the original public key.")

        header = (version + "\n").encode("ascii").ljust(16, b"\0")
        with image.open("r+b") as stream:
            stream.write(header)
        manifest, count = re.subn(rb"(?m)^version=[^\r\n]*",
                                  b"version=" + version.encode("ascii"), before_manifest)
        if count != 1:
            raise pack.PackError("Expected exactly one MANIFEST version field.")
        (work / "MANIFEST").write_bytes(manifest)
        for name in ("MANIFEST", "image-bmc"):
            pack.run_openssl([
                "dgst", "-sha256", "-sign", str(key), "-out", str(work / (name + ".sig")),
                str(work / name)
            ], "Cannot sign " + name)

        updated = pack.parse_image(image)
        if (updated["version"] != version or updated["partitions"] != original["partitions"]
                or updated["size"] != original["size"] or image.read_bytes()[16:] != before[16:]):
            raise pack.PackError("Unexpected firmware payload or layout change.")
        for name, contents in before_members.items():
            if name not in ("MANIFEST", "MANIFEST.sig", "image-bmc.sig"):
                if (work / name).read_bytes() != contents:
                    raise pack.PackError("Unexpected package member change: " + name)

        candidate = work / "obmc-bios.tar.gz"
        with tarfile.open(candidate, "w:gz", format=tarfile.GNU_FORMAT) as archive:
            for member in members:
                path = work / member.name
                member.size = path.stat().st_size
                with path.open("rb") as stream:
                    archive.addfile(member, stream)
        result_status = pack.verify_bmc(candidate, image, version, fields["MachineName"])
        result = {
            "source_package": str(source), "source_sha256": sha(source),
            "source_version": original["version"], "version": version,
            "package": str(output), "package_sha256": sha(candidate),
            "package_bytes": candidate.stat().st_size,
            "image_bmc_sha256": sha(image), "image_bmc_bytes": updated["size"],
            "machine_name": fields["MachineName"], "partitions": updated["partitions"],
            "source_signature": source_status, "signature": result_status,
            "checks": {"matching_signing_key": True, "manifest_and_header_version_match": True,
                       "image_after_16_byte_header_unchanged": True,
                       "all_partition_hashes_and_layout_unchanged": True,
                       "all_package_signatures_verified": True},
            "deployment_status": "local package validated; not flashed",
        }
        os.link(candidate, output)
        with record.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
    print(f"Version: {version}\nPackage: {output}\nSHA-256: {result['package_sha256']}")
    print("Verified: signatures, version metadata, and all firmware partitions.")


if __name__ == "__main__":
    main()
