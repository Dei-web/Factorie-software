"""Verificación automática: lo que el harness comprueba cuando el agente dice «terminado»."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.config.agent_config import FactorieConfig, ShellRule, TerminalPolicy
from harness.execution.runtime import LocalRuntime
from harness.verification import compose, gate as gate_module
from harness.verification.files import fingerprint, walk
from harness.verification.gate import VerificationGate
from harness.verification.report import Check, Report
from harness.verification.verifier import Verifier, _find_apps, _import_candidates


def write(root: Path, files: dict[str, str]) -> Path:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root


def status(report: Report) -> dict[str, str]:
    return {c.name: c.status for c in report.checks}


# ------------------------------------------------------------------------------- archivos
def test_files_ignore_links_and_docs(tmp_path):
    secret = tmp_path / "secreto.txt"
    secret.write_text("clave")
    root = write(tmp_path / "p", {"a.py": "x = 1", "README.md": "hola", ".venv/b.py": "", "node_modules/c.js": ""})
    (root / "enlace.py").symlink_to(secret)
    assert [f.name for f in walk(root)] == ["README.md", "a.py"]
    before = fingerprint(root)
    (root / "README.md").write_text("otra cosa")
    assert fingerprint(root) == before
    (root / "a.py").write_text("x = 2")
    assert fingerprint(root) != before


# -------------------------------------------------------------------------------- compose
COMPOSE = """
services:
  db:
    image: postgres:${PG_VERSION:-16}
    environment: {POSTGRES_USER: shop, POSTGRES_DB: shop}
  api:
    build: {context: ., dockerfile: api/Dockerfile}
    environment:
      - DATABASE_URL=postgresql://shop:x@db:5432/shop
"""


def check_compose(root, monkeypatch, missing=()):
    asked = []
    monkeypatch.setattr(compose, "image_exists", lambda image: asked.append(image) or image not in missing)
    report = Report()
    stacks = compose.check_stacks(root, walk(root), True, report)
    return report, stacks, asked


def test_compose_wrong_module_and_missing_files(tmp_path, monkeypatch):
    root = write(tmp_path, {
        "docker-compose.yml": COMPOSE,
        "api/Dockerfile": 'FROM python:3.12\nWORKDIR /app\nCOPY nada.txt ./\nCOPY . .\nCMD ["uvicorn", "main:app"]',
        "api/main.py": "",
    })
    report, stacks, asked = check_compose(root, monkeypatch)
    failure = report.of("fail")[0]
    assert "nada.txt" in failure.detail and "/app/main.py" in failure.detail
    assert asked == ["postgres:16", "python:3.12"]
    assert stacks[0].services["api"].env["DATABASE_URL"].endswith("@db:5432/shop")


@pytest.mark.parametrize("dockerfile", [
    'FROM python:3.12\nWORKDIR /app\nCOPY api/ ./\nCMD ["uvicorn", "main:app"]',
    'FROM python:3.12\nWORKDIR /app\nCOPY api/main.py .\nCMD uvicorn main:app --host 0.0.0.0:80',
    'FROM python:3.12\nWORKDIR /app\nCOPY . .\nCMD ["uvicorn", "api.main:app"]',
    'FROM python:3.12\nWORKDIR /app\nENV PYTHONPATH=/app/api\nCOPY . .\nCMD ["uvicorn", "main:app"]',
    'FROM python:3.12\nWORKDIR /app\nCOPY . .\nCMD ["uvicorn", "main:app", "--app-dir", "api"]',
    'FROM python:3.12 AS b\nCOPY . /src\nFROM b\nWORKDIR /app\nCOPY --from=b /src/api .\nCMD ["uvicorn", "main:app"]',
])
def test_compose_valid_dockerfiles(tmp_path, monkeypatch, dockerfile):
    root = write(tmp_path, {"docker-compose.yml": COMPOSE, "api/Dockerfile": dockerfile, "api/main.py": ""})
    report, _, _ = check_compose(root, monkeypatch)
    assert not report.failed, report.summary()
    assert status(report)["Levantar el stack con Docker Compose"] == "skip"


def test_missing_images_and_private_registries(tmp_path, monkeypatch):
    root = write(tmp_path, {"compose.yml": (
        "services:\n  a: {image: 'grafana/loki:2.9'}\n  b: {image: 'interno.local:5000/x:1'}\n"
    )})
    report, _, asked = check_compose(root, monkeypatch, missing={"grafana/loki:2.9"})
    assert "grafana/loki:2.9" in report.of("fail")[0].detail
    assert asked == ["grafana/loki:2.9"]  # nunca se consulta un registro que elija el agente


def test_compose_cannot_leave_the_project(tmp_path, monkeypatch):
    write(tmp_path, {"fuera/Dockerfile": "FROM x"})
    root = write(tmp_path / "p", {"compose.yml": "services:\n  a: {build: ../fuera}\n"})
    report, stacks, _ = check_compose(root, monkeypatch)
    assert "fuera del proyecto" in report.of("fail")[0].detail
    assert stacks[0].services["a"].context is None


def test_invalid_compose(tmp_path, monkeypatch):
    report, _, _ = check_compose(write(tmp_path, {"compose.yml": "services: [\n"}), monkeypatch)
    assert report.failed


# ------------------------------------------------------------------------------ verificador
def test_find_apps_and_candidates(tmp_path):
    assert _find_apps("from fastapi import FastAPI\napp = FastAPI()\n") == [("app", "asgi")]
    assert _find_apps("import flask\nweb = flask.Flask(__name__)\n") == [("web", "wsgi")]
    assert _find_apps("app = create_app()\n") == [("app", "asgi")]
    assert _find_apps("def f():\n    app = FastAPI()\n") == []
    assert _import_candidates(tmp_path, tmp_path / "src/main.py") == [(tmp_path, "src.main"), (tmp_path / "src", "main")]
    assert _import_candidates(tmp_path, tmp_path / "order-service/infra/main.py")[0] == (
        tmp_path / "order-service", "infra.main")


PYPROJECT = '[project]\nname = "demo"\nversion = "0"\nrequires-python = ">=3.12"\ndependencies = ["fastapi", "uvicorn"]\n'


def verify(root, **kwargs):
    return Verifier(LocalRuntime(root), **kwargs).run()


def test_working_project_passes_and_is_not_modified(tmp_path):
    root = write(tmp_path, {
        "pyproject.toml": PYPROJECT,
        "main.py": "from fastapi import FastAPI\napp = FastAPI()\n\n@app.get('/items')\ndef items():\n    return []\n",
        "tests/test_main.py": "from main import items\n\ndef test_items():\n    assert items() == []\n",
    })
    report = verify(root)
    assert status(report) == {
        "Sintaxis de Python": "ok", "Instalar raíz desde cero": "ok", "Pruebas de raíz": "ok", "Arrancar main.py": "ok",
    }, report.for_agent()
    assert sorted(p.name for p in root.iterdir()) == ["main.py", "pyproject.toml", "tests"]


def test_passing_tests_do_not_hide_an_app_that_fails(tmp_path):
    root = write(tmp_path, {
        "pyproject.toml": PYPROJECT,
        "roto.py": "from fastapi import FastAPI\nimport modulo_que_no_existe\napp = FastAPI()\n",
        "falla.py": "from fastapi import FastAPI\napp = FastAPI()\n\n@app.get('/x')\ndef x():\n    return 1 / 0\n",
        "tests/test_nada.py": "def test_nada():\n    assert True\n",
    })
    report = verify(root)
    result = status(report)
    assert result["Pruebas de raíz"] == "ok"
    assert result["Arrancar roto.py"] == result["Arrancar falla.py"] == "fail"
    text = report.for_agent()
    assert "modulo_que_no_existe" in text and "GET /x -> 500" in text and "ZeroDivisionError" in text


def test_terminal_policy_is_respected(tmp_path):
    root = write(tmp_path, {"tests/test_a.py": "def test_a():\n    open('/tmp/no-debe', 'w')\n"})
    policy = TerminalPolicy(default_action="allow", rules=[ShellRule(pattern="uv run*", action="ask")])
    report = verify(root, terminal=policy)
    assert status(report)["Pruebas de raíz"] == "skip"


# ------------------------------------------------------------------------- puerta de salida
class FakeTracer:
    def __init__(self):
        self.events = []

    def record_verification(self, state, title, data):
        self.events.append({"status": state, "title": title, "data": data})

    def last_verification(self):
        return self.events[-1] if self.events else None


class Result(str):
    stop_reason = "end_turn"


BAD = Report([Check("Arrancar api", "fail", "ImportError: x", "uvicorn api:app")])
GOOD = Report([Check("Arrancar api", "ok")])


def make_gate(tmp_path, monkeypatch, reports, rounds=3, enabled=True):
    config = FactorieConfig()
    config.verification.enabled, config.verification.max_fix_rounds = enabled, rounds
    queue = list(reports)

    def run(self):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(gate_module, "verify", lambda *a: run(None))
    root = write(tmp_path, {"a.py": "0"})
    budget = SimpleNamespace(exceeded=False)
    gate = VerificationGate(config, LocalRuntime(root), FakeTracer(), budget)
    gate.start()
    sent = []

    def agent(message):
        sent.append(message)
        (root / "a.py").write_text(str(len(sent)) + "x")
        return Result("Listo")

    return gate, agent, sent, root, budget


def test_failures_go_back_to_the_team_until_it_works(tmp_path, monkeypatch):
    gate, agent, sent, _, _ = make_gate(tmp_path, monkeypatch, [BAD, BAD, GOOD])
    _, response, _ = gate.finish(agent("tarea"), agent)
    assert len(sent) == 3 and "ImportError: x" in sent[1] and "uvicorn api:app" in sent[1]
    assert response.startswith("Listo") and "✅ Verificado" in response


def test_never_says_done_if_it_still_fails(tmp_path, monkeypatch):
    gate, agent, sent, _, _ = make_gate(tmp_path, monkeypatch, [BAD] * 3, rounds=2)
    _, response, _ = gate.finish(agent("tarea"), agent)
    assert len(sent) == 3 and response.startswith("## ❌ NO terminado")
    assert gate.tracer.events[-1]["status"] == "error"
    # En la siguiente petición el agente lo sabe, y contestar «listo» sin cambiar nada no lo tapa.
    assert "FALLÓ" in gate.start()
    _, response, _ = gate.finish(Result("Todo listo"), agent)
    assert response.startswith("## ❌ NO terminado") and len(sent) == 3


def test_no_changes_no_verification(tmp_path, monkeypatch):
    gate, agent, sent, root, _ = make_gate(tmp_path, monkeypatch, [])
    gate.tracer.record_verification("ok", "", {"fingerprint": "anterior"})
    gate.tracer.events[0]["data"]["checks"] = []
    (root / "spec.md").write_text("solo documentación")
    assert gate.finish(Result("Hola"), agent)[1] == "Hola"
    assert len(gate.tracer.events) == 1


def test_a_project_never_verified_is_checked_even_without_changes(tmp_path, monkeypatch):
    gate, agent, sent, _, _ = make_gate(tmp_path, monkeypatch, [BAD, GOOD])
    _, response, _ = gate.finish(Result("No es culpa mía, es la red"), agent)
    assert len(sent) == 1 and "✅ Verificado" in response

    gate, agent, sent, _, _ = make_gate(tmp_path, monkeypatch, [Report()])
    assert gate.finish(Result("Hola"), agent)[1] == "Hola"


def test_unverified_is_not_presented_as_working(tmp_path, monkeypatch):
    for report in (Report(), Report([Check("x", "skip", "sin red")]), RuntimeError("roto")):
        gate, agent, _, _, _ = make_gate(tmp_path, monkeypatch, [report])
        _, response, _ = gate.finish(agent("tarea"), agent)
        assert "⚪ Sin verificar" in response and "✅" not in response


def test_interrupt_stop_budget_and_disabled(tmp_path, monkeypatch):
    gate, agent, sent, _, _ = make_gate(tmp_path, monkeypatch, [])
    asking = agent("tarea")
    asking.stop_reason = "interrupt"
    assert gate.finish(asking, agent)[0] is asking

    gate, agent, sent, _, _ = make_gate(tmp_path, monkeypatch, [gate_module.Stopped()])
    assert gate.finish(agent("tarea"), agent)[2] is True
    assert gate.active is False

    gate, agent, sent, _, budget = make_gate(tmp_path, monkeypatch, [BAD])
    budget.exceeded = True
    assert gate.finish(agent("tarea"), agent)[1].startswith("## ❌") and len(sent) == 1

    gate, agent, sent, _, _ = make_gate(tmp_path, monkeypatch, [], enabled=False)
    assert gate.finish(agent("tarea"), agent)[1] == "Listo"


def test_summary_shows_the_error_not_the_last_line():
    report = Report([Check("Instalar", "fail", "Traceback\n  ValueError: falta el paquete\n\nhint: mira la ayuda")])
    assert report.summary() == "- ❌ Instalar — ValueError: falta el paquete"


def test_submit_task_uses_the_gate(tmp_path, monkeypatch):
    from harness.aplication.services.submit_task import SubmitTask

    gate, agent, sent, _, budget = make_gate(tmp_path, monkeypatch, [BAD, GOOD])
    budget.reset = lambda: None

    def call(message):
        result = agent(message)
        result.interrupts = None
        return result

    service = SubmitTask()
    conversation = {
        "agent": call, "execution": SimpleNamespace(execution_id="e"), "is_new": False, "gate": gate, "budget": budget,
        "runtime": SimpleNamespace(ensure=lambda: False), "tracer": gate.tracer, "workdir": tmp_path,
    }
    service.conversations["cli"] = conversation
    monkeypatch.setattr(service, "_get_conversation", lambda *a: conversation)
    call.messages = []
    # `agent.messages` se consulta en la primera petición.
    result = service.submit("haz algo")
    assert sent[0] == "haz algo" and "ronda 1" in sent[1]
    assert "✅ Verificado" in result.response and not result.cancelled


# ---------------------------------------------------------------------- Compose en el host
def test_isolated_stack_cannot_touch_user_resources(tmp_path):
    from harness.verification.stack import isolate, outside_mounts

    config = {
        "name": "tienda",
        "volumes": {"datos": {"name": "datos_reales"}},
        "services": {
            "api": {"build": {"context": "."}, "image": "mia:1", "container_name": "api", "ports": [{"target": 80, "published": "80"}]},
            "db": {"image": "postgres:16", "ports": [{"target": 5432, "published": "5432"}],
                   "volumes": [{"type": "bind", "source": "/var/run/docker.sock"}]},
        },
    }
    assert isolate(config, "v1") == ""
    assert config["volumes"]["datos"]["name"] == "v1_datos"
    api, db = config["services"]["api"], config["services"]["db"]
    assert "container_name" not in api and "image" not in api and "ports" not in db
    assert api["ports"] == [{"target": 80, "host_ip": "127.0.0.1", "protocol": "tcp"}]
    assert outside_mounts(config, tmp_path) == ["db: /var/run/docker.sock"]
    assert isolate({"services": {}, "volumes": {"d": {"external": True}}}, "v1")
    assert isolate({"services": {"a": {"privileged": True}}}, "v1")


SERVER = (
    "import http.server, sys\n"
    "class H(http.server.BaseHTTPRequestHandler):\n"
    "    def do_GET(self):\n"
    "        self.send_response(500 if self.path == '/health' and CODE else 200); self.end_headers()\n"
    "http.server.HTTPServer(('0.0.0.0', 8000), H).serve_forever()\n"
)


@pytest.mark.parametrize("source, expected", [
    ("CODE = 0\n" + SERVER, "ok"), ("CODE = 1\n" + SERVER, "GET /health -> 500"), ("raise SystemExit('roto')", "roto"),
])
def test_compose_really_runs(tmp_path, source, expected):
    import subprocess

    from harness.verification.stack import run_stack

    base = "python:3.12-slim"
    if subprocess.run(["docker", "image", "inspect", base], capture_output=True).returncode:
        pytest.skip(f"falta {base}")
    root = write(tmp_path / "p", {
        "compose.yml": "services:\n  api:\n    build: .\n    container_name: fijo\n    ports: ['${PORT}:8000']\n",
        ".env.example": "PORT=5432\n",
        "Dockerfile": f"FROM {base}\nCOPY s.py /s.py\nCMD [\"python\", \"-u\", \"/s.py\"]\n",
        "s.py": source,
    })
    verifier = Verifier(LocalRuntime(root))
    verifier.deadline = float("inf")
    run_stack(root, root / "compose.yml", verifier.report, verifier._checkpoint, verifier._probe_when_ready)
    check = verifier.report.checks[0]
    assert check.status == ("ok" if expected == "ok" else "fail"), check.detail
    assert expected == "ok" or expected in check.detail
    left = subprocess.run(["docker", "ps", "-aq", "--filter", "name=factorie-verify-"], capture_output=True, text=True)
    assert left.stdout == ""
