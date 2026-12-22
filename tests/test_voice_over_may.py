import numpy as np

from vat.audio.runtime import voice_over_may


def test_mic_voice_triggers_when_not_echo():
    assert voice_over_may(mic_energy=0.05, loop_energy=0.0, echo_active=False, floor=0.005)


def test_mic_echo_background_ignored_during_tts():
    assert not voice_over_may(mic_energy=0.2, loop_energy=0.0, echo_active=True, floor=0.005)


def test_loopback_teammate_triggers_during_tts():
    assert voice_over_may(mic_energy=0.0, loop_energy=0.08, echo_active=True, floor=0.005)


def test_quiet_room_does_not_trigger():
    assert not voice_over_may(mic_energy=0.001, loop_energy=0.001, echo_active=False, floor=0.005)


def test_loopback_gunfire_needs_higher_floor():
    # 2x floor is just game noise, 10x is a real voice-like burst.
    assert not voice_over_may(mic_energy=0.0, loop_energy=0.01, echo_active=True, floor=0.005)
    assert voice_over_may(mic_energy=0.0, loop_energy=0.05, echo_active=True, floor=0.005)


def test_mic_soft_threshold():
    assert not voice_over_may(mic_energy=0.006, loop_energy=0.0, echo_active=False, floor=0.005)
    assert voice_over_may(mic_energy=0.02, loop_energy=0.0, echo_active=False, floor=0.005)


def test_speaker_mode_loud_mic_interrupts_even_during_tts():
    assert voice_over_may(
        mic_energy=0.12, loop_energy=0.0, echo_active=True, floor=0.005, speaker_mode=True
    )


def test_speaker_mode_soft_leak_does_not_interrupt():
    assert not voice_over_may(
        mic_energy=0.03, loop_energy=0.0, echo_active=True, floor=0.005, speaker_mode=True
    )


def test_cable_mode_ignores_mic_echo_as_before():
    assert not voice_over_may(
        mic_energy=0.2, loop_energy=0.0, echo_active=True, floor=0.005
    )
