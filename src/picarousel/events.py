import asyncio

import anyio
from fastapi import WebSocket, WebSocketDisconnect


class Events:
    """Signaux d’invalidation coalescés pour les abonnés de ce worker."""

    def __init__(self) -> None:
        self.subscribers: dict[asyncio.Event, bool] = {}

    def changed(self) -> None:
        for subscriber in self.subscribers:
            subscriber.set()

    async def stream(self, websocket: WebSocket, *, local: bool = False) -> None:
        active = sum(is_local == local for is_local in self.subscribers.values())
        if active >= (4 if local else 24):
            await websocket.close(code=1013)
            return
        signal = asyncio.Event()
        self.subscribers[signal] = local
        try:
            await websocket.accept()
            await websocket.send_json({"type": "ready"})

            async with anyio.create_task_group() as tasks:
                async def send() -> None:
                    try:
                        while True:
                            await signal.wait()
                            signal.clear()
                            await websocket.send_json({"type": "changed"})
                    except (WebSocketDisconnect, OSError):
                        tasks.cancel_scope.cancel()

                tasks.start_soon(send)
                while (await websocket.receive())["type"] != "websocket.disconnect":
                    pass
                tasks.cancel_scope.cancel()
        except (WebSocketDisconnect, OSError):
            pass
        finally:
            self.subscribers.pop(signal, None)
