Option Explicit

Dim fso, WshShell, env, scriptDir, projectDir, pythonwExe, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
projectDir = fso.GetParentFolderName(scriptDir)
pythonwExe = projectDir & "\.venv\Scripts\pythonw.exe"

If Not fso.FileExists(pythonwExe) Then
    MsgBox "Ambiente virtual nao encontrado em: " & pythonwExe, vbCritical, "Zé IA"
    WScript.Quit 1
End If

WshShell.CurrentDirectory = projectDir

Set env = WshShell.Environment("PROCESS")
env("PYTHONUTF8") = "1"
env("PYTHONIOENCODING") = "utf-8"

cmd = """" & pythonwExe & """ -m ze_assistant.main --live --ui"
WshShell.Run cmd, 0, False
WScript.Quit 0
