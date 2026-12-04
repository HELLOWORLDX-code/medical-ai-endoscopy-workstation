Option Explicit

Dim shell, fileSystem, projectRoot, launcherPath
Set shell = CreateObject("WScript.Shell")
Set fileSystem = CreateObject("Scripting.FileSystemObject")
projectRoot = fileSystem.GetParentFolderName(WScript.ScriptFullName)
launcherPath = projectRoot & "\00_RUN_SOFTWARE.cmd"

shell.Run Chr(34) & launcherPath & Chr(34), 1, False
