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
* `<Class>.<method>.pcode`: the AS3 P-code of one method's body (instance or static; `constructor` for the class's
  constructor); everything else in the swf stays byte for byte.
  `tools/swf_abc.py` finds the method's body index for ffdec. Recompiling the whole `UserInfoBox` class made Flash
  Player drop the connection right after login (2026-12-07); the one-method P-code patch replaced it.
  Keep `maxstack` at least as deep as the code's operand stack: Flash Player (not Ruffle) refuses the method and
  drops the game right after login. `patch_client.py` checks it (`tools/pcode_stack.py`) and stops the build; the
  event bar's `showButtons` built a 19-button array under `maxstack 6` and crashed every login (2026-12-09).
* `<characterId>.png`: replaces that bitmap (redrawn art, made by a script in `tools/art/` from the exported
  original; `ffdec-cli -format image:png -export image <dir> <swf>` names the export by character id).

| swf | class | change |
|---|---|---|
| `Main.swf` | `util.ChineseString` | Big numbers as `1.5 k`, `12.3 m`, `2 b`, `1 t` (three significant digits, rounded down; below 1,000 as they are) instead of the Chinese 10,000-based units ("Vạn" = 10⁴, "Triệu" used for 10⁸, "tỉ" = 10¹²). Every formatter of the class (`desNum`, `desNumInSingle`, `desNumbyScale`, `numFloorToString`, `convertIntegerStr`) goes through the new `shortNum`; modules call Main's copy |
| `assets/battleRecord/Battle.swf` | `util.ChineseString` | The same, for the battle replay viewer's own copy of the class |
| `assets/modules/UserPanelModule.swf` | `UserInfoBox.updateExecution` (P-code) | Stamina in the top-left panel through `ChineseString.desNum`, e.g. `1.8 b/100 k`; it was a plain `cur/max` |
| `Main.swf` | `main.onUncaughtError` (P-code) | Uncaught script errors (with stack trace) go to the server as `debug.clientError` and land in `logs/server.log` (`modules/client_debug.py`); the original only hid them |
| `Main.swf` | `ReleaseMain.useUncaughtError` (P-code getter) | `true`: the release build had it `false`, so the handler above was never registered and no client error ever reached the log |
| `Main.swf` | `main.init` (P-code) | The stage scales with the window (`StageScaleMode.SHOW_ALL`, centred) instead of `NO_SCALE` / `TOP_LEFT`: the game keeps its 1260 × 660 layout and every picture (backgrounds included) grows with a maximized window, keeping its proportions (black bars where the window's shape differs). The original only moved the toolbars and left the fixed-size backgrounds as they were |
| `Main.swf` | `HeroStandAnimationWithToolTip.addStandMC` (P-code) | Crew window (Đồng đội): a hero's standing animation wider than 150 or taller than 194 px is shrunk to fit between the gear slots (the original never scaled it here), its feet stay at (60, 200), and an invisible frame (`pkStandFrame`, -15..135 × 6..213) clips what still grows past it mid-animation |
| `Main.swf` | `CopyTeam.minPlayerNum` (P-code getter) | Team window (Danh sách tổ đội): the army's minimum team size is always 1, so the Start button sends `team.start` with the player alone (the window refused below the XML's `minPlayerNum`, 2-3). The server asks no minimum either (`group_battle.py`) |
| `Main.swf` | `RoleHeroTranforWindowInnerControler.switchToNoneItemState` / `switchToNeedItemState` (P-code) | Job change window: the requirement labels start at x=100 / 28 (originally 161 / 41) so the Vietnamese labels no longer run into the numbers |
| `Main.swf` | `RoleHeroTransforWindow.addUI` (P-code) | Job change window: the job count label ("Lần chuyển nghề") starts at x=130 and is 115 wide (originally 161 and 45), ending before the number |
| `Main.swf` | `HeroBagEquipmentsOfFrendsPanelMediator.handleNotification` (P-code) | Crew window bag list: the original built it only if the gear, treasure or element tab was already visible; while the window was still being set up none was, the list stayed unset and the gear list sometimes came up empty. Now the gear list is the default |
| `Main.swf` | `GuideGirlTips` constructor (P-code) | The guide girl's tip bubble (shown when some quests are handed in, e.g. 19006 opening the Gold Room) closes only when it is clicked; the original listened on the whole stage, so the next click anywhere closed it (and its follow-up tip) unread. The 14 px text's letter spacing is 0 instead of 2 so the English tips fit their 260 × 50 box |
| `Main.swf` | `HeroesInfoMainPanel.show` (P-code) | The crew window centres itself when first built (it is opened without centring and started at the top-left corner after each login); later openings keep where it was left |
| `assets/modules/CopyGame.swf` | `AbstractCopyMapModule.playEnterEffects`, `AbstractCopyMap.playBornEffect` / `effectsPlay` (P-code) | Copy map: after each battle the map replayed its enter effects with the mouse locked (about 1.5 s, then 0.5 s per new enemy, then 1 s; new enemies faded in for 1 s before taking clicks). Now the mouse stays free, the wait is 0.2 s, enemies appear 0.1 s apart and fade in over 0.3 s |
| `assets/modules/TeamWarModule.swf` | `SourceManagerOfTW.getRoleActionAnimation` (P-code) | Team fight replay: the viewer wants `<model>_<action>_small` from `battle/<model>_small.swf`, and only 15 of those files exist (in `assets/teamWar/`). When the small class is missing it uses the normal `<model>_<action>` at half size (the small models are drawn at about half the normal size). The web server answers a missing `battle/<model>_small.swf` with `teamWar/<model>_small.swf` or else the normal `battle/<model>.swf` (`HttpServer._small_model`) |
| `assets/modules/TeamWarModule.swf` | `RoleUI` constructor (P-code) | Team fight replay: each fighter stands with `<model>_stand_small`, else `A001_stand_small`; with neither defined `getDefinition` threw inside the loader's completion, the error was swallowed and the replay stayed on its black loading screen. Now `<model>_stand_small`, else `<model>_stand` at half size, else A001 the same way |
| `assets/modules/TeamWarModule.swf` | `TransFormTool.flop` (P-code) | Mirrors the right-hand team by negating the matrix's `a` (the original set it to -1 or 1, which put a half-size fighter back to full width) |
| `assets/modules/StrengthenModule.swf` | `StrengthenShowInfoPanel` constructor, `strengthen_Handler`, `StrengthenProxy.onGetData` (P-code) | Equipment upgrade panel: a small "Max" button (`pkMaxReinforce`, x 158, y 360) right of the upgrade button. It goes through the upgrade button's handler, which sends -1 as the gold for it; the server upgrades up to the character's level (`forge.reinforce_to_max`). The answer's `pk_level` sets the equipment's level before the client's usual +1 on success. A frozen cooldown opens the usual gold-reset window, which then retries the same click |
| `assets/modules/BattleModule.swf` | `PlayerRole` constructor, `SourceManager.getRenderItem`, `TransFormToolOfBattleNineGrid.flop` (P-code) | Battle: a player hero (template id below 1,000,000) whose model is drawn taller than 170 px (head point in `roleModelConfig.xml`; normal heroes are 126-170, giants and 3×3 bosses used as recruitable heroes reach 500) is shrunk to 170 px (220 at first: still 1.5× the others), with its head, heart and attack points, so its hp bar, name and hit effects follow. The scale is noted on the model config's root (`pk_<model>`, 1 for monsters) and `getRenderItem` gives it to the model's attack, move and hit animations. Monsters keep their size (a boss fills the grid on purpose). `flop` mirrors by negating the matrix's `a` (it set ±1, undoing the shrink) |
| `assets/modules/BattleModule.swf` | `BattleResultHeroImgList.refresh` (P-code) | Battle result window: the heroes' experience cells (3 a row) had room for 2 rows; with 7-9 heroes the grid taller than 140 px is scaled down to fit, 1-6 heroes look as before |
| `assets/modules/CopyGame.swf` | `MonsterInfoPane.setBossData` (P-code) | Campaign battle node window: the army description is 295 px wide (was 270) and a text taller than its two lines is scaled down to fit (to 60% at least), wrapping at the same on-screen width |
| `Main.swf` | `SpecialButtonModule.showButtons`, `hidePanel_Handler`, `showPanel_Handler` (P-code) | Town event icons (top right): the bar's hide/show button switches between every icon and the main ones only: daily activities, daily tasks, sign-in, arena and its prize, gems, gear, VIP salary, compensation, gift package, soul, All Blue, tower, element system, resource battle, guild war, mining, week card. Recharge offers, lotteries, wheels and festival events are hidden. The original button hid every icon and was offered from level 80, usable from 100; now at any level, with English tooltips |
| `assets/battle/meffect_37.swf`, `meffect_38.swf` | bitmap 1 (`1.png`, drawn by `tools/art/rage_tips.py`) | Battle: the floating "怒气↑ / 怒气↓" a buffer shows when it raises or lowers rage now reads "Rage ↑ / Rage ↓", same size, colours and arrow. The other buffer effects (`beffect_*`) are pictures with no lettering |

Activity points (daily tasks) are small numbers and are left as they are. Not changed: a few modules build "vạn" amounts themselves (`BankWindowModule`, `CardModule`, `NewHappyBigWheelModule`,
`RechargeIncentive`, `CrossServerShipFightModule`), all for features the server does not have yet.

## Number limits

The server stores amounts as 64-bit integers and sends large ones as AMF doubles, so the limit is the client's: it
keeps belly and gold in a `Number` (exact to 2⁵³) but prestige, experience points, food and a few gold values in a
32-bit `int`, which turns negative past 2,147,483,647. `user.add_resource` caps gains below that: belly, experience
points, prestige and gold at 2,000,000,000, food at 214,748,364, the blood package at 2,099,999,999 (rpcfw's caps;
it had none for gold and prestige, which is how they overflowed).
