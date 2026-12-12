# Wire protocol

Sources: the client's `game.net.BabelTimeSocket` (decompiled `Main.swf`), the PHP side's own client
`rpcfw/lib/RPCProxy.class.php`, `rpcfw/lib/RPCFramework.class.php` and the `lcserver` config
`lcserver/conf/game20002.xml`. Implemented in `src/pirate_king_server/protocol/` and `net/server.py`.

## Connection

The launcher page (`www/T9NuoYa/T9NuoYa.html`) embeds `loading.swf` with these `flashvars`:

| flashvar | original value | meaning |
|---|---|---|
| `host`, `port` | `192.168.0.142`, `8002` | game socket |
| `AMF` | `3` | AMF version of the socket bodies |
| `serverID` | `game20002` | server group (`rpcfw/conf/gsc/game20002`) |
| `pid` | `?sid=` of the page URL | account id (plain number in this repack); website accounts send their link key instead |
| `openDateTime`, `mergeServerTime` | `2015-10-18-00-00-00`, ... | server open/merge dates |
| `assetPath`, `swfURL`, `configURL` | `http://<host>/T9NuoYa/...` | client files |

Before connecting, Flash asks for a socket policy: it sends `<policy-file-request/>\0` to port 843, then to the
game port, and expects the policy XML followed by `\0`. The server answers on both.

## Framing

All integers are big-endian. Each frame has an 8-byte header:

```
client -> server   u32 body_length | u8 has_checksum | u8 0          | u16 0
server -> client   u32 body_length | u8 has_checksum | u8 compressed | u8 batch | u8 0
```

* `has_checksum`: 16 bytes of checksum follow the header. The client sends it between `user.login` and a
  successful `user.userLogin` (`useEncrypt`). It comes from an Alchemy module (`cmodule.encrypt`); rpcfw's copy
  of the algorithm is `md5(mess_code + bytes(b[i] ^ b[i+1] for each byte) + bytes(b[last] ^ len))` with the mess
  code `BabelTime` (or `4bd4ace59`). The server logs mismatches but does not reject them. The client ignores the
  checksum on frames it receives, so the server never sends one.
* `compressed`: the body is zlib (`ByteArray.uncompress`). The server compresses bodies over 102,400 bytes.
* `batch`: `0` means the body is one response; otherwise the body is `{ret: [response, ...], token, time}` and the
  client handles each element (an object, or a ByteArray containing one). The emulator always sends batches.

The body is one AMF3 value **without** the `0x11` AMF0 switch marker (`ByteArray.writeObject` with
`objectEncoding = 3`).

rpcfw wrote PHP arrays as AMF arrays. The emulator writes a Python `dict` as an AMF object, `list` as a dense
array, and `amf3.PhpArray` as rpcfw did (keys 0..n-1 dense, others associative). Where the client stores a value
in an `Array`-typed field, an object fails with a type error (often silently, leaving a screen black): such values
must be a `list` or `PhpArray`, even when empty (e.g. the ship's `all_design`, `now_design`, `now_skill`).
Everything sent to the client (`framing.build_server_frame`, battle replays) is encoded with `php=True`: an empty
plain `dict` goes out as an empty array, as PHP's `array()` did, so a handler typing an empty result `Array`
(`hero.masterTransfer`'s `var grid:Array = data.grid`) no longer throws. Stored `va_*` values keep the empty object.

## Messages

Request (client → server):

```
{ method: "module.name",            // e.g. "user.login"; NetConst.as lists every one
  args: [ ... ],                    // positional arguments of the PHP method
  callback: { callbackName: "...",  // echoed back so the client can route the answer
              callbackParameID: n },// optional, echoed back
  type: 2,                          // 2 = debug server, 1 = release
  token: "..." }                    // last token the server sent
```

Response (server → client), inside the batch:

```
{ err: "ok" | "<error code>", callback: <request.callback>, ret: <return value> }
```

* `err` other than `ok` makes the client show an alert. `ping` is a heartbeat and is ignored; the server sends
  one every 60 s.
* Batch-level `time` (Unix seconds) sets the client clock; `token` is stored and sent with the next request.
* Server pushes use the same shape with a callback name the client registered (e.g. `re.resource.dueTime`).

rpcfw error codes: `close` (invalid or unauthorised call; the connection is closed), `fake` (forged request),
`sys` / `inter` (server error), `php` (PHP error), `timeout`. While methods are still being ported, the emulator
answers an unknown method with `unimplemented: <method>` and keeps the connection open.

## Access levels

From `rpcfw/conf/Framework.cfg.php`:

| level | table | needs |
|---|---|---|
| anyone | `$ARR_EXCLUDE_CONNECT_METHOD` | nothing (`user.login`, `battle.getRecord`, `gm.getTime`, ...) |
| connected | `$ARR_EXCLUDE_LOGIN_METHOD` | `global.pid` (`user.getUsers`, `createUser`, `userLogin`, `getRandomName`, `cancelDel`) |
| logged in | `$ARR_PUBLIC_METHOD` | `global.uid` (everything else the client calls) |
| private | `$ARR_PRIVATE_METHOD` | server-internal only (timers, cross-server calls); never from a client |

## Login flow

From `game/modules/createRole/CreateRoleProxy.as`:

1. `user.login(pid)` returns `ok`, `full`, `timeout` or `fail`. It sets `global.pid` for the connection.
2. `user.getUsers()` returns the account's characters. An empty list opens the create-character screen
   (`user.getRandomName`, `user.createUser`); otherwise the client logs in with the first one.
3. `user.userLogin(uid)` returns `ok`, `logined` (already online; the client retries after 1.5 s) or
   `ban:<unix time>`. On `ok` the client stops sending checksums and loads its data (`openSwitchData`, then
   `userData`), then enters the town.
