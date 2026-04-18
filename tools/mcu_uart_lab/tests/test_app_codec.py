from levoit_mcu_lab.protocol.app import AppPacket
from levoit_mcu_lab.protocol.commands import build_set_auto_mode


def test_app_packet_round_trip() -> None:
    packet = AppPacket(opcode=0x4011, status=0, body=b"")
    decoded = AppPacket.from_bytes(packet.to_bytes())
    assert decoded.opcode == 0x4011
    assert decoded.status == 0
    assert decoded.body == b""


def test_auto_mode_payload_matches_current_re_model() -> None:
    packet = build_set_auto_mode(55, True).packet
    assert packet.opcode == 0x4010
    assert packet.body == bytes([52, 58, 0x09, 0x05, 0x01, 0x01])
