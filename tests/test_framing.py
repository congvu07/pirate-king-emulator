import zlib

from pirate_king_server.protocol import amf3, framing


def test_client_frame_layout() -> None:
    request = {"method": "user.login", "args": ["20001"]}
    raw = framing.build_client_frame(request, with_checksum=True)
    length, has_checksum, compressed = framing.parse_client_header(raw[:8])
    assert (has_checksum, compressed) == (True, False)
    body = raw[8 + 16 :]
    assert length == len(body)
    assert amf3.decode(body) == request
    frame = framing.ClientFrame(body, raw[8:24], compressed=False)
    assert framing.checksum_matches(frame)


def test_checksum_follows_rpcproxy_encrypt() -> None:
    # RPCProxy::encrypt: md5("BabelTime" . chr(b0^b1) . chr(b1^b2) . chr(b2^len))
    import hashlib

    body = bytes([1, 2, 3])
    expected = hashlib.md5(b"BabelTime" + bytes([1 ^ 2, 2 ^ 3, 3 ^ 3])).digest()
    assert framing.checksum(body) == expected


def test_server_frame_round_trip_and_compression() -> None:
    small = {"ret": [{"err": "ok"}]}
    payload, batch = framing.parse_server_frame(framing.build_server_frame(small, batch=True))
    assert (payload, batch) == (small, True)

    big = {"ret": ["x" * 10 + str(i) for i in range(20000)]}
    raw = framing.build_server_frame(big, batch=False)
    assert raw[5] == 1  # compressed flag
    assert zlib.decompress(raw[8:]) == amf3.encode(big)
    assert framing.parse_server_frame(raw) == (big, False)
