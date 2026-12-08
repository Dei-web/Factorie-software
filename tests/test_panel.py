"""Panel web: protección de la API, entorno de los proyectos y vista previa."""

import json
import os
import shutil
import subprocess
import time
import urllib.request
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from harness.adapters.inbound.web import config_api, runtime_api
from harness.adapters.inbound.web.guard import LocalOnlyGuard
from harness.config import agent_config
from harness.execution import runtime as rt
from harness.execution.preview import suggest_command

BASE = "http://127.0.0.1:8765"


# --------------------------------------------------------------------------- protección
@pytest.fixture
def guarded():
    async def ok(request):
        return PlainTextResponse("ok")

    app = Starlette(routes=[Route("/", ok), Route("/api/x", ok, methods=["GET", "POST"])])
    return TestClient(LocalOnlyGuard(app, {"mipc.local"}), base_url=BASE)


@pytest.mark.parametrize(
    ("path", "headers", "status"),
    [
        ("/api/x", {}, 200),  # curl
        ("/api/x", {"sec-fetch-site": "same-origin"}, 200),
        ("/api/x", {"sec-fetch-site": "none"}, 200),
        ("/api/x", {"sec-fetch-site": "same-site"}, 403),  # la app de la vista previa, en otro puerto
        ("/api/x", {"sec-fetch-site": "cross-site"}, 403),
        ("/api/x", {"origin": BASE}, 200),
        ("/api/x", {"origin": "http://localhost:40000"}, 403),
        ("/api/x", {"origin": "null"}, 403),
        ("/api/x", {"host": "localhost:8765"}, 200),
        ("/api/x", {"host": "mipc.local:8765"}, 200),
        ("/", {"host": "evil.com"}, 403),  # DNS rebinding
        ("/", {"host": ""}, 403),
        ("/", {"sec-fetch-site": "cross-site"}, 200),  # un enlace al panel
    ],
)
def test_guard(guarded, path, headers, status):
    assert guarded.get(path, headers=headers).status_code == status
    if path.startswith("/api"):
        assert guarded.post(path, headers=headers).status_code == status


# -------------------------------------------------------------------------- sugerencias
@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"package.json": '{"scripts": {"dev": "vite"}}'}, ("npm install && npm run dev", 5173)),
        ({"package.json": '{"scripts": {"start": "node ."}}'}, ("npm install && npm run start", 3000)),
        ({"package.json": "[roto", "index.html": ""}, ("python3 -m http.server 8000", 8000)),
        ({"package.json": "[]", "index.html": ""}, ("python3 -m http.server 8000", 8000)),
        ({"main.py": "api = FastAPI()"}, ("uv run uvicorn main:api --port 8000", 8000)),
        (
            {"app/main.py": "app: FastAPI = FastAPI(title='x')", "requirements.txt": ""},
            ("uv run --with-requirements requirements.txt uvicorn app.main:app --port 8000", 8000),
        ),
        ({"app.py": "app = Flask(__name__)"}, ("uv run flask --app app run --port 8000", 8000)),
    ],
)
def test_suggested_command(tmp_path, files, expected):
    for name, content in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(content)
    suggestion = suggest_command(tmp_path)
    assert (suggestion["command"], suggestion["port"]) == expected


def test_suggestion_does_not_follow_links_outside(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (tmp_path / "fuera.py").write_text("secreto = FastAPI()")
    os.symlink(tmp_path / "fuera.py", project / "main.py")
    assert suggest_command(project) is None


# ------------------------------------------------------------------------------ entorno
@pytest.fixture
def config_path(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(agent_config, "CONFIG_PATH", path)
    return path


def test_allow_domain(config_path):
    client = TestClient(Starlette(routes=config_api.routes))
    assert "api.ejemplo.com" in client.post("/api/config/allow-domain", json={"domain": "API.ejemplo.com"}).json()["allowed_domains"]
    assert "api.ejemplo.com" in json.loads(config_path.read_text())["sandbox"]["allowed_domains"]
    assert client.post("/api/config/allow-domain", json={"domain": "*"}).status_code == 400


@pytest.fixture
def panel(tmp_path, monkeypatch, config_path):
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode:
        pytest.skip("Docker no está disponible")
    root = tmp_path / "projects"
    workdir = root / "demo"
    workdir.mkdir(parents=True)
    (workdir / "index.html").write_text("hola desde el contenedor")
    monkeypatch.setattr(rt, "GENERATED_PROJECTS_DIR", root)
    executions = {"e1": SimpleNamespace(workdir=str(workdir))}
    web = {"busy": False, "execution_id": "e1"}
    api = runtime_api.RuntimeApi(SimpleNamespace(get_execution=executions.get), lambda: web)
    with TestClient(Starlette(routes=api.routes)) as client:
        yield SimpleNamespace(client=client, web=web, workdir=workdir, url="/api/executions/e1/runtime")
        client.post("/api/executions/e1/runtime/stop-app")
    rt.stop_all()
    name = rt.DockerRuntime(workdir, agent_config.load_config().sandbox).container
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    rt._runtimes.append(SimpleNamespace(stop=lambda: None, container=""))
    rt.stop_all()  # ya sin contenedor: borra también el volumen del proxy


def wait_for(panel, state):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        app = panel.client.get(panel.url).json()["app"]
        if app["state"] == state:
            return app
        time.sleep(0.3)
    raise AssertionError(app)


def test_run_open_stop_and_recreate(panel):
    client, url = panel.client, panel.url
    status = client.get(url).json()
    assert status["state"] == "missing" and status["app"] is None
    assert status["suggestion"]["command"] == "python3 -m http.server 8000"

    assert client.post(f"{url}/run", json={**status["suggestion"]}).status_code == 200
    app = wait_for(panel, "ready")
    assert urllib.request.urlopen(app["url"], timeout=10).read() == b"hola desde el contenedor"
    assert "GET /" in wait_for(panel, "ready")["log"]
    assert client.get(f"{url}/stats").json()["stats"]["pids"].isdigit()

    # Volver a ejecutar sustituye al anterior aunque use el mismo puerto.
    assert client.post(f"{url}/run", json={"command": "printf '\\033[31mrojo\\033[0m'; exit 3", "port": 8000}).status_code == 200
    app = wait_for(panel, "exited")
    assert (app["exit_code"], app["log"]) == (3, "rojo")

    client.post(f"{url}/run", json=status["suggestion"])
    wait_for(panel, "ready")
    stopped = client.post(f"{url}/stop").json()
    assert (stopped["state"], stopped["app"]) == ("stopped", None)
    recreated = client.post(f"{url}/recreate").json()
    assert recreated["state"] == "running" and not recreated["outdated"]
    assert (panel.workdir / "index.html").exists()


def test_response_without_length_ends_when_the_server_closes(panel):
    (panel.workdir / "s.py").write_text(
        "import socket\ns = socket.create_server(('127.0.0.1', 8000))\n"
        "while True:\n    c, _ = s.accept(); c.recv(4096); c.sendall(b'HTTP/1.0 200 OK\\r\\n\\r\\nfin'); c.close()\n"
    )
    panel.client.post(f"{panel.url}/run", json={"command": "python3 s.py", "port": 8000})
    app = wait_for(panel, "ready")
    started = time.monotonic()
    assert urllib.request.urlopen(app["url"], timeout=20).read() == b"fin"
    assert time.monotonic() - started < 5


def test_busy_agent_and_bad_input_are_rejected(panel):
    client, url = panel.client, panel.url
    panel.web["busy"] = True
    for action in ("stop", "recreate"):
        assert client.post(f"{url}/{action}").status_code == 409
    for body in ({"command": "", "port": 8000}, {"command": "x", "port": 0}, {"command": "x", "port": "abc"}):
        assert client.post(f"{url}/run", json=body).status_code == 409
    assert client.get("/api/executions/otra/runtime").status_code == 404


def test_blocked_domains_and_policy_change(panel):
    client, url = panel.client, panel.url

    def blocked():
        return {b["domain"]: b["count"] for b in client.get(url).json()["blocked"]}.get("example.com", 0)

    # El proxy se comparte con los proyectos en marcha: el contador puede no empezar en cero.
    before = blocked()
    client.post(f"{url}/run", json={"command": "curl -s https://example.com; curl -s https://example.com", "port": 8000})
    wait_for(panel, "exited")
    assert blocked() == before + 2
    config = agent_config.load_config()
    config.sandbox.memory = "1g"
    agent_config.save_config(config)
    assert client.get(url).json()["outdated"]
    config.sandbox.mode = "local"
    agent_config.save_config(config)
    assert client.get(url).json()["mode"] == "local"
    assert client.post(f"{url}/run", json={"command": "touch /tmp/x", "port": 1}).status_code == 409
    config.sandbox.mode, config.sandbox.memory = "docker", "4g"
    agent_config.save_config(config)


# ---------------------------------------------------------------------------- preguntas
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1. **Broker:** ¿Kafka o RabbitMQ?\n\nResponde con las opciones elegidas.", True),
        ("**¿Sigo?**", True),
        ("Which database?", True),
        ("Listo: 12 tests en verde.", False),
        ("Prueba `GET /items?` o https://x.com/a?b=1 y https://x.com/?", False),
        ("```js\nconst x = a ? b : c;\n```\nHecho.", False),
        ("", False),
        (None, False),
    ],
)
def test_asks_user(text, expected):
    from harness.domain.questions import asks_user

    assert asks_user(text) is expected


def test_overview_shows_questions_left_in_the_final_answer(monkeypatch):
    from harness.adapters.inbound.web import server

    def execution(name, key):
        return {"execution_id": name, "project_name": name, "workdir": "/x", "updated_at": "", "conversation_key": key}

    summary = {"events": 2, "last_ts": 1.0, "state": "done", "response": "¿Kafka o RabbitMQ?"}
    monkeypatch.setattr(server, "store", SimpleNamespace(
        summaries=lambda: {"abierta": summary, "vieja": summary, "lista": {**summary, "response": "Hecho."}},
        last_id=lambda: 0,
    ))
    monkeypatch.setattr(server, "memory", SimpleNamespace(
        list_executions=lambda: [execution("abierta", "web"), execution("vieja", None), execution("lista", "cli")]
    ))
    monkeypatch.setattr(server.web, "status", lambda key: {})
    items = {e["execution_id"]: e for e in TestClient(server.app).get("/api/overview").json()["executions"]}
    assert (items["abierta"]["state"], items["abierta"]["question"]) == ("waiting", "¿Kafka o RabbitMQ?")
    for name in ("vieja", "lista"):
        assert (items[name]["state"], items[name]["question"]) == ("done", None)
