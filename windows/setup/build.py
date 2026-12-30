"""Build Navi Setup from a finished package: build.py PACKAGE OUTPUT.exe

The program and its themed window come first, then the package as a ZIP, then an
80-byte footer: manifest SHA-256 (64 hex digits), ZIP length and a marker."""
import hashlib
import os
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

here = Path(__file__).resolve().parent
NET = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
WPF = [f"/r:{NET / 'WPF' / name}" for name in ("PresentationFramework.dll", "PresentationCore.dll", "WindowsBase.dll")]


def window(output, *names, xaml):
    """Compile one of the themed WPF programs."""
    subprocess.run([NET / "csc.exe", "/nologo", "/optimize", "/target:winexe", "/platform:x64", f"/out:{output}",
                    f"/win32icon:{here / 'navi.ico'}", f"/win32manifest:{here / 'app.manifest'}", *WPF,
                    "/r:System.Xaml.dll", "/r:System.Web.Extensions.dll", "/r:System.Windows.Forms.dll",
                    "/r:System.IO.Compression.dll", "/r:System.IO.Compression.FileSystem.dll",
                    f"/resource:{here / 'Theme.xaml'},Theme.xaml", f"/resource:{here / xaml},{xaml}",
                    f"/resource:{here / 'navi.ico'},navi.ico", *(here / n for n in names)], check=True)


def launcher(output):
    subprocess.run([NET / "csc.exe", "/nologo", "/optimize", "/target:winexe", "/platform:x64", f"/out:{output}",
                    f"/win32icon:{here / 'navi.ico'}", f"/win32manifest:{here / 'app.manifest'}",
                    "/r:System.Web.Extensions.dll", "/r:System.Windows.Forms.dll", here / "Launcher.cs"], check=True)


def main():
    if sys.argv[1] == "--parts":
        folder = Path(sys.argv[2])
        window(folder / "NaviVM.exe", "Vm.cs", "Ui.cs", xaml="Vm.xaml")
        launcher(folder / "NaviLauncher.exe")
        return
    package, output = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    sys.path.insert(0, str(here.parent))
    import installer
    installer.verify(package)
    window(output, "Setup.cs", "Ui.cs", xaml="Setup.xaml")
    start = output.stat().st_size
    with output.open("r+b") as stream:
        stream.seek(0, 2)
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(installer.files(package)):
                archive.write(path, path.relative_to(package).as_posix())
        stream.seek(0, 2)
        length = stream.tell() - start
        stream.write(installer.digest(package / installer.MANIFEST).encode() + struct.pack("<Q", length) + b"NAVIPAY1")
    with output.open("rb") as stream:
        print(hashlib.file_digest(stream, "sha256").hexdigest(), output.name, output.stat().st_size)


if __name__ == "__main__":
    main()
