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
