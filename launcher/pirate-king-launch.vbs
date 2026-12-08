' Opens a "pirateking:" link from the game page's Play button in the Flash Player projector.
' The link is pirateking:<URL-encoded loading.swf URL>. Only the game's own loading.swf on this PC or the home
' network (127.0.0.1, localhost, 192.168.x.x, 10.x.x.x) is opened, so no website can start anything else.
Dim url, low, sh, fso, here, player, re
If WScript.Arguments.Count = 0 Then WScript.Quit
url = WScript.Arguments(0)
url = Mid(url, InStr(url, ":") + 1)
If Left(url, 2) = "//" Then url = Mid(url, 3)
url = Unescape(url)
If InStr(url, """") > 0 Or InStr(url, " ") > 0 Then WScript.Quit
Set re = New RegExp
re.IgnoreCase = True
re.Pattern = "^http://(127\.0\.0\.1|localhost|192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3})(:\d{1,5})?/T9NuoYa/loading\.swf\?[^#]*$"
If Not re.Test(url) Then WScript.Quit
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
' The projector: next to this script, else the shared one in ..\..\launcher (Old Games\launcher).
player = here & "\flashplayer_32_sa.exe"
If Not fso.FileExists(player) Then player = fso.GetParentFolderName(fso.GetParentFolderName(here)) & "\launcher\flashplayer_32_sa.exe"
If Not fso.FileExists(player) Then
  MsgBox "flashplayer_32_sa.exe not found. Put it in " & here, 48, "Pirate King"
  WScript.Quit
End If
Set sh = CreateObject("WScript.Shell")
sh.Run """" & player & """ """ & url & """", 1, False
