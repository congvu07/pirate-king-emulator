# Battles

The original ran fights in a separate closed-source C++ server (`home/pirate/battle/bin/battle`), called by the PHP
`BattleLogic::doHero` over its RPC proxy. The binary was decompiled with Ghidra (it was only read, never run; see
`tools/ghidra/`) and ported to `src/pirate_king_server/battle/`:

| File | Original |
|---|---|
| `engine.py` | `CManager` (`Battle`), `CFormation`, `CHero` (`Fighter`), `CSkill`, `CBuffer`, `CProtector`, `C*Record` |
| `data.py` | `CCsvReader` and the `CSkillParser` / `CBufferParser` / `CTargetParser` column maps |
| `lua.py` | `execLuaString`, `getHeroAttribute`, `getSkillAttribute` (the buffer scripts) |
| `creature.py` | `Creature.class.php`, `EnFormation::getBossFormationInfo` |
| `hero.py` | `OtherHeroObj::getInfo` and `getMaxHp` (player heroes) |
| `bonuses.py` | the getters `getInfo` calls: astrolabe, goodwill, research, pets, formation, titles |
| `modules/battle.py` | `BattleLogic::doHero` / `doMultiHero` (`BattleManager`), `BattleUtil::prepare*Formation`, `BattleDao`, `Battle::getRecord` |

## Data

`battle/data/skill.csv`, `buffer.csv` and `target.csv` (UTF-8 with a BOM; the `*2.csv` copies are unused). Rows 1-2
are headers. Every cell is converted with `boost::lexical_cast` rules: a cell that does not parse gives the default,
and unsigned columns accept `-1` (wrapping). A file's last line without a newline is dropped. Lists are
comma-separated, maps `k|v,k|v`, weights are maps sorted by key, and the 5×5 target matrices have 25 cells.

`conf/config.xml`: `attack_coef` = `defend_coef` = 0.0001.

## A fight

`doHero(team1, team2, type, endCondition)`: up to 9 fighters per side, in input order. The end condition is
`{"attackRound": n}` or `{"defendRound": n}` (1-29; the default is 30 rounds), plus optional
`{"team1"|"team2": [[hid, percent×100], ...]}`: the fight stops when that fighter's hp falls to the percentage.

1. Aura (light-ring) skills of every fighter run once, before round 1.
2. Each round both sides rewind to their first slot. **Normal** rounds alternate team 1, team 2, ...; when one side
   runs out of fighters this round, the other side's remaining fighters act. **Force** rounds: team 1 acts
   fighter by fighter; after each, team 2's next fighter acts (team 2 starts over when exhausted).
3. A fighter's turn (`executeSkill`): round-begin buffers; a fainted fighter only records an empty action.
   Otherwise the skill is: the charm or chaos skill when under those effects; the rage skill at more than 99 rage
   (unless silenced); else a weighted pick among the equipped normal skills (`actWeight` out of 10000) and the
   plain attack. Each part of a composite skill picks a target facing the attacker (same column first, then the
   other columns), rolls its probability, and hits every fighter its target rule selects.
4. The fight ends when a side is empty, an hp condition is met, or the rounds run out.

### Targets (`target.csv`)

* Type 1, allies: self, allies but self, all allies, allies but self + all enemies, everyone with self last, most hp
  lost, most rage, least rage, least hp but self.
* Type 2, around the enemy faced: one, row, column, cross, all, a 5×5 matrix centred on it or on the middle slot
  (with per-cell damage and rage coefficients), most hp, least hp, most rage, least rage.
* Type 3, random: `randomNum` distinct fighters among allies, enemies or both (optionally never the attacker).
* `damageCoefMap`: damage multiplier by the number of fighters hit.

### One hit (`CSkill::attack`)

* Dodge (not on counters, nor against fainted defenders): weights hit = attacker hit + skill `hitAmend`, dodge =
  defender dodge.
* Critical: weights critical = attacker fatal + `fatalAmend`, normal = 9000. ×1.25.
* Parry (only if the defender has a parry skill): weights parry = defender parry, normal = 9000. ×0.5.
* Base damage, for the skill's type (physical/strength, kill/agility, magic/intelligence):
  * `attack = 0.0001 × ((base + skill amend + buffs) × (1 + additions / 10000) + absolute attack) × stat`
  * `defend = 0.0001 × ((base + buffs) × (1 + additions / 10000) + absolute defend) × stat`
  * `ratio = skill ratio × ((attacker ratio − defender ignore ratio) / 10000) / 10000`, at least 0
  * `d = (attack − defend) × (1 + (modify attack − modify defend) / 10000)` (normal or rage modifiers by skill
    type), × `(1 + (absolute attack ratio − absolute defend ratio) / 10000)`, at least `attack × 0.08`
  * damage = `int(int(d) × ratio)`; 0 when the defender is invincible or immune to that type.
* Final: `int(damage × target coefficient × critical × parry × random(0.96-1.03) × rage bonus) + absolute damage`,
  at least 1. Rage bonus (skills with `useRageAddition`): `1 + (min(rage, 150) − 100) × 0.005` above 100 rage.
* Then each element of the skill: `(1 + skill ratio / 10000) × element attack × (1 − resistance / 10000)`, with the
  same coefficients except critical.
* Rage: defenders hit gain `rageAmend + skill absolute + (offset + rageBase) × coefficient × (1 + ratio / 10000)`;
  the attacker gains the attacker formula once if anyone was hit. Rage skills cost `rageCost`.
* A single defender who parried counters with its parry skill; one who dodged and has a dodge skill counters with
  its **parry** skill (original bug, kept).

### Buffers

A skill's `addBuffers` roll their probability, then the `specialCond` script. Immune effects are refused. Cover
types when the fighter already has the buffer: replace, ignore, keep the longer, stack. Removal: after N effects,
after a random number of rounds (`lastWeight`), or never. Effects fire on a trigger (`enBufferCondition`: instantly,
on hit, being hit, hp change, kill, round begin/end, attacks, rage change, skill begin/end) and change a stat by the
`data` script's value; removal subtracts what was added (hp and rage changes are not undone). Flags: faint, silence,
immunities, invincible, no rage gain, chaos, charm, poison; counters: burning, no healing, indomitable (hp cannot
fall below 1). Shields (0x45, 0x46) absorb damage up to a total or per hit.

Original bugs kept: counters and death skills target the caster's **own** side; effect 0x34 applies its buffer back
onto the sender; a refused buffer still sets its flag; effects 0x13/0x15 change the fighter's own magic base/ratio.

### Appraisal

Team 1 loses ("F") if it is wiped out, a team-1 hp condition is met, or the rounds run out in an `attackRound`
fight. Otherwise, with `cost` = % of team 1's hp lost: SSS if round < 5 or cost < 6; SS (7, 11); S (9, 16);
A (10, 21); B (11, 31); C (12, 41); else D. PHP maps SSS..F to 1..9.

## Rebuilt skills 🧪

176 devil fruits and elements name 1,081 skills `skill.csv` lacks (the original battle server could not load this
`skill.csv` at all). `battle/rebuilt.py` adds them at start-up, in memory, from two GM-tool files: `skill.xml` (every
skill's design line, `name,kind,category,target,damage,effect,,rage,...,weight`) and
`toolCompareXmls/XMLS-CN/buffer.xml` (the client's buffer list: names and the ids it has icons for).
`python -m pirate_king_server.battle.rebuilt` lists every rebuilt skill with its status.

* **Attacks** (`物理攻击`, about 600): a copy of an existing skill of the same kind/target/damage/rage, with the design
  line's trigger weight. The effect is the existing buffer of that name, or a copy of the nearest poison/burn of the
  grid with the chance (`N率` = N × 20%) and rounds the name gives. 464 skills in all are **faithful** this way.
  Guessed: paralysis (`麻痹`) is a faint, as the table's own `罗级麻痹1级`; 天马蜘蛛 stuns every target hit for one
  round; 碎裂催眠 takes 35 rage at 50%.
* **Passives** (`被动技能`, about 480): **guessed** from the items' descriptions, values interpolated from level 0
  to 10. Kinds: first-time bonuses and reductions, bonuses on conditions (target rage or hp, own hp lost), heal or
  rage on a kill, lifesteal, status immunities by round and chance, revive, revenge marks, armour break.
  `src/pirate_king_server/battle/rebuilt.py` has the table (`_FAMILIES`) with each family's rule and values.
  The test fruits (`天赋晋升`, `自残专用`, ...) have no description and do nothing.

Buffers keep the client's id when it has one for that name (so its icon shows); helper buffers get ids from 9000000.
Four effects exist only for them (`engine.EXT_*`):

* `0x1000 | f`: adds to effect `f`'s field (`0x39`..`0x40`, `0x2D`) for the current strike only;
* `0x2000`: refuse buffers of one status kind (stun, petrify, freeze, paralysis, charm, chaos, silence, seal healing,
  poison, weakness; told apart by buffer name and effect) while it lasts;
* `0x2001`: apply buffer `data` to the fighter being struck;
* `0x2002`: a fall to 0 hp leaves the fighter at `data` hp (shown as a heal), `effectCount` times.

Their scripts may read `target`, the fighter the receiver is striking (0 for every field when none).

## Results and records

`doHero` returns `{"server": {round, team1/team2: [{hid, hp, costHp}], appraisal, uid1, uid2, brid, reward},
"client": base64}`. The client record is `{battle: [actions], appraisal, reward, bgId, type, musicId, brid, url_brid,
team1, team2}`; an action is `{attacker, defender, action (skill id), round, rage, enBuffer, deBuffer, imBuffer,
buffer, arrReaction: [{defender, reaction (1 hit, 2 dodge, 4 parry), arrDamage: [{damageType, damageValue}], fatal,
rage, ...}], arrChild}`. It is stored AMF3-encoded and zlib-compressed in `t_battle_record` and served by
`battle.getRecord(brid)`. `url_brid` = hex of DES-CBC (key `BabelTim`, IV `32210967`, PKCS#7) of the id's bytes.

## Fighter stats

Monsters (`Creature::getInfo`): strength/agility/intelligence = `base + level × growth` (× ratio); attack and defence
bases = `stat / 100 × conversion + base + level × growth`; ratios add `stat × coefficient`. The magic attack ratio
and magic ignore ratio both use the intelligence→magic-ignore coefficient and the magic damage growth (original).
Army formations add their formation's attribute (`base_val + attrLv × level`) to every monster.

Player heroes (`OtherHeroObj::getInfo_`) start from their CREATURES row; a master hero takes its strength, agility,
intelligence and damage ratios from `MASTER_HEROES_TRANSFER`, the ratios overridden by the equipped talent chart's
gift. Then, in order:

1. Star charts (switch 40): the talent chart (master only) and the main chart, except the damage ratios, final hp and
   hp % (`AST_EXPT`). Main chart level L: every star of trays 1..L/10, then the first L%10 stars of the next tray;
   talent chart: each of its stars × its level.
2. Goodwill: `GOODWILL[level].info`, mapped 1→hp, 6/7/8→physical/kill/magic attack, 9→physical defence,
   10→**magic** defence, 11→**kill** defence.
3. Worn items (arms, fashion, devil fruits, jewelry, elements) by attribute name (`MapItemHeroDef`). Devil fruits
   and elements also add their skill for the item's level.
4. Research (switch 12, `level × attrLv` per technology), pet and second pet (switch 16: innate skill, learned skills,
   aptitude × coefficient / 10000), formation (switch 4), then the shown, unexpired title, all through `MapSciHero`.

Max hp = `talent[208] + main[208] + int((creature hp + talent/main hp + items hp + research hp + goodwill hp +
title hp + level × growth) × (1 + (hp % of the same sources) / 10000)) + int(goodwill[46]) + int(research/pet[46])`.

## Team series (`doMultiHero`)

Two teams of members (each a formation) fight on 1-3 lines at once. On a line, the first members fight (normal
rounds); a winner below its `maxWin` keeps its survivors with their remaining hp (the dead leave) and, if it was the
attacker, becomes the defender against the other team's next member; otherwise the loser's next member comes in. A
draw ("E", rounds out) replaces the defender. A team with members left wins; if both are out, the side that won the
last fight. Each fight is stored as a record, and the series as one more (`arena`: the records per line, `index`:
each member's records, `maxWin`).
