@echo off
setlocal DisableDelayedExpansion
rem Read the entire command before update can replace this launcher.
(
  "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0scripts\Invoke-AdamCli.ps1" %*
  call exit /b %%errorlevel%%
)
