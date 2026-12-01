---
name: windows-release-build
description: Run SerialTool test suite, package dist/SerialTool.exe with PyInstaller, and verify packaged executable startup and shutdown on Windows. Use when building, packaging, releasing, or troubleshooting SerialTool.exe.
---

# Windows Release Build & Verification (SerialTool)

## Standard Workflow
Run from repository root (`C:\Workspace\SerialTool`):

```powershell
# 1. Run all checks (ruff + pytest + GUI smoke) and build dist\SerialTool.exe
python build.py --with-tests

# Or run separately:
python test.py
python build.py
```

`test.py` and `build.py` automatically prefer `.venv\Scripts\python.exe` when present and fall back to the active Python interpreter.

## Build & Packaging Pitfalls
1. **Locked Executable**: PyInstaller cannot overwrite `dist\SerialTool.exe` while it is running. `build.py` checks `tasklist` for `SerialTool.exe` and aborts early; ask the user before terminating a running instance.
2. **PyInstaller Stderr in PowerShell**: PyInstaller writes `INFO:` logs to stderr. Never pipe `build.py` or PyInstaller with `*>&1` under `$ErrorActionPreference = "Stop"` in PowerShell, or INFO output will raise a false `NativeCommandError`.
3. **Bundled Assets**: `SerialTool.spec` bundles `(src/serialtool/ui/assets, "serialtool/ui/assets")` and `pyproject.toml` includes `ui/assets/*.svg`. Confirm `hook-PyQt6.QtSvg.py` runs in build output so SVG icons render inside the EXE.

## Packaged EXE Smoke Verification
PyInstaller `--onefile` spawns a child `SerialTool` process that owns the actual GUI window (the outer bootloader PID has `MainWindowHandle == 0`). Verify by locating the child process window title `"SerialTool"`, closing it gracefully, and ensuring zero `SerialTool` processes remain:

```powershell
$p = Start-Process -FilePath 'C:\Workspace\SerialTool\dist\SerialTool.exe' -PassThru
$target = $null
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 300
    $procs = Get-Process SerialTool -ErrorAction SilentlyContinue
    $target = $procs | Where-Object { $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle -eq 'SerialTool' } | Select-Object -First 1
    if ($target) { break }
    $p.Refresh()
    if ($p.HasExited) { break }
}
Write-Output ("window_ok=" + ($null -ne $target) + " pid=" + $target.Id)
if ($target) {
    $null = $target.CloseMainWindow()
    $null = $target.WaitForExit(5000)
}
```
