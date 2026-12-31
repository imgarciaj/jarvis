# Makes Jarvis start with Windows, microphone off. Undo: startup.ps1 -Remove
param([switch]$Remove)
$file = Join-Path ([Environment]::GetFolderPath('Startup')) 'Jarvis.lnk'
if ($Remove) { Remove-Item $file -ErrorAction SilentlyContinue; "Jarvis no longer starts with Windows."; exit }
$shell = New-Object -ComObject WScript.Shell
$from = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'Jarvis.lnk'))
$to = $shell.CreateShortcut($file)
$to.TargetPath = $from.TargetPath
$to.Arguments = $from.Arguments + ' --muted'
$to.WorkingDirectory = $from.WorkingDirectory
$to.IconLocation = $from.IconLocation
$to.Save()
"Saved: $file -> $($to.TargetPath) $($to.Arguments)"
