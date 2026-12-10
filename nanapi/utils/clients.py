from functools import cache
from typing import cast

import aiohttp
import gel
import meilisearch_python_sdk
from meilisearch_python_sdk.json_handler import OrjsonHandler

from nanapi.settings import EDGEDB_CONFIG, MEILISEARCH_CONFIG, MEILISEARCH_HOST_URL


@cache
def get_edgedb() -> gel.AsyncIOClient:
    return _get_edgedb()


def _get_edgedb() -> gel.AsyncIOClient:
    client = gel.create_async_client(**EDGEDB_CONFIG)  # pyright: ignore[reportUnknownMemberType]
    # TODO: something more clever
    client = client.with_retry_options(gel.RetryOptions(attempts=300))
    return cast(gel.AsyncIOClient, client)


def get_meilisearch() -> meilisearch_python_sdk.AsyncClient:
    client = meilisearch_python_sdk.AsyncClient(
        MEILISEARCH_HOST_URL, json_handler=OrjsonHandler(), **MEILISEARCH_CONFIG
    )
    return client


@cache
def get_session() -> aiohttp.ClientSession:
    timeout = aiohttp.ClientTimeout(total=30, connect=5, sock_connect=5)
    return aiohttp.ClientSession(timeout=timeout)
