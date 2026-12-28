"""Produce Chromium MV3 and Windows native host manifests from the original extension."""

import json
import sys
from pathlib import Path

KEY = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAwzSfCuKtefl6+er5etyVaan0TP5VR3U4OFSvR0MlLiKlz4jdDZlmIoz0hqD6RXWt8fcvcReBga04HDzDfAPXChIHfEaZx8QXQszW9TkzAku0mzxY9u/cdpagFCI6twoUJWhqOZQrTTFzoxCcoT1w+HZuli112ZsLkH5F4EAanQduUsgQGKmTDbblmCNiZerE4jPS7efnqu++C/VPgUF63HqAH2Y34k0V81A7qmBPVKVA8XCNXQbAOqS6Uv8UoNaMItstH/vWeFPyQNwaitxLqFp8akc7bHSF3LGchVMx8CQ6EskFBVEWJM6ol6LYQCbOuOeaU9hWoM1MEEH6YR/G4QIDAQAB"
ORIGIN = "chrome-extension://glbaonghkoakjanjkmmendlemffabkfm/"
pkg = Path(sys.argv[1])
source = pkg / "app/browser"
dest = pkg / "app/chromium"
dest.mkdir(exist_ok=True)
manifest = json.loads((source / "manifest.json").read_bytes())
del manifest["browser_specific_settings"]
manifest.update(
    key=KEY,
    background={"service_worker": "background.js"},
    description="Connect a tab you explicitly attach to Navi Station on this PC.",
)
manifest["permissions"].remove("tabs")
(dest / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
for name in ("popup.js", "popup.html", "content.js", "background.js"):
    data = (source / name).read_text(encoding="utf8")
    if name.endswith(".js"):
        data = "(() => {\n'use strict';\nconst browser=chrome;\n" + data + "\n})();\n"
    if name == "background.js":
        start = data.index("const tabs = (await browser.tabs.query")
        end = data.index("if (tabId === null", start)
        data = (
            data[:start]
            + """const tabs = [];
    if (tabId !== null && epoch === attachmentEpoch) {
      const tab=await browser.tabs.get(tabId);
      tabs.push({id:tab.id,title:(tab.title||"").slice(0,120),url:sanitizeUrl(tab.url||""),active:tab.active});
    }
    """
            + data[end:]
        )
    (dest / name).write_text(data, encoding="utf8")
    if name == "background.js":
        (source / name).write_text(
            data.split("const browser=chrome;\n", 1)[1].rsplit("\n})();\n", 1)[0],
            encoding="utf8",
        )
firefox = json.loads((source / "manifest.json").read_bytes())
firefox["permissions"].remove("tabs")
firefox["description"] = manifest["description"]
(source / "manifest.json").write_text(json.dumps(firefox, indent=2), encoding="utf8")
for name, scope in (
    ("chromium", dict(allowed_origins=[ORIGIN])),
    ("firefox", dict(allowed_extensions=["station@navi.local"])),
):
    obj = dict(
        name="dev.navi.station",
        type="stdio",
        description="Navi Station browser synchronization",
        path="NaviBrowserHost.exe",
        **scope,
    )
    (pkg / f"host-{name}.json").write_text(json.dumps(obj, indent=2), encoding="utf8")
