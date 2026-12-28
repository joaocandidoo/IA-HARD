Option Explicit

Dim WshShell, wmi, procs, env, projectDir, pythonExe, cmd, rc
Set WshShell = CreateObject("WScript.Shell")
Set wmi = GetObject("winmgmts:\\.\root\cimv2")
Set procs = wmi.ExecQuery("SELECT ProcessId FROM Win32_Process WHERE (Name='python.exe' OR Name='pythonw.exe') AND CommandLine LIKE '%ze_assistant.main%'")

If procs.Count > 0 Then
    WScript.Quit 0
End If

projectDir = "C:\Users\Joao Candido\Desktop\IA-HARD"
pythonExe = projectDir & "\.venv\Scripts\python.exe"

WshShell.CurrentDirectory = projectDir

Set env = WshShell.Environment("PROCESS")
env("PYTHONUTF8") = "1"
env("PYTHONIOENCODING") = "utf-8"

cmd = """" & pythonExe & """ -m ze_assistant.main"
rc = WshShell.Run(cmd, 0, True)
WScript.Quit rc
