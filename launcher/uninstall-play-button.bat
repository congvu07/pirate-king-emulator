@echo off
reg delete "HKCU\Software\Classes\pirateking" /f >nul 2>&1
echo Play button removed.
