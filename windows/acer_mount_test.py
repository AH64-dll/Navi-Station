"""Test re-mounting a private clone of the Acer mount without changing the host mount."""
import subprocess
import acer

def identity():
    return subprocess.check_output([acer.WSL, "-d", "Debian", "--exec", "/usr/bin/findmnt",
        "-nro", "ID,SOURCE,OPTIONS", "--mountpoint", "/mnt/wsl/acer"], timeout=10)

before = identity()
print(acer.probe())
isolated = """
import os, subprocess, sys
target = "/mnt/wsl/acer"
if os.readlink("/proc/self/ns/mnt") == os.readlink("/proc/1/ns/mnt"):
    sys.exit("Expected an independent mount namespace")
for directory in ["/", "/mnt/wsl", target]:
    propagation = subprocess.check_output(["/usr/bin/findmnt", "-nro", "PROPAGATION",
                                           "--target", directory], text=True).strip()
    if propagation != "private":
        sys.exit("Mount propagation is not private")
subprocess.run(["/usr/bin/umount", "--", target], check=True)
"""
try:
    subprocess.run([acer.WSL, "-d", "Debian", "-u", "root", "--exec",
        "/usr/bin/unshare", "--mount", "--propagation", "private",
        "/usr/bin/python3", "-I", "-B", "-", "connect", acer.PART, acer.UUID, acer.SHA, acer.DIRECTORY],
        input=(isolated + acer.PROBE).encode(), check=True, timeout=45)
finally:
    if identity() != before:
        raise RuntimeError("Host mount changed")
    print(acer.probe())
print("Read-only mount verified in private namespace. Original mount unchanged.")
