"""A shared fake Home Assistant WebSocket server on 127.0.0.1, with a made-up token.

It answers the handshake, `supported_features`, `auth/current_user`, `ping`, `unsubscribe_events`
and every other command with a null success, and records each command it receives. Hooks let a
test shape the answers: `reject` returns an error `(code, message)` for a command, `on_command`
runs after the result is sent, `results` maps a command type to a callable that gives its
success result. `silent` returns True for a command that is recorded but never answered.
`push` sends an event to a subscription id, `drop` closes the
socket. Nothing here waits on the wall clock; tests wait on `connected` and `wait_command`.
"""

import asyncio
import json
from collections.abc import Callable
from typing import Any

import aiohttp
from aiohttp import web

TOKEN = "made-up-token-FAKE"
TIMEOUT = 10

Reject = Callable[[dict[str, Any]], tuple[str, str] | None]
OnCommand = Callable[[dict[str, Any]], Any]
Result = Callable[[dict[str, Any]], Any]


class FakeHA:
    def __init__(self, user_name: str | None = "Panel User") -> None:
        self.user_name = user_name
        self.user_id: Any = None  # sent as `id` when not None
        self.is_admin = False
        self.upgrade_status: int | None = None  # answer the upgrade with this HTTP status
        self.reject_auth = False  # answer the auth message with auth_invalid
        self.commands: list[dict[str, Any]] = []
        self.connections = 0
        self.connected = asyncio.Event()
        self.reject: Reject | None = None
        self.silent: Callable[[dict[str, Any]], bool] | None = None
        self.on_command: OnCommand | None = None
        # Command type to a callable that gives the success result for that command.
        self.results: dict[str, Result] = {}
        self.ws: web.WebSocketResponse | None = None
        self.url = ""
        # GET /api/camera_proxy/{entity}: status, extra headers, body, framing and hang flag.
        self.still_status = 200
        self.still_headers: dict[str, str] = {"Content-Type": "image/jpeg"}
        self.still_body = b""
        self.still_chunked = False  # no Content-Length; the body is sent in chunks
        self.still_declared_length: int | None = None  # announced Content-Length, if not len(body)
        self.still_hang = False  # never answer; `still_hung` is set when a request arrives
        self.still_hung = asyncio.Event()
        # One entry per request: path, query, has_auth.
        self.still_requests: list[dict[str, Any]] = []
        self._runner: web.AppRunner | None = None
        self._release = asyncio.Event()
        self._arrived = asyncio.Condition()

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/api/websocket", self._handler)
        app.router.add_get("/api/camera_proxy/{entity}", self._still)
        app.router.add_get("/api/image/serve/{image_id}/{name}", self._still)  # same knobs
        app.router.add_get("/api/media_player_proxy/{entity}", self._still)
        app.router.add_get("/api/map_tiles/raster/{z}/{x}/{name}", self._still)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", 0).start()
        self.url = f"ws://127.0.0.1:{self._runner.addresses[0][1]}/api/websocket"

    async def stop(self) -> None:
        self._release.set()
        if self._runner is not None:
            await self._runner.cleanup()

    async def _still(self, request: web.Request) -> web.StreamResponse:
        self.still_requests.append(
            {
                "path": request.path,
                "query": request.query_string,
                "has_auth": "Authorization" in request.headers,
            }
        )
        if self.still_hang:
            self.still_hung.set()
            await self._release.wait()  # until the test stops the fake
        resp = web.StreamResponse(status=self.still_status, headers=self.still_headers)
        if self.still_chunked:
            resp.enable_chunked_encoding()
        else:
            resp.content_length = (
                self.still_declared_length
                if self.still_declared_length is not None
                else len(self.still_body)
            )
        await resp.prepare(request)
        step = 16 * 1024
        for start in range(0, len(self.still_body), step):
            await resp.write(self.still_body[start : start + step])
        await resp.write_eof()
        return resp

    async def _handler(self, request: web.Request) -> web.StreamResponse:
        if self.upgrade_status is not None:
            return web.Response(status=self.upgrade_status)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required", "ha_version": "2026.12.0"})
        await ws.receive_json()
        if self.reject_auth:
            await ws.send_json({"type": "auth_invalid", "message": "Invalid password"})
            await ws.close()
            return ws
        await ws.send_json({"type": "auth_ok", "ha_version": "2026.12.0"})
        self.ws = ws
        self.connections += 1
        self.connected.set()
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            data = json.loads(msg.data)
            await self._answer(ws, data)
        return ws

    async def _answer(self, ws: web.WebSocketResponse, data: dict[str, Any]) -> None:
        kind = data["type"]
        if kind == "ping":
            await ws.send_json({"id": data["id"], "type": "pong"})
            return
        self.commands.append(data)
        if self.silent is not None and self.silent(data):
            async with self._arrived:
                self._arrived.notify_all()
            return
        error = self.reject(data) if self.reject is not None else None
        if error is not None:
            body = {"code": error[0], "message": error[1]}
            reply = {"id": data["id"], "type": "result", "success": False, "error": body}
            await ws.send_json(reply)
        else:
            result: Any = None
            if kind == "auth/current_user":
                result = {"is_admin": self.is_admin, "is_owner": False}
                if self.user_name is not None:
                    result["name"] = self.user_name
                if self.user_id is not None:
                    result["id"] = self.user_id
            elif kind in self.results:
                result = self.results[kind](data)
            reply = {"id": data["id"], "type": "result", "success": True, "result": result}
            await ws.send_json(reply)
        if self.on_command is not None:
            outcome = self.on_command(data)
            if asyncio.iscoroutine(outcome):
                await outcome
        async with self._arrived:
            self._arrived.notify_all()

    def of_type(self, kind: str) -> list[dict[str, Any]]:
        return [c for c in self.commands if c["type"] == kind]

    async def wait_command(self, predicate: Callable[[], bool]) -> None:
        """Wait until the predicate holds, re-checked after each command; the timeout is a guard."""
        async with asyncio.timeout(TIMEOUT):
            async with self._arrived:
                await self._arrived.wait_for(predicate)

    async def push(self, sub_id: int, event: dict[str, Any]) -> None:
        assert self.ws is not None
        await self.ws.send_json({"id": sub_id, "type": "event", "event": event})

    async def drop(self) -> None:
        assert self.ws is not None
        self.connected.clear()
        await self.ws.close()
