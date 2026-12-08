# Campaign (copies)

The story dungeons, `rpcfw/module/copy`, ported to `src/pirate_king_server/modules/copy.py`. The game calls a
dungeon a *copy*; its fights are *armies* (btstore `ARMY`, `copy_id` says which copy).

## Data

* `COPY[id]`: `copy_type` (0 normal, 1 hidden), `enemy_num` (armies to beat to pass it), `experience`, `belly`
  and `item_ids` given when passed, `over_score`, the four prize chests (`prize_scores`, `prize_ids`,
  `prize_type_values_0N`: `[type, value]` with 0 items, 1 belly, 2 gold, 6 experience, 7 prestige;
  `prize_items_0N`). `COPY.task[taskId]` and `COPY.enemy[armyId]` list the copies a quest or a beaten army opens.
* `COPY_CHOOSE[id].copy_ids`: the copies on one map.
* `ARMY[id]`: `monster_list_id` (the enemy `TEAM`), `army_type` (1 normal, 2 story fight, 3 naval), `con_enemies`
  (armies to beat first), `next_enemies`, `task_id` (a quest that must be accepted for the first fight),
  `need_execution`, `cd_time`, rewards (`init_exp`, `init_belly`, `init_prestige`, `init_experience`, `lose_exp`,
  `drop_ids`, `drop_hero_id` / `drop_hero_weight`), `battle_type` (1 force rounds), `npc_condition` /
  `monster_condition` / `fight_round` / `defend_round` (end conditions), `can_not_refight`, defeat limits
  (`free_time`, `max_defeat`, `belong`, `need_gold`).
* `PRIZE`: per-army score prizes: beat it N times, beat it with a grade, or a special condition (grade, hp lost
  ratio, at most N heroes). `PRIZE.enemy[armyId]` lists them.
* `t_copy` holds each opened copy: `raid_times` (passes), `score`, `prized_num` (chests opened, bits 1/2/4/8) and
  `va_copy_info` {`progress`, `defeat_id_times`, `id_appraisal` (best grade), `prize_ids`}.

## Attacking (`copy.attack(copyId, armyId, npcTeamId?, heroList?)`)

1. The army must belong to the copy, and the copy be open.
2. Fighters: a normal army fights the current formation; a story fight (`army_type` 2) takes the story's own
   formation `npcTeamId` (`TEAM.fmt`: 0 empty, 1 a hero the player picks in `heroList`, else a fixed creature).
3. Every player hero is refilled from the blood package (`setToMaxHp`); if the package runs short the answer is
   `hp` and nothing is spent.
4. Checks: execution (free copy token + regenerated execution ≥ `need_execution`), the fight cooldown (`cd`),
   no refight when forbidden, the quest when fought for the first time, the previous armies beaten.
5. Defeat counters (`checkServerDefeat`): the win counts for the character, or, after its free fights on a past
   day, for the server; with a server limit reached it costs 6 gold + `need_gold` per extra fight. The data has no
   limits, so this never costs anything.
6. The fight (`doHero`, battle type 9), then `calculateFightRet`:
   * fight cooldown; on a loss (E/F) only `lose_exp`;
   * on a win: the copy token, then execution, is spent; belly, prestige, experience × (1 + guild experience
     level × 25 / 1000) × festival, exp × (1 + guild exp level × 25 / 1000) × festival; quest notice; counters;
   * first-time progress: copies opened by the army, the army's `next_enemies` become the progress, best grade,
     and when every army is beaten the copy is passed (raid +1, `over_score`, its belly, experience and items);
   * drops (army tables, then the accepted quests' tables for the army, then the copy's items when passed) go to
     the bag (the temporary bag when full); a hero may join the tavern (`rand(0, 1000) < drop_hero_weight`);
   * score prizes; exp to the main character and every hero who fought.
   * Once switch 11 is open, heroes keep the hp they lost and are refilled from the blood package as far as it
     goes (never left at 0).
7. A win also enters the army's first-down ranking (first 10, record kept for good) and, on the first win, the
   replay list (15, or 5 per faction; the oldest is replaced).

Returns `{fightRet, bloodPackage, curHp, cd, reward: {arrHero, belly, exp, experience, prestige, equip: {bag,
heroID}}, appraisal (1-9), prizeIDs}`.

## Other calls

`enterCopy`, `leaveCopy`, `getUserCopies` (opens the copies of accepted quests first), `getUserLatestCopyInfo`,
`getCopiesInfoByCopyChooseID` (false when none is open), `getCopyInfo`, `getAllCopiesID`, `isEnemyDefeated`,
`getEnemiesDefeatNum`, `getEnemyDefeatNum` (today's wins), `isCopyOver`, `getReplayList`, `clearFightCdByGold`
(one gold per started minute), `getPrize(copyId, chest)`.

## Execution and the blood package (`user`)

Execution regenerates one point per 120 s (`calcExecution`). At 12:00 and 19:30 every day the free tokens
(copy, vassal, resource, attack: 1 each) come back and the blood package is filled (`extraExecution`, at login).
The blood package holds `MEDICAL_ROOM.max_hp_package_percent` (10,000,000) × (medical room level + 1).
