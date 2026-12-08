# Extraction from the original VM

The repack (`C:\Users\congv\My Games\vua hai tac offline`) ships the server as a VMware VM (`Server\热血海贼王.vmx`):
CentOS 6.4 x64, IP `192.168.0.142`, root SSH. It was read **offline**; the VM was never booted for this project,
and its original files were not modified.

## Steps

1. Merge the snapshot chain (`热血海贼王.vmdk` ← `热血海贼王-000002.vmdk`) into one flat raw disk:
   `vmware-vdiskmanager -r 热血海贼王-000002.vmdk -t 2 work\disk.vmdk` → `work\disk-flat.vmdk` (40 GiB).
2. Partition 2 is LVM (VG with `lv_root` 35.6 GiB, `lv_swap` 3.9 GiB). 7-Zip cannot read LVM, so
   `tools/carve_lvm.py` parses the LVM metadata and copies `lv_root` to `work\root.ext4`:
   `python tools\carve_lvm.py work\disk-flat.vmdk --lv lv_root --out work\root.ext4`
3. 7-Zip extracts the ext4 image: `7z x work\root.ext4 -owork\rootfs home\* root\* etc\* usr\local\* ...`
4. The Flash client is decompiled with FFDec into `work\decomp\{Main,loading}\scripts`; module SWFs as needed
   (`work\decomp\TownModule` from `assets/modules/TownModule.swf`).
5. `tools/copy_client.py` copies the client's static files (SWF, images, animations, sounds, XML) from
   `www/T9NuoYa` into the project's `client/` folder (not committed), which the web server serves. Only the file
   types `net/http.py` allows are copied: no PHP, pages or scripts from the infected image.

`disk-flat.vmdk` was deleted after carving; `root.ext4` is kept until the database import is done.

The MySQL 5.1 data files are copied to `work/mysql-data` (the extracted original stays untouched) for reading with
MariaDB 5.5.68 (`work/mariadb`, official zip, SHA-256 checked against archive.mariadb.org), which opens MySQL 5.1
data directories as they are.

## Where things are (`work/rootfs/home/pirate`)

| Path | What |
|---|---|
| `rpcfw/` | All game logic, PHP source (BabelTime's RPC framework, tag `rpcfw_1-0-21-57`). `module/<name>` per system, `conf/` config, `def/` constants, `conf/gsc/game20002/` per-server config |
| `rpcfw/data/btstore/` | 184 static data tables (PHP `serialize()` format), e.g. `ARMY`, `ACHIEVE`, `ITEM...` |
| `lcserver/` | C++ socket front end; `conf/game20002.xml` (protocol settings), `data/{town,npc,copy_team}.csv` |
| `battle/` | C++ battle simulator; `data/{skill,buffer,target}.csv` |
| `dataproxy/` | C++ MySQL/memcache proxy; `conf/data.xml` maps tables, `conf/id.xml` id generators |
| `phpproxy/` | Unix-socket bridge from PHP to the C++ services |
| `programs/mysql/var/` | MySQL 5.1.59 data: `pirate20002` (game, 210 tables), `t9@002drxhzw@002dweb` (portal accounts) |
| `www/T9NuoYa/` | Flash client (`loading.swf`, `Main.swf`, `assets/`) and launcher page |
| `www/app`, `www/core` | Portal (registration/login/server list) in PHP |

## Malware found in the image

The VM image is compromised. **Do not boot it**; if you must, switch its network to host-only first.

* An XOR.DDoS-style bot: init scripts `/etc/init.d/nrexbfxgsc` and `/etc/init.d/gelcud` run `/bin/nrexbfxgsc` and
  `/bin/ducleg`, with a copy at `/lib/libudev.so` (installed 2022-09-24; `gelcud` was rewritten on 2026-03-10, the
  last boot).
* A second backdoor started from `/etc/rc.d/rc.local` → `/etc/init.d/samba` → `/etc/seconfig/samba` (2018-09-18).
* Leftovers of a Ramnit-style HTML infector (`<SCRIPT Language=VBScript>` appended, payload removed) in
  `www/T9NuoYa/assets/battleRecord/Battle.html` and `history/history-{3,4}.html`. Windows Defender blocks 15
  JavaScript files under `www/phpMyAdmin` and `rpcfw/exlib/phpunit`; neither is needed.
* A PHP web shell, `www/T9NuoYa/php.php` (gzip+base64 `eval` payload, "web-shell.com", password `root`): anyone
  who could reach the VM's web server could run commands on it. The emulator's web server only serves static
  client files and refuses `.php` (`net/http.py`).

Only data and PHP source are used from the image. No binary from it is ever run.
