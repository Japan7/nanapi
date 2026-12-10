lazy import asyncio
lazy import io
lazy import logging
lazy import time
lazy from functools import singledispatch, wraps
lazy from typing import Callable, ParamSpec, TypedDict, TypeVar

import tenacity
lazy import aiohttp
lazy from yarl import URL

lazy from nanapi.settings import PRODUCER_TOKEN, PRODUCER_UPLOAD_ENDPOINT
lazy from nanapi.utils.clients import get_session

conn_backoff = tenacity.retry(
    wait=tenacity.wait_exponential(max=600),
    retry=tenacity.retry_if_exception_type(
        (
            aiohttp.ClientConnectorError,
            aiohttp.ClientConnectionError,
            aiohttp.ContentTypeError,
        )
    ),
)


def client_exception_predicate(exception: BaseException) -> bool:
    return isinstance(exception, aiohttp.ClientResponseError) and not (
        400 <= exception.status < 500
    )


response_backoff = tenacity.retry(
    wait=tenacity.wait_exponential(max=600),
    retry=tenacity.retry_if_exception(client_exception_predicate),
)

timeout_backoff = tenacity.retry(
    wait=tenacity.wait_exponential(max=300),
    retry=tenacity.retry_if_exception_type(aiohttp.ServerTimeoutError),
)


default_backoff = tenacity.retry(
    wait=tenacity.wait_exponential(max=300),
    retry=tenacity.retry_if_exception_type(aiohttp.ServerTimeoutError)
    | tenacity.retry_if_exception(client_exception_predicate),
)


class ProducerResponse(TypedDict):
    url: str


@singledispatch
async def to_producer(file: str | URL | io.IOBase) -> ProducerResponse:
    raise RuntimeError('shouldn’t be here')


@to_producer.register
@default_backoff
async def _(file: str | URL) -> ProducerResponse:
    url = URL(file) if isinstance(file, str) else file

    async with get_session().get(url) as resp:
        filename = url.name
        headers: dict[str, str] = {
            'Authorization': PRODUCER_TOKEN,
            'Expires': '0',
            'Filename': filename,
        }

        async with get_session().post(
            PRODUCER_UPLOAD_ENDPOINT, headers=headers, data=resp.content
        ) as req:
            return await req.json()


async def chunk_iter(file: io.IOBase):
    while chunk := file.read(64 * 1024):
        yield chunk


@to_producer.register
@default_backoff
async def _(file: io.IOBase, filename: str) -> ProducerResponse:
    headers: dict[str, str] = {
        'Authorization': PRODUCER_TOKEN,
        'Expires': '0',
        'Filename': filename,
    }

    async with get_session().post(
        PRODUCER_UPLOAD_ENDPOINT, headers=headers, data=chunk_iter(file)
    ) as req:
        return await req.json()


P = ParamSpec('P')
T = TypeVar('T')


def log_time(func: Callable[P, T]):
    logger = logging.getLogger(func.__module__)

    @wraps(func)
    async def decorated(*args: P.args, **kwargs: P.kwargs):
        begin = time.monotonic()
        ret = func(*args, **kwargs)
        if asyncio.iscoroutine(ret):
            ret = await ret
        end = time.monotonic()
        name = getattr(func, '__name__', type(func).__name__)
        logger.debug(f'{name} took {end - begin:.2f}s')
        return ret

    return decorated
