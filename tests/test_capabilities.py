"""Exercise the public API using device descriptions and topology changes."""

from unittest.mock import Mock
import warnings

import pytest

from soco.capabilities import Capabilities
from soco.core import SOUNDBARS
from soco.exceptions import NotSupportedException


def description(words, name="Unknown", zone=0):
    """Make a minimal device description, omitting unavailable words."""
    fields = "".join(
        f"<feature{i}>{word}</feature{i}>"
        for i, word in enumerate(words, 1)
        if word is not None
    )
    return f"""<root xmlns="urn:schemas-upnp-org:device-1-0">
        <device><modelName>{name}</modelName><serialNum>test</serialNum>
        <zoneType>{zone}</zoneType>{fields}</device></root>"""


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
        (
            (0, "0x41108336", "0x05411814"),
            "is_subwoofer supports_satellite has_status_led supports_ble supports_sub_crossover",
        ),
        ((0, 0, 0x44), "supports_satellite can_be_surround"),
        ((0, 0, 0x40), "supports_satellite"),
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
        and name
        not in {
            "is_airplay_capable",
            "supports_fixed_volume",
            "supports_sub_controls",
        }
        and getattr(caps, name)
    }
    assert flags == set(expected.split())
    assert player.capabilities is caps
    assert requests_mock.call_count == 1


@pytest.mark.parametrize(
    "words, supported",
    [
        (None, True),
        ({"feature1": 1 << 16, "feature3": 1 << 29}, False),
        ({"feature1": 0, "feature3": 0}, True),
    ],
)
def test_fixed_volume_query(player, requests_mock, words, supported):
    """The existing SOAP support query is authoritative."""
    player.capabilities._words = words
    player.renderingControl.GetSupportsOutputFixed.return_value = {
        "CurrentSupportsFixed": "1" if supported else "0"
    }
    assert player.capabilities.supports_fixed_volume is supported
    player.renderingControl.GetSupportsOutputFixed.assert_called_once_with(
        [("InstanceID", 0)]
    )
    assert requests_mock.call_count == 0


def test_refresh(player, requests_mock):
    """Refresh a retained view and exercise the Play:3 zone type exception."""
    requests_mock.get(
        player.base_url + "/xml/device_description.xml",
        [
            {"text": description([0x05004001, 0x11218772], "Unknown")},
            {"text": description([0, 0, 0], "Sonos Amp", 7)},
        ],
    )
    caps = player.capabilities
    assert player.capabilities.is_home_theater_source
    assert not caps.is_physical_soundbar
    assert caps.supports_speaker_output
    assert caps.supports_sub_output
    player.get_speaker_info(refresh=True)
    assert not player.capabilities.is_home_theater_source
    assert not caps.supports_sub_output
    assert not caps.supports_speaker_output
    assert caps.can_be_surround


@pytest.mark.parametrize(
    "words, crossover, wired, sub",
    [
        # Original desktop descriptor words: Amp, S51, Sub, Playbar.
        ([0x05004001, 0x11218772, 0x0561523C], True, True, False),
        ([0x05000009, 0x11008732, 0x0F454A18], True, True, False),
        ([0, 0x41108336, 0x05411814], True, False, True),
        ([0x8000, 0x30206772, 0x00037008], False, False, False),
        # The independent gates must not be conflated.
        ([1 << 26, 1 << 21, 0], False, True, False),
        ([0, 0, 1 << 4], True, False, False),
    ],
)
def test_sub_crossover_and_wired_output(
    player, requests_mock, words, crossover, wired, sub
):
    requests_mock.get(
        player.base_url + "/xml/device_description.xml", text=description(words)
    )
    player.renderingControl.GetEQ.return_value = {"CurrentValue": "80"}
    assert player.capabilities.supports_sub_crossover is crossover
    assert player.capabilities.supports_sub_output is wired
    assert player.capabilities.supports_sub_controls is wired
    assert player.capabilities.is_subwoofer is sub
    assert player.sub_crossover == (80 if crossover else None)
    if crossover:
        player.renderingControl.GetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "SubCrossover")]
        )
        player.sub_crossover = 80
        player.renderingControl.SetEQ.assert_called_once_with(
            [("InstanceID", 0), ("EQType", "SubCrossover"), ("DesiredValue", 80)]
        )
    else:
        player.renderingControl.GetEQ.assert_not_called()
        with pytest.raises(NotSupportedException):
            player.sub_crossover = 80
        player.renderingControl.SetEQ.assert_not_called()


@pytest.mark.parametrize("name", ["Sonos Amp", "Sonos Beam Ultra"])
def test_missing_words(player, requests_mock, name):
    """A familiar name must never substitute for an absent flag."""
    requests_mock.get(
        player.base_url + "/xml/device_description.xml", text=description([], name)
    )
    assert not player.capabilities.is_home_theater_source
    assert not player.capabilities.supports_sub_output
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
        ("has_subwoofer", "supports_sub_controls"),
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


@pytest.mark.parametrize(
    "feature1,feature2,feature3,zone,expected",
    [
        (1 << 26, 0, 0, 0, (True, False, False, False)),
        (0, 1 << 20, 0x44, 0, (False, True, True, False)),
        (0, 0, 0x4, 0, (False, False, True, True)),
        (0, 0, 0x40, 0, (False, False, True, False)),
        (0, 0, 0, 7, (False, False, False, True)),
        (0, 1 << 20, 0x4, 7, (False, True, True, True)),
        (0, 0, 0, 0, (False, False, False, False)),
    ],
)
def test_sub_hardware_properties(
    player, requests_mock, feature1, feature2, feature3, zone, expected
):
    """Only the named hardware fields and zone type determine these predicates."""
    requests_mock.get(
        player.base_url + "/xml/device_description.xml",
        text=description([feature1, feature2, feature3], zone=zone),
    )
    player._channel = "SW"
    caps = player.capabilities
    assert caps._supports_wireless_satellite is bool(feature3 & 4)
    assert (
        caps.supports_sub_output,
        caps.is_subwoofer,
        caps.supports_satellite,
        caps.can_be_surround,
    ) == expected
    player.zone_group_state.poll.assert_not_called()
    # Legacy player.is_subwoofer is still based on the room channel assignment.
    assert player.is_subwoofer


def test_subwoofer_channel(player):
    """Only the old player property recognizes a Sub channel without hardware info."""
    player._channel = "SW,SW"
    player.capabilities._words = {}
    assert player.is_subwoofer
    assert not player.capabilities.is_subwoofer


def test_subwoofer_room(player, requests_mock):
    requests_mock.get(
        player.base_url + "/xml/device_description.xml", text=description([0, 0x200000])
    )
    player._ht_sat_chan_map = "P:LF,RF;R:LR;S:SW"
    assert player.capabilities.supports_sub_controls
    assert not player.capabilities.is_subwoofer
    player._ht_sat_chan_map = "P:LF,RF;R:LR"
    assert not player.capabilities.supports_sub_controls
