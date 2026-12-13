Option Explicit
Dim root, shell
root = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = root
shell.Run """.venv\Scripts\pythonw.exe"" ""tools\gui.py""", 0, False
