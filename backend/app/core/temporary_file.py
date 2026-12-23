"""Sending a file made for one response and removing it afterwards."""

import shutil

from starlette.responses import FileResponse
from starlette.types import Receive, Scope, Send

# The extension by which a server opens the file on its own, some time after the response returns.
_PATH_SEND_EXTENSION = "http.response.pathsend"


class TemporaryFileResponse(FileResponse):
    """
    A file download whose folder is removed once it is sent, or once the client goes away. The
    bytes are always sent by the app, since a server given only the path would look for the file
    after its folder is gone.
    """

    def __init__(self, path: str, folder: str, **options) -> None:
        super().__init__(path, **options)
        self.folder = folder

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        extensions = {k: v for k, v in (scope.get("extensions") or {}).items() if k != _PATH_SEND_EXTENSION}
        try:
            await super().__call__({**scope, "extensions": extensions}, receive, send)
        finally:
            shutil.rmtree(self.folder, ignore_errors=True)
