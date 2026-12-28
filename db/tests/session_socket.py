"""Test transport for the production session gate. Core 0 has no application socket."""
from fastapi import FastAPI, WebSocket

SOCKET = '/test/session'


def app():
    from services.auth import AuthGate

    surface = FastAPI()
    surface.add_middleware(AuthGate)

    @surface.websocket(SOCKET)
    async def hold(socket: WebSocket):
        await socket.accept()
        async for _ in socket.iter_text():
            pass

    return surface
