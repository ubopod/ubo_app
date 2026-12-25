"""Homebridge Docker composition.

Homebridge runs as a Compose-managed app on the host network stack so Apple
HomeKit mDNS/Bonjour discovery (`_hap._tcp`) and HAP bridge/accessory TCP ports
are reachable on the local network.

The compose file is re-rendered on every (re)start via `prepare_home_bridge`
(called by `run_composition`), and persistent Homebridge state lives outside
the composition directory so `docker compose down -v` and uninstall do not
destroy the user's configuration, plugins, or HomeKit pairings.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from apps._compose import render_compose
from apps._registry import COMPOSITIONS_PATH, ContainerEntry
from ubo_app.constants import CONFIG_PATH
from ubo_app.logger import logger

if TYPE_CHECKING:
    from apps._compose import ComposeValue

HOME_BRIDGE_COMPOSITION_ID = 'home_bridge'
HOME_BRIDGE_LABEL = 'Home Bridge'
HOME_BRIDGE_ICON = '󰘘'
HOME_BRIDGE_IMAGE = 'homebridge/homebridge:latest'
HOME_BRIDGE_UI_PORT = 8581

# Persistent host directory for Homebridge state, kept OUTSIDE the composition
# directory so neither `docker compose down -v` nor composition-directory
# removal on uninstall destroys the user's config, plugins, or pairings.
HOME_BRIDGE_DATA_PATH = CONFIG_PATH / 'homebridge'


def _detect_timezone() -> str:
    """Best-effort host timezone for Homebridge's `TZ` env (falls back to UTC)."""
    timezone_file = Path('/etc/timezone')
    if timezone_file.exists():
        timezone = timezone_file.read_text().strip()
        if timezone:
            return timezone
    localtime = Path('/etc/localtime')
    if localtime.is_symlink():
        marker = '/zoneinfo/'
        target = str(localtime.resolve())
        if marker in target:
            return target.split(marker, 1)[1]
    return 'UTC'


def _homebridge_service() -> dict[str, ComposeValue]:
    """Build Homebridge's Compose service entry.

    Uses `network_mode: host` (with no `ports:` or `networks:`) because Apple
    HomeKit requires LAN mDNS advertisements (`_hap._tcp`) and direct TCP
    reachability to Homebridge's HAP bridge port and dynamic child-bridge /
    accessory ports. Do not set `user:` here — the official image boots
    `s6-overlay` as root and manages `/homebridge` permissions internally.
    """
    return {
        'image': HOME_BRIDGE_IMAGE,
        'container_name': 'homebridge',
        'restart': 'unless-stopped',
        'network_mode': 'host',
        'environment': {'TZ': _detect_timezone()},
        'volumes': [f'{HOME_BRIDGE_DATA_PATH}:/homebridge'],
        'logging': {
            'driver': 'json-file',
            'options': {
                'max-size': '10m',
                'max-file': '1',
            },
        },
    }


def _write_home_bridge_compose(composition_path: Path) -> None:
    """Render Homebridge's `docker-compose.yml`."""
    compose: dict[str, ComposeValue] = {
        'services': {
            'homebridge': _homebridge_service(),
        },
    }
    (composition_path / 'docker-compose.yml').write_text(render_compose(compose))


def _write_home_bridge_metadata(composition_path: Path) -> None:
    """Write Homebridge's composition metadata and user instructions."""
    metadata = {
        'label': HOME_BRIDGE_LABEL,
        'icon': HOME_BRIDGE_ICON,
        'instructions': (
            'Home Bridge is installed and running.\n\n'
            f'Open http://{{{{hostname}}}}:{HOME_BRIDGE_UI_PORT} in a browser '
            'to finish setup and pair with Apple HomeKit. Configuration and '
            'plugins are stored on the device and survive reinstalling the '
            'app.\n\n'
            'Home Bridge uses host networking so HomeKit mDNS discovery and '
            'pairing work on your local network. If you import a backup from '
            'another device, make sure the mDNS advertiser is set to Ciao and '
            'check Network Interfaces in Homebridge Settings.'
        ),
        'compose_id': HOME_BRIDGE_COMPOSITION_ID,
    }
    (composition_path / 'metadata.json').write_text(json.dumps(metadata))


async def prepare_home_bridge() -> bool:
    """Render Homebridge's compose file + metadata and create persistent dirs."""
    try:
        logger.info('Preparing Home Bridge composition')
        composition_path = COMPOSITIONS_PATH / HOME_BRIDGE_COMPOSITION_ID
        composition_path.mkdir(exist_ok=True, parents=True)
        HOME_BRIDGE_DATA_PATH.mkdir(exist_ok=True, parents=True)
        _write_home_bridge_compose(composition_path)
        _write_home_bridge_metadata(composition_path)
    except Exception:
        logger.exception('Failed to prepare Home Bridge')
        return False
    else:
        return True


ENTRY = ContainerEntry(
    id=HOME_BRIDGE_COMPOSITION_ID,
    label=HOME_BRIDGE_LABEL,
    icon=HOME_BRIDGE_ICON,
    path=HOME_BRIDGE_IMAGE,
    registry='docker.io',
    prepare=prepare_home_bridge,
    is_composition=True,
    keeps_data_on_delete=True,
    category='Home Automation',
    ports={f'{HOME_BRIDGE_UI_PORT}/tcp': HOME_BRIDGE_UI_PORT},
)
