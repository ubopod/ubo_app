"""Docker composition management."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from dataclasses import replace
from typing import TYPE_CHECKING

from apps import IMAGES, PREDEFINED_IMAGE_IDS
from apps._port_binding import apply_compose_port_binding
from apps._registry import RETAINED_COMPOSE_NAME
from apps.home_assistant import HOME_ASSISTANT_COMPOSITION_ID
from calculate_progress import (
    LayerProgressTracker,
    ServiceTrackers,
    calculate_composition_progress,
)
from compose_ps import failing_services, has_running, parse_compose_ps
from docker_app import prepare_app

from ubo_app.colors import DANGER_COLOR
from ubo_app.constants import CONFIG_PATH
from ubo_app.logger import logger
from ubo_app.store.core.types import DeregisterRegularAppAction
from ubo_app.store.main import store
from ubo_app.store.services.docker import (
    DockerImageFetchCompositionEvent,
    DockerImageReleaseCompositionEvent,
    DockerImageRemoveCompositionEvent,
    DockerImageReportExitAction,
    DockerImageRunCompositionEvent,
    DockerImageSetStatusAction,
    DockerImageStopCompositionEvent,
    DockerItemStatus,
)
from ubo_app.store.services.notifications import (
    Chime,
    Notification,
    NotificationDisplayType,
    NotificationsAddAction,
)
from ubo_app.utils import IS_RPI, secrets
from ubo_app.utils.async_ import create_task
from ubo_app.utils.log_process import log_async_process
from ubo_app.utils.server import send_command

if TYPE_CHECKING:
    from apps._registry import ContainerEntry

    from ubo_app.store.services.docker import DockerState

COMPOSITIONS_PATH = CONFIG_PATH / 'docker_compositions'
DOCKER_COMPOSITION_FETCH_PROGRESS_NOTIFICATION_ID = (
    'docker:composition_fetch_progress:{}'
)


def _create_composition_fetch_notification(
    composition_id: str,
    label: str,
    content: str,
    progress: float | None = 0,
) -> Notification:
    """Create a fetch progress notification for a composition."""
    return Notification(
        id=DOCKER_COMPOSITION_FETCH_PROGRESS_NOTIFICATION_ID.format(composition_id),
        title=label,
        content=content,
        display_type=NotificationDisplayType.BACKGROUND,
        icon='󰡨',
        show_dismiss_action=False,
        progress=progress,
    )


async def stop_composition(event: DockerImageStopCompositionEvent) -> None:
    """Stop the composition."""
    id = event.image

    store.dispatch(
        DockerImageSetStatusAction(image=id, status=DockerItemStatus.PROCESSING),
    )
    stop_process = await asyncio.subprocess.create_subprocess_exec(
        'docker',
        'compose',
        'stop',
        cwd=COMPOSITIONS_PATH / id,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await stop_process.communicate()
    store.dispatch(
        await log_async_process(
            stop_process,
            title='Docker Composition Error',
            message='Failed to stop composition.',
            stdout=stdout,
            stderr=stderr,
        ),
    )
    await check_composition(id=id)


def _apply_composition_port_binding(id: str, *, expose_to_lan: bool) -> None:
    """Rewrite an opt-in composition's compose ports for the current binding.

    Only apps that opt into the toggle are touched, so user-imported
    compositions keep whatever bindings they declared.
    """
    entry = IMAGES.get(id)
    if entry is None or not entry.supports_lan_toggle:
        return
    compose_path = COMPOSITIONS_PATH / id / 'docker-compose.yml'
    if not compose_path.exists():
        return
    text = compose_path.read_text()
    patched = apply_compose_port_binding(text, expose_to_lan=expose_to_lan)
    if patched != text:
        compose_path.write_text(patched)


async def _apply_composition_lan_config(id: str, *, expose_to_lan: bool) -> None:
    """Run an app's LAN-config hook, if any (e.g. OpenClaw device auth)."""
    entry = IMAGES.get(id)
    if entry is None or entry.apply_lan_config is None:
        return
    result = entry.apply_lan_config(expose_to_lan)
    if result is not None:
        await result


@store.with_state(lambda state: state.docker.service.expose_to_lan)
async def run_composition(
    expose_to_lan: dict[str, bool],
    event: DockerImageRunCompositionEvent,
) -> None:
    """Run the composition."""
    id = event.image

    # Re-render the compose file from current intent *before* `up`. The compose
    # file is a derived artifact (Zigbee device mapping, network mode, etc. are read
    # from store/persistent state at render time), and `up -d` only re-reads the
    # file on (re)create — so the render must happen here, not just at pull time.
    # No-op for entries without a `prepare` hook. Port binding runs afterwards
    # because it mutates the freshly rendered file.
    if not await prepare_app(IMAGES[id]):
        store.dispatch(
            DockerImageSetStatusAction(image=id, status=DockerItemStatus.ERROR),
        )
        return

    _apply_composition_port_binding(
        id,
        expose_to_lan=expose_to_lan.get(id, False),
    )
    await _apply_composition_lan_config(
        id,
        expose_to_lan=expose_to_lan.get(id, False),
    )

    store.dispatch(
        DockerImageSetStatusAction(image=id, status=DockerItemStatus.PROCESSING),
    )
    run_process = await asyncio.subprocess.create_subprocess_exec(
        'docker',
        'compose',
        'up',
        '-d',
        '--remove-orphans',
        cwd=COMPOSITIONS_PATH / id,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await run_process.communicate()
    store.dispatch(
        await log_async_process(
            run_process,
            title='Docker Composition Error',
            message='Failed to run composition.',
            stdout=stdout,
            stderr=stderr,
        ),
    )
    await check_composition(id=id)


async def _run_cleanup_hook(id: str) -> None:
    """Run an app's cleanup hook, if any, tolerating its failure."""
    cleanup = IMAGES[id].cleanup
    if cleanup is None:
        return
    try:
        result = cleanup()
        if result is not None:
            await result
    except Exception:
        logger.exception(
            'Composition cleanup hook failed',
            extra={'composition_id': id},
        )


async def _remove_composition_files(id: str, *, keep_data: bool) -> None:
    """Remove the composition's directory, or just disable it to keep its data."""
    composition_path = COMPOSITIONS_PATH / id
    compose_file = composition_path / 'docker-compose.yml'
    # On Pi: use system manager with elevated privileges
    # (Docker creates root-owned directories)
    # On Mac/dev: use shutil.rmtree (no elevated privileges needed)
    try:
        if keep_data:
            if compose_file.exists():
                compose_file.rename(composition_path / RETAINED_COMPOSE_NAME)
        elif IS_RPI:
            await send_command(
                'docker',
                'composition_delete',
                str(composition_path),
            )
        # Development environment - use shutil directly
        elif composition_path.exists():
            shutil.rmtree(composition_path)
    except Exception:
        logger.exception(
            'Failed to remove composition directory',
            extra={'composition_id': id},
        )


async def remove_composition(event: DockerImageRemoveCompositionEvent) -> None:
    """Remove the composition."""
    id = event.image
    logger.info('Removing composition', extra={'composition_id': id})

    store.dispatch(
        DockerImageSetStatusAction(image=id, status=DockerItemStatus.PROCESSING),
    )

    # Tear down containers and volumes before removing the directory.
    # The `-v` flag removes named volumes (e.g. postgres data) so that
    # a fresh install doesn't reuse stale credentials/data. An app whose data
    # is in there keeps its volumes, credentials and directory instead.
    data_in_composition = id in IMAGES and IMAGES[id].data_in_composition
    composition_path = COMPOSITIONS_PATH / id
    if composition_path.exists():
        try:
            down_process = await asyncio.subprocess.create_subprocess_exec(
                'docker',
                'compose',
                'down',
                *([] if data_in_composition else ['-v']),
                cwd=composition_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await down_process.communicate()
            store.dispatch(
                await log_async_process(
                    down_process,
                    title='Docker Composition Error',
                    message='Failed to tear down composition.',
                    stdout=stdout,
                    stderr=stderr,
                ),
            )
        except OSError:
            logger.exception(
                'Failed to run docker compose down',
                extra={'composition_id': id},
            )

    await _remove_composition_files(id, keep_data=data_in_composition)

    # Run app-specific cleanup, then clear stored secrets for this composition
    if id in IMAGES:
        await _run_cleanup_hook(id)
        if not data_in_composition:
            for key in IMAGES[id].secret_keys:
                secrets.clear_secret(key)

    # For predefined compositions (immich, n8n, etc.), keep them in the menu
    # as re-installable. Only fully remove dynamically-loaded compositions.
    if id in PREDEFINED_IMAGE_IDS:
        store.dispatch(
            DockerImageSetStatusAction(
                image=id,
                status=DockerItemStatus.NOT_AVAILABLE,
            ),
        )
        logger.info(
            'Reset predefined composition to NOT_AVAILABLE',
            extra={'composition_id': id},
        )
    elif id in IMAGES:
        del IMAGES[id]
        logger.info('Removed composition from IMAGES', extra={'composition_id': id})

        # Remove from menu
        store.dispatch(
            DeregisterRegularAppAction(
                key=id,
            ),
        )


async def get_composition_label(composition_id: str) -> str:
    """Get the label for a composition from metadata."""
    try:
        # Try to read from metadata.json
        metadata_path = COMPOSITIONS_PATH / composition_id / 'metadata.json'
        if metadata_path.exists():
            with metadata_path.open() as f:
                metadata = json.load(f)
                return metadata.get('label', composition_id)
    except Exception:
        logger.exception(
            'Failed to read metadata.json',
            extra={'composition_id': composition_id},
        )

    # Fallback to composition_id
    return composition_id.replace('_', ' ').title()


async def _get_composition_image_count(composition_id: str) -> int:
    """Get the number of images in a composition."""
    logger.debug(
        'Starting composition image count',
        extra={
            'composition_id': composition_id,
            'path': COMPOSITIONS_PATH / composition_id,
        },
    )
    try:
        config_process = await asyncio.subprocess.create_subprocess_exec(
            'docker',
            'compose',
            'config',
            '--images',
            cwd=COMPOSITIONS_PATH / composition_id,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        logger.info('Process created, waiting for output',
                    extra={'composition_id': composition_id})
        stdout, stderr = await config_process.communicate()
        logger.info(
            'Got process output',
            extra={
                'composition_id': composition_id,
                'stdout': stdout.decode(),
                'stderr': stderr.decode(),
                'returncode': config_process.returncode,
            },
        )
        image_list = [img for img in stdout.decode().strip().split('\n') if img]
        logger.info(
            'Got composition image list',
            extra={'composition_id': composition_id, 'image_list': image_list},
        )
        return len(image_list)
    except (OSError, ValueError) as e:
        logger.exception(
            'Failed to get composition image count',
            extra={'composition_id': composition_id, 'error': str(e)},
        )
        return 0

def _process_layer_line(
    layer_match: re.Match[str],
    current_service: str | None,
    service_trackers: ServiceTrackers,
) -> None:
    """Process a layer progress line from docker compose output.

    Args:
        layer_match: Regex match object for layer line
        current_service: Name of the current service being processed
        service_trackers: Dict mapping service names to their trackers

    """
    if not current_service:
        return

    layer_id = layer_match.group(1)
    rest_of_line = layer_match.group(2)

    # Check if there's bracketed progress info
    bracket_match = re.search(r'\[(.+?)\]\s*(.+)$', rest_of_line)
    if bracket_match:
        # Format: "status [progress bar] size_info"  # noqa: ERA001
        # Extract status (everything before bracket)
        status = rest_of_line[:rest_of_line.index('[')].strip()
        progress = bracket_match.group(2).strip()  # Size info after bracket
    else:
        # No brackets, entire rest is status
        status = rest_of_line.strip()
        progress = ''

    if current_service in service_trackers:
        service_trackers[current_service].update_layer(
            layer_id,
            status,
            progress,
        )
        logger.debug(
            'Layer update',
            extra={
                'service': current_service,
                'layer': layer_id,
                'status': status,
                'progress': progress,
            },
        )


def _process_service_line(
    service_match: re.Match[str],
    service_trackers: ServiceTrackers,
    completed_services: set[str],
) -> str | None:
    """Process a service-level status line from docker compose output.

    Args:
        service_match: Regex match object for service line
        service_trackers: Dict mapping service names to their trackers
        completed_services: Set to track which services have completed

    Returns:
        The service name if it's currently pulling, None otherwise

    """
    service_name = service_match.group(1)
    status = service_match.group(2)

    # Track which service we're currently processing
    if 'Pulling' in status:
        if service_name not in service_trackers:
            service_trackers[service_name] = LayerProgressTracker(service_name)
        logger.info(
            'Service pulling started',
            extra={'service_name': service_name},
        )
        return service_name

    # Mark service as complete
    if 'Pulled' in status or 'Already exists' in status:
        completed_services.add(service_name)
        # Mark all layers of this service as complete
        if service_name in service_trackers:
            service_trackers[service_name].mark_all_complete()
        logger.info('Service completed', extra={
            'service_name': service_name,
            'status': status,
            'total_completed': len(completed_services),
        })

    return None


async def _stream_pull_output(
    process: asyncio.subprocess.Process,
    service_trackers: ServiceTrackers,
    completed_services: set[str],
) -> None:
    """Stream docker compose pull output and track service progress.

    Args:
        process: The subprocess running docker compose pull
        service_trackers: Dict mapping service names to their LayerProgressTracker
        completed_services: Set to track which services have completed

    """
    if not process.stdout:
        return

    current_service = None

    while True:
        line_bytes = await process.stdout.readline()
        if not line_bytes:
            break

        line = line_bytes.decode('utf-8', errors='ignore').strip()
        if not line:
            continue

        logger.debug('Got line', extra={'line': line})

        # Docker Compose outputs two types of lines:
        # 1. Service-level: "service-name Pulling" or "service-name Pulled"
        # 2. Layer-level: "hash-id status [progress]" (12-char hex hash)

        # Check if this is a layer hash line (12-character hex at start)
        # Format examples:
        # "22f7f53393bf Already exists"
        # "9a80f9a05524 Download complete"
        # "6f22bf4a69c6 Downloading [==> ] 1.5MB/10MB" # noqa: ERA001
        layer_match = re.match(r'^([a-f0-9]{12})\s+(.+)$', line)
        if layer_match:
            _process_layer_line(layer_match, current_service, service_trackers)
        else:
            # Service-level status line
            service_match = re.match(r'^([\w-]+)\s+(.+)', line)
            if service_match:
                new_service = _process_service_line(
                    service_match,
                    service_trackers,
                    completed_services,
                )
                if new_service:
                    current_service = new_service


async def _handle_pull_success(
    base_notification: Notification,
    *,
    previous_ids: set[str],
    current_ids: set[str],
) -> None:
    """Report a successful pull, saying whether it changed anything."""
    if previous_ids - current_ids:
        content = 'Updated to the latest version'
    elif previous_ids == current_ids:
        content = 'Already up to date'
    else:
        # Images were only added: a first install.
        content = 'All images pulled!'
    store.dispatch(
        NotificationsAddAction(
            notification=replace(
                base_notification,
                content=content,
                progress=1.0,
                display_type=NotificationDisplayType.FLASH,
                show_dismiss_action=True,
                dismiss_on_close=True,
                chime=Chime.DONE,
            ),
        ),
    )


async def _handle_pull_error(
    base_notification: Notification,
    process: asyncio.subprocess.Process | None = None,
) -> None:
    """Handle composition pull error."""
    notification_action = NotificationsAddAction(
        notification=replace(
            base_notification,
            content='Pull failed',
            color=DANGER_COLOR,
            display_type=NotificationDisplayType.FLASH,
            dismiss_on_close=True,
            chime=Chime.FAILURE,
            show_dismiss_action=True,
            progress=None,
        ),
    )

    if process:
        store.dispatch(
            notification_action,
            await log_async_process(
                process,
                title='Docker Composition Error',
                message='Failed to pull composition images.',
            ),
        )
    else:
        store.dispatch(notification_action)


@store.with_state(lambda state: state.docker)
def _is_home_assistant_bus_up(docker_state: DockerState) -> bool:
    """Whether the bundled MQTT broker's host (Home Assistant) is running."""
    home_assistant = getattr(docker_state, HOME_ASSISTANT_COMPOSITION_ID, None)
    return home_assistant is not None and home_assistant.status in (
        DockerItemStatus.STARTING,
        DockerItemStatus.RUNNING,
    )


def _warn_if_mqtt_bus_down(container: ContainerEntry) -> None:
    """Warn (but don't block) when an MQTT add-on installs while HA is down.

    Bundling Mosquitto in the Home Assistant stack makes HA a hard dependency
    of every MQTT add-on. The policy is warn + accept: notify the user, then
    proceed with the install regardless.
    """
    if not container.requires_mqtt or _is_home_assistant_bus_up():
        return
    store.dispatch(
        NotificationsAddAction(
            notification=Notification(
                title=container.label,
                content=(
                    'This add-on uses the MQTT broker bundled with Home '
                    'Assistant. Start Home Assistant for messaging to work.'
                ),
                display_type=NotificationDisplayType.FLASH,
                icon='󰍡',
            ),
        ),
    )


async def _docker_output(id: str, *args: str) -> str:
    """Run a docker command in the composition's directory, returning stdout."""
    process = await asyncio.subprocess.create_subprocess_exec(
        'docker',
        *args,
        cwd=COMPOSITIONS_PATH / id,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    stdout, _ = await process.communicate()
    return stdout.decode('utf-8', errors='replace')


async def _is_composition_running(id: str) -> bool:
    """Ask docker whether any container of the composition is up."""
    return has_running(
        parse_compose_ps(
            await _docker_output(id, 'compose', 'ps', '-a', '--format', 'json'),
        ),
    )


async def _composition_image_ids(id: str) -> set[str]:
    """Get the ids of the composition's images that are on the device."""
    names = (await _docker_output(id, 'compose', 'config', '--images')).split()
    if not names:
        return set()
    ids = await _docker_output(id, 'image', 'inspect', '--format', '{{.Id}}', *names)
    return set(ids.split())


async def _remove_replaced_images(id: str, replaced_ids: set[str]) -> None:
    """Remove the images an update replaced, sparing any still in use."""
    for image_id in replaced_ids:
        tags = await _docker_output(
            id, 'image', 'inspect', '--format', '{{len .RepoTags}}', image_id,
        )
        # A tag means something else refers to it. Without `--force`, docker
        # itself refuses to remove an image that a container uses.
        if tags.strip() == '0':
            await _docker_output(id, 'image', 'rm', image_id)


async def pull_composition(event: DockerImageFetchCompositionEvent) -> None:
    """Pull the composition images with progress tracking.

    Serves both the first install and "Update": if the app is up once the pull
    has finished, it is re-run so its containers move to the new images. The
    images it replaced are then removed.
    """
    id = event.image
    container = IMAGES[id]

    _warn_if_mqtt_bus_down(container)

    logger.info('About to call prepare_app', extra={'image': id})
    # Prepare the composition (download files, generate credentials, update metadata)
    if not await prepare_app(container):
        logger.error('prepare_app returned False, exiting', extra={'image': id})
        # A failed update leaves the installed app as it was.
        await check_composition(id=id)
        return

    composition_label = await get_composition_label(id)
    total_images = await _get_composition_image_count(id)

    # Create base notification
    base_notification = _create_composition_fetch_notification(
        id,
        composition_label,
        f'Pulling {total_images} image{"s" if total_images != 1 else ""}...',
    )

    # Dispatch initial status and notification
    store.dispatch(
        DockerImageSetStatusAction(image=id, status=DockerItemStatus.FETCHING),
        NotificationsAddAction(notification=base_notification),
    )

    # Track service progress
    service_trackers: ServiceTrackers = {}
    completed_services: set[str] = set()
    update_interval = 1.0

    try:
        previous_image_ids = await _composition_image_ids(id)
        run_process = await asyncio.subprocess.create_subprocess_exec(
            'docker',
            'compose',
            'pull',
            cwd=COMPOSITIONS_PATH / id,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )

        # Stream output and track progress in background
        stream_task = asyncio.create_task(
            _stream_pull_output(run_process, service_trackers, completed_services),
        )

        # Update progress periodically while streaming
        while not stream_task.done():
            # Wait up to update_interval or until streaming completes
            done, _ = await asyncio.wait(
                [stream_task],
                timeout=update_interval,
            )

            # Update progress if task is still running
            if not done:
                progress = calculate_composition_progress(
                    service_trackers,
                    completed_services,
                    total_images,
                )
                # Count completed services
                completed = len(completed_services)
                store.dispatch(
                    NotificationsAddAction(
                        notification=replace(
                            base_notification,
                            content=(
                                f'Pulling images... ({completed}/'
                                f'{total_images if total_images > 0 else "?"}'
                            ),
                            progress=progress,
                        ),
                    ),
                )

        # Ensure streaming task completes
        await stream_task
        await run_process.wait()

        if run_process.returncode != 0:
            await _handle_pull_error(base_notification, run_process)
        else:
            current_image_ids = await _composition_image_ids(id)
            # Checked after the pull, not before: the user may have stopped or
            # deleted the app while it was downloading.
            if await _is_composition_running(id):
                await run_composition(DockerImageRunCompositionEvent(image=id))
            await _handle_pull_success(
                base_notification,
                previous_ids=previous_image_ids,
                current_ids=current_image_ids,
            )
            await _remove_replaced_images(id, previous_image_ids - current_image_ids)

    except (OSError, ValueError) as e:
        logger.exception(
            'Failed to pull composition',
            extra={'composition_id': id, 'error': str(e)},
        )
        await _handle_pull_error(base_notification)

    finally:
        # Clean up progress trackers to prevent memory leak
        # Each tracker contains layer dictionaries that can grow large
        service_trackers.clear()
        completed_services.clear()
        logger.debug(
            'Cleaned up progress trackers',
            extra={'composition_id': id},
        )
        await check_composition(id=id)


async def _release_composition(id: str) -> None:
    store.dispatch(
        DockerImageSetStatusAction(image=id, status=DockerItemStatus.PROCESSING),
    )
    check_process = await asyncio.subprocess.create_subprocess_exec(
        'docker',
        'compose',
        'down',
        cwd=COMPOSITIONS_PATH / id,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await check_process.communicate()
    store.dispatch(
        await log_async_process(
            check_process,
            title='Docker Composition Error',
            message='Failed to release resources.',
            stdout=stdout,
            stderr=stderr,
        ),
    )
    await check_composition(id=id)


def release_composition(event: DockerImageReleaseCompositionEvent) -> None:
    """Release resources of composition."""
    id = event.image
    create_task(_release_composition(id))


def _report_failing(id: str, names: tuple[str, ...]) -> None:
    """Publish which services are failing — including none of them.

    Always dispatched, on every path out of ``check_composition``. A record that
    is only ever *set* outlives what it describes: releasing a stack removes its
    containers and deleting one removes its directory, so a later check has
    nothing left to inspect and could never retract a stale name on its own.
    """
    store.dispatch(
        DockerImageReportExitAction(
            image=id,
            restart_count=0,
            failing_services=names,
        ),
    )


async def check_composition(*, id: str) -> None:
    """Check the status of the composition."""
    # The compose file, not the directory: a deleted app that keeps its data
    # still has the directory.
    composition_path = COMPOSITIONS_PATH / id
    if not (composition_path / 'docker-compose.yml').exists():
        _report_failing(id, ())
        store.dispatch(
            DockerImageSetStatusAction(image=id, status=DockerItemStatus.NOT_AVAILABLE),
        )
        return

    # One `ps` covering every container, reporting per-service state rather
    # than bare ids. `--quiet` twice told us only whether *something* existed,
    # so a stack with one healthy container and four crash-looping ones read as
    # running. `-a` is required: a service between restart-backoff attempts is
    # absent from the default listing.
    ps = await asyncio.subprocess.create_subprocess_exec(
        'docker',
        'compose',
        'ps',
        '-a',
        '--format',
        'json',
        cwd=composition_path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    # Get required images from compose file
    config = await asyncio.subprocess.create_subprocess_exec(
        'docker',
        'compose',
        'config',
        '--images',
        cwd=composition_path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    await asyncio.gather(
        ps.wait(),
        config.wait(),
        return_exceptions=True,
    )

    store.dispatch(
        *await asyncio.gather(
            log_async_process(
                ps,
                title='Docker Composition Error',
                message='Failed to check containers.',
            ),
            log_async_process(
                config,
                title='Docker Composition Error',
                message='Failed to check composition config.',
            ),
        ),
    )

    ps_output = await ps.stdout.read() if ps.stdout else b''
    services = parse_compose_ps(ps_output.decode('utf-8', errors='replace'))

    # Before the branch, so the no-containers case below clears it too — that is
    # the state a released stack lands in.
    _report_failing(id, failing_services(services))

    if services:
        store.dispatch(
            DockerImageSetStatusAction(
                image=id,
                status=DockerItemStatus.STARTING
                if has_running(services)
                else DockerItemStatus.CREATED,
            ),
        )
        return

    # Check if images are pulled
    config_output = await config.stdout.read() if config.stdout else b''
    if config_output:
        image_names = config_output.decode().strip().split('\n')
        all_exist = True
        for image_name in image_names:
            if not image_name:
                continue
            inspect = await asyncio.subprocess.create_subprocess_exec(
                'docker',
                'image',
                'inspect',
                image_name,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await inspect.wait()
            if inspect.returncode != 0:
                all_exist = False
                break

        status = DockerItemStatus.AVAILABLE if \
                all_exist else DockerItemStatus.NOT_AVAILABLE
        store.dispatch(DockerImageSetStatusAction(image=id, status=status))
    else:
        store.dispatch(
            DockerImageSetStatusAction(image=id, status=DockerItemStatus.NOT_AVAILABLE),
        )
