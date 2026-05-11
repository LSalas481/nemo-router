import httpx
from fastapi import Request
from fastapi.responses import StreamingResponse

GOOGLE_API_BASE = "https://www.googleapis.com"
GOOGLE_AUTH_BASE = "https://oauth2.googleapis.com"
STRIP_HEADERS = {"host", "content-length", "transfer-encoding", "content-encoding"}

async def common_proxy(upstream: str, path: str, request: Request, log_prefix: str) -> StreamingResponse:
    url = f"{upstream}/{path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() not in STRIP_HEADERS}
    body = await request.body()
    async with httpx.AsyncClient(follow_redirects=True, timeout=30.0) as client:
        resp = await client.request(
            method=request.method,
            url=url,
            headers=headers,
            content=body or None,
            params=dict(request.query_params),
        )
    response_headers = {k: v for k, v in resp.headers.items() if k.lower() not in STRIP_HEADERS}
    print(f"[{log_prefix}] {request.method} {url} -> {resp.status_code}", flush=True)
    return StreamingResponse(resp.aiter_bytes(), status_code=resp.status_code, headers=response_headers)
