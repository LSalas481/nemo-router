from fastapi import FastAPI, Request
from common_bridge import common_proxy, GOOGLE_API_BASE, GOOGLE_AUTH_BASE

app = FastAPI()


@app.get("/health")
async def health():
    return {"status": "ok", "googleapis": GOOGLE_API_BASE, "oauth2": GOOGLE_AUTH_BASE}


@app.api_route("/googleapis/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def google_api(path: str, request: Request):
    return await common_proxy(GOOGLE_API_BASE, path, request, "bridge")


@app.api_route("/gauth/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def google_auth(path: str, request: Request):
    return await common_proxy(GOOGLE_AUTH_BASE, path, request, "bridge")
