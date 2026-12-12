@echo off
rem Registers the "pirateking:" link for this Windows user only (no admin needed), so the game page's
rem button opens the game in the Coowon browser (which has Flash).
set "HERE=%~dp0"
reg add "HKCU\Software\Classes\pirateking" /ve /d "URL:Pirate King local launcher" /f >nul
reg add "HKCU\Software\Classes\pirateking" /v "URL Protocol" /d "" /f >nul
reg add "HKCU\Software\Classes\pirateking\shell\open\command" /ve /d "wscript.exe \"%HERE%pirate-king-launch.vbs\" \"%%1\"" /f >nul
echo Play button installed.
