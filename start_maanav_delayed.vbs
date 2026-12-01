Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
projectDir = fso.GetParentFolderName(WScript.ScriptFullName)
WScript.Sleep 120000
shell.CurrentDirectory = projectDir
shell.Run """" & projectDir & "\.venv\Scripts\pythonw.exe"" """ & projectDir & "\launch_maanav.pyw""", 0, False
