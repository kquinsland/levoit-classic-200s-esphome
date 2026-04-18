from levoit_mcu_lab.protocol.transport import (
    SYNC_BYTE,
    TransportFrame,
    TransportStreamDecoder,
)


def test_transport_frame_round_trip() -> None:
    frame = TransportFrame(flags=0x22, sequence=0x01, payload=b"\x01\x11\x40\x00")
    encoded = frame.to_bytes()
    assert encoded[0] == SYNC_BYTE
    decoded = TransportStreamDecoder().feed(encoded)
    assert len(decoded) == 1
    decoded_frame = decoded[0]
    assert isinstance(decoded_frame, TransportFrame)
    assert decoded_frame.flags == 0x22
    assert decoded_frame.sequence == 0x01
    assert decoded_frame.payload == b"\x01\x11\x40\x00"


def test_stream_decoder_skips_noise_before_sync() -> None:
    frame = TransportFrame(flags=0x22, sequence=0x02, payload=b"\x01\x11\x40\x00")
    decoder = TransportStreamDecoder()
    results = decoder.feed(b"\x00\xff" + frame.to_bytes())
    assert len(results) == 1
    assert isinstance(results[0], TransportFrame)
    assert results[0].sequence == 0x02
