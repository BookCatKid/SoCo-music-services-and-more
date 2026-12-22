"""Exercise the public API using device descriptions and topology changes."""

from unittest.mock import Mock
import warnings

import pytest

from soco.capabilities import Capabilities
from soco.core import SOUNDBARS


def description(words, name="Unknown"):
    """Make a minimal device description, omitting unavailable words."""
    fields = "".join(
        f"<feature{i}>{word}</feature{i}>"
        for i, word in enumerate(words, 1)
        if word is not None
    )
    return f"""<root xmlns="urn:schemas-upnp-org:device-1-0">
        <device><modelName>{name}</modelName><serialNum>test</serialNum>
        {fields}</device></root>"""


@pytest.fixture
def player(moco):
    """Isolate topology requests from device description reads."""
    moco._uid = "P"
    moco.zone_group_state.poll = Mock()
    return moco


@pytest.mark.parametrize(
    "words, expected",
    [
        (
            ("0x00008000", "0x30206772", "0x00037008"),
            "is_home_theater_source is_physical_soundbar supports_button_controls "
            "has_status_led has_mute_led",
        ),
        (
            (0, "0x07c38b12", "0x07414c8a"),
            "supports_usb_ethernet supports_button_controls supports_voice "
            "supports_ble "
            "has_microphone supports_stereo_pair is_portable supports_self_trueplay "
            "has_status_led is_wakeable",
        ),
        ((0x2000, 0, 0), "supports_earc supports_hdmi"),
        ((0x4000, 0, 0), "supports_hdmi"),
        (
            (0x01010000, 0x04000000, 0x40B00220),
            "supports_speaker_output has_microphone "
            "supports_flex_surrounds supports_dolby_atmos supports_dual_mono "
            "supports_height_channel_tuning supports_speaker_detection "
            "supports_eq_balance",
        ),
        (("bad", -1, 0x100000000), ""),
    ],
)
def test_capabilities(player, requests_mock, words, expected):
    requests_mock.get(
        player.base_url + "/xml/device_description.xml", text=description(words)
    )
    caps = player.capabilities
    assert isinstance(caps, Capabilities)
    flags = {
        name
        for name, field in vars(Capabilities).items()
        if isinstance(field, property)
        and not name.startswith("_")
        and name not in {"is_airplay_capable", "supports_fixed_volume"}
        and getattr(caps, name)
    }
    assert flags == set(expected.split())
    assert player.capabilities is caps
    assert requests_mock.call_count == 1


@pytest.mark.parametrize(
    "words,expected",
    [
        ([0x10000, 0, 0], True),
        ([0, 0, 0x20000000], True),
        ([0, 0, 0], False),
        ([0x10000], True),
    ],
)
def test_fixed_volume_flags(player, requests_mock, words, expected):
    """Both firmware flags are sufficient without another SOAP call."""
    requests_mock.get(
        player.base_url + "/xml/device_description.xml", text=description(words)
    )
    assert player.capabilities.supports_fixed_volume is expected
    player.renderingControl.GetSupportsOutputFixed.assert_not_called()


def test_refresh(player, requests_mock):
    """Refresh the hardware flags on a retained view."""
    requests_mock.get(
        player.base_url + "/xml/device_description.xml",
        [
            {"text": description([0x01004001, 0x11218772], "Unknown")},
            {"text": description([0, 0, 0], "Sonos Amp")},
        ],
    )
    caps = player.capabilities
    assert player.capabilities.is_home_theater_source
    assert not caps.is_physical_soundbar
    assert caps.supports_speaker_output
    player.get_speaker_info(refresh=True)
    assert not player.capabilities.is_home_theater_source
    assert not caps.supports_speaker_output


@pytest.mark.parametrize("name", ["Sonos Amp", "Sonos Beam Ultra"])
def test_missing_words(player, requests_mock, name):
    """A familiar name must never substitute for an absent flag."""
    requests_mock.get(
        player.base_url + "/xml/device_description.xml", text=description([], name)
    )
    assert not player.capabilities.is_home_theater_source
    assert not player.capabilities.supports_speaker_output


def test_airplay_topology(player, requests_mock):
    caps = player.capabilities
    for field, expected in [
        ('AirPlayEnabled="1"', True),
        ('AirPlayEnabled="0"', False),
        ("", None),
    ]:
        payload = f"""<ZoneGroups><ZoneGroup Coordinator="P" ID="P:1">
        <ZoneGroupMember UUID="P"
            Location="{player.base_url}/xml/device_description.xml"
            {field}/></ZoneGroup></ZoneGroups>"""
        player.zone_group_state.process_payload(
            payload, source="event", source_ip=player.ip_address
        )
        assert caps.is_airplay_capable is expected
    assert not requests_mock.called


@pytest.mark.parametrize(
    "old,new",
    [
        ("is_soundbar", "is_home_theater_source"),
        ("is_arc_ultra_soundbar", "is_arc_ultra_soundbar"),
        ("is_ultra_soundbar", "is_ultra_soundbar"),
        ("supports_fixed_volume", "supports_fixed_volume"),
    ],
)
def test_legacy_aliases(player, old, new):
    """The old API forwards the result without warning."""
    for value in (True, False):
        player._capabilities = Mock(spec=Capabilities, **{new: value})
        with warnings.catch_warnings():
            warnings.simplefilter("error", UserWarning)
            assert getattr(player, old) is value


@pytest.mark.parametrize(
    "words, home_theater, physical",
    [
        ([0x01004001, 0x11218772, 0], True, False),  # Amp
        ([0x00008000, 0x30206772, 0x00037008], True, True),  # Playbar
        ([0, 0x07C38B12, 0x07414C8A], False, False),  # Move
    ],
)
def test_soundbar_semantics(player, requests_mock, words, home_theater, physical):
    """The old role includes Amp; the physical soundbar predicate does not."""
    requests_mock.get(
        player.base_url + "/xml/device_description.xml", text=description(words)
    )
    assert player.is_soundbar is home_theater
    assert player.capabilities.is_home_theater_source is home_theater
    assert player.capabilities.is_physical_soundbar is physical


def test_legacy_soundbar_names():
    """Preserve the existing import and its exact values."""
    assert SOUNDBARS == (
        "arc",
        "arc sl",
        "arc ultra",
        "beam",
        "beam ultra",
        "playbase",
        "playbar",
        "ray",
        "sonos amp",
    )
