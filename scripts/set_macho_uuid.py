"""Give a copied Mach-O its own LC_UUID, derived from a bundle id and the old UUID.

Local Network Privacy names a process by its executable's UUID, so a byte copy
of Python.app's stub is judged as org.python.python (DESIGN.md, launch_app.py → Local network).
Usage: set_macho_uuid.py <binary> <bundle-id>. Re-sign the binary afterwards.
"""
import struct
import sys
import uuid

MH_MAGIC_64 = 0xFEEDFACF
LC_UUID = 0x1B


def main(path: str, bundle_id: str) -> None:
    data = bytearray(open(path, "rb").read())
    magic, _cpu, _sub, _ftype, ncmds, _size, _flags, _res = struct.unpack_from("<8I", data, 0)
    if magic != MH_MAGIC_64:
        sys.exit(f"{path}: not a thin little-endian 64-bit Mach-O")
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<2I", data, off)
        if cmd == LC_UUID:
            old = uuid.UUID(bytes=bytes(data[off + 8:off + 24]))
            new = uuid.uuid5(uuid.NAMESPACE_DNS, f"{bundle_id}.{old}")
            data[off + 8:off + 24] = new.bytes
            open(path, "wb").write(data)
            print(f"LC_UUID {old} -> {new}")
            return
        off += cmdsize
    sys.exit(f"{path}: no LC_UUID")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
