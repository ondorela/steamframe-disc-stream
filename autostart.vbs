' disc-stream: run hidden, restart if it crashes. Keep this file next to server.js.
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
app = fs.BuildPath(fs.GetParentFolderName(WScript.ScriptFullName), "server.js")
node = sh.ExpandEnvironmentStrings("%ProgramFiles%") & "\nodejs\node.exe"
logFile = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\disc-stream.log"
q = Chr(34)
Do
  If fs.FileExists(app) Then
    rc = sh.Run("cmd /c " & q & q & node & q & " " & q & app & q & " > " & q & logFile & q & " 2>&1" & q, 0, True)
    If rc = 0 Or rc = 3 Then Exit Do
  End If
  WScript.Sleep 5000
Loop
