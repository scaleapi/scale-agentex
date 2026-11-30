import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from anyio import CancelScope
from anyio.lowlevel import checkpoint
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from src.adapters.authentication.exceptions import (
    AuthenticationServiceUnavailableError,
)
from src.adapters.crud_store.exceptions import DuplicateItemError, ItemDoesNotExist
from src.api.schemas.authorization_types import AuthorizedOperationType
from src.domain.entities.agents import ACPType, AgentEntity, AgentStatus
from src.domain.repositories.task_repository import TaskRepository
from src.domain.services.authorization_service import AuthorizationService
from src.domain.services.task_service import AgentTaskService
from src.domain.use_cases import agents_acp_use_case
from src.domain.use_cases.agents_acp_use_case import AgentsACPUseCase

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    monkeypatch.setattr(agents_acp_use_case.asyncio, "sleep", AsyncMock())


def make_use_case(grant_error):
    authorization_service = MagicMock()
    authorization_service.grant = AsyncMock(side_effect=grant_error)
    authorization_service.revoke = AsyncMock()
    authorization_service.register_resource = AsyncMock()
    authorization_service.deregister_resource = AsyncMock()
    task_repository = MagicMock()
    task_repository.get = AsyncMock(side_effect=ItemDoesNotExist("not found"))
    task_repository.create = AsyncMock(
        side_effect=lambda agent_id, task, **kwargs: task
    )
    task_service = AgentTaskService(
        acp_client=MagicMock(),
        task_state_repository=MagicMock(),
        task_repository=task_repository,
        event_repository=MagicMock(),
        stream_repository=MagicMock(),
        authorization_service=authorization_service,
    )
    use_case = AgentsACPUseCase(
        agent_repository=MagicMock(),
        deployment_repository=MagicMock(),
        acp_client=MagicMock(),
        task_service=task_service,
        task_message_service=MagicMock(),
        authorization_service=authorization_service,
    )
    return use_case, task_repository, authorization_service


def use_database_sessions(use_case, *sessions):
    writer = MagicMock(side_effect=sessions)
    for session in sessions:
        session.__aenter__.return_value = session
    repository = TaskRepository(writer, MagicMock())
    use_case.task_service.task_repository = repository
    return writer


AGENT = AgentEntity(
    id="agent-id",
    name="agent",
    description="",
    status=AgentStatus.READY,
    acp_type=ACPType.ASYNC,
    acp_url="http://agent",
)


async def test_persistent_auth_service_failure_does_not_persist_task():
    error = AuthenticationServiceUnavailableError(
        message="Auth provider rejected this service's identity (forbidden)"
    )
    use_case, task_repository, authorization_service = make_use_case(error)

    with pytest.raises(AuthenticationServiceUnavailableError):
        await use_case._get_or_create_task(agent=AGENT, task_name="run:s:f")

    assert authorization_service.grant.await_count == 4
    task_repository.create.assert_not_awaited()
    authorization_service.revoke.assert_awaited_once()
    authorization_service.deregister_resource.assert_awaited_once()


async def test_retry_after_persistent_failure_grants_new_task():
    unavailable = AuthenticationServiceUnavailableError(message="Auth provider error")
    use_case, task_repository, authorization_service = make_use_case(
        [unavailable] * 4 + [None]
    )

    with pytest.raises(AuthenticationServiceUnavailableError):
        await use_case._get_or_create_task(agent=AGENT, task_name="run:s:f")
    task = await use_case._get_or_create_task(agent=AGENT, task_name="run:s:f")

    assert authorization_service.grant.await_count == 5
    granted = authorization_service.grant.await_args.kwargs["resource"]
    assert granted.selector == task.id
    task_repository.create.assert_awaited_once()


async def test_cleanup_failures_do_not_mask_grant_error():
    error = AuthenticationServiceUnavailableError(message="Auth provider error")
    use_case, task_repository, authorization_service = make_use_case(error)
    authorization_service.revoke.side_effect = RuntimeError("revoke unavailable")
    authorization_service.deregister_resource.side_effect = RuntimeError("down")

    with pytest.raises(AuthenticationServiceUnavailableError) as raised:
        await use_case._get_or_create_task(agent=AGENT, task_name="run:s:f")
    assert raised.value is error
    task_repository.create.assert_not_awaited()
    authorization_service.deregister_resource.assert_awaited_once()


async def test_transient_auth_service_failure_persists_task():
    use_case, task_repository, authorization_service = make_use_case(
        [AuthenticationServiceUnavailableError(message="Auth provider error"), None]
    )

    task = await use_case._get_or_create_task(agent=AGENT, task_name="run:s:f")

    assert authorization_service.grant.await_count == 2
    task_repository.create.assert_awaited_once()
    authorization_service.revoke.assert_not_awaited()
    authorization_service.deregister_resource.assert_not_awaited()
    assert task.name == "run:s:f"


@pytest.mark.parametrize("cancel_scope", [False, True], ids=["asyncio", "anyio"])
async def test_cancelled_grant_cleans_up_before_propagating(cancel_scope):
    async def grant(resource):
        cancel = scope.cancel if cancel_scope else asyncio.current_task().cancel
        asyncio.get_running_loop().call_soon(cancel)
        await asyncio.Event().wait()

    use_case, task_repository, authorization_service = make_use_case(grant)
    # Both cleanup operations must survive the outer scope's cancellation at
    # an actual async checkpoint, as happens on a disconnected stream.
    cleaned = []

    async def cleanup(resource, *, operation=None):
        await checkpoint()
        cleaned.append(resource)

    authorization_service.revoke.side_effect = cleanup
    authorization_service.deregister_resource.side_effect = cleanup
    with CancelScope() as scope:
        if cancel_scope:
            await use_case._get_or_create_task(agent=AGENT)
        else:
            with pytest.raises(asyncio.CancelledError):
                await use_case._get_or_create_task(agent=AGENT)

    assert scope.cancelled_caught == cancel_scope
    registered = authorization_service.register_resource.await_args.args[0]
    assert cleaned == [registered, registered]
    authorization_service.revoke.assert_awaited_once_with(
        registered, operation=AuthorizedOperationType.create
    )
    authorization_service.deregister_resource.assert_awaited_once_with(registered)
    task_repository.create.assert_not_awaited()


@pytest.mark.parametrize(
    "failure", [DuplicateItemError("duplicate name"), OSError("DB connection failed")]
)
async def test_failed_insert_compensates_grant_and_registration(failure):
    use_case, _, auth = make_use_case(None)
    session = MagicMock(spec=AsyncSession)
    session.flush.side_effect = failure
    writer = use_database_sessions(use_case, session)

    with pytest.raises(type(failure)) as raised:
        await use_case.task_service.create_task(
            agent=AGENT, task_name="reused", grant_owner=use_case.grant_with_retry
        )

    assert raised.value is failure
    resource = auth.grant.await_args.kwargs["resource"]
    auth.revoke.assert_awaited_once_with(
        resource, operation=AuthorizedOperationType.create
    )
    auth.deregister_resource.assert_awaited_once_with(resource)
    session.commit.assert_not_awaited()
    writer.assert_called_once()


@pytest.mark.parametrize(
    "failure", [OSError("lost commit response"), asyncio.CancelledError()]
)
async def test_uncertain_commit_preserves_access_and_propagates(failure):
    use_case, _, auth = make_use_case(None)
    session = MagicMock(spec=AsyncSession)
    session.commit.side_effect = failure
    writer = use_database_sessions(use_case, session)

    with pytest.raises(type(failure)) as raised:
        await use_case.task_service.create_task(
            agent=AGENT, grant_owner=use_case.grant_with_retry
        )

    assert raised.value is failure
    writer.assert_called_once()
    auth.revoke.assert_not_awaited()
    auth.deregister_resource.assert_not_awaited()


async def test_deferred_constraint_failure_at_commit_removes_access():
    use_case, _, auth = make_use_case(None)
    session = MagicMock(spec=AsyncSession)
    session.commit.side_effect = IntegrityError(
        None, None, ValueError("duplicate key value")
    )
    use_database_sessions(use_case, session)

    with pytest.raises(DuplicateItemError):
        await use_case.task_service.create_task(
            agent=AGENT, grant_owner=use_case.grant_with_retry
        )

    resource = auth.grant.await_args.kwargs["resource"]
    auth.revoke.assert_awaited_once_with(
        resource, operation=AuthorizedOperationType.create
    )
    auth.deregister_resource.assert_awaited_once_with(resource)


@pytest.mark.parametrize(
    "failure", [OSError("lost register response"), asyncio.CancelledError()]
)
async def test_failed_register_deregisters_without_revoking_a_grant(failure):
    use_case, task_repository, auth = make_use_case(None)
    registered = set()

    async def register(resource, parent):
        registered.add(resource.selector)
        raise failure

    async def deregister(resource):
        registered.remove(resource.selector)

    auth.register_resource.side_effect = register
    auth.deregister_resource.side_effect = deregister
    with pytest.raises(type(failure)) as raised:
        await use_case._get_or_create_task(agent=AGENT)

    assert raised.value is failure
    assert not registered
    auth.grant.assert_not_awaited()
    auth.revoke.assert_not_awaited()
    task_repository.create.assert_not_awaited()


async def test_rollback_revokes_the_exact_granted_operation():
    use_case, task_repository, _ = make_use_case(None)
    gateway = AsyncMock()
    request = MagicMock()
    request.state.principal_context = {"user_id": "owner"}
    request.state.agent_identity = None
    auth = AuthorizationService(enabled=True, gateway=gateway, request=request)
    use_case.authorization_service = use_case.task_service.authorization_service = auth
    task_repository.create.side_effect = DuplicateItemError("duplicate name")

    with pytest.raises(DuplicateItemError):
        await use_case._get_or_create_task(agent=AGENT)

    resource = gateway.register_resource.await_args.args[1]
    edge = (request.state.principal_context, resource, AuthorizedOperationType.create)
    gateway.grant.assert_awaited_once_with(*edge)
    gateway.revoke.assert_awaited_once_with(*edge)
