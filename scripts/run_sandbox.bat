@echo off
setlocal

REM Launch Toolkit Hub in isolated temporary sandbox mode via Poe/uv, forwarding extra CLI flags
for %%I in ("%~dp0..") do set "REPO_ROOT=%%~fI"

uv run --directory "%REPO_ROOT%" poe sandbox %*
