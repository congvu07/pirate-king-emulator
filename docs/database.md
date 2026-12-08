# Database

SQLite file `data/pirate.db` (`PK_DB`), created on the first `run` or with `pirate-king-server db init`
(`db reset` deletes and recreates it). Code: `src/pirate_king_server/persistence/`.

## Same layout as the original

The original server kept everything in MySQL (`pirate20002`) behind `dataproxy`. The emulator keeps the **same
table and column names**, so the PHP data-access code (`*Dao.class.php`) ports line by line. 130 tables:

* The definitions come from MySQL's own `.frm` files (`programs/mysql/var/pirate20002`, read by `mysql_frm.py`):
  column names, integer defaults, auto-increment, primary/unique keys and indexes. The SQL scripts in
  `rpcfw/module/*/doc` are not enough on their own: 20 tables in use have no script (`t_user_ride`,
  `t_user_dress`, `t_bbpay_gold`...), and 4 scripts are older than the live tables (`t_soul` lacks `green` and
  `level`, `t_user` and `t_charity` lack `prestige_salary_time`, `t_hero_formation` lacks `layer`).
* Any table without a `.frm` would come from its script instead (`mysql_sql.py`; none at present).
* Every column is `NOT NULL` with a default. MySQL ran in non-strict mode, so an insert that left out a column
  got `0` or `''`, and the PHP relies on that (`RideLogic::insertDefault` only sets `va_ridids`).
* Sharded copies (`t_bag_0` ... `t_bag_9`, `t_battle_record_1`...) are folded into one table: `dataproxy` split
  tables by uid behind the PHP code's back (`dataproxy/conf/data.xml`), and the PHP code only names the base table.
* `t_emu_meta.schema_version` records the layout version; after an upgrade that changes it, the server asks for
  `pirate-king-server db reset`.
* `va_*` columns hold structured values as AMF3 (as `dataproxy` stored them); `Database` encodes and decodes them,
  so callers see Python dicts and lists.

## Id generators

`dataproxy` handed out ids (`IdGenerator::nextId`); the emulator keeps them in `t_emu_id`, seeded from
`dataproxy/conf/id.xml` (`uid` starts at 20000, `hid` at 10010000, `item_id` at 1000000, ...). `Database.next_id`.

## Seeds

From `setup.SEEDS`: `user/doc/init_user.sql` (arena NPC accounts, pid 1-5) and `user/doc/insert_random_name.sql`
(189,000 names for `user.getRandomName`). Other seed scripts (ports, world resources, group war, olympic) are added
with their modules.

## Access

`Database.select / select_one / count / insert / update / increment` mirror rpcfw's `CData` query builder;
conditions are `(column, op, value)` tuples (`=`, `==`, `!=`, `<`, `<=`, `>`, `>=`, `IN`, `LIKE`).
`Database.transaction()` nests. SQLite runs synchronously on the event loop, so each RPC is atomic like a PHP
request was.
