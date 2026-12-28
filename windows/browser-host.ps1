param([Parameter(Mandatory=$true)][ValidateSet('Chrome','Brave','Edge','Firefox')][string]$Browser,
      [Parameter(Mandatory=$true)][ValidateSet('Register','Remove','Status')][string]$Action)
$ErrorActionPreference='Stop'
# Brave reads Chrome's native messaging key, so both share one registration.
$vendors=@{Chrome='Google\Chrome'; Brave='Google\Chrome'; Edge='Microsoft\Edge'; Firefox='Mozilla'}
$path="Software\$($vendors[$Browser])\NativeMessagingHosts\dev.navi.station"
$file=if($Browser -eq 'Firefox'){'host-firefox.json'}else{'host-chromium.json'}
$expected=Join-Path $PSScriptRoot $file
$key=[Microsoft.Win32.Registry]::CurrentUser
$existing=$key.OpenSubKey($path)
$value=$null
if($existing){try{$value=$existing.GetValue('')}finally{$existing.Dispose()}}
if($Action -eq 'Status'){[pscustomobject]@{Browser=$Browser;Registered=($value -eq $expected);Manifest=$value};return}
if($value -and $value -ne $expected){throw 'A different native host is already registered. No change made.'}
if($Action -eq 'Register'){
    if(!(Test-Path -LiteralPath $expected -PathType Leaf) -or !(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'NaviBrowserHost.exe') -PathType Leaf)){throw 'Missing Navi native host files.'}
    $hostKey=$key.CreateSubKey($path)
    try{$hostKey.SetValue('',$expected,[Microsoft.Win32.RegistryValueKind]::String)}finally{$hostKey.Dispose()}
    Write-Output "Registered Navi for $Browser under the current Windows user."
}elseif($value -eq $expected){
    $hostKey=$key.OpenSubKey($path,$true)
    try{if($hostKey.GetValue('') -eq $expected){$hostKey.DeleteValue('')}}finally{$hostKey.Dispose()}
    Write-Output "Removed Navi registration for $Browser."
}
