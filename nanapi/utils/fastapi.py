lazy from functools import cache, cached_property
lazy from typing import Annotated, Any, Self, cast, override
lazy from uuid import UUID

lazy import gel
lazy import jwt
lazy from fastapi import APIRouter, Depends, FastAPI, HTTPException, Security, status
lazy from fastapi.responses import HTMLResponse
lazy from fastapi.security import HTTPBasicCredentials
lazy from pydantic import BaseModel
lazy from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
lazy from starlette.requests import Request

lazy from nanapi.database.default.client_get_by_username import (
    ClientGetByUsernameResult,
    client_get_by_username,
)
lazy from nanapi.settings import JWT_ALGORITHM, JWT_SECRET_KEY, PROFILING
lazy from nanapi.utils.clients import get_edgedb
lazy from nanapi.utils.security import (
    HTTP_BASIC_AUTH,
    OAUTH2_BEARER_AUTH,
    authenticate_client,
    japan7_basic_auth,
)


class HTTPExceptionModel(BaseModel):
    detail: str


class NanAPIRouter(APIRouter):
    @cached_property
    def public(self) -> Self:
        return cast(Self, APIRouterProxy(self))

    @cached_property
    def japan7_basic_auth(self) -> Self:
        return cast(
            Self,
            APIRouterProxy(
                self,
                dependencies=[Depends(japan7_basic_auth)],
                responses={
                    status.HTTP_401_UNAUTHORIZED: dict(model=HTTPExceptionModel),
                },
            ),
        )

    @cached_property
    def oauth2(self) -> Self:
        return cast(
            Self,
            APIRouterProxy(
                self,
                dependencies=[
                    Depends(get_current_client),
                ],
                responses={
                    status.HTTP_401_UNAUTHORIZED: dict(model=HTTPExceptionModel),
                },
            ),
        )

    @cached_property
    def oauth2_client(self) -> Self:
        return cast(
            Self,
            APIRouterProxy(
                self,
                dependencies=[
                    Depends(client_id_param),
                    Depends(get_current_client),
                ],
                responses={
                    status.HTTP_401_UNAUTHORIZED: dict(model=HTTPExceptionModel),
                },
            ),
        )

    @cached_property
    def oauth2_client_restricted(self) -> Self:
        return cast(
            Self,
            APIRouterProxy(
                self,
                dependencies=[
                    Depends(client_id_param),
                    Depends(get_current_client),
                    Depends(check_restricted_access),
                ],
                responses={
                    status.HTTP_401_UNAUTHORIZED: dict(model=HTTPExceptionModel),
                    status.HTTP_403_FORBIDDEN: dict(model=HTTPExceptionModel),
                },
            ),
        )


class APIRouterProxy:
    def __init__(
        self,
        router: APIRouter,
        dependencies: list[Any] | None = None,
        responses: dict[int, Any] | None = None,
    ) -> None:
        self.router = router
        self.dependencies = dependencies
        self.responses = responses

    def _prepare_kwargs(self, kwargs: dict[str, Any]) -> None:
        if self.dependencies:
            kwargs.setdefault('dependencies', []).extend(self.dependencies)
        if self.responses:
            kwargs.setdefault('responses', {}).update(self.responses)

    def get(self, *args: Any, **kwargs: Any):
        self._prepare_kwargs(kwargs)
        return self.router.get(*args, **kwargs)

    def post(self, *args: Any, **kwargs: Any):
        self._prepare_kwargs(kwargs)
        return self.router.post(*args, **kwargs)

    def put(self, *args: Any, **kwargs: Any):
        self._prepare_kwargs(kwargs)
        return self.router.put(*args, **kwargs)

    def patch(self, *args: Any, **kwargs: Any):
        self._prepare_kwargs(kwargs)
        return self.router.patch(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any):
        self._prepare_kwargs(kwargs)
        return self.router.delete(*args, **kwargs)

    def __getattr__(self, key: str):
        return getattr(self.router, key)


class TokenData(BaseModel):
    username: str


async def get_current_client(
    bearer: Annotated[str | None, Security(OAUTH2_BEARER_AUTH)],
    basic: Annotated[HTTPBasicCredentials | None, Security(HTTP_BASIC_AUTH)],
) -> ClientGetByUsernameResult:
    client: ClientGetByUsernameResult | None = None

    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail='Could not validate credentials',
        headers={'WWW-Authenticate': 'Bearer, Basic'},
    )

    if bearer is not None:
        try:
            payload = jwt.decode(bearer, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])  # pyright: ignore[reportUnknownMemberType]
            username: str | None = payload.get('sub', None)
            if username is None:
                raise credentials_exception
            token_data = TokenData(username=username)
        except jwt.PyJWTError:
            raise credentials_exception
        client = await client_get_by_username(get_edgedb(), username=token_data.username)

    elif basic is not None:
        client = await authenticate_client(basic.username, basic.password)

    if client is not None:
        return client

    raise credentials_exception


def client_id_param(
    client_id: UUID | None = None,
    current_client: ClientGetByUsernameResult = Depends(get_current_client),
) -> UUID:
    return client_id or current_client.id


async def check_restricted_access(
    client_id: UUID = Depends(client_id_param),
    current_client: ClientGetByUsernameResult = Depends(get_current_client),
):
    if client_id != current_client.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='client_id does not match the current client',
        )


@cache
def get_client_edgedb(client_id: UUID = Depends(client_id_param)) -> gel.AsyncIOClient:
    client = get_edgedb().with_globals(client_id=client_id)  # pyright: ignore[reportUnknownMemberType]
    return cast(gel.AsyncIOClient, client)


if PROFILING:
    from pyinstrument import Profiler

    class ProfilerMiddleware(BaseHTTPMiddleware):
        """https://pyinstrument.readthedocs.io/en/latest/guide.html#profile-a-web-request-in-fastapi"""

        def __init__(self, *args: Any, fastapi_app: FastAPI | None = None, **kwargs: Any):
            super().__init__(*args, **kwargs)
            self.results: list[tuple[str, str, str]] = []
            if fastapi_app is not None:
                router = APIRouter(prefix='/profiler', tags=['profiler'])
                router.add_api_route('/', self.list_results, response_class=HTMLResponse)
                router.add_api_route('/{id}', self.get_result, response_class=HTMLResponse)
                fastapi_app.include_router(router)

        @override
        async def dispatch(self, request: Request, call_next: RequestResponseEndpoint):
            profiler = Profiler()
            profiler.start()
            resp = await call_next(request)
            profiler.stop()
            self.results.append((request.method, str(request.url), profiler.output_html()))
            return resp

        async def list_results(self):
            li = [
                f'<li><a href="/profiler/{i}">{method} {url}</a></li>'
                for i, (method, url, _) in enumerate(self.results)
            ]
            resp = f'<ul>\n{"\n".join(reversed(li))}\n</ul>'
            return resp

        async def get_result(self, id: int):
            return self.results[id][-1]
