"""Verify this machine's original T3 media. Connecting is always explicit."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

SYSTEM = Path(os.environ["SystemRoot"]) / "System32"
WSL = SYSTEM / "wsl.exe"
POWERSHELL = SYSTEM / "WindowsPowerShell/v1.0/powershell.exe"
import re
import uuid

PROFILE = Path.home() / ".navi" / "acer.json"


def media_settings():
    if not PROFILE.is_file():
        return "", "", ""
    data = json.loads(PROFILE.read_text(encoding="utf-8-sig"))
    directory = data["directory"]
    if not re.fullmatch(r"navi-pilot-[A-Za-z0-9_-]+", directory):
        raise ValueError("Unexpected T3 media directory")
    return str(uuid.UUID(data["part"])), str(uuid.UUID(data["uuid"])), directory


PART, UUID, DIRECTORY = media_settings()
SHA = "f1edde95de34cf72ab4872e29ad47ddf65ed5eb40606e5b8d9a387453d27377c"
PROBE = r"""
import hashlib,json,os,sys,pathlib,subprocess
mode,part,uuid,sha,directory=sys.argv[1:]
def require(ok,why):
    if not ok: sys.exit(why)
def read(*args):
    return subprocess.check_output(args,text=True).strip()
root=pathlib.Path('/mnt/wsl/acer')
require(root.resolve()==root, 'Unexpected Acer mount path')
mounted=root.is_mount()
if not mounted:
    require(mode=='connect','Acer is not mounted. Choose Connect Acer read-only in Station.')
    rows=json.loads(read('/usr/bin/lsblk','--json','--paths','--list','--output',
                         'NAME,PARTUUID,UUID,FSTYPE,MOUNTPOINTS'))['blockdevices']
    matches=[row for row in rows if row['partuuid']==part]
    if not matches: sys.exit(42)
    require(len(matches)==1,'Ambiguous Acer partition')
    row=matches[0]
    require(row['uuid']==uuid and row['fstype']=='ext4','Unexpected Acer filesystem')
    require(not any(row['mountpoints']),'Acer partition is mounted elsewhere. Leave it in place.')
    root.mkdir(exist_ok=True)
    require(not any(root.iterdir()),'Mount directory contains files')
    device=row['name']
    require(read('/usr/sbin/blkid','-p','-s','UUID','-o','value',device)==uuid,
            'Acer partition identity changed')
    subprocess.run(['/usr/bin/mount','-t','ext4','-o','ro,noload,nosuid,nodev,noexec',device,root],check=True)
device,fs,options=read('/usr/bin/findmnt','-nro','SOURCE,FSTYPE,OPTIONS','--mountpoint',str(root)).split()
opts=set(options.split(','))
require(fs=='ext4' and {'ro','nodev','nosuid','noexec'}<=opts and opts & {'norecovery','noload'},
        'Acer must be mounted read-only with journal replay disabled')
require(read('/usr/bin/lsblk','-ndo','UUID',device)==uuid and
        read('/usr/bin/lsblk','-ndo','PARTUUID',device)==part,'Wrong Acer partition')
image=root/directory/'base.qcow2'
require(image.resolve()==image and image.is_file(),'Missing original T3 image or unexpected link')
with image.open('rb',buffering=0) as f:
    st=os.fstat(f.fileno())
    require(st.st_dev==root.stat().st_dev and (st.st_ino,st.st_size,int(st.st_mtime))==
            (8650756,15634137088,1798318462) and f.read(4)==b'QFI\xfb','T3 image changed')
    if mode=='full':
        f.seek(0)
        h=hashlib.sha256()
        while chunk:=f.read(8*1024**2):
            h.update(chunk)
            os.posix_fadvise(f.fileno(),f.tell()-len(chunk),len(chunk),os.POSIX_FADV_DONTNEED)
        require(h.hexdigest()==sha,'T3 SHA-256 mismatch')
print('Acer verified read-only. Original T3 OS image found.'+
      (' SHA-256 verified '+sha if mode=='full' else ' Metadata check passed.'),flush=True)
"""


def select_disk(rows):
    matches = [row for row in rows if row.get("part") == PART]
    if len(matches) != 1:
        raise RuntimeError("Connect the original Acer SA100. Expected one matching partition.")
    disk = matches[0]
    if (disk.get("name") != "Acer SSD SA100 240GB" or disk.get("size") != 240057401344
            or disk.get("usb") is not True or disk.get("safe") is not True
            or type(disk.get("number")) is not int or not 0 <= disk["number"] <= 65535):
        raise RuntimeError("Acer safety checks failed. No disk was attached.")
    return disk["number"]


def powershell(code):
    return subprocess.check_output([POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive",
                                    "-Command", "$ErrorActionPreference='Stop';"+code],
                                   timeout=120, cwd=SYSTEM, text=True)


def locate():
    data = powershell(r"""
    $items=@(foreach($d in Get-Disk){
        if([string]$d.BusType -ne 'USB' -or $d.PartitionStyle -ne 'GPT'){continue}
        $parts=@(Get-Partition -DiskNumber $d.Number)
        foreach($p in $parts){
            [pscustomobject]@{part=([guid]$p.Guid).ToString();number=$d.Number;size=$d.Size;
              name=$d.FriendlyName;usb=$true;safe=(!$d.IsBoot -and !$d.IsSystem -and
              $parts.Count -eq 1 -and ![int]$p.DriveLetter -and !$p.IsBoot -and !$p.IsSystem)}
        }
    })
    ConvertTo-Json -Compress -InputObject $items
    """)
    return select_disk(json.loads(data))


def probe(mode="quick"):
    if not DIRECTORY:
        raise RuntimeError("Missing private Acer settings. See windows/README.md for acer.json.")
    args = [WSL, "-d", "Debian"]
    if mode == "connect":
        args += ["-u", "root"]
    result = subprocess.run(args + ["--exec", "/usr/bin/python3", "-I", "-B", "-", mode, PART, UUID, SHA, DIRECTORY],
                            input=PROBE.encode(), capture_output=True, timeout=900 if mode == "full" else 25)
    if result.returncode == 42 and mode == "connect":
        return None
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace").strip()[-500:] or "Debian WSL unavailable")
    return result.stdout.decode().strip()


def connect():
    result = probe("connect")
    if result:
        return result
    number = locate()
    # Only the Windows-supplied WSL executable is elevated. Never elevate a script.
    powershell(r"""
    $p=Start-Process -FilePath "$env:SystemRoot\System32\wsl.exe" -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList '--mount','\\.\PHYSICALDRIVE%d','--bare'
    if($p.ExitCode -ne 0){throw 'WSL could not attach the Acer SSD'}
    """ % number)
    for _ in range(12):
        result = probe("connect")
        if result:
            return result
        time.sleep(.5)
    raise RuntimeError("Acer partition did not appear in Debian")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--full", action="store_true")
    actions.add_argument("--connect", action="store_true")
    args = parser.parse_args()
    try:
        print(connect() if args.connect else probe("full" if args.full else "quick"))
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
