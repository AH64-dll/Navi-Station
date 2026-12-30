"""Run one reviewed Bash script as the unprivileged guest worker."""
import json
import os
import platform
import resource
import signal
import subprocess
import sys
import tempfile
import time

LIMIT = 90000
SECONDS = 150


def prepare():
    # The worker service is protected from the OOM killer. A job must not be.
    with open("/proc/self/oom_score_adj", "w") as f:
        f.write("500")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (512 * 1024**2,) * 2)


def run(job, seconds=SECONDS):
    start = time.monotonic()
    # Leave time to return the output before the host stops waiting.
    seconds = max(1, min(seconds, job["deadline"] - time.time() - 8))
    timed_out = False
    with tempfile.TemporaryDirectory(prefix="navi-job-") as work, tempfile.TemporaryFile() as log:
        env = dict(PATH="/usr/local/bin:/usr/bin:/bin", HOME=work, TMPDIR=work,
                   LANG="C.UTF-8", NAVI_OS="1", CI="1")
        proc = subprocess.Popen(["/bin/bash", "-s"], cwd=work, env=env, stdin=subprocess.PIPE,
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                preexec_fn=prepare)
        try:
            proc.communicate(job["goal"].encode(), timeout=seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        size = log.seek(0, os.SEEK_END)
        # Failures are usually explained at the end, so keep both ends of long output.
        log.seek(0)
        if size <= LIMIT:
            data = log.read()
        else:
            head = log.read(LIMIT // 3)
            log.seek(size - LIMIT * 2 // 3)
            data = head + b"\n... output shortened by Navi ...\n" + log.read()
    # Replacement characters can take more room than the bytes they replace.
    output = data.decode("utf-8", "replace").encode()[:LIMIT + 200].decode("utf-8", "ignore")
    return dict(id=job["id"], generation=job["generation"], exit=124 if timed_out else proc.returncode,
                timed_out=timed_out, output=output, output_bytes=size, kernel=platform.release(),
                elapsed_ms=round((time.monotonic() - start) * 1000))


if __name__ == "__main__":
    print(json.dumps(run(json.load(sys.stdin))))
