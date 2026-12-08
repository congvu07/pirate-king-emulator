# Client patches

Applied 2026-12-07. `uv run python tools/patch_client.py --restore` puts the original swfs back.

The Flash client is served from the project's `client/` folder (`tools/copy_client.py` copies it from the extracted
server). A few of its ActionScript classes are replaced: the new sources live in `client_patches/`, laid out as
`<swf path without .swf>/<package>/<Class>.as`, and `tools/patch_client.py` recompiles them into the swf with the
JPEXS decompiler's command line (`ffdec-cli`). It always starts from the untouched original in `work/`, so it can be
run again; run it after `copy_client.py`, which would otherwise leave the original swfs in place.

Two kinds of patch file:
* `<Class>.as`: the whole class, recompiled by ffdec from source. ffdec's compiler does not reproduce the original
  bytecode exactly (other instructions, scope depths, names), so keep this to small, self-contained classes.
* `<Class>.<method>.pcode`: the AS3 P-code of one method's body; everything else in the swf stays byte for byte.
  `tools/swf_abc.py` finds the method's body index for ffdec. Recompiling the whole `UserInfoBox` class made Flash
  Player drop the connection right after login (2026-12-07); the one-method P-code patch replaced it.

| swf | class | change |
|---|---|---|
| `Main.swf` | `util.ChineseString` | Big numbers as `1.5 k`, `12.3 m`, `2 b`, `1 t` (three significant digits, rounded down; below 1,000 as they are) instead of the Chinese 10,000-based units ("Vạn" = 10⁴, "Triệu" used for 10⁸, "tỉ" = 10¹²). Every formatter of the class (`desNum`, `desNumInSingle`, `desNumbyScale`, `numFloorToString`, `convertIntegerStr`) goes through the new `shortNum`; modules call Main's copy |
| `assets/battleRecord/Battle.swf` | `util.ChineseString` | The same, for the battle replay viewer's own copy of the class |
| `assets/modules/UserPanelModule.swf` | `UserInfoBox.updateExecution` (P-code) | Stamina in the top-left panel through `ChineseString.desNum`, e.g. `1.8 b/100 k`; it was a plain `cur/max` |
| `Main.swf` | `main.onUncaughtError` (P-code) | Uncaught script errors (with stack trace) go to the server as `debug.clientError` and land in `logs/server.log` (`modules/client_debug.py`); the original only hid them |

Activity points (daily tasks) are small numbers and are left as they are. Not changed: a few modules build "vạn" amounts themselves (`BankWindowModule`, `CardModule`, `NewHappyBigWheelModule`,
`RechargeIncentive`, `CrossServerShipFightModule`), all for features the server does not have yet.

## Number limits

The server stores amounts as 64-bit integers and sends large ones as AMF doubles, so the limit is the client's: it
keeps belly and gold in a `Number` (exact to 2⁵³) but prestige, experience points, food and a few gold values in a
32-bit `int`, which turns negative past 2,147,483,647. `user.add_resource` caps gains below that: belly, experience
points, prestige and gold at 2,000,000,000, food at 214,748,364, the blood package at 2,099,999,999 (rpcfw's caps;
it had none for gold and prestige, which is how they overflowed).
