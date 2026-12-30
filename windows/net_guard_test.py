"""The network filter lets Navi OS reach the internet and nothing on this PC or network."""
import ipaddress
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.environ["NAVI_TEST_PACKAGE"]).resolve() / "t3"))
from net_guard import permitted


def frame(target, port=443, protocol=6, fragment=0, options=0, kind=b"\x08\x00"):
    header = bytes([0x45 + options, 0]) + struct.pack(">HHH", 40, 1, fragment) + bytes([64, protocol, 0, 0])
    header += ipaddress.ip_address("10.0.2.15").packed + ipaddress.ip_address(target).packed + bytes(options * 4)
    return bytes(12) + kind + header + struct.pack(">HH", 40000, port) + bytes(16)


for good in (frame("93.184.216.34"), frame("1.1.1.1", 53, 17), frame("10.0.2.3", 53, 17), frame("10.0.2.3", 53, 6),
             frame("10.0.2.2", 67, 17), frame("255.255.255.255", 67, 17), frame("8.8.8.8", fragment=0x2000),
             bytes(12) + b"\x08\x06" + bytes(28)):
    assert permitted(good), good
for bad in (frame("10.0.2.2", 445), frame("10.0.2.2", 67, 6), frame("10.0.2.3", 80), frame("10.0.2.7", 80),
            frame("10.0.2.3", 53, 17, fragment=0x2000), frame("10.0.2.3", 53, 17, fragment=1),
            frame("127.0.0.1"), frame("192.168.1.1"), frame("172.16.4.4"), frame("10.1.2.3"), frame("169.254.169.254"),
            frame("100.100.1.1"), frame("224.0.0.251", 5353, 17), frame("0.0.0.0"), frame("192.168.1.1", options=2),
            frame("93.184.216.34", kind=b"\x86\xdd"), frame("93.184.216.34", kind=b"\x81\x00"), b"", bytes(20)):
    assert not permitted(bad), bad
assert not permitted(frame("10.0.2.2", 80, options=1)) and permitted(frame("10.0.2.3", 53, 17, options=1))
print("Network filter passed: internet, lookups and address assignment only")
