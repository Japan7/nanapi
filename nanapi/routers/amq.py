lazy from typing import Annotated, Any

lazy from fastapi import Body, Depends
lazy from gel import AsyncIOClient
lazy from pydantic import Json

lazy from nanapi.database.amq.account_merge import AccountMergeResult, account_merge
lazy from nanapi.database.amq.account_select import AccountSelectResult, account_select
lazy from nanapi.database.amq.settings_merge import SettingsMergeResult, settings_merge
lazy from nanapi.database.amq.settings_select_all import (
    SettingsSelectAllResult,
    settings_select_all,
)
lazy from nanapi.models.amq import UpsertAMQAccountBody
lazy from nanapi.utils.clients import get_edgedb
lazy from nanapi.utils.fastapi import NanAPIRouter, get_client_edgedb

router = NanAPIRouter(prefix='/amq', tags=['amq'])


@router.oauth2.get('/accounts', response_model=list[AccountSelectResult])
async def get_accounts(username: str | None = None):
    """Retrieve AMQ accounts, optionally filtered by username."""
    return await account_select(get_edgedb(), username=username)


@router.oauth2.patch('/accounts/{discord_id}', response_model=AccountMergeResult)
async def upsert_account(discord_id: str, body: UpsertAMQAccountBody):
    """Create or update an AMQ account by Discord ID."""
    return await account_merge(get_edgedb(), discord_id=discord_id, **body.model_dump())


@router.oauth2_client.get('/settings', response_model=list[SettingsSelectAllResult])
async def get_settings(edgedb: AsyncIOClient = Depends(get_client_edgedb)):
    """Retrieve all AMQ settings."""
    return await settings_select_all(edgedb)


@router.oauth2_client_restricted.patch('/settings', response_model=list[SettingsMergeResult])
async def update_settings(
    settings: Annotated[Json[Any], Body()], edgedb: AsyncIOClient = Depends(get_client_edgedb)
):
    """Update AMQ settings."""
    return await settings_merge(edgedb, settings=settings)
