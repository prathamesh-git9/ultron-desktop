' Starts Ultron at login: the tray (keeps the core running) and the taskbar app. No windows.
' After "Ultron exit" nothing starts until Ultron is opened by hand from the desktop.
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
st = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\hermes-control\state.json"
If fso.FileExists(st) Then
  txt = fso.OpenTextFile(st, 1).ReadAll
  If InStr(txt, """exited"": true") > 0 Then WScript.Quit
End If
root = fso.GetParentFolderName(WScript.ScriptFullName)
py = Chr(34) & root & "\.venv\Scripts\pythonw.exe" & Chr(34) & " "
sh.Run py & Chr(34) & root & "\hermes_tray.py" & Chr(34), 0, False
sh.Run py & Chr(34) & root & "\ultron_app.py" & Chr(34) & " --hidden", 0, False
