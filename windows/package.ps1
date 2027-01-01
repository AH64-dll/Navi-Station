param([string]$Sdk,[string]$Destination,[string]$Qemu,[string]$Llama,[string]$Mini,[string]$T3,[string]$Python,[string]$Version)
$ErrorActionPreference='Stop'
$dst=[IO.Path]::GetFullPath($Destination)
$Sdk=[IO.Path]::GetFullPath($Sdk)
$target=if($env:CARGO_TARGET_DIR){[IO.Path]::GetFullPath($env:CARGO_TARGET_DIR)}else{Join-Path $PSScriptRoot '..\target'}
$bin=Join-Path $target 'debug'
Push-Location "$PSScriptRoot\.."
try {
if(Test-Path -LiteralPath $dst){
    if(Get-ChildItem -LiteralPath $dst -Force){throw 'Use a new or empty destination to avoid packaging unrelated files.'}
}
if(!$Version){
    $revision=git rev-parse --short=12 HEAD
    if($LASTEXITCODE){throw 'Supply -Version when building outside a Git checkout.'}
    $Version="preview-$revision"
}
New-Item -ItemType Directory -Force $dst,"$dst\app" | Out-Null
Copy-Item "$Sdk/lib/net462/Microsoft.Web.WebView2.Core.dll","$Sdk/lib/net462/Microsoft.Web.WebView2.WinForms.dll","$Sdk/runtimes/win-x64/native/WebView2Loader.dll","windows/bridge.js","$bin/navid.exe","$bin/navi-vm.exe" $dst -Force
Copy-Item "$Sdk/LICENSE.txt" "$dst/WebView2-LICENSE.txt"
Copy-Item "$Sdk/NOTICE.txt" "$dst/WebView2-NOTICE.txt"
Copy-Item LICENSE,windows/README.md,windows/migrate.py,windows/installer.py $dst
New-Item -ItemType Directory -Force "$dst/sandbox" | Out-Null
Copy-Item windows/sandbox.py,windows/private_display.py,apps/navi/scripts/workspace.py,apps/navi/scripts/workspace_practice.py,apps/navi/scripts/workspace_browser.py,apps/navi/scripts/workspace_window.py,apps/navi/scripts/workspace_guest_browser.py "$dst/sandbox"
# Mini, local assignments and Station use these controllers without a guest image.
New-Item -ItemType Directory -Force "$dst/t3" | Out-Null
Copy-Item windows/windows_queue.py,crates/navi-vm/python/assignments.py,crates/navi-vm/python/activity.py,crates/navi-vm/python/meter.py,crates/navi-vm/python/station.py "$dst/t3"
Copy-Item windows/navi_machine.py,crates/navi-vm/python/net_guard.py,crates/navi-vm/python/guest_live.py,crates/navi-vm/python/guest_desktop.py,crates/navi-vm/python/computer.py,crates/navi-vm/python/watch.py,windows/acer.py,crates/navi-vm/python/os_image.py,windows/t3_browser.py,crates/navi-vm/python/console_disk.py,crates/navi-vm/python/tuning.py,crates/navi-vm/python/hardware.py,crates/navi-vm/python/navi_os_settings.py,crates/navi-vm/python/gpu_service.py,crates/navi-vm/python/certificates.py,crates/navi-vm/python/bootstrap.py "$dst/t3"
if($T3){
    New-Item -ItemType Directory -Force "$dst/t3/pycdlib" | Out-Null
    Copy-Item "$T3/navi-vm-linux" "$dst/t3"
    Copy-Item "$T3/iso-lib/pycdlib/*.py" "$dst/t3/pycdlib"
    Copy-Item "$T3/iso-lib/pycdlib-1.14.0.dist-info/COPYING" "$dst/t3/pycdlib/COPYING"
}
if($Python) {
    # A private runtime, so users never have to install Python themselves.
    New-Item -ItemType Directory -Force "$dst/python/DLLs" | Out-Null
    Copy-Item "$Python/python.exe","$Python/pythonw.exe","$Python/python3*.dll","$Python/vcruntime140*.dll","$Python/LICENSE.txt" "$dst/python"
    Get-ChildItem "$Python/DLLs" -File | Where-Object { $_.Name -notmatch '^(_test|_tkinter|tcl|tk|_ctypes_test|py)' } | Copy-Item -Destination "$dst/python/DLLs"
    robocopy "$Python/Lib" "$dst/python/Lib" /E /XD __pycache__ site-packages test tests idlelib tkinter ensurepip turtledemo venv lib2to3 pydoc_data /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
    if($LASTEXITCODE -ge 8){throw 'Copying Python failed'}
}
if($Qemu) {
    New-Item -ItemType Directory -Force "$dst/qemu/share" | Out-Null
    Copy-Item "$Qemu/*.dll","$Qemu/qemu-system-x86_64.exe","$Qemu/qemu-img.exe","$Qemu/COPYING","$Qemu/COPYING.LIB" "$dst/qemu"
    Copy-Item "$Qemu/share/*.rom","$Qemu/share/*.bin" "$dst/qemu/share"
}
if($Llama) {
    New-Item -ItemType Directory -Force "$dst/llama" | Out-Null
    Copy-Item "$Llama/*.dll","$Llama/llama-completion.exe","$Llama/LICENSE*" "$dst/llama"
}
if($Mini) {
    New-Item -ItemType Directory -Force "$dst/mini" | Out-Null
    Copy-Item "$Mini/vmlinuz","$Mini/base.cpio" "$dst/mini"
}
Copy-Item apps/navi/ui,apps/navi/browser,apps/navi/station_launcher.py,apps/navi/config "$dst\app" -Recurse -Force
Copy-Item "$bin/navid.exe" "$dst/NaviBrowserHost.exe" -Force
Copy-Item skills $dst -Recurse -Force
if(Test-Path "$bin/anu-bot.exe"){Copy-Item "$bin/anu-bot.exe" $dst -Force}
Copy-Item windows/browser-host.ps1 $dst
python.exe -I -B windows/browser_package.py $dst
if($LASTEXITCODE){throw 'Browser package failed'}
$speech=Get-ChildItem "$env:windir\Microsoft.NET\assembly\GAC_MSIL\System.Speech" -Recurse -Filter System.Speech.dll | Select-Object -First 1
if(!$speech){throw 'Windows .NET System.Speech is required'}
& "$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /platform:x64 /win32icon:windows\setup\navi.ico "/out:$dst\Navi.exe" "/r:$dst\Microsoft.Web.WebView2.Core.dll" "/r:$dst\Microsoft.Web.WebView2.WinForms.dll" "/r:$($speech.FullName)" /r:System.Web.Extensions.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll windows\Station.cs windows\PrivateStation.cs windows\Speech.cs
if ($LASTEXITCODE) { throw 'Station compilation failed' }
python.exe -I -B windows/setup/build.py --parts $dst
if($LASTEXITCODE){throw 'Navi VM window compilation failed'}
python.exe -I -B windows/build_manifest.py $dst $Version
if ($LASTEXITCODE) { throw 'Package verification manifest failed' }
} finally { Pop-Location }
