param(
    [Parameter(Mandatory = $true)][string]$AppDir,
    [switch]$Autostart
)
$AppDir = (Resolve-Path $AppDir).Path.TrimEnd('\')
$ws = New-Object -ComObject WScript.Shell
$pyw = Join-Path $AppDir '.venv\Scripts\pythonw.exe'
$script = Join-Path $AppDir 'run_inspector.py'
$icon = Join-Path $AppDir 'assets\icon.ico'

# program version, read from inspector\config.py (VERSION = "x.y.z")
$ver = '?'
$m = Select-String -Path (Join-Path $AppDir 'inspector\config.py') -Pattern '^VERSION = "([^"]+)"' | Select-Object -First 1
if ($m) { $ver = $m.Matches[0].Groups[1].Value }

function New-Link([string]$Path, [string]$Extra, [string]$Desc) {
    $s = $ws.CreateShortcut($Path)
    $s.TargetPath = $pyw
    $s.Arguments = ('"{0}" {1}' -f $script, $Extra).Trim()
    $s.WorkingDirectory = $AppDir
    if (Test-Path $icon) { $s.IconLocation = $icon }
    $s.Description = $Desc
    $s.Save()
}

function Remove-OldLinks([string]$Folder) {
    # shortcuts of earlier versions (with or without a version number) - only ours, pointing at this program
    Get-ChildItem -Path $Folder -Filter '*.lnk' -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.Name -like 'AI Vision Inspector*' -or $_.Name -like 'Inspector de visi*') {
            try {
                $t = $ws.CreateShortcut($_.FullName)
                if ($t.Arguments -like '*run_inspector.py*') { Remove-Item $_.FullName -Force }
            } catch { }
        }
    }
}

$desk = [Environment]::GetFolderPath('Desktop')
Remove-OldLinks $desk
New-Link (Join-Path $desk "AI Vision Inspector v$ver.lnk") '--lang en' "AI Vision Inspector v$ver - INSPECTOR, production (English)"
New-Link (Join-Path $desk "AI Vision Inspector v$ver (DEMO).lnk") '--demo --lang en' "AI Vision Inspector v$ver - DEMO: real turntable and camera, no PLC (English)"
New-Link (Join-Path $desk "AI Vision Inspector v$ver (SIMULATOR).lnk") '--sim --lang en' "AI Vision Inspector v$ver - SIMULATOR: no hardware, choose 8 photos (English)"
New-Link (Join-Path $desk "Inspector de visión IA v$ver (Español).lnk") '--lang es' "Inspector de visión IA v$ver - INSPECTOR, producción (español)"
New-Link (Join-Path $desk "Inspector de visión IA v$ver DEMO (Español).lnk") '--demo --lang es' "Inspector de visión IA v$ver - DEMO sin PLC (español)"
New-Link (Join-Path $desk "Inspector de visión IA v$ver SIMULADOR (Español).lnk") '--sim --lang es' "Inspector de visión IA v$ver - SIMULADOR sin hardware (español)"
Write-Host "   Desktop shortcuts created for v$ver (English + Español)."

if ($Autostart) {
    $startup = [Environment]::GetFolderPath('Startup')
    Remove-OldLinks $startup
    New-Link (Join-Path $startup "AI Vision Inspector v$ver.lnk") '' "AI Vision Inspector v$ver - autostart"
    Write-Host '   Autostart at login enabled (remove it from shell:startup to disable).'
}
