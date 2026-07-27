@echo off
REM Convenience launcher (Windows). Runs the counter from this directory.
cd /d "%~dp0"
python aoe2-winloss %*
