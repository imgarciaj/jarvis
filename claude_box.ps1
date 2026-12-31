# Puts the keyboard in the Claude app's message box and nowhere else. Prints the window number, or nothing if it is not there.
# -Look only finds it, without moving the keyboard.
param([switch]$Look)
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$A = [System.Windows.Automation.AutomationElement]
$box = New-Object System.Windows.Automation.AndCondition(
    (New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit)),
    (New-Object System.Windows.Automation.PropertyCondition($A::NameProperty, 'Prompt')))
foreach ($p in Get-Process claude -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 }) {
    $window = $A::FromHandle($p.MainWindowHandle)
    foreach ($try in 1..4) {                     # the app only describes itself a moment after the first question
        $found = $window.FindFirst('Descendants', $box)
        if ($found) { break }
        Start-Sleep -Milliseconds 300
    }
    if (-not $found) { continue }
    if ($Look) { "$($p.MainWindowHandle)"; exit }
    $found.SetFocus()
    Start-Sleep -Milliseconds 120
    $now = $A::FocusedElement.Current
    if ($now.Name -eq 'Prompt' -and $now.ProcessId -eq $p.Id) { "$($p.MainWindowHandle)"; exit }
}
