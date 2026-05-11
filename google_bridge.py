import httpx
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

GOOGLE_API_BASE = "https://www.googleapis.com"
GOOGLE_AUTH_BASE = "https://oauth2.googleapis.com"
_STRIP = {"host", "content-length", "transfer-encoding", "content-encoding"}

app = FastAPI()


@app.get("/health")
async def health():
    return {"status": "ok", "googleapis": GOOGLE_API_BASE, "oauth2": GOOGLE_AUTH_BASE}


async def _proxy(upstream: str, path: str, request: Request) -> StreamingResponse:
    url = f"{upstream}/{path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _STRIP}
    body = await request.body()
    async with httpx.AsyncClient(follow_redirects=True, timeout=30.0) as client:
        resp = await client.request(
            method=request.method,
            url=url,
            headers=headers,
            content=body or None,
            params=dict(request.query_params),
        )
    response_headers = {k: v for k, v in resp.headers.items() if k.lower() not in _STRIP}
    print(f"[bridge] {request.method} {url} -> {resp.status_code}", flush=True)
    return StreamingResponse(resp.aiter_bytes(), status_code=resp.status_code, headers=response_headers)


@app.api_route("/googleapis/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def google_api(path: str, request: Request):
    return await _proxy(GOOGLE_API_BASE, path, request)


@app.api_route("/gauth/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def google_auth(path: str, request: Request):
    return await _proxy(GOOGLE_AUTH_BASE, path, request)
