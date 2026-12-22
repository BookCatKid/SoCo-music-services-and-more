# pylint: disable=protected-access
"""Capabilities reported by a Sonos player."""

from functools import wraps
from typing import Optional

from .exceptions import NotSupportedException
from .zonegroupstate import subwoofer_uids

ARC_ULTRA_PRODUCT_NAME = "arc ultra"
BEAM_ULTRA_PRODUCT_NAME = "beam ultra"
ULTRA_SOUNDBARS = (ARC_ULTRA_PRODUCT_NAME, BEAM_ULTRA_PRODUCT_NAME)
_PLAY_3_ZONE_TYPE = 7


def only_on_soundbars(function):
    """Decorator to raise an exception on soundbar property access on non-soundbars."""

    @wraps(function)
    def inner_function(self, *args, **kwargs):
        if not self.capabilities.is_home_theater_source:
            raise NotSupportedException(
                "The device is not a soundbar and doesn't support %s."
                % function.__name__
            )

        return function(self, *args, **kwargs)

    return inner_function


def _word(device, name):
    """Return a valid unsigned word or None for missing or invalid data."""
    value = device.findtext("{urn:schemas-upnp-org:device-1-0}" + name)
    try:
        result = int(value, 0)
    except (TypeError, ValueError):
        return None
    return result if 0 <= result <= 0xFFFFFFFF else None


def _flag(word, mask, description):
    """Read-only property set when any bit in the mask is present."""

    def enabled(self) -> bool:
        return bool(self._features.get(word, 0) & mask)

    return property(enabled, doc=description)


class Capabilities:
    """Read-only view of a player's hardware and topology capabilities.

    Access through :attr:`soco.SoCo.capabilities`. Hardware flags share the
    device description cache. AirPlay follows the current group topology.
    """

    def __init__(self, player):
        self._player = player
        self._words = None
        self._airplay_enabled = None

    def _update_topology(self, attributes):
        """Clear the cached value if the player stops reporting AirPlay."""
        value = attributes.get("AirPlayEnabled")
        self._airplay_enabled = None if value is None else value == "1"

    def _update(self, device):
        """Replace all words together when the device description is refreshed."""
        words = {}
        for key in ("feature1", "feature2", "feature3", "zoneType"):
            value = _word(device, key)
            if value is not None:
                words[key] = value
        self._words = words

    @property
    def _features(self):
        if self._words is None:
            self._player.get_speaker_info()
        return self._words or {}

    supports_hdmi = _flag("feature1", 0x6000, "HDMI input, including ARC and eARC.")
    supports_earc = _flag("feature1", 1 << 13, "Enhanced Audio Return Channel.")
    supports_speaker_output = _flag("feature1", 1 << 24, "Amplified speaker output.")
    supports_sub_output = _flag("feature1", 1 << 26, "Wired subwoofer output.")
    supports_usb_ethernet = _flag("feature2", 1 << 11, "USB Ethernet adapter support.")
    supports_button_controls = _flag("feature2", 0x15000, "Physical button controls.")
    is_subwoofer = _flag("feature2", 1 << 20, "The player is a Sonos Sub.")
    is_home_theater_source = _flag(
        "feature2",
        1 << 21,
        "The player can act as a home theater source, including Amp.",
    )
    supports_voice = _flag(
        "feature2", 1 << 23, "Voice services, regardless of configuration."
    )
    supports_ble = _flag(
        "feature2", 1 << 24, "Bluetooth Low Energy, independent of audio streaming."
    )
    has_microphone = _flag(
        "feature2", 1 << 26, "A built-in microphone, regardless of its current state."
    )
    supports_stereo_pair = _flag(
        "feature3", 1 << 1, "Stereo pairing with a compatible player."
    )
    supports_satellite = _flag(
        "feature3", 0x44, "Satellite operation, including a Sub."
    )
    supports_sub_crossover = _flag(
        "feature3", 1 << 4, "Subwoofer crossover adjustment."
    )
    supports_eq_balance = _flag("feature3", 1 << 5, "Left/right EQ balance.")
    is_portable = _flag("feature3", 1 << 7, "Portable operation.")
    supports_speaker_detection = _flag("feature3", 1 << 9, "Speaker detection.")
    supports_self_trueplay = _flag("feature3", 1 << 10, "Self Trueplay tuning.")
    has_status_led = _flag("feature3", 1 << 16, "A status LED.")
    has_mute_led = _flag("feature3", 1 << 17, "A mute LED.")
    supports_height_channel_tuning = _flag(
        "feature3", 1 << 20, "Height channel adjustment."
    )
    supports_dual_mono = _flag("feature3", 1 << 21, "Dual mono output.")
    supports_dolby_atmos = _flag("feature3", 1 << 23, "Dolby Atmos playback.")
    is_wakeable = _flag("feature3", 1 << 25, "Wake support.")
    supports_flex_surrounds = _flag(
        "feature3", 1 << 30, "Flexible surround configurations on a primary player."
    )

    # This bit is proven in Sonos's canBeSurround and supportsSatellite
    # predicates. The wireless-satellite name is strongly suggested by the
    # model table but inferred rather than recovered from a named accessor.
    _supports_wireless_satellite = _flag(
        "feature3", 1 << 2, "Wireless satellite support (inferred name)."
    )

    @property
    def can_be_surround(self) -> bool:
        """Whether this player can be a rear speaker, including Play:3 (zone 7)."""
        return self._features.get("zoneType") == _PLAY_3_ZONE_TYPE or (
            not self.is_subwoofer and self._supports_wireless_satellite
        )

    @property
    def is_physical_soundbar(self) -> bool:
        """A physical soundbar, excluding home theater amplifiers."""
        return self.is_home_theater_source and not self.supports_speaker_output

    @property
    def is_airplay_capable(self) -> Optional[bool]:
        """Current AirPlay availability, or None if absent from the topology."""
        self._player.zone_group_state.poll(self._player)
        return self._airplay_enabled

    @property
    def supports_sub_controls(self) -> bool:
        """Whether the room supports controls for a bonded or wired Sub.

        Check the room primary. A wired output counts even without an RCA cable.
        """
        if self.supports_sub_output:
            return True
        player = self._player
        player.zone_group_state.poll(player)
        return bool(subwoofer_uids(player._channel_map, player._ht_sat_chan_map))

    @property
    def supports_fixed_volume(self) -> bool:
        """Whether the device supports fixed volume output."""
        response = self._player.renderingControl.GetSupportsOutputFixed(
            [("InstanceID", 0)]
        )
        return response["CurrentSupportsFixed"] == "1"

    @property
    def supports_speech_enhancement_levels(self) -> bool:
        """Separate speech enhancement switch and adjustable dialog levels.

        A basic soundbar can expose both EQ names but reject switch writes.
        SupportsMaxDialogLevel alone does not establish switch support.
        """
        return self.is_ultra_soundbar

    @property
    def is_arc_ultra_soundbar(self) -> bool:
        """Whether the device is an Arc Ultra."""
        return self._model_name.endswith(ARC_ULTRA_PRODUCT_NAME)

    @property
    def is_ultra_soundbar(self) -> bool:
        """Ultra models with a separate speech switch and multilevel dialog."""
        return self._model_name.endswith(ULTRA_SOUNDBARS)

    @property
    def _model_name(self):
        info = self._player.get_speaker_info()
        return (info.get("model_name") or "").lower() if info else ""
