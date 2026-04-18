from levoit_mcu_lab.protocol.status import StatusBlob


def test_status_blob_parsing() -> None:
    data = bytes(
        [
            10,
            2,
            1,
            1,
            1,
            0,
            0,
            1,
            1,
            55,
            49,
            4,
            3,
            21,
            0,
        ]
    )
    status = StatusBlob.from_bytes(data)
    assert status.version_string == "1.2.10"
    assert status.enabled is True
    assert status.target_humidity == 55
    assert status.mode_name == "manual"
    assert status.mist_level == 3
