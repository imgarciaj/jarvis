# Presses the button, link, box or list item at a point by asking the app itself, so no mouse is needed. Stays open; hands.py writes one line each time:
#   kind x y pid      kind is click or double. The thing must belong to that program, or nothing is pressed.
# Answers "did <how>: <name>" or "no".
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,WindowsBase
Add-Type -Name Dpi -Namespace J -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(System.IntPtr v);'
[void][J.Dpi]::SetProcessDpiAwarenessContext([IntPtr](-4))
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$A = [System.Windows.Automation.AutomationElement]; $walk = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$P = @{ invoke = [System.Windows.Automation.InvokePattern]::Pattern; toggle = [System.Windows.Automation.TogglePattern]::Pattern
        pick = [System.Windows.Automation.SelectionItemPattern]::Pattern; open = [System.Windows.Automation.ExpandCollapsePattern]::Pattern }
"ready"
while ($null -ne ($line = [Console]::In.ReadLine())) {
    $answer = 'no'
    try {
        $kind, $x, $y, $owner = $line.Split(' ')
        $e = $A::FromPoint((New-Object System.Windows.Point([double]$x, [double]$y)))
        for ($i = 0; $e -and $i -lt 4 -and $answer -eq 'no'; $i++) {
            if ($e.Current.ProcessId -ne [int]$owner -or -not $e.Current.IsEnabled) { break }
            $type = $e.Current.ControlType.ProgrammaticName
            if ($type -match 'Window|Pane$|List$|Tree$|Tab$') { break }              # big containers are never what was pointed at
            $q = $null
            $ways = if ($kind -eq 'double') { 'invoke' } elseif ($type -match 'ListItem|DataItem|TreeItem') { 'pick', 'invoke' } else { 'invoke', 'toggle', 'pick', 'open' }
            foreach ($way in $ways) {
                if ($e.TryGetCurrentPattern($P[$way], [ref]$q)) {
                    $name = $e.Current.Name
                    switch ($way) {
                        'invoke' { $q.Invoke() }
                        'toggle' { $q.Toggle() }
                        'pick'   { $q.Select() }
                        'open'   { if ("$($q.Current.ExpandCollapseState)" -eq 'Expanded') { $q.Collapse() } else { $q.Expand() } }
                    }
                    $answer = "did ${way}: $name"
                    break
                }
            }
            if ($answer -eq 'no' -and $kind -eq 'click' -and $type -match 'Edit|Document' -and $e.Current.IsKeyboardFocusable) {
                $e.SetFocus(); $answer = "did focus: $($e.Current.Name)"
            }
            $e = $walk.GetParent($e)
        }
    } catch { $answer = 'no' }
    [Console]::Out.WriteLine(($answer -replace '\s+', ' ')); [Console]::Out.Flush()
}
