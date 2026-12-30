"""Check admission and balloon decisions for the Windows offline T3 browser."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "crates/navi-vm/python"))
import tuning

def plan(free=24000, commit=24000, **settings):
    return tuning.browser_plan(dict(tuning.DEFAULTS, **settings), free, commit, 12)

assert plan() == (12, 19200)
assert plan(max_gib=14, max_cpus=6) == (6, 14336)
assert plan(free=10400) == (12, 5632)
assert plan(commit=8704) == (12, 4096)
assert plan(dynamic=False) == (12, 8192)
assert plan(dynamic=False, max_gib=12) == (12, 12288)
assert plan(dynamic=False, max_gib=4, max_cpus=3) == (3, 4096)
for case in [dict(free=8703), dict(commit=8703), dict(dynamic=False, max_gib=22)]:
    try:
        plan(**case)
        raise AssertionError("Unsafe admission")
    except RuntimeError:
        pass
assert tuning.browser_target(4352, 8192, 3600) == 4096
assert tuning.browser_target(5632, 8192, 3650) == 5120
assert tuning.browser_target(5376, 8192, 4600) == 5376
assert tuning.browser_target(5376, 8192, 5500) == 5632
assert tuning.browser_target(8192, 8192, 5500) == 8192
print("Passed dynamic sizing above and below 8 GiB, fixed limits, commit, reserve and hysteresis")

# Navi OS starts on far less than the T3 system, and leaves processors for Windows.
def os_size(free=12000, commit=None, total=24000, capacity=12, reserve=0, policy="balanced", **settings):
    return tuning.os_plan(dict(tuning.DEFAULTS, **settings), free, commit or free, total, capacity, reserve, policy)

assert os_size()[0] == 8 and os_size(policy="performance")[0] == 12 and os_size(policy="efficiency")[0] == 4
assert os_size(capacity=1)[0] == 1 and os_size(capacity=2)[0] == 2 and os_size(max_cpus=3)[0] == 3
cpus, ram, kept = os_size(free=5100)
assert ram == 1536 and kept == 3000 and ram + kept <= 5100
assert os_size(free=60000)[1] <= 12000 and os_size(free=20000, max_gib=4)[1] == 4096
assert os_size(free=9000, dynamic=False)[1] == 4096 and os_size(reserve=6000)[2] == 6000
assert tuning.host_reserve(8000) == 2048 and tuning.host_reserve(64000) == 4096
for case in [dict(free=5000), dict(free=12000, commit=4000), dict(free=7000, dynamic=False), dict(policy="turbo")]:
    try:
        os_size(**case)
        raise AssertionError("Unsafe Navi OS admission")
    except (RuntimeError, ValueError):
        pass
# A running guest shrinks when Windows is short of memory and never below its floor.
assert tuning.balance(3072, 6144, 1000, 1536, 3000) == 2560 and tuning.balance(1792, 6144, 1000, 1536, 3000) == 1536
assert tuning.balance(3072, 6144, 9000, 1536, 3000) > 3072
print("Passed Navi OS sizing for small and large PCs, power policy, reserve and balancing")
# Count on a growing page file only when Windows manages it and the drive keeps 12 GiB free.
assert [tuning.growth(True, n) for n in (5000, 12288, 14288, 90000)] == [0, 0, 2000, 4096]
assert tuning.growth(False, 90000) == 0
print("Passed page file growth limits")
assert tuning.self_sized("?:\\pagefile.sys") and tuning.self_sized(["C:\\pagefile.sys 0 0"])
assert not tuning.self_sized(["C:\\pagefile.sys 4096 8192"]) and not tuning.self_sized([])
