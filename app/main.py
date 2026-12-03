import asyncio
import base64
import json
import os
import re
import secrets
import shutil
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

REPO_URL = os.environ.get("GITHUB_REPO", "https://github.com/bimooo-app/mobile-app.git")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
DEFAULT_BRANCH = os.environ.get("DEFAULT_BRANCH", "dev")
AUTH_USER = os.environ.get("AUTH_USER", "")
AUTH_PASS = os.environ.get("AUTH_PASS", "")
GOOGLE_MAPS_API_KEY = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
REPO_DIR = Path(os.environ.get("REPO_DIR", "/data/repo"))
APK_DIR = Path(os.environ.get("APK_DIR", "/data/apks"))
KEEP_APKS = max(1, int(os.environ.get("KEEP_APKS", "5")))

ASKPASS_SCRIPT = Path("/tmp/git_askpass.sh")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
HOST_RE = re.compile(r"^[A-Za-z0-9.:-]+$")

app = FastAPI(title="Respawn APK Builder", version="1.0.0")


@app.middleware("http")
async def basic_auth_middleware(request: Request, call_next):
    if AUTH_USER and AUTH_PASS:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth_header[6:]).decode("utf-8")
                user, _, password = decoded.partition(":")
                if secrets.compare_digest(user, AUTH_USER) and secrets.compare_digest(
                    password, AUTH_PASS
                ):
                    return await call_next(request)
            except Exception:
                pass
        return Response(
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="Respawn APK Builder"'},
            content="Unauthorized",
        )
    return await call_next(request)

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class BuildRequest(BaseModel):
    branch: str = Field(min_length=1, max_length=120)
    build_type: Literal["debug", "release"] = "debug"
    backend_mode: Literal["dev_firebase", "emulator", "dev_preview"] = "dev_firebase"
    emulator_host: str = Field(default="", max_length=120)
    run_tests: bool = False


class BuildState:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.status: Literal["idle", "running", "success", "failed"] = "idle"
        self.current_branch: Optional[str] = None
        self.current_build_type: Optional[str] = None
        self.current_backend_mode: Optional[str] = None
        self.started_at: Optional[str] = None
        self.finished_at: Optional[str] = None
        self.last_apk: Optional[str] = None
        self.logs: list[str] = []
        self.subscribers: set[asyncio.Queue[tuple[str, str]]] = set()

    def append_log(self, line: str) -> None:
        clean = line.rstrip("\r\n")
        self.logs.append(clean)
        if len(self.logs) > 4000:
            self.logs = self.logs[-3000:]
        for queue in list(self.subscribers):
            queue.put_nowait(("log", clean))

    def notify_status(self) -> None:
        payload = json.dumps(self.to_dict())
        for queue in list(self.subscribers):
            queue.put_nowait(("status", payload))

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "branch": self.current_branch,
            "build_type": self.current_build_type,
            "backend_mode": self.current_backend_mode,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "last_apk": self.last_apk,
        }


state = BuildState()


def ensure_askpass_script() -> None:
    """Create a temporary GIT_ASKPASS helper so credentials never appear in URLs or logs."""
    ASKPASS_SCRIPT.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        '  *Username*) echo "x-access-token" ;;\n'
        '  *Password*) printf "%s\\n" "$GITHUB_TOKEN" ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    ASKPASS_SCRIPT.chmod(stat.S_IRWXU)


def git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    if GITHUB_TOKEN:
        ensure_askpass_script()
        env["GIT_ASKPASS"] = str(ASKPASS_SCRIPT)
        env["GITHUB_TOKEN"] = GITHUB_TOKEN
    return env


def sanitize_filename_part(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-") or "unknown"


async def run_streamed_cmd(
    cmd: list[str],
    cwd: Optional[Path] = None,
    env: Optional[dict[str, str]] = None,
) -> int:
    masked_cmd = [
        re.sub(r"(GOOGLE_MAPS_API_KEY)=.+", r"\1=***", part) for part in cmd
    ]
    state.append_log(f"$ {' '.join(masked_cmd)}")
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    assert proc.stdout is not None
    while True:
        raw = await proc.stdout.readline()
        if not raw:
            break
        state.append_log(raw.decode("utf-8", errors="replace"))
    return await proc.wait()


async def run_capture_cmd(
    cmd: list[str],
    cwd: Optional[Path] = None,
    env: Optional[dict[str, str]] = None,
) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await proc.communicate()
    return proc.returncode or 0, out.decode("utf-8", errors="replace")


def cleanup_old_apks() -> list[str]:
    APK_DIR.mkdir(parents=True, exist_ok=True)
    apks = sorted(
        APK_DIR.glob("*.apk"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed: list[str] = []
    for old_apk in apks[KEEP_APKS:]:
        old_apk.unlink(missing_ok=True)
        old_apk.with_suffix(".json").unlink(missing_ok=True)
        removed.append(old_apk.name)
    return removed


async def execute_build(req: BuildRequest) -> None:
    try:
        APK_DIR.mkdir(parents=True, exist_ok=True)
        REPO_DIR.parent.mkdir(parents=True, exist_ok=True)
        env = git_env()

        if not (REPO_DIR / ".git").exists():
            state.append_log(f"==> Cloning repository ({REPO_URL})...")
            rc = await run_streamed_cmd(
                ["git", "clone", "--branch", req.branch, REPO_URL, str(REPO_DIR)],
                env=env,
            )
            if rc != 0:
                raise RuntimeError("Git clone failed.")
        else:
            state.append_log("==> Fetching latest changes from origin...")
            rc = await run_streamed_cmd(
                ["git", "remote", "set-url", "origin", REPO_URL],
                cwd=REPO_DIR,
                env=env,
            )
            if rc != 0:
                raise RuntimeError("Failed to update git remote URL.")
            rc = await run_streamed_cmd(
                ["git", "fetch", "--prune", "origin"],
                cwd=REPO_DIR,
                env=env,
            )
            if rc != 0:
                raise RuntimeError("Git fetch failed.")

        state.append_log(f"==> Checking out origin/{req.branch}...")
        for cmd in (
            ["git", "checkout", "-f", "-B", req.branch, f"origin/{req.branch}"],
            ["git", "reset", "--hard", f"origin/{req.branch}"],
            ["git", "clean", "-fd"],
        ):
            rc = await run_streamed_cmd(cmd, cwd=REPO_DIR, env=env)
            if rc != 0:
                raise RuntimeError(f"Git checkout step failed: {' '.join(cmd)}")

        _, sha_out = await run_capture_cmd(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_DIR
        )
        commit_sha = sha_out.strip() or "unknown"
        state.append_log(f"==> Building commit {commit_sha} on branch {req.branch}")

        state.append_log("==> Running flutter pub get...")
        rc = await run_streamed_cmd(["flutter", "pub", "get"], cwd=REPO_DIR)
        if rc != 0:
            raise RuntimeError("flutter pub get failed.")

        if req.run_tests:
            state.append_log("==> Running flutter test...")
            rc = await run_streamed_cmd(["flutter", "test"], cwd=REPO_DIR)
            if rc != 0:
                raise RuntimeError("flutter test failed.")

        build_cmd = ["flutter", "build", "apk", f"--{req.build_type}"]
        if GOOGLE_MAPS_API_KEY:
            build_cmd.append(f"--dart-define=GOOGLE_MAPS_API_KEY={GOOGLE_MAPS_API_KEY}")
        if req.backend_mode == "emulator":
            build_cmd.append("--dart-define=USE_EMULATOR=true")
            if req.emulator_host:
                build_cmd.append(f"--dart-define=EMULATOR_HOST={req.emulator_host}")
        elif req.backend_mode == "dev_preview":
            build_cmd.extend(["-t", "lib/main_development.dart"])

        state.append_log("==> Starting Flutter APK build...")
        rc = await run_streamed_cmd(build_cmd, cwd=REPO_DIR)
        if rc != 0:
            raise RuntimeError("flutter build apk failed.")

        apk_source = REPO_DIR / "build" / "app" / "outputs" / "flutter-apk" / f"app-{req.build_type}.apk"
        if not apk_source.exists():
            raise RuntimeError(f"Expected APK not found at {apk_source}")

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        safe_branch = sanitize_filename_part(req.branch)
        out_name = f"respawn-{safe_branch}-{req.backend_mode}-{req.build_type}-{timestamp}-{commit_sha}.apk"
        apk_dest = APK_DIR / out_name
        shutil.copy2(apk_source, apk_dest)

        meta = {
            "filename": out_name,
            "branch": req.branch,
            "build_type": req.build_type,
            "backend_mode": req.backend_mode,
            "emulator_host": req.emulator_host,
            "commit": commit_sha,
            "size_bytes": apk_dest.stat().st_size,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        apk_dest.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

        removed = cleanup_old_apks()
        if removed:
            state.append_log(f"==> Cleanup removed old APKs: {', '.join(removed)}")

        state.last_apk = out_name
        state.status = "success"
        state.append_log(f"==> Build finished successfully: {out_name}")
    except Exception as exc:
        state.status = "failed"
        state.append_log(f"ERROR: {exc}")
    finally:
        state.finished_at = datetime.now(timezone.utc).isoformat()
        state.notify_status()
        state.lock.release()


@app.get("/", response_class=HTMLResponse)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
async def get_status() -> dict:
    return state.to_dict()


@app.get("/api/branches")
async def get_branches() -> dict:
    rc, out = await run_capture_cmd(
        ["git", "ls-remote", "--heads", REPO_URL],
        env=git_env(),
    )
    if rc != 0:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to fetch branches from remote: {out.strip()}",
        )

    branches: list[str] = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 2 and parts[1].startswith("refs/heads/"):
            branches.append(parts[1].removeprefix("refs/heads/"))

    branches.sort()
    selected = DEFAULT_BRANCH if DEFAULT_BRANCH in branches else (
        "dev" if "dev" in branches else ("main" if "main" in branches else (branches[0] if branches else ""))
    )
    return {"branches": branches, "default": selected}


@app.post("/api/build", status_code=202)
async def start_build(req: BuildRequest) -> dict:
    if not BRANCH_RE.match(req.branch) or ".." in req.branch:
        raise HTTPException(status_code=400, detail="Invalid branch name.")
    if req.emulator_host and not HOST_RE.match(req.emulator_host):
        raise HTTPException(status_code=400, detail="Invalid emulator host.")

    if state.lock.locked():
        raise HTTPException(status_code=409, detail="A build is already running.")

    await state.lock.acquire()
    state.status = "running"
    state.current_branch = req.branch
    state.current_build_type = req.build_type
    state.current_backend_mode = req.backend_mode
    state.started_at = datetime.now(timezone.utc).isoformat()
    state.finished_at = None
    state.last_apk = None
    state.logs = []
    state.notify_status()

    asyncio.create_task(execute_build(req))
    return state.to_dict()


@app.get("/api/logs/stream")
async def stream_logs() -> StreamingResponse:
    queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
    state.subscribers.add(queue)

    async def event_generator():
        try:
            yield f"event: status\ndata: {json.dumps(state.to_dict())}\n\n"
            for line in list(state.logs):
                yield f"event: log\ndata: {json.dumps(line)}\n\n"

            while True:
                try:
                    event_type, payload = await asyncio.wait_for(queue.get(), timeout=20.0)
                    if event_type == "log":
                        yield f"event: log\ndata: {json.dumps(payload)}\n\n"
                    else:
                        yield f"event: status\ndata: {payload}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            state.subscribers.discard(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/api/apks")
async def list_apks() -> dict:
    APK_DIR.mkdir(parents=True, exist_ok=True)
    apks = sorted(APK_DIR.glob("*.apk"), key=lambda p: p.stat().st_mtime, reverse=True)
    items: list[dict] = []
    for apk in apks:
        meta_path = apk.with_suffix(".json")
        if meta_path.exists():
            try:
                items.append(json.loads(meta_path.read_text(encoding="utf-8")))
                continue
            except json.JSONDecodeError:
                pass
        stat_info = apk.stat()
        items.append(
            {
                "filename": apk.name,
                "branch": "unknown",
                "build_type": "unknown",
                "backend_mode": "unknown",
                "commit": "unknown",
                "size_bytes": stat_info.st_size,
                "created_at": datetime.fromtimestamp(stat_info.st_mtime, timezone.utc).isoformat(),
            }
        )
    return {"apks": items, "keep_apks": KEEP_APKS}


@app.get("/api/apks/{filename}")
async def download_apk(filename: str) -> FileResponse:
    if "/" in filename or "\\" in filename or not filename.endswith(".apk"):
        raise HTTPException(status_code=400, detail="Invalid filename.")
    target = (APK_DIR / filename).resolve()
    if target.parent != APK_DIR.resolve() or not target.is_file():
        raise HTTPException(status_code=404, detail="APK not found.")
    return FileResponse(
        path=target,
        filename=target.name,
        media_type="application/vnd.android.package-archive",
    )
