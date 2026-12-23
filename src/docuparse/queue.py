"""RabbitMQ topology: a work queue, a delay queue for retries, and a dead-letter queue."""

from uuid import UUID

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractQueue

from .config import settings

MAIN = settings.queue_name
RETRY = f"{MAIN}.retry"
DEAD = f"{MAIN}.dlq"


async def declare(channel: AbstractChannel) -> AbstractQueue:
    """Messages in RETRY wait retry_delay_ms, then dead-letter back into MAIN."""
    main = await channel.declare_queue(MAIN, durable=True)
    await channel.declare_queue(
        RETRY,
        durable=True,
        arguments={
            "x-message-ttl": settings.retry_delay_ms,
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": MAIN,
        },
    )
    await channel.declare_queue(DEAD, durable=True)
    return main


async def publish(channel: AbstractChannel, doc_id: UUID, routing_key: str = MAIN) -> None:
    await channel.default_exchange.publish(
        aio_pika.Message(
            body=str(doc_id).encode(),
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            content_type="text/plain",
        ),
        routing_key=routing_key,
    )
