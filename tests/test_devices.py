import pytest
from vat.audio.devices import DeviceError, find_cable_input, find_cable_output, pick_device, require_cable

NAMES = [
    "Microphone (Realtek)",
    "CABLE Input (VB-Audio Virtual Cable)",
    "CABLE Output (VB-Audio Virtual Cable)",
    "Speakers (Realtek)",
]


def test_pick_substring():
    assert pick_device(NAMES, "cable input") == "CABLE Input (VB-Audio Virtual Cable)"


def test_pick_case_insensitive():
    assert pick_device(NAMES, "CABLE OUTPUT") == "CABLE Output (VB-Audio Virtual Cable)"


def test_pick_empty_means_default():
    assert pick_device(NAMES, "") is None


def test_pick_missing_returns_none():
    assert pick_device(NAMES, "nope") is None


def test_require_cable_finds_output():
    assert "CABLE" in require_cable(NAMES)


def test_require_cable_raises_with_guidance():
    with pytest.raises(DeviceError) as e:
        require_cable(["Microphone (Realtek)"])
    assert "VB-Audio" in str(e.value)


def test_find_cable_sides():
    assert find_cable_input(NAMES).startswith("CABLE Input")
    assert find_cable_output(NAMES).startswith("CABLE Output")


def test_find_cable_missing():
    assert find_cable_input(["Speakers"]) is None
    assert find_cable_output(["Speakers"]) is None
