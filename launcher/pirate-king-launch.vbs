' Opens a "pirateking:" link from the Play page in the Coowon browser, which has its own Flash Player.
' The link is pirateking:<URL-encoded game page URL>. Only the game's own page on this PC or the home network
' (127.0.0.1, localhost, 192.168.x.x, 10.x.x.x) is opened, so no website can start anything else.
Dim url, sh, fso, browser, folder, re
If WScript.Arguments.Count = 0 Then WScript.Quit
url = WScript.Arguments(0)
url = Mid(url, InStr(url, ":") + 1)
If Left(url, 2) = "//" Then url = Mid(url, 3)
url = Unescape(url)
Set re = New RegExp
re.IgnoreCase = True
re.Pattern = "^http://(127\.0\.0\.1|localhost|192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3})(:\d{1,5})?/T9NuoYa/T9NuoYa\.html\?sid=[A-Za-z0-9_-]{1,64}&embed=1$"
If Not re.Test(url) Then WScript.Quit
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
browser = ""
For Each folder In Array("%LOCALAPPDATA%", "%ProgramFiles%", "%ProgramFiles(x86)%")
  If browser = "" Then
    folder = sh.ExpandEnvironmentStrings(folder) & "\Coowon\Coowon\Application\chrome.exe"
    If fso.FileExists(folder) Then browser = folder
  End If
Next
If browser = "" Then
  MsgBox "The Coowon browser was not found. Install it to play in the browser.", 48, "Pirate King"
  WScript.Quit
End If
' Coowon blocks its own (2014) Flash as out of date unless told not to; the switch counts when Coowon starts.
sh.Run """" & browser & """ --allow-outdated-plugins """ & url & """", 1, False
