# Prints the text highlighted in the app in front, without touching the keyboard or clipboard. Prints nothing if there is none.
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
foreach ($try in 1..3) {                         # browsers only describe themselves a moment after the first question
    $e = [System.Windows.Automation.AutomationElement]::FocusedElement
    if ($e -and $e.Current.IsPassword) { exit }
    for ($i = 0; $e -and $i -lt 12; $i++) {
        $p = $null
        if ($e.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$p)) {
            try { $t = (($p.GetSelection() | ForEach-Object { $_.GetText(20000) }) -join "`n").Trim() } catch { $t = '' }
            if ($t) { $t; exit }
        }
        $e = $walker.GetParent($e)
    }
    Start-Sleep -Milliseconds 250
}
