@echo off
setlocal

REM Launch Toolkit Hub via Poe/uv against OS user app-data, forwarding extra CLI flags
for %%I in ("%~dp0..") do set "REPO_ROOT=%%~fI"

uv run --directory "%REPO_ROOT%" poe serve %*
