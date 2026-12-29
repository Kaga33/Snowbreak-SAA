@echo off
setlocal DisableDelayedExpansion
start "" "%~dp0SAA-Daily.exe" --check-task-tabs
