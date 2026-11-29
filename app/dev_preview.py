"""Authenticated, single-slot live preview for ADA-M development workspaces."""
from __future__ import annotations

import asyncio
import json
import shlex
import secrets
import time
from urllib.parse import quote

import httpx
from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response

from app.dev_agent import _get_project, _owner, _owner_folder, _run, _same_origin

router = APIRouter(prefix="/api/dev-agent", tags=["ADA-M Dev Preview"])
_PREVIEW_STATE = "/home/ada-runner/workspace/.ada-m-preview.json"
_PREVIEW_PORT = 4173
_PREVIEW_TOKENS: dict[str, tuple[str, str, float]] = {}

# Runs only inside the selected project workspace. One preview at a time keeps
# memory/CPU use predictable on the 2 GB VPS.
_START_SCRIPT = r"""
import fcntl, json, os, signal, socket, subprocess, sys, time
from pathlib import Path
root, owner_key, project_id = sys.argv[1:4]
root = Path(root).resolve()
allowed = Path("/home/ada-runner/workspace/ada-m-dev").resolve()
if allowed not in root.parents:
    raise SystemExit("workspace inválido")
state_path = Path("/home/ada-runner/workspace/.ada-m-preview.json")
lock = open(str(state_path) + ".lock", "a+")
fcntl.flock(lock, fcntl.LOCK_EX)
if state_path.exists():
    try:
        old = json.loads(state_path.read_text())
        pid = int(old.get("pid", 0))
        if pid > 1:
            try: os.kill(pid, 0)
            except ProcessLookupError: state_path.unlink(missing_ok=True)
            else:
                if old.get("owner_key") != owner_key:
                    raise SystemExit("O slot único de preview está sendo usado por outra sessão. Encerre o preview ativo antes de iniciar outro.")
                try: os.killpg(pid, signal.SIGTERM)
                except ProcessLookupError: pass
                state_path.unlink(missing_ok=True)
        else:
            state_path.unlink(missing_ok=True)
    except SystemExit:
        raise
    except Exception:
        state_path.unlink(missing_ok=True)
package_path = root / "package.json"
if package_path.exists():
    package = json.loads(package_path.read_text())
    scripts = package.get("scripts") or {}
    if not scripts.get("dev"):
        raise SystemExit("package.json não possui um script dev.")
    deps = {**(package.get("dependencies") or {}), **(package.get("devDependencies") or {})}
    if not (root / "node_modules").exists():
        raise SystemExit("Dependências não instaladas. Peça à ADA-M para executar npm install no projeto e tente novamente.")
    if "next" in deps:
        command = ["npm", "run", "dev", "--", "--hostname", "127.0.0.1", "--port", "4173"]
        framework = "Next.js"
    elif "vite" in deps or "astro" in deps or "@sveltejs/kit" in deps:
        command = ["npm", "run", "dev", "--", "--host", "127.0.0.1", "--port", "4173", "--strictPort"]
        framework = "Vite/Astro/SvelteKit"
    else:
        command = ["npm", "run", "dev", "--", "--host", "127.0.0.1", "--port", "4173"]
        framework = "Node dev server"
elif (root / "index.html").exists():
    command = ["python3", "-m", "http.server", "4173", "--bind", "127.0.0.1"]
    framework = "HTML estático"
else:
    raise SystemExit("Não encontrei package.json com script dev nem index.html na raiz do projeto.")
for _ in range(20):
    try:
        with socket.create_connection(("127.0.0.1", 4173), timeout=0.2): time.sleep(0.2)
    except OSError:
        break
else:
    raise SystemExit("A porta interna 4173 já está ocupada por um processo não gerenciado.")
command = ["timeout", "--signal=TERM", "7200s", *command]
log = open(root / ".ada-preview.log", "ab", buffering=0)
env = os.environ.copy()
env.update({"HOST": "127.0.0.1", "PORT": "4173", "BROWSER": "none"})
proc = subprocess.Popen(command, cwd=str(root), stdin=subprocess.DEVNULL,
                        stdout=log, stderr=subprocess.STDOUT, env=env,
                        start_new_session=True, close_fds=True)
state = {"pid": proc.pid, "owner_key": owner_key, "project_id": project_id,
         "root": str(root), "framework": framework, "port": 4173, "started_at": int(time.time())}
state_path.write_text(json.dumps(state))
ready = False
for _ in range(35):
    if proc.poll() is not None: break
    try:
        with socket.create_connection(("127.0.0.1", 4173), timeout=0.2): ready = True
        break
    except OSError:
        time.sleep(0.3)
if not ready:
    try: os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError: pass
    state_path.unlink(missing_ok=True)
    tail = (root / ".ada-preview.log").read_text(errors="replace")[-2500:]
    raise SystemExit("O servidor não ficou pronto em 10 segundos: " + tail)
print(json.dumps({"ok": True, "framework": framework, "port": 4173, "pid": proc.pid}))
"""

_STOP_SCRIPT = r"""
import json, os, signal, sys
state_path = "/home/ada-runner/workspace/.ada-m-preview.json"
owner_key, project_id = sys.argv[1:3]
try: state = json.load(open(state_path))
except Exception: state = {}
if state.get("owner_key") != owner_key or state.get("project_id") != project_id:
    print(json.dumps({"stopped": False, "reason": "not_owner"})); raise SystemExit(0)
pid = int(state.get("pid", 0))
if pid > 1:
    try: os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError: pass
os.unlink(state_path)
print(json.dumps({"stopped": True}))
"""


def _preview_owner_key(owner: str) -> str:
    return _owner_folder(owner)


async def _state_for_owner(owner: str, project_id: str) -> tuple[dict, dict]:
    project = _get_project(owner, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Projeto não encontrado nesta sessão.")
    result = await _run(f"test -f {_PREVIEW_STATE} && cat {_PREVIEW_STATE} || echo '{{}}'")
    try:
        state = json.loads(str(result.get("stdout") or "{}").strip().splitlines()[-1])
    except (ValueError, IndexError):
        state = {}
    if state.get("owner_key") != _preview_owner_key(owner) or state.get("project_id") != project_id:
        raise HTTPException(status_code=404, detail="Preview não está ativo para este projeto.")
    return project, state


async def _state_for(request: Request, project_id: str) -> tuple[dict, dict]:
    return await _state_for_owner(_owner(request), project_id)


async def _state_for_token(token: str, project_id: str) -> tuple[dict, dict]:
    entry = _PREVIEW_TOKENS.get(token)
    if not entry:
        raise HTTPException(status_code=404, detail="Token de preview inválido ou expirado.")
    owner, bound_project, expires_at = entry
    if bound_project != project_id or expires_at < time.time():
        _PREVIEW_TOKENS.pop(token, None)
        raise HTTPException(status_code=404, detail="Token de preview inválido ou expirado.")
    return await _state_for_owner(owner, project_id)


@router.post("/projects/{project_id}/preview/start")
async def start_project_preview(project_id: str, request: Request) -> dict:
    _same_origin(request)
    project = _get_project(_owner(request), project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Projeto não encontrado nesta sessão.")
    owner_key = _preview_owner_key(_owner(request))
    command = (
        f"python3 - {shlex.quote(project['workspace_path'])} {shlex.quote(owner_key)} {shlex.quote(project_id)} "
        f"<<'ADA_PREVIEW_PY'\n{_START_SCRIPT}\nADA_PREVIEW_PY"
    )
    result = await _run(command)
    try:
        payload = json.loads(str(result.get("stdout") or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise HTTPException(status_code=422, detail=str(result.get("stderr") or result.get("stdout") or "Não foi possível iniciar o preview.")[-2500:])
    token = secrets.token_urlsafe(24)
    _PREVIEW_TOKENS[token] = (_owner(request), project_id, time.time() + 7200)
    return {**payload, "preview_url": f"/api/dev-agent/projects/{project_id}/preview/{token}/"}


@router.post("/projects/{project_id}/preview/stop")
async def stop_project_preview(project_id: str, request: Request) -> dict:
    _same_origin(request)
    project = _get_project(_owner(request), project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Projeto não encontrado nesta sessão.")
    command = (
        f"python3 -c {shlex.quote(_STOP_SCRIPT)} "
        f"{shlex.quote(_preview_owner_key(_owner(request)))} {shlex.quote(project_id)}"
    )
    result = await _run(command)
    for token, entry in list(_PREVIEW_TOKENS.items()):
        if entry[0] == _owner(request) and entry[1] == project_id:
            _PREVIEW_TOKENS.pop(token, None)
    try:
        return json.loads(str(result.get("stdout") or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise HTTPException(status_code=502, detail="Não foi possível encerrar o preview.")


@router.get("/projects/{project_id}/preview/status")
async def project_preview_status(project_id: str, request: Request) -> dict:
    try:
        _, state = await _state_for(request, project_id)
        owner = _owner(request)
        token = next((key for key, entry in _PREVIEW_TOKENS.items() if entry[0] == owner and entry[1] == project_id and entry[2] >= time.time()), None)
        return {"running": bool(token), "framework": state.get("framework"), "port": _PREVIEW_PORT,
                "preview_url": f"/api/dev-agent/projects/{project_id}/preview/{token}/" if token else None}
    except HTTPException as exc:
        if exc.status_code == 404:
            return {"running": False}
        raise


async def _proxy_preview(project_id: str, token: str, path: str, request: Request) -> Response:
    await _state_for_token(token, project_id)
    clean_path = quote(path, safe="/@:+-._~")
    url = f"http://127.0.0.1:{_PREVIEW_PORT}/{clean_path}"
    if request.url.query:
        url += "?" + request.url.query
    body = await request.body()
    if len(body) > 2_000_000:
        raise HTTPException(status_code=413, detail="Requisição de preview excede 2 MB.")
    headers = {
        key: value for key, value in request.headers.items()
        if key.lower() in {"accept", "content-type", "range", "if-none-match", "if-modified-since"}
    }
    if request.method == "OPTIONS":
        return Response(status_code=204, headers={
            "access-control-allow-origin": "null",
            "access-control-allow-credentials": "true",
            "access-control-allow-methods": "GET,HEAD,POST,PUT,PATCH,DELETE,OPTIONS",
            "access-control-allow-headers": "content-type,authorization,x-requested-with",
            "access-control-max-age": "600",
            "vary": "Origin",
        })
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=3.0), follow_redirects=False) as client:
            upstream = await client.request(request.method, url, headers=headers, content=body)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="O servidor de preview não está respondendo.")
    response_headers = {}
    for key in ("content-type", "cache-control", "etag", "last-modified", "accept-ranges"):
        if key in upstream.headers:
            response_headers[key] = upstream.headers[key]
    content = upstream.content
    content_type = upstream.headers.get("content-type", "")
    prefix = f"/api/dev-agent/projects/{project_id}/preview/{token}"
    if "text/html" in content_type:
        html = content.decode("utf-8", errors="replace")
        html = html.replace('href="/', f'href="{prefix}/').replace('src="/', f'src="{prefix}/')
        html = html.replace('action="/', f'action="{prefix}/')
        content = html.encode("utf-8")
    elif "text/css" in content_type:
        css = content.decode("utf-8", errors="replace")
        css = css.replace('url(/', f'url({prefix}/').replace('@import "/', f'@import "{prefix}/')
        content = css.encode("utf-8")
    elif "javascript" in content_type or "ecmascript" in content_type:
        script = content.decode("utf-8", errors="replace")
        script = script.replace('from "/', f'from "{prefix}/').replace('import "/', f'import "{prefix}/')
        script = script.replace('import("/', f'import("{prefix}/').replace('fetch("/', f'fetch("{prefix}/')
        content = script.encode("utf-8")
    if request.headers.get("origin") == "null":
        response_headers.update({"access-control-allow-origin": "null", "access-control-allow-credentials": "true", "vary": "Origin"})
    if upstream.status_code in (301, 302, 303, 307, 308) and "location" in upstream.headers:
        location = upstream.headers["location"]
        if location.startswith("/"):
            response_headers["location"] = prefix + location
        else:
            response_headers["location"] = location
    return Response(content=content, status_code=upstream.status_code, headers=response_headers)


@router.api_route("/projects/{project_id}/preview/{token}/", methods=["GET", "HEAD"])
async def preview_root_slash(project_id: str, token: str, request: Request) -> Response:
    return await _proxy_preview(project_id, token, "", request)


@router.api_route("/projects/{project_id}/preview/{token}", methods=["GET", "HEAD"])
async def preview_root(project_id: str, token: str, request: Request) -> Response:
    return await _proxy_preview(project_id, token, "", request)


@router.api_route("/projects/{project_id}/preview/{token}/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def preview_path(project_id: str, token: str, path: str, request: Request) -> Response:
    return await _proxy_preview(project_id, token, path, request)


@router.websocket("/projects/{project_id}/preview/{token}/{path:path}")
async def preview_websocket(project_id: str, token: str, path: str, websocket: WebSocket) -> None:
    await _state_for_token(token, project_id)
    try:
        import websockets
        upstream_url = f"ws://127.0.0.1:{_PREVIEW_PORT}/{quote(path, safe='/@:+-._~')}"
        if websocket.url.query:
            upstream_url += "?" + websocket.url.query
        async with websockets.connect(upstream_url, open_timeout=5, max_size=2**20) as upstream:
            await websocket.accept()
            async def browser_to_preview():
                while True:
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        return
                    if message.get("text") is not None:
                        await upstream.send(message["text"])
                    elif message.get("bytes") is not None:
                        await upstream.send(message["bytes"])
            async def preview_to_browser():
                async for message in upstream:
                    if isinstance(message, bytes):
                        await websocket.send_bytes(message)
                    else:
                        await websocket.send_text(message)
            tasks = [asyncio.create_task(browser_to_preview()), asyncio.create_task(preview_to_browser())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in done:
                task.result()
    except (ImportError, OSError, RuntimeError, WebSocketDisconnect):
        try:
            await websocket.close(code=1011)
        except RuntimeError:
            pass
