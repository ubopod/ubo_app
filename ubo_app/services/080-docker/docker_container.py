"""Docker container management."""

from __future__ import annotations

import contextlib
import datetime
import ipaddress
import itertools
import threading
import time
from inspect import isawaitable
from typing import TYPE_CHECKING, cast, overload

import docker
import docker.errors
from apps import IMAGES
from apps._port_binding import loopback_ports
from docker.models.containers import Container
from docker.models.images import Image
from redux import FinishEvent

from ubo_app.logger import logger
from ubo_app.store.main import store
from ubo_app.store.services.docker import (
    DockerImageRemoveContainerEvent,
    DockerImageReportExitAction,
    DockerImageRunContainerEvent,
    DockerImageSetDockerIdAction,
    DockerImageSetStatusAction,
    DockerImageStopContainerEvent,
    DockerItemStatus,
    DockerState,
)
from ubo_app.store.services.notifications import (
    Importance,
    Notification,
    NotificationsAddAction,
)
from ubo_app.utils.async_ import to_thread

# Track which event monitors are already running to prevent duplicates
_active_monitors: set[str] = set()

# Per-image callbacks invoked when that image's container emits a ``start``
# event. Lets a service react to "its container started" without polling status.
_container_start_hooks: dict[str, Callable[[], None]] = {}


def register_container_start_hook(image_id: str, hook: Callable[[], None]) -> None:
    """Register a callback fired when ``image_id``'s container starts."""
    _container_start_hooks[image_id] = hook


def start_event_monitor(image_id: str) -> None:
    """Bootstrap the long-lived docker event monitor for an image (idempotent)."""
    if image_id in _active_monitors:
        return
    _active_monitors.add(image_id)
    logger.debug('Starting event monitor', extra={'image_id': image_id})

    @store.autorun(lambda state: getattr(state.docker, image_id).docker_id)
    def get_docker_id(docker_id: str) -> str:
        return docker_id

    thread = threading.Thread(
        target=_monitor_events,
        kwargs={
            'image_id': image_id,
            'get_docker_id': get_docker_id,
        },
        name=f'docker-monitor:{image_id}',
        daemon=True,
    )
    thread.start()


if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


def _image_ref_matches(ref: str | None, image_path: str) -> bool:
    """Return True if a docker image reference matches an app's registry-stripped path.

    Docker drops the default ``docker.io/`` registry prefix from local
    references, so we match on the registry-stripped path with an optional
    registry prefix (e.g. ``docker.io/path`` or ``ghcr.io/path``).
    """
    return bool(ref) and (ref == image_path or ref.endswith(f'/{image_path}'))


def find_container(client: docker.DockerClient, *, image_path: str) -> Container | None:
    """Find a container by image path (without registry).

    Args:
        client: Docker client instance.
        image_path: Image path without registry (e.g., 'homebridge/homebridge:latest').

    """
    for container in client.containers.list(all=True):
        if not isinstance(container, Container):
            continue

        with contextlib.suppress(docker.errors.DockerException):
            container_image = container.image
            if isinstance(container_image, Image):
                # Check if any tag matches exactly or ends with the image path
                # (to handle registry prefixes like docker.io/path or ghcr.io/path)
                for tag in container_image.tags:
                    if _image_ref_matches(tag, image_path):
                        return container

    return None


def _container_bind_mounts_stale(container: Container, image_id: str) -> bool:
    """Return True if a container's bind mounts differ from the app's desired.

    TRANSITIONAL MIGRATION — safe to deprecate/remove once every device has been
    updated past this version. Older software rendered some app configs (notably
    Envoy's) *inside* the versioned install tree and bind-mounted that path; after
    an update that path is chmod'd 0700 (unreadable to the container's non-root
    user) and moves to a new version dir, so the reused container stays bound to a
    stale, unreadable config and crash-loops. Comparing the container's actual
    bind sources to the app's currently-declared ``volumes`` lets us detect such
    pre-migration containers and recreate them against the stable ``CONFIG_PATH``
    mount. Once no device runs the old layout this always returns False.
    """
    desired = IMAGES[image_id].volumes or []
    if not desired:
        return False
    desired_sources = {spec.split(':', 1)[0] for spec in desired}
    # ``containers.list()`` returns summary attrs without HostConfig.Binds, so
    # reload to get the full inspect payload before comparing.
    with contextlib.suppress(docker.errors.DockerException):
        container.reload()
    binds = ((container.attrs or {}).get('HostConfig') or {}).get('Binds') or []
    actual_sources = {spec.split(':', 1)[0] for spec in binds}
    return desired_sources != actual_sources


@overload
async def _process_str(
    value: str
    | Callable[[], str | Awaitable[str]]
    | Awaitable[str],
) -> str: ...
@overload
async def _process_str(
    value: str
    | Callable[[], str | Awaitable[str | None] | None]
    | Awaitable[str | None]
    | None,
) -> str | None: ...
@overload
async def _process_str(
    value: str
    | list[str]
    | Callable[[], str | list[str] | Awaitable[str | list[str]]]
    | Awaitable[str | list[str]],
) -> str | list[str]: ...
@overload
async def _process_str(
    value: str
    | list[str]
    | Callable[[], str | list[str] | Awaitable[str | list[str] | None] | None]
    | Awaitable[str | list[str] | None]
    | None,
) -> str | list[str] | None: ...
async def _process_str(
    value: str
    | list[str]
    | Callable[[], str | list[str] | Awaitable[str | list[str] | None] | None]
    | Awaitable[str | list[str] | None]
    | None,
) -> str | list[str] | None:
    if callable(value):
        value = value()
    if isawaitable(value):
        value = await value
    return value


async def _process_environment_variables(image_id: str) -> dict[str, str]:
    environment_variables = IMAGES[image_id].environment_vairables or {}
    result: dict[str, str] = {}

    for key in environment_variables:
        result[key] = await _process_str(environment_variables[key])

    return result


@store.with_state(lambda state: state.docker)
async def run_container(
    docker_state: DockerState,
    event: DockerImageRunContainerEvent,
) -> None:
    """Run a container."""
    from docker_app import prepare_app

    id = event.image

    docker_client = docker.from_env()
    container = find_container(docker_client, image_path=IMAGES[id].path)

    # --- BEGIN transitional migration (deprecate once all users have updated) ---
    # A container created by older software may be bound to a now-stale config
    # path (e.g. Envoy's config rendered inside the versioned install tree, made
    # unreadable by the installer's ``chmod -R 700 /opt/ubo``). Reusing it would
    # just restart the same crash loop, so drop it and let the branch below
    # recreate it against the current (``CONFIG_PATH``-based) mount. When every
    # device has migrated, ``_container_bind_mounts_stale`` always returns False
    # and this whole block can be removed.
    if container is not None and _container_bind_mounts_stale(container, id):
        logger.info(
            'Recreating container with stale bind mounts',
            extra={'image': id},
        )
        container.remove(v=True, force=True)
        container = None
    # --- END transitional migration ---

    if container:
        if container.status != 'running':
            container.start()
    else:
        hosts = {}
        # Special Docker host values that should be passed through literally
        special_hosts = {'host-gateway', 'host.docker.internal'}

        for key, value in IMAGES[id].hosts.items():
            # Check if it's a special Docker value or IP address
            is_ip_address = False
            with contextlib.suppress(ValueError):
                ipaddress.ip_address(value)
                is_ip_address = True

            if value in special_hosts or is_ip_address:
                # Pass through special values and IPs directly
                hosts[key] = value
            elif hasattr(docker_state, value):
                # It's a container name - look up its IP
                container_ip = getattr(docker_state, value).container_ip
                if not container_ip:
                    store.dispatch(
                        NotificationsAddAction(
                            notification=Notification(
                                title='Dependency error',
                                content=f'Container "{value}" does not \
                                        have an IP address',
                                importance=Importance.MEDIUM,
                            ),
                        ),
                    )
                    return
                hosts[key] = container_ip
            else:
                # Unknown container - show error
                store.dispatch(
                    NotificationsAddAction(
                        notification=Notification(
                            title='Dependency error',
                            content=f'Container "{value}" is not loaded',
                            importance=Importance.MEDIUM,
                        ),
                    ),
                )
                return

        # Prepare the container (if needed)
        if not await prepare_app(IMAGES[id]):
            docker_client.close()
            return

        # Bind to loopback only for apps that opt into the LAN toggle and have
        # not been switched to LAN. publish_all_ports must be off in that case
        # so undeclared EXPOSEd ports aren't leaked to 0.0.0.0.
        loopback = IMAGES[id].supports_lan_toggle and not (
            docker_state.service.expose_to_lan.get(id, False)
        )
        # docker-py accepts ``('127.0.0.1', port)`` host bindings at runtime but
        # its stub only types ``int | list[int] | tuple[str, int] | None``.
        ports = cast(
            'dict[str, int | list[int] | tuple[str, int] | None]',
            loopback_ports(IMAGES[id].ports) if loopback else IMAGES[id].ports,
        )
        docker_client.containers.run(
            IMAGES[id].full_path,
            hostname=id,
            publish_all_ports=not loopback,
            detach=True,
            volumes=IMAGES[id].volumes,
            ports=ports,
            network_mode=IMAGES[id].network_mode,
            environment=await _process_environment_variables(id),
            extra_hosts=hosts,
            restart_policy={'Name': 'always'},
            command=await _process_str(IMAGES[id].command),
        )
    docker_client.close()


def stop_container(event: DockerImageStopContainerEvent) -> None:
    """Stop a container."""
    id = event.image

    docker_client = docker.from_env()
    container = find_container(docker_client, image_path=IMAGES[id].path)
    if container and container.status != 'exited':
        container.stop()
    docker_client.close()


def remove_container(event: DockerImageRemoveContainerEvent) -> None:
    """Remove a container."""
    id = event.image

    docker_client = docker.from_env()
    container = find_container(docker_client, image_path=IMAGES[id].path)
    if container:
        container.remove(v=True, force=True)
    docker_client.close()


# Docker's zero value for a timestamp that never happened.
_NEVER = '0001-01-01T00:00:00Z'


def _parse_docker_time(value: object) -> float | None:
    """Parse one of Docker's RFC3339 timestamps into an epoch, or ``None``.

    Docker reports nanosecond precision, which ``fromisoformat`` refuses; the
    fractional part is trimmed to the microseconds it will accept.
    """
    if not isinstance(value, str) or not value or value == _NEVER:
        return None
    text = value.replace('Z', '+00:00')
    if '.' in text:
        head, _, tail = text.partition('.')
        digits = ''.join(itertools.takewhile(str.isdigit, tail))
        text = f'{head}.{digits[:6]}{tail[len(digits) :]}'
    try:
        return datetime.datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def report_exit_record(
    *,
    image_id: str,
    container: Container,
    exit_code: int | None = None,
    exit_at: float | None = None,
) -> None:
    """Latch how this container last exited, as the daemon reports it.

    ``RestartCount`` is the load-bearing field. The exit code cannot tell a
    crash from a deliberate stop — ``container.stop()`` is SIGTERM then SIGKILL,
    so a clean stop exits 143 or 137 — but only the restart policy increments
    this counter, and a manual start resets it.
    """
    attributes = container.attrs or {}
    state = attributes.get('State') or {}

    error = state.get('Error') or ''
    if state.get('OOMKilled'):
        error = error or 'Killed for exceeding available memory'

    store.dispatch(
        DockerImageReportExitAction(
            image=image_id,
            restart_count=int(attributes.get('RestartCount') or 0),
            exit_code=exit_code if exit_code is not None else state.get('ExitCode'),
            exit_at=exit_at
            if exit_at is not None
            else _parse_docker_time(state.get('FinishedAt')),
            error=error,
        ),
    )


def update_container(*, image_id: str, container: Container) -> None:
    """Update a container's state in store based on its real state."""
    # Catches an app that was already crash-looping before ubo started, which
    # the `die` event handler cannot see because it happened while nobody was
    # listening. A no-op when the container has never exited.
    report_exit_record(image_id=image_id, container=container)

    if container.status == 'running':
        logger.debug(
            'Container running image found',
            extra={'image': image_id, 'path': IMAGES[image_id].full_path},
        )
        store.dispatch(
            DockerImageSetStatusAction(
                image=image_id,
                status=DockerItemStatus.STARTING,
                # Docker reports ``None`` (not ``[]``) for ports that are
                # EXPOSEd but not published to the host, so skip empty values
                # before iterating the binding list.
                ports=[
                    f'{binding["HostIp"]}:{binding["HostPort"]}'
                    for bindings in container.ports.values()
                    if bindings
                    for binding in bindings
                ],
                ip=container.attrs['NetworkSettings']['Networks']['bridge']['IPAddress']
                if container.attrs
                and 'bridge' in container.attrs['NetworkSettings']['Networks']
                else None,
            ),
        )
        return
    if container.status == 'restarting':
        # A container in the restart-policy backoff is *trying* to start, not
        # stopped. Every container is created with `restart_policy: always`
        # (see `run_container`), so a crash-looping app spends most of its life
        # here — and reporting CREATED offered the user a "Start" button for
        # something that is already starting, over and over, while hiding the
        # fault entirely.
        logger.debug(
            'Container for the image found, restarting',
            extra={'image': image_id, 'path': IMAGES[image_id].full_path},
        )
        store.dispatch(
            DockerImageSetStatusAction(
                image=image_id,
                status=DockerItemStatus.STARTING,
            ),
        )
        return
    logger.debug(
        "Container for the image found, but it's not running",
        extra={'image': image_id, 'path': IMAGES[image_id].full_path},
    )
    store.dispatch(
        DockerImageSetStatusAction(
            image=image_id,
            status=DockerItemStatus.CREATED,
        ),
    )


def _monitor_events(  # noqa: C901, PLR0912, PLR0915
    image_id: str,
    get_docker_id: Callable[[], str],
) -> None:
    path = IMAGES[image_id].full_path
    logger.info(
        'Starting event monitor',
        extra={'image_id': image_id, 'path': path},
    )
    try:
        docker_client = docker.from_env()
        events = docker_client.events(
            decode=True,
            filters={'type': ['image', 'container']},
        )
    except docker.errors.DockerException:
        logger.warning(
            'Event monitor connect failed; will retry on next bootstrap',
            extra={'image_id': image_id},
        )
        _active_monitors.discard(image_id)
        return
    store.subscribe_event(
        FinishEvent,
        events.close,
    )
    for event in events:
        logger.verbose('Docker event received',
        extra={
            'event': event,
            'image_id': image_id,
        })
        if event.get('Type') == 'image':
            # Docker image events use 'Action' key, not 'status'
            action = event.get('Action') or event.get('status')
            logger.debug(
                'Image event received',
                extra={
                    'image_id': image_id,
                    'action': action,
                    'event_id': event.get('id'),
                    'docker_id': get_docker_id(),
                    'path': path,
                },
            )
            if action == 'pull' and str(event.get('id', '')) in path:
                try:
                    image = docker_client.images.get(path)
                    store.dispatch(
                        DockerImageSetStatusAction(
                            image=image_id,
                            status=DockerItemStatus.AVAILABLE,
                        ),
                    )
                    if isinstance(image, Image) and image.id:
                        store.dispatch(
                            DockerImageSetDockerIdAction(
                                image=image_id,
                                docker_id=image.id,
                            ),
                        )
                except docker.errors.DockerException:
                    # A 'pull' event fires per-layer, so ``event['id']`` can
                    # match ``path`` before the image is actually committed/
                    # tagged — ``images.get`` 404s (ImageNotFound) on that
                    # intermediate event. Don't re-raise: that would kill this
                    # thread for good (nothing restarts it, and
                    # ``_active_monitors`` is never cleared on this path — see
                    # Sentry UBO-APP-QC), permanently freezing the image's
                    # status. A later 'pull' event for the same image retries
                    # this lookup once it actually resolves.
                    logger.debug(
                        'Event monitor: image not found yet after pull event',
                        extra={'image_id': image_id},
                    )
                    store.dispatch(
                        DockerImageSetStatusAction(
                            image=image_id,
                            status=DockerItemStatus.NOT_AVAILABLE,
                        ),
                    )
            elif action == 'delete':
                current_docker_id = get_docker_id()
                if current_docker_id:
                    event_id = event.get('id')
                    is_this_image = event_id == current_docker_id
                    if not is_this_image and not event_id:
                        try:
                            docker_client.images.get(path)
                        except docker.errors.ImageNotFound:
                            is_this_image = True
                        except docker.errors.DockerException:
                            is_this_image = False
                    if is_this_image:
                        store.dispatch(
                            DockerImageSetStatusAction(
                                image=image_id,
                                status=DockerItemStatus.NOT_AVAILABLE,
                            ),
                        )
        elif event.get('Type') == 'container':
            # Container events use 'Action' key (like 'start', 'die', 'destroy')
            # but some older events might use 'status'
            status = event.get('Action') or event.get('status')
            # Get the image path from Actor.Attributes.image or 'from' field
            event_image = event.get('from') or (
                event.get('Actor', {}).get('Attributes', {}).get('image')
            )
            if status is None:
                logger.warning(
                    'Container event missing Action/status key',
                    extra={'event': event, 'image_id': image_id},
                )
                continue

            if not _image_ref_matches(event_image, IMAGES[image_id].path):
                continue

            # Healthcheck/exec events fire on every HEALTHCHECK interval and
            # are not state transitions; ignore them to avoid expensive
            # find_container scans per healthcheck cycle.
            if status.startswith(('exec_create', 'exec_start', 'exec_die')):
                continue

            logger.debug(
                'Container event received',
                extra={
                    'image_id': image_id,
                    'status': status,
                    'event_image': event_image,
                },
            )

            if status == 'start':
                container = find_container(
                    docker_client,
                    image_path=IMAGES[image_id].path,
                )
                if container:
                    update_container(image_id=image_id, container=container)
                    hook = _container_start_hooks.get(image_id)
                    if hook is not None:
                        hook()
                else:
                    logger.warning(
                        '_monitor_events: Container not found after start event',
                        extra={'image_id': image_id, 'image_path': path},
                    )
            elif status == 'die':
                logger.info(
                    'Container die event detected - setting status to CREATED',
                    extra={'image_id': image_id, 'event_image': event_image},
                )
                store.dispatch(
                    DockerImageSetStatusAction(
                        image=image_id,
                        status=DockerItemStatus.CREATED,
                    ),
                )
                # Latch how it went before the restart policy erases the
                # evidence: with `restart_policy: always` the container is
                # usually back up within seconds of this event.
                exit_code = event.get('Actor', {}).get('Attributes', {}).get('exitCode')
                container = find_container(
                    docker_client,
                    image_path=IMAGES[image_id].path,
                )
                if container is not None:
                    with contextlib.suppress(docker.errors.DockerException):
                        container.reload()
                        report_exit_record(
                            image_id=image_id,
                            container=container,
                            exit_code=int(exit_code)
                            if exit_code is not None
                            else None,
                            # The event *is* the exit, observed now — more
                            # reliable than re-parsing the daemon's timestamp.
                            exit_at=time.time(),
                        )
                logger.info(
                    'Status updated to CREATED',
                    extra={'image_id': image_id},
                )
            elif status == 'destroy':
                logger.info(
                    'Container destroy event detected - setting status to AVAILABLE',
                    extra={'image_id': image_id, 'event_image': event_image},
                )
                store.dispatch(
                    DockerImageSetStatusAction(
                        image=image_id,
                        status=DockerItemStatus.AVAILABLE,
                    ),
                )
                logger.info(
                    'Status updated to AVAILABLE',
                    extra={'image_id': image_id},
                )
            else:
                logger.debug(
                    'Unhandled container event for this image',
                    extra={
                        'image_id': image_id,
                        'status': status,
                        'event_image': event_image,
                    },
                )


def check_container(*, image_id: str) -> None:
    """Check the container status."""
    path = IMAGES[image_id].full_path

    def act() -> None:
        logger.debug('Checking image', extra={'image': image_id, 'path': path})
        docker_client = docker.from_env()
        try:
            image = docker_client.images.get(path)
            if not isinstance(image, Image):
                raise docker.errors.ImageNotFound(path)  # noqa: TRY301

            if image.id:
                store.dispatch(
                    DockerImageSetDockerIdAction(
                        image=image_id,
                        docker_id=image.id,
                    ),
                )
            logger.debug('Image found', extra={'image': image_id, 'path': path})

            container = find_container(docker_client, image_path=IMAGES[image_id].path)
            if container:
                update_container(image_id=image_id, container=container)
                return

            logger.debug(
                'Container running image not found',
                extra={'image': image_id, 'path': path},
            )
            store.dispatch(
                DockerImageSetStatusAction(
                    image=image_id,
                    status=DockerItemStatus.AVAILABLE,
                ),
            )
        except docker.errors.ImageNotFound:
            store.dispatch(
                DockerImageSetStatusAction(
                    image=image_id,
                    status=DockerItemStatus.NOT_AVAILABLE,
                ),
            )
        except docker.errors.DockerException:
            store.dispatch(
                DockerImageSetStatusAction(
                    image=image_id,
                    status=DockerItemStatus.ERROR,
                ),
            )
            raise
        finally:
            docker_client.close()

    to_thread(act)
