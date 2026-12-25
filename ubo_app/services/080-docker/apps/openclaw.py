"""OpenClaw personal AI gateway Docker composition."""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets as py_secrets
from pathlib import Path
from typing import TYPE_CHECKING

from apps._compose import render_compose
from apps._helpers import (
    SecretKeyEntry,
    build_provider_fields,
    is_checkbox_on,
    resolve_provider_result,
)
from apps._port_binding import LOOPBACK_IP
from apps._registry import COMPOSITIONS_PATH, ContainerEntry
from ubo_app.constants import CONFIG_PATH
from ubo_app.logger import logger
from ubo_app.store.core.action_registry import register_action
from ubo_app.store.core.types import MenuItemData
from ubo_app.store.input.types import (
    InputFieldDescription,
    InputFieldType,
    WebUIInputDescription,
)
from ubo_app.store.services.notification_helpers import create_notification_action
from ubo_app.store.services.speech_synthesis import ReadableInformation
from ubo_app.utils import secrets
from ubo_app.utils.async_ import create_task
from ubo_app.utils.input import ubo_input

if TYPE_CHECKING:
    from collections.abc import Mapping

    from apps._compose import ComposeValue

OPENCLAW_COMPOSITION_ID = 'openclaw'
OPENCLAW_IMAGE_REF = 'ghcr.io/openclaw/openclaw:latest'
OPENCLAW_GATEWAY_PORT = 18789
OPENCLAW_BRIDGE_PORT = 18790
OPENCLAW_GATEWAY_TOKEN_SECRET = 'openclaw_gateway_token'  # noqa: S105

# Persistent host directory for all OpenClaw state (config, workspace, and
# auth-profile secrets), kept outside the composition directory so neither
# `docker compose down -v` nor deleting/reinstalling the app wipes user state.
OPENCLAW_DATA_PATH = CONFIG_PATH / 'openclaw'

OPENCLAW_PROVIDER_MAP: dict[str, SecretKeyEntry] = {
    'openai': SecretKeyEntry(
        'OpenAI', 'OPENAI_API_KEY', 'openai_api_key', 'openai',
    ),
    'anthropic': SecretKeyEntry(
        'Anthropic', 'ANTHROPIC_API_KEY', 'anthropic_api_key', 'anthropic',
    ),
    'gemini': SecretKeyEntry(
        'Google / Gemini', 'GEMINI_API_KEY', 'google_api_key', 'google',
    ),
    'openrouter': SecretKeyEntry(
        'OpenRouter', 'OPENROUTER_API_KEY', 'openrouter_api_key', 'openrouter',
    ),
    'grok': SecretKeyEntry(
        'Grok (xAI)', 'XAI_API_KEY', 'grok_api_key', 'grok',
    ),
}

OPENCLAW_CHANNEL_MAP: dict[str, SecretKeyEntry] = {
    'telegram': SecretKeyEntry(
        'Telegram', 'TELEGRAM_BOT_TOKEN', 'telegram_bot_token', 'telegram',
    ),
    'discord': SecretKeyEntry(
        'Discord', 'DISCORD_BOT_TOKEN', 'discord_bot_token', 'discord',
    ),
    'slack_bot': SecretKeyEntry(
        'Slack (bot token)', 'SLACK_BOT_TOKEN', 'slack_bot_token', 'slack_bot',
    ),
    'slack_app': SecretKeyEntry(
        'Slack (app token)', 'SLACK_APP_TOKEN', 'slack_app_token', 'slack_app',
    ),
}


# ---------------------------------------------------------------------------
# Configuration flow (three-step webUI)
# ---------------------------------------------------------------------------


def is_openclaw_configured() -> bool:
    """Check whether OpenClaw's composition files have already been written."""
    composition_path = COMPOSITIONS_PATH / OPENCLAW_COMPOSITION_ID
    return (
        (composition_path / 'docker-compose.yml').exists()
        and (composition_path / '.env').exists()
        and (OPENCLAW_DATA_PATH / 'config' / '.env').exists()
    )


async def _prompt_openclaw_providers() -> list[str] | None:
    """Step 1: which model providers should be configured.

    Returns ``None`` only when the form is dismissed/cancelled. An empty list
    means the user submitted without selecting any provider, which is valid —
    providers can be configured later in the OpenClaw dashboard.
    """
    provider_fields = [
        InputFieldDescription(
            name=slug,
            label=entry.label,
            type=InputFieldType.CHECKBOX,
            default_value='false',
            required=False,
        )
        for slug, entry in OPENCLAW_PROVIDER_MAP.items()
    ]
    _, result = await ubo_input(
        prompt='OpenClaw — select the AI providers you want to configure',
        title='Selecting providers is optional. Leave everything unchecked to '
        'skip this step and add your API keys later in the OpenClaw dashboard.',
        descriptions=[WebUIInputDescription(fields=provider_fields)],
    )
    if not result:
        return None
    return [
        slug
        for slug in OPENCLAW_PROVIDER_MAP
        if is_checkbox_on(result.data.get(slug))
    ]


async def _prompt_openclaw_keys(
    provider_slugs: list[str],
    *,
    resolved: dict[str, str],
) -> bool:
    """Step 2: collect an API key for each chosen provider."""
    key_fields: list[InputFieldDescription] = []
    for slug in provider_slugs:
        entry = OPENCLAW_PROVIDER_MAP[slug]
        key_fields.extend(
            build_provider_fields(
                slug, entry.label, entry.canonical, entry.match_substring,
                required=True,
            ),
        )
    _, result = await ubo_input(
        prompt='OpenClaw — enter or reuse API keys',
        descriptions=[WebUIInputDescription(fields=key_fields)],
    )
    if not result:
        return False
    for slug in provider_slugs:
        entry = OPENCLAW_PROVIDER_MAP[slug]
        value = resolve_provider_result(result.data, slug, entry.canonical)
        if not value:
            logger.warning(
                'OpenClaw provider submitted without a key',
                extra={'provider': slug},
            )
            return False
        resolved[entry.env_var] = value
    return True


async def _prompt_openclaw_channels(*, resolved: dict[str, str]) -> None:
    """Step 3: optional channel tokens. Skipping is always valid."""
    channel_fields: list[InputFieldDescription] = []
    for slug, entry in OPENCLAW_CHANNEL_MAP.items():
        channel_fields.extend(
            build_provider_fields(
                slug, entry.label, entry.canonical, entry.match_substring,
                required=False,
            ),
        )
    try:
        _, result = await ubo_input(
            prompt='OpenClaw — connect messaging channels',
            title='This step is optional. Leave the fields blank to skip and '
            'configure your channels later in the OpenClaw dashboard.',
            descriptions=[WebUIInputDescription(fields=channel_fields)],
        )
    except asyncio.CancelledError:
        return
    if not result:
        return
    for slug, entry in OPENCLAW_CHANNEL_MAP.items():
        value = resolve_provider_result(result.data, slug, entry.canonical)
        if value:
            resolved[entry.env_var] = value


async def configure_openclaw() -> dict[str, str] | None:
    """Run the three-step OpenClaw configuration flow."""
    try:
        providers = await _prompt_openclaw_providers()
        if providers is None:
            return None
        resolved: dict[str, str] = {}
        if providers and not await _prompt_openclaw_keys(
            providers,
            resolved=resolved,
        ):
            return None
        await _prompt_openclaw_channels(resolved=resolved)
    except asyncio.CancelledError:
        return None
    return resolved


# ---------------------------------------------------------------------------
# File writers
# ---------------------------------------------------------------------------


def _generate_gateway_token() -> str:
    return py_secrets.token_urlsafe(32)


def _detect_timezone() -> str:
    """Best-effort host timezone for OpenClaw's ``TZ`` env (falls back to UTC)."""
    env_tz = os.environ.get('TZ')
    if env_tz:
        return env_tz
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


def _openclaw_shared_volumes() -> list[ComposeValue]:
    return [
        '${OPENCLAW_CONFIG_DIR}:/home/node/.openclaw',
        '${OPENCLAW_WORKSPACE_DIR}:/home/node/.openclaw/workspace',
        '${OPENCLAW_AUTH_PROFILE_SECRET_DIR}:/home/node/.config/openclaw',
    ]


def _openclaw_shared_env() -> dict[str, ComposeValue]:
    # Pin container-side state/config/workspace paths so host paths written to
    # `.env` for Compose bind mounts cannot leak into runtime code inside the
    # container (upstream fix 34f805a0).
    return {
        'HOME': '/home/node',
        'OPENCLAW_HOME': '/home/node',
        'TERM': 'xterm-256color',
        'OPENCLAW_STATE_DIR': '/home/node/.openclaw',
        'OPENCLAW_CONFIG_PATH': '/home/node/.openclaw/openclaw.json',
        'OPENCLAW_CONFIG_DIR': '/home/node/.openclaw',
        'OPENCLAW_WORKSPACE_DIR': '/home/node/.openclaw/workspace',
        'OPENCLAW_GATEWAY_PORT': f'{OPENCLAW_GATEWAY_PORT}',
        'OPENCLAW_GATEWAY_TOKEN': '${OPENCLAW_GATEWAY_TOKEN:-}',
        'TZ': '${OPENCLAW_TZ:-UTC}',
    }


def _openclaw_gateway_service() -> dict[str, ComposeValue]:
    """Build the OpenClaw Gateway Compose service."""
    return {
        'image': f'${{OPENCLAW_IMAGE:-{OPENCLAW_IMAGE_REF}}}',
        'container_name': 'openclaw-gateway',
        'user': '${OPENCLAW_UID:-1000}:${OPENCLAW_GID:-1000}',
        'env_file': [
            {'path': '.env', 'required': False},
        ],
        'environment': _openclaw_shared_env(),
        'volumes': _openclaw_shared_volumes(),
        'cap_drop': ['NET_RAW', 'NET_ADMIN'],
        'security_opt': ['no-new-privileges:true'],
        'extra_hosts': ['host.docker.internal:host-gateway'],
        'ports': [
            # Loopback-only by default; `apply_compose_port_binding` strips
            # `127.0.0.1:` when the user toggles "Expose to LAN".
            f'{LOOPBACK_IP}:'
            f'${{OPENCLAW_GATEWAY_PORT:-{OPENCLAW_GATEWAY_PORT}}}:'
            f'{OPENCLAW_GATEWAY_PORT}',
            f'{LOOPBACK_IP}:'
            f'${{OPENCLAW_BRIDGE_PORT:-{OPENCLAW_BRIDGE_PORT}}}:'
            f'{OPENCLAW_BRIDGE_PORT}',
        ],
        'init': True,
        'restart': 'unless-stopped',
        'command': [
            'node',
            'dist/index.js',
            'gateway',
            '--bind',
            '${OPENCLAW_GATEWAY_BIND:-lan}',
            '--port',
            f'{OPENCLAW_GATEWAY_PORT}',
        ],
        'healthcheck': {
            'test': ['CMD', 'node', 'dist/docker-healthcheck.js'],
            'interval': '30s',
            'timeout': '5s',
            'retries': 5,
            'start_period': '20s',
        },
        'logging': {
            'driver': 'json-file',
            'options': {
                'max-size': '10m',
                'max-file': '1',
            },
        },
    }


def _openclaw_cli_service() -> dict[str, ComposeValue]:
    """Build the on-demand OpenClaw CLI service (used for device pairing).

    Gated behind ``profiles: ['cli']`` so ``docker compose up -d`` never starts
    it with no arguments (which exits immediately and would trip partial-failure
    detection in ``compose_ps``), while ``docker compose run --rm -T
    openclaw-cli ...`` works on demand. Shares the gateway's network and PID
    namespaces (upstream fix f71c1ae0) so CLI writes can verify the running
    gateway's lock holder.
    """
    env = _openclaw_shared_env()
    env['BROWSER'] = 'echo'
    return {
        'image': f'${{OPENCLAW_IMAGE:-{OPENCLAW_IMAGE_REF}}}',
        'profiles': ['cli'],
        'user': '${OPENCLAW_UID:-1000}:${OPENCLAW_GID:-1000}',
        'network_mode': 'service:openclaw-gateway',
        'pid': 'service:openclaw-gateway',
        'env_file': [
            {'path': '.env', 'required': False},
        ],
        'cap_drop': ['NET_RAW', 'NET_ADMIN'],
        'security_opt': ['no-new-privileges:true'],
        'environment': env,
        'volumes': _openclaw_shared_volumes(),
        'stdin_open': True,
        'tty': True,
        'entrypoint': ['node', 'dist/index.js'],
        'depends_on': ['openclaw-gateway'],
    }


def _write_openclaw_compose(composition_path: Path) -> None:
    """Render OpenClaw's ``docker-compose.yml`` locally (works offline)."""
    compose: dict[str, ComposeValue] = {
        'services': {
            'openclaw-gateway': _openclaw_gateway_service(),
            'openclaw-cli': _openclaw_cli_service(),
        },
    }
    (composition_path / 'docker-compose.yml').write_text(render_compose(compose))


def _write_openclaw_user_env(env_vars: Mapping[str, str]) -> None:
    config_dir = OPENCLAW_DATA_PATH / 'config'
    config_dir.mkdir(exist_ok=True, parents=True)
    lines = [f'{key}={value}' for key, value in env_vars.items()]
    env_path = config_dir / '.env'
    env_path.touch(mode=0o600, exist_ok=True)
    env_path.chmod(0o600)
    env_path.write_text('\n'.join(lines) + ('\n' if lines else ''))


def _build_allowed_origins() -> list[str]:
    """Build the list of origins the OpenClaw dashboard should accept."""
    from ubo_app.utils.pod_id import get_pod_id

    origins = [
        f'http://localhost:{OPENCLAW_GATEWAY_PORT}',
        f'http://127.0.0.1:{OPENCLAW_GATEWAY_PORT}',
    ]
    pod_id = get_pod_id()
    if pod_id:
        origins.append(f'http://{pod_id}.local:{OPENCLAW_GATEWAY_PORT}')
    return origins


def _ensure_openclaw_json_config() -> None:
    """Seed or update ``openclaw.json`` with required gateway settings.

    Always ensures ``gateway.mode`` and ``gateway.controlUi.allowedOrigins``
    are set, merging into an existing config if one was already written.

    Also removes legacy ``allowInsecureAuth`` (removed from upstream's strict
    Zod schema, which otherwise rejects the config at startup) and deprecated
    ``dangerouslyDisableDeviceAuth`` — upstream now signs Control UI device
    identities with pure-JS Ed25519 so plain-HTTP LAN pairing works without
    disabling device auth.
    """
    config_dir = OPENCLAW_DATA_PATH / 'config'
    config_dir.mkdir(exist_ok=True, parents=True)
    config_path = config_dir / 'openclaw.json'

    if config_path.exists():
        try:
            loaded = json.loads(config_path.read_text())
            config = loaded if isinstance(loaded, dict) else {}
        except (json.JSONDecodeError, OSError):
            config = {}
    else:
        config = {}

    gateway = config.setdefault('gateway', {})
    gateway.setdefault('mode', 'local')
    control_ui = gateway.setdefault('controlUi', {})
    control_ui['allowedOrigins'] = _build_allowed_origins()
    control_ui.pop('allowInsecureAuth', None)
    control_ui.pop('dangerouslyDisableDeviceAuth', None)

    config_path.write_text(json.dumps(config, indent=2))


def _write_openclaw_docker_env(
    composition_path: Path,
    token: str,
) -> None:
    # The OpenClaw image runs as its built-in `node` user (UID 1000) and creates
    # state inside the bind-mounted config dir. The host dirs are created and
    # owned by the ubo-core process, so run the container under that same UID/GID.
    # This lets the container write to the mounts and keeps ubo-core able to
    # rewrite openclaw.json/.env without a privileged host-side chown. The image
    # pins HOME/OPENCLAW_HOME, so an arbitrary UID with no /etc/passwd entry is
    # fine.
    docker_env = (
        f'OPENCLAW_IMAGE={OPENCLAW_IMAGE_REF}\n'
        f'OPENCLAW_GATEWAY_TOKEN={token}\n'
        f'OPENCLAW_GATEWAY_PORT={OPENCLAW_GATEWAY_PORT}\n'
        f'OPENCLAW_BRIDGE_PORT={OPENCLAW_BRIDGE_PORT}\n'
        f'OPENCLAW_GATEWAY_BIND=lan\n'
        f'OPENCLAW_UID={os.getuid()}\n'
        f'OPENCLAW_GID={os.getgid()}\n'
        f'OPENCLAW_CONFIG_DIR={OPENCLAW_DATA_PATH / "config"}\n'
        f'OPENCLAW_WORKSPACE_DIR={OPENCLAW_DATA_PATH / "workspace"}\n'
        f'OPENCLAW_AUTH_PROFILE_SECRET_DIR='
        f'{OPENCLAW_DATA_PATH / "auth-profile-secrets"}\n'
        f'OPENCLAW_TZ={_detect_timezone()}\n'
    )
    (composition_path / '.env').write_text(docker_env)


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


def _dispatch_openclaw_notification(token: str) -> None:
    from ubo_app.store.main import store
    from ubo_app.store.services.notifications import (
        Importance,
        Notification,
        NotificationDisplayType,
        NotificationsAddAction,
    )

    store.dispatch(
        NotificationsAddAction(
            notification=Notification(
                id='docker:openclaw:gateway_token',
                title='OpenClaw installed',
                content=(
                    f'Dashboard: http://localhost:{OPENCLAW_GATEWAY_PORT}\n'
                    f'Token: {token}\n\n'
                    'The dashboard is reachable from this device only by '
                    'default. Use "Expose to LAN" in the OpenClaw menu to open '
                    'it to your local network, then use "Approve pairing" to '
                    'approve your browser.'
                ),
                importance=Importance.MEDIUM,
                icon='󰒍',
                display_type=NotificationDisplayType.STICKY,
                show_dismiss_action=True,
                dismiss_on_close=True,
            ),
        ),
    )


def _dispatch_openclaw_cancelled_notification(reason: str) -> None:
    from ubo_app.store.main import store
    from ubo_app.store.services.notifications import (
        Importance,
        Notification,
        NotificationsAddAction,
    )

    store.dispatch(
        NotificationsAddAction(
            notification=Notification(
                title='OpenClaw not installed',
                content=reason,
                importance=Importance.MEDIUM,
                icon='󰒍',
            ),
        ),
    )


# ---------------------------------------------------------------------------
# Prepare / reconfigure
# ---------------------------------------------------------------------------


async def prepare_openclaw() -> bool:
    """Prepare the OpenClaw composition: collect keys, render compose, write files."""
    try:
        composition_path = COMPOSITIONS_PATH / OPENCLAW_COMPOSITION_ID
        logger.info(
            'Preparing OpenClaw composition',
            extra={'composition_path': str(composition_path)},
        )

        was_configured = is_openclaw_configured()
        if not was_configured:
            resolved = await configure_openclaw()
            if resolved is None:
                _dispatch_openclaw_cancelled_notification(
                    'Installation was cancelled. Open OpenClaw again to retry. '
                    'You can install without any API keys and configure '
                    'providers later in the OpenClaw dashboard.',
                )
                return False
        else:
            resolved = None

        composition_path.mkdir(exist_ok=True, parents=True)
        # All three persistent bind-mount sources live under OPENCLAW_DATA_PATH
        # (outside COMPOSITIONS_PATH) and are owned by the ubo-core process.
        OPENCLAW_DATA_PATH.mkdir(exist_ok=True, parents=True)
        for name in ('config', 'workspace', 'auth-profile-secrets'):
            # 2.1 kept these in the composition directory; carry them over.
            legacy_path = composition_path / name
            if legacy_path.exists() and not (OPENCLAW_DATA_PATH / name).exists():
                legacy_path.rename(OPENCLAW_DATA_PATH / name)
            (OPENCLAW_DATA_PATH / name).mkdir(exist_ok=True)

        gateway_token = (
            secrets.read_secret(OPENCLAW_GATEWAY_TOKEN_SECRET)
            or _generate_gateway_token()
        )
        secrets.write_secret(
            key=OPENCLAW_GATEWAY_TOKEN_SECRET, value=gateway_token,
        )

        _write_openclaw_compose(composition_path)
        _write_openclaw_docker_env(composition_path, gateway_token)
        if resolved is not None:
            _write_openclaw_user_env(resolved)
        _ensure_openclaw_json_config()

        metadata = {
            'label': 'OpenClaw',
            'icon': '󰒍',
            'instructions': (
                'OpenClaw is installed and running!\n\n'
                f'Dashboard: http://{{{{hostname}}}}:{OPENCLAW_GATEWAY_PORT}\n\n'
                'Your gateway token is available from the OpenClaw menu → '
                '"Show gateway token". On first connection from a new browser, '
                'use "Approve pairing" in the OpenClaw menu.\n\n'
                'For security the dashboard is reachable from this device only '
                '(loopback) by default. Use "Expose to LAN" in the OpenClaw '
                'menu to open it to your local network.'
            ),
            'compose_id': OPENCLAW_COMPOSITION_ID,
        }
        (composition_path / 'metadata.json').write_text(json.dumps(metadata))

        if not was_configured:
            _dispatch_openclaw_notification(gateway_token)
    except Exception:
        logger.exception('Failed to prepare OpenClaw')
        return False
    else:
        return True


async def reconfigure_openclaw() -> bool:
    """Re-prompt for keys and rewrite ``config/.env`` only."""
    resolved = await configure_openclaw()
    if resolved is None:
        return False
    _write_openclaw_user_env(resolved)
    return True


def read_openclaw_token() -> str | None:
    """Return the stored gateway token, if any."""
    return secrets.read_secret(OPENCLAW_GATEWAY_TOKEN_SECRET)


def regenerate_openclaw_token() -> str:
    """Mint a fresh gateway token and update the compose ``.env``."""
    token = _generate_gateway_token()
    secrets.write_secret(key=OPENCLAW_GATEWAY_TOKEN_SECRET, value=token)
    env_path = COMPOSITIONS_PATH / OPENCLAW_COMPOSITION_ID / '.env'
    if env_path.exists():
        lines = env_path.read_text().splitlines()
        replaced = False
        for index, line in enumerate(lines):
            if line.startswith('OPENCLAW_GATEWAY_TOKEN='):
                lines[index] = f'OPENCLAW_GATEWAY_TOKEN={token}'
                replaced = True
                break
        if not replaced:
            lines.append(f'OPENCLAW_GATEWAY_TOKEN={token}')
        env_path.write_text('\n'.join(lines) + '\n')
    return token


# ---------------------------------------------------------------------------
# CLI helpers (device pairing)
# ---------------------------------------------------------------------------


_OPENCLAW_UUID_RE = re.compile(
    r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b',
    re.IGNORECASE,
)


async def _run_openclaw_cli(*args: str) -> tuple[int, str]:
    composition_path = COMPOSITIONS_PATH / OPENCLAW_COMPOSITION_ID
    if not composition_path.exists():
        return 1, 'OpenClaw is not installed.'
    process = await asyncio.subprocess.create_subprocess_exec(
        'docker',
        'compose',
        'run',
        '--rm',
        '-T',
        'openclaw-cli',
        *args,
        cwd=composition_path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout_bytes, _ = await process.communicate()
    return process.returncode or 0, stdout_bytes.decode('utf-8', errors='replace')


async def approve_openclaw_pairings() -> tuple[int, str]:
    """Approve every pending OpenClaw device-pair request."""
    code, output = await _run_openclaw_cli('devices', 'list')
    if code != 0:
        return 0, f'Failed to list devices:\n{output.strip()[:500]}'

    pending = _OPENCLAW_UUID_RE.findall(output)
    if not pending:
        return 0, (
            'No pending pairing requests. Open the OpenClaw dashboard and '
            'click Connect to create one, then try again.'
        )

    approved: list[str] = []
    failures: list[str] = []
    for uuid in pending:
        approve_code, approve_output = await _run_openclaw_cli(
            'devices', 'approve', uuid,
        )
        if approve_code == 0:
            approved.append(uuid)
        else:
            failures.append(f'{uuid[:8]}…: {approve_output.strip()[:120]}')

    if failures and not approved:
        return 0, 'All approvals failed:\n' + '\n'.join(failures)
    if failures:
        return len(approved), (
            f'Approved {len(approved)} device(s), '
            f'{len(failures)} failed:\n'
            + '\n'.join(failures)
            + '\n\nRefresh the dashboard to continue.'
        )
    return len(approved), (
        f'Approved {len(approved)} device(s). Refresh your dashboard to continue.'
    )


# ---------------------------------------------------------------------------
# Menu hook
# ---------------------------------------------------------------------------


def _menu_actions(
    menu_id: str,
    items: list[MenuItemData],
    action_ids: dict[str, list[str]],
) -> None:
    """Add OpenClaw-specific menu items."""
    from ubo_app.store.main import store
    from ubo_app.store.services.docker import (
        DockerImageRunAction,
    )
    from ubo_app.store.services.notifications import (
        Importance,
        Notification,
        NotificationsAddAction,
    )

    reconfigure_id = 'docker:reconfigure:openclaw'
    action_ids[menu_id].append(reconfigure_id)
    register_action(
        reconfigure_id,
        lambda: create_task(reconfigure_openclaw()),
    )
    items.append(
        MenuItemData(
            key='reconfigure',
            label='Reconfigure',
            icon='󰒓',
            action_id=reconfigure_id,
        ),
    )

    show_token_id = 'docker:openclaw:show_token'  # noqa: S105
    action_ids[menu_id].append(show_token_id)

    def _show_token() -> None:
        token = read_openclaw_token()
        if not token:
            store.dispatch(
                NotificationsAddAction(
                    notification=Notification(
                        title='OpenClaw gateway token',
                        content='No token is stored yet. Install OpenClaw first.',
                        icon='󰍛',
                        importance=Importance.LOW,
                    ),
                ),
            )
            return

        def _regenerate() -> None:
            new_token = regenerate_openclaw_token()
            store.dispatch(
                DockerImageRunAction(image='openclaw'),
                NotificationsAddAction(
                    notification=Notification(
                        title='OpenClaw token regenerated',
                        content=f'New token: {new_token}',
                        icon='󰒍',
                        importance=Importance.MEDIUM,
                    ),
                ),
            )

        store.dispatch(
            NotificationsAddAction(
                notification=Notification(
                    id='docker:openclaw:show_token',
                    title='OpenClaw gateway token',
                    content=f'Token: {token}',
                    icon='󰒍',
                    importance=Importance.MEDIUM,
                    extra_information=ReadableInformation(
                        text='Use this token to authenticate when visiting '
                        'the OpenClaw dashboard. Regenerating invalidates the '
                        'old token and restarts the composition.',
                    ),
                    actions=[
                        create_notification_action(
                            action=_regenerate,
                            icon='󰑐',
                            label='Regenerate',
                        ),
                    ],
                ),
            ),
        )

    register_action(show_token_id, _show_token)
    items.append(
        MenuItemData(
            key='show_token',
            label='Show gateway token',
            icon='󰌋',
            action_id=show_token_id,
        ),
    )

    approve_id = 'docker:openclaw:approve_pairing'
    action_ids[menu_id].append(approve_id)

    def _approve() -> None:
        async def _do() -> None:
            _, message = await approve_openclaw_pairings()
            store.dispatch(
                NotificationsAddAction(
                    notification=Notification(
                        title='OpenClaw pairing',
                        content=message,
                        icon='󰒍',
                        importance=Importance.MEDIUM,
                    ),
                ),
            )

        create_task(_do())

    register_action(approve_id, _approve)
    items.append(
        MenuItemData(
            key='approve_pairing',
            label='Approve pairing',
            icon='󰔂',
            action_id=approve_id,
        ),
    )


# ---------------------------------------------------------------------------
# Entry
# ---------------------------------------------------------------------------

ENTRY = ContainerEntry(
    id=OPENCLAW_COMPOSITION_ID,
    label='OpenClaw',
    icon='󰒍',
    path='openclaw/openclaw:latest',
    registry='ghcr.io',
    prepare=prepare_openclaw,
    is_composition=True,
    keeps_data_on_delete=True,
    category='AI Agents',
    # Token-gated, but expose to the LAN only when the user opts in.
    supports_lan_toggle=True,
    ports={
        f'{OPENCLAW_GATEWAY_PORT}/tcp': OPENCLAW_GATEWAY_PORT,
        f'{OPENCLAW_BRIDGE_PORT}/tcp': OPENCLAW_BRIDGE_PORT,
    },
    secret_keys=(OPENCLAW_GATEWAY_TOKEN_SECRET,),
    menu_actions=_menu_actions,
)
