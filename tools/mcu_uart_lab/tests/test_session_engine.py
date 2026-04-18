from levoit_mcu_lab.engine.policies import AckPolicy, SessionMode
from levoit_mcu_lab.engine.session import SessionEngine
from levoit_mcu_lab.protocol.app import AppPacket
from levoit_mcu_lab.protocol.commands import build_query_status
from levoit_mcu_lab.protocol.transport import TransportFrame, parse_frame
from levoit_mcu_lab.transport.mock_port import MockEndpoint


def test_session_engine_sends_command_and_auto_acks_inbound_frame() -> None:
    endpoint = MockEndpoint()
    engine = SessionEngine(
        mode=SessionMode.DIRECT,
        ack_policy=AckPolicy.AUTO_SUCCESS,
        write_bytes=endpoint.write,
    )
    engine.send_command(build_query_status())
    assert endpoint.writes

    inbound_payload = AppPacket(opcode=0x4012, body=bytes(range(15))).to_bytes()
    inbound_frame = TransportFrame(flags=0x22, sequence=0x10, payload=inbound_payload)
    engine.process_incoming_bytes(inbound_frame.to_bytes())

    assert len(endpoint.writes) == 2
    auto_ack = parse_frame(endpoint.writes[-1])
    assert auto_ack.is_ack_frame is True
    assert auto_ack.sequence == 0x10


def test_pending_tx_clears_after_matching_ack() -> None:
    endpoint = MockEndpoint()
    engine = SessionEngine(
        mode=SessionMode.DIRECT,
        ack_policy=AckPolicy.AUTO_SUCCESS,
        write_bytes=endpoint.write,
    )
    engine.send_command(build_query_status())
    assert engine.has_pending_tx is True

    ack_payload = AppPacket(opcode=0x4011, body=bytes(range(15))).to_bytes()
    ack_frame = TransportFrame(flags=0x12, sequence=0x00, payload=ack_payload)
    engine.process_incoming_bytes(ack_frame.to_bytes())

    assert engine.has_pending_tx is False
    assert engine.latest_status is not None


def test_silent_mode_suppresses_commands_and_auto_ack() -> None:
    endpoint = MockEndpoint()
    engine = SessionEngine(
        mode=SessionMode.DIRECT,
        ack_policy=AckPolicy.AUTO_SUCCESS,
        write_bytes=endpoint.write,
    )
    engine.set_silent(True)

    assert engine.send_command(build_query_status()) == []
    assert not endpoint.writes
    assert engine.has_pending_tx is False

    inbound_payload = AppPacket(opcode=0x4012, body=bytes(range(15))).to_bytes()
    inbound_frame = TransportFrame(flags=0x22, sequence=0x10, payload=inbound_payload)
    events = engine.process_incoming_bytes(inbound_frame.to_bytes())

    assert len(events) == 1
    assert not endpoint.writes
    assert engine.latest_status is not None


def test_silent_mode_can_be_disabled_again() -> None:
    endpoint = MockEndpoint()
    engine = SessionEngine(
        mode=SessionMode.DIRECT,
        ack_policy=AckPolicy.AUTO_SUCCESS,
        write_bytes=endpoint.write,
    )
    engine.set_silent(True)
    engine.set_silent(False)

    engine.send_command(build_query_status())

    assert len(endpoint.writes) == 1
    assert engine.has_pending_tx is True


def test_expire_stale_pending_clears_blocked_poll_state() -> None:
    endpoint = MockEndpoint()
    events = []
    engine = SessionEngine(
        mode=SessionMode.DIRECT,
        ack_policy=AckPolicy.AUTO_SUCCESS,
        write_bytes=endpoint.write,
        event_sink=events.append,
    )
    engine.send_command(build_query_status())
    assert engine.has_pending_tx is True

    pending = next(iter(engine._pending.values()))
    pending.sent_at -= 10

    expired_events = engine.expire_stale_pending(max_age=2.5)

    assert engine.has_pending_tx is False
    assert len(expired_events) == 1
    assert len(events) == 2
    assert "tx timeout waiting for ACK" in expired_events[0].message
