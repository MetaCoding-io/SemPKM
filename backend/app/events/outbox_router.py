"""Admin/internal API router for the rebuildable SQLite event outbox.

Exposes subscription registration, polling, drop-and-rebuild from the
RDF4J ledger, delivery inspection, leasing, ack, and nack endpoints under
``/api/events/outbox/*``.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import require_role_or_api
from app.auth.models import User
from app.events.outbox import EventDelivery, EventSubscription, OutboxService
from app.events.store import EventStore

router = APIRouter(prefix="/api/events/outbox", tags=["events-outbox"])


def _get_outbox_service(request: Request) -> OutboxService:
    svc = getattr(request.app.state, "outbox_service", None)
    if svc is not None:
        return svc
    return OutboxService(
        request.app.state.triplestore_client,
        request.app.state.async_session_factory,
    )


class CreateSubscriptionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    consumer_type: str = "internal"
    filter_config: dict[str, Any] = Field(default_factory=dict)
    max_retries: int = Field(default=5, ge=1, le=100)
    lease_seconds: int = Field(default=60, ge=1, le=86400)
    enabled: bool = True
    start_from_sequence: int = Field(default=0, ge=0)


class PollRequest(BaseModel):
    subscription_id: str | None = None
    batch_size: int = Field(default=200, ge=1, le=2000)


class RebuildRequest(BaseModel):
    from_sequence: int = Field(default=0, ge=0)
    subscription_id: str | None = None
    reset: bool = False
    batch_size: int = Field(default=500, ge=1, le=2000)


class LeaseRequest(BaseModel):
    lease_owner: str = Field(min_length=1, max_length=255)
    limit: int = Field(default=10, ge=1, le=500)


class NackRequest(BaseModel):
    error: str | None = None
    backoff_seconds: int | None = Field(default=None, ge=0, le=86400)


def _serialize_subscription(sub: EventSubscription) -> dict[str, Any]:
    return {
        "id": sub.id,
        "name": sub.name,
        "consumer_type": sub.consumer_type,
        "filter_config": sub.filter_config,
        "last_sequence": sub.last_sequence,
        "last_event_iri": sub.last_event_iri,
        "enabled": sub.enabled,
        "max_retries": sub.max_retries,
        "lease_seconds": sub.lease_seconds,
    }


def _serialize_delivery(d: EventDelivery) -> dict[str, Any]:
    return {
        "id": d.id,
        "subscription_id": d.subscription_id,
        "sequence": d.sequence,
        "event_iri": d.event_iri,
        "operation_type": d.operation_type,
        "affected_iris": d.affected_iris,
        "performed_by": d.performed_by,
        "event_timestamp": d.event_timestamp,
        "payload": d.payload,
        "status": d.status,
        "attempts": d.attempts,
        "max_attempts": d.max_attempts,
        "lease_owner": d.lease_owner,
        "last_error": d.last_error,
    }


@router.get("/status")
async def outbox_status(
    request: Request,
    user: User = Depends(require_role_or_api("owner")),
    outbox: OutboxService = Depends(_get_outbox_service),
) -> dict[str, Any]:
    status_data = await outbox.get_status()
    client = getattr(request.app.state, "triplestore_client", None)
    current_seq = EventStore(client).get_current_sequence() if client is not None else 0
    return {
        "current_sequence": current_seq,
        **status_data,
    }


@router.get("/subscriptions")
async def list_subscriptions(
    user: User = Depends(require_role_or_api("owner")),
    outbox: OutboxService = Depends(_get_outbox_service),
) -> dict[str, Any]:
    subs = await outbox.list_subscriptions()
    return {"subscriptions": [_serialize_subscription(s) for s in subs]}


@router.post("/subscriptions", status_code=201)
async def create_subscription(
    body: CreateSubscriptionRequest,
    user: User = Depends(require_role_or_api("owner")),
    outbox: OutboxService = Depends(_get_outbox_service),
) -> dict[str, Any]:
    sub = await outbox.create_subscription(
        body.name,
        consumer_type=body.consumer_type,
        filter_config=body.filter_config,
        max_retries=body.max_retries,
        lease_seconds=body.lease_seconds,
        enabled=body.enabled,
        start_from_sequence=body.start_from_sequence,
    )
    return _serialize_subscription(sub)


@router.delete("/subscriptions/{subscription_id}")
async def delete_subscription(
    subscription_id: str,
    user: User = Depends(require_role_or_api("owner")),
    outbox: OutboxService = Depends(_get_outbox_service),
) -> dict[str, Any]:
    deleted = await outbox.delete_subscription(subscription_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Subscription not found")
    return {"deleted": True, "subscription_id": subscription_id}


@router.post("/poll")
async def poll_outbox(
    body: PollRequest | None = None,
    user: User = Depends(require_role_or_api("owner")),
    outbox: OutboxService = Depends(_get_outbox_service),
) -> dict[str, Any]:
    req = body or PollRequest()
    return await outbox.poll_and_record(
        subscription_id=req.subscription_id,
        batch_size=req.batch_size,
    )


@router.post("/rebuild")
async def rebuild_outbox(
    body: RebuildRequest | None = None,
    user: User = Depends(require_role_or_api("owner")),
    outbox: OutboxService = Depends(_get_outbox_service),
) -> dict[str, Any]:
    req = body or RebuildRequest()
    return await outbox.rebuild_from_ledger(
        from_sequence=req.from_sequence,
        subscription_id=req.subscription_id,
        reset=req.reset,
        batch_size=req.batch_size,
    )


@router.get("/deliveries")
async def list_deliveries(
    subscription_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    user: User = Depends(require_role_or_api("owner")),
    outbox: OutboxService = Depends(_get_outbox_service),
) -> dict[str, Any]:
    deliveries = await outbox.list_deliveries(
        subscription_id=subscription_id,
        status=status,
        limit=limit,
    )
    return {"deliveries": [_serialize_delivery(d) for d in deliveries]}


@router.post("/subscriptions/{subscription_id}/lease")
async def lease_deliveries(
    subscription_id: str,
    body: LeaseRequest,
    user: User = Depends(require_role_or_api("owner")),
    outbox: OutboxService = Depends(_get_outbox_service),
) -> dict[str, Any]:
    sub = await outbox.get_subscription(subscription_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="Subscription not found")
    deliveries = await outbox.lease_deliveries(
        subscription_id=subscription_id,
        lease_owner=body.lease_owner,
        limit=body.limit,
    )
    return {"deliveries": [_serialize_delivery(d) for d in deliveries]}


@router.post("/deliveries/{delivery_id}/ack")
async def ack_delivery(
    delivery_id: int,
    user: User = Depends(require_role_or_api("owner")),
    outbox: OutboxService = Depends(_get_outbox_service),
) -> dict[str, Any]:
    delivery = await outbox.ack(delivery_id)
    if delivery is None:
        raise HTTPException(status_code=404, detail="Delivery not found")
    return _serialize_delivery(delivery)


@router.post("/deliveries/{delivery_id}/nack")
async def nack_delivery(
    delivery_id: int,
    body: NackRequest | None = None,
    user: User = Depends(require_role_or_api("owner")),
    outbox: OutboxService = Depends(_get_outbox_service),
) -> dict[str, Any]:
    req = body or NackRequest()
    delivery = await outbox.nack(
        delivery_id,
        error=req.error,
        backoff_seconds=req.backoff_seconds,
    )
    if delivery is None:
        raise HTTPException(status_code=404, detail="Delivery not found")
    return _serialize_delivery(delivery)
