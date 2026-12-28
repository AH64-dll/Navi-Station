"""Exercise rejection before opening a pipe or recording an admitted job."""
import json
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

runner = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve() / "navi-vm.exe"
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    (root / "generation.txt").write_text(uuid.uuid4().hex)
    job = {"kind": "fixture", "generation": uuid.uuid4().hex, "id": "stale",
           "goal": "Test invalid generation", "deadline": int(time.time()) + 90}
    result = subprocess.run([runner, "send-port", root, "1"], capture_output=True,
                            input=json.dumps(job).encode(), timeout=5)
    assert result.returncode and b"generation mismatch" in result.stderr, result.stderr
    assert not json.loads(subprocess.check_output([runner, "list", root], timeout=5))
    print("Stale generation rejected before admission")

