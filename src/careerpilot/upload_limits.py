"""Bound upload request bodies before multipart parsing consumes them."""

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .document_parser import MAX_DOCUMENT_BYTES

# Allow space for multipart headers and the document kind form field.
MAX_UPLOAD_REQUEST_BYTES = MAX_DOCUMENT_BYTES + 64 * 1024


class UploadSizeLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") != "POST"
            or scope.get("path", "").rstrip("/") != "/documents"
        ):
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        try:
            declared_size = int(headers.get(b"content-length", b"0"))
        except ValueError:
            await JSONResponse({"detail": "invalid Content-Length"}, status_code=400)(
                scope, receive, send
            )
            return
        if declared_size > MAX_UPLOAD_REQUEST_BYTES:
            await JSONResponse(
                {"detail": "upload request exceeds the size limit"}, status_code=413
            )(scope, receive, send)
            return

        received = 0

        async def bounded_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_UPLOAD_REQUEST_BYTES:
                    raise HTTPException(
                        status_code=413, detail="upload request exceeds the size limit"
                    )
            return message

        await self.app(scope, bounded_receive, send)
