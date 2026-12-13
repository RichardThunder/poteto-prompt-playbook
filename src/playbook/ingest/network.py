"""Validate all DNS answers and connect using only numeric public addresses."""

import asyncio
import socket
from collections.abc import Awaitable, Callable, Iterable
from ipaddress import ip_address

import httpcore
import httpx

from playbook.exceptions import IngestError

type Resolver = Callable[[str, int], Awaitable[list[str]]]


class UnsafeDestinationError(IngestError):
    """The destination could not be established as a public address."""


async def resolve_addresses(host: str, port: int) -> list[str]:
    results = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(sockaddr[0]) for _, _, _, _, sockaddr in results]


class PublicNetworkBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, resolver: Resolver, backend: httpcore.AsyncNetworkBackend) -> None:
        self._resolver = resolver
        self._backend = backend

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore keyword
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            async with asyncio.timeout(timeout):
                try:
                    addresses = [ip_address(host)]
                except ValueError:
                    addresses = [ip_address(ip) for ip in await self._resolver(host, port)]
                if not addresses or any(
                    not ip.is_global
                    or ip.is_multicast
                    or ip.is_reserved
                    or getattr(ip, "is_site_local", False)
                    or getattr(ip, "scope_id", None)
                    for ip in addresses
                ):
                    raise UnsafeDestinationError("DNS destination is not public")
                # Preserve the HTTP origin. httpcore uses it for Host and TLS SNI.
                for address in dict.fromkeys(addresses):
                    try:
                        return await self._backend.connect_tcp(
                            str(address), port, timeout, local_address, socket_options
                        )
                    except httpcore.ConnectError:
                        continue
                raise httpcore.ConnectError("Could not connect to a public address")
        except TimeoutError as exc:
            raise httpcore.ConnectTimeout("DNS or connection timed out") from exc
        except (OSError, ValueError) as exc:
            raise UnsafeDestinationError("Could not resolve a public destination") from exc


class PublicHTTPTransport(httpx.AsyncHTTPTransport):
    def __init__(self, resolver: Resolver, backend: httpcore.AsyncNetworkBackend) -> None:
        # HTTPX has no network_backend constructor argument. Keep its request,
        # streaming and exception mapping while supplying our own httpcore pool.
        super().__init__(trust_env=False)
        self._pool = httpcore.AsyncConnectionPool(
            network_backend=PublicNetworkBackend(resolver, backend)
        )
