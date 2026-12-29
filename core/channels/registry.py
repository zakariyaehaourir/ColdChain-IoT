import inspect
from collections.abc import Mapping

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string

from core.channels.base import NotificationChannel


class ChannelNotFoundError(Exception):
    """Raised when a Notification references an unregistered channel name."""


class ChannelRegistry:
    """Builds active channels from ``settings.NOTIFICATION_CHANNELS``.

    Settings maps channel names to dotted paths of ``NotificationChannel``
    subclasses. Adding a plugin channel requires no change in this registry,
    the dispatcher or the engine.
    """

    def __init__(self, channel_paths: Mapping[str, str] | None = None) -> None:
        paths = (
            channel_paths
            if channel_paths is not None
            else getattr(settings, "NOTIFICATION_CHANNELS", {})
        )
        self._channels: dict[str, NotificationChannel] = {
            name: self._instantiate(name, path) for name, path in paths.items()
        }

    @staticmethod
    def _instantiate(name: str, path: str) -> NotificationChannel:
        try:
            channel_class = import_string(path)
        except ImportError as exc:
            raise ImproperlyConfigured(
                f"Notification channel '{name}' cannot be imported from '{path}': {exc}"
            ) from exc
        if not (
            isinstance(channel_class, type)
            and issubclass(channel_class, NotificationChannel)
            and not inspect.isabstract(channel_class)
        ):
            raise ImproperlyConfigured(
                f"Notification channel '{name}' ({path}) must subclass NotificationChannel."
            )
        channel = channel_class()
        if getattr(channel, "name", None) != name:
            raise ImproperlyConfigured(
                f"Notification channel '{name}' must declare name = '{name}'."
            )
        return channel

    def get(self, name: str) -> NotificationChannel:
        try:
            return self._channels[name]
        except KeyError as exc:
            raise ChannelNotFoundError(f"Canal de notification inconnu : '{name}'.") from exc

    def has(self, name: str) -> bool:
        return name in self._channels

    def names(self) -> tuple[str, ...]:
        return tuple(self._channels)
