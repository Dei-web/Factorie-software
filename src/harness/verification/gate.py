"""Puerta de salida: una petición que cambió código no termina hasta que el harness la comprueba.

Cuando el equipo dice «terminado», el harness verifica el proyecto él mismo. Si falla, devuelve los
errores al equipo para que los corrija, hasta ``max_fix_rounds`` veces. Si aun así falla, la respuesta
al usuario empieza diciendo que NO está terminado, diga lo que diga el agente.
"""

from collections.abc import Callable
from typing import Any

from harness.config.agent_config import FactorieConfig
from harness.observability.tracer import FlowTracer
from harness.policies.budget import TokenBudget
from harness.verification.files import fingerprint
from harness.verification.report import Check, Report
from harness.verification.verifier import Stopped, verify

FIX_PROMPT = """[Verificación automática del harness — ronda {round} de {rounds}]
Has dado el trabajo por terminado, pero el harness ha instalado el proyecto desde cero, ha ejecutado sus \
pruebas y ha arrancado sus aplicaciones, y esto falla:

{failures}

Corrige la causa de cada fallo (si coordinas un equipo, delega en `coding_agent` con el comando y el error \
exactos, agrupando los que tengan la misma causa). Son resultados reales, no un problema de tu entorno: no \
los descartes, no borres ni debilites pruebas y no silencies errores (`except: pass`, `|| true`). Si crees que \
un fallo viene de la verificación y no del proyecto, no lo rodees en el código: explícalo en tu respuesta. \
Comprueba con `verify_project` antes de responder. Al terminar, el harness lo verificará otra vez."""

REMINDER = """

[Dato del harness: la última verificación automática de este proyecto FALLÓ y el código no ha cambiado. No \
digas que está listo. Fallos:
{failures}]"""


class VerificationGate:
    def __init__(self, config: FactorieConfig, machine, tracer: FlowTracer, budget: TokenBudget):
        self.settings = config.verification
        self.machine = machine
        self.tracer = tracer
        self.budget = budget
        self.active = False  # verificando ahora: no hay ningún agente al que cancelar
        self._stop = False
        self._round = 0
        self._baseline = ""
        self._verify = lambda: verify(machine, config, lambda: self._stop)

    # ---------------------------------------------------------------------- petición
    def start(self) -> str:
        """Nueva petición. Devuelve lo que el agente debe saber de la última verificación."""
        self._stop, self._round = False, 0
        if not self.settings.enabled:
            return ""
        self._baseline = fingerprint(self.machine.workdir)
        last = self._last_failure()
        return REMINDER.format(failures=last.for_agent(4000)) if last else ""

    def stop(self) -> None:
        self._stop = True

    def finish(self, result: Any, run: Callable[[str], Any]) -> tuple[Any, str, bool]:
        """(resultado, respuesta para el usuario, cancelada). ``run`` envía un mensaje al agente."""
        while True:
            response = str(result)
            if result.stop_reason in {"interrupt", "cancelled"} or not self.settings.enabled:
                return result, response, result.stop_reason == "cancelled"
            current = fingerprint(self.machine.workdir)
            unchanged = current == self._baseline
            # Un proyecto que nunca se ha verificado se comprueba aunque esta vez no cambie nada.
            if unchanged and (self._round or self._verified_before()):
                # Solo contestó algo. Si el proyecto seguía roto, se recuerda: puede haber dicho «listo».
                last = self._last_failure()
                if last is not None:
                    response = self._close(last, response, current)
                return result, response, False

            self.active = True
            self.tracer.record_verification("running", "Verificando el proyecto", {})
            try:
                report = self._verify()
            except Stopped:
                self.tracer.record_verification("info", "Verificación detenida por el usuario", {"response": response})
                return result, response, True
            except Exception as error:  # un fallo del verificador no debe perder el trabajo del agente
                report = Report([Check("Verificación automática", "skip", f"{type(error).__name__}: {error}")])
            finally:
                self.active = False

            if unchanged and not report.checks:
                # Solo conversación y nada que ejecutar: no se añade ningún informe.
                self._record(report, response, current, "No hay nada que verificar")
                return result, response, False
            if not report.failed or self._round >= self.settings.max_fix_rounds or self.budget.exceeded:
                return result, self._close(report, response, current), False

            self._round += 1
            # Si en esta ronda no cambia nada, no tiene sentido volver a verificar lo mismo.
            self._baseline = current
            self._record(report, "", current, f"La verificación falla: se devuelve al equipo (ronda {self._round})")
            result = run(
                FIX_PROMPT.format(
                    round=self._round, rounds=self.settings.max_fix_rounds, failures=report.for_agent()
                )
            )

    # ----------------------------------------------------------------------- informe
    def _close(self, report: Report, response: str, code: str) -> str:
        failed, skipped, passed = (len(report.of(s)) for s in ("fail", "skip", "ok"))
        if not report.checks:
            title = "Sin verificar: el harness no encontró nada que ejecutar"
        elif failed:
            title = f"NO terminado: fallan {failed} comprobaciones"
        elif not passed:
            title = "Sin verificar: no se pudo comprobar nada"
        else:
            title = f"Verificado: {passed} comprobaciones correctas" + (f", {skipped} sin verificar" if skipped else "")
        icon = "❌" if failed else "✅" if passed else "⚪"
        section = f"## {icon} {title}\n\n{report.summary()}".rstrip()
        if failed:
            text = f"{section}\n\n---\n\nRespuesta del agente (contradice o no resuelve lo anterior):\n\n{response}"
        else:
            text = f"{response}\n\n---\n\n{section}"
        self._record(report, text, code, title)
        return text

    def _record(self, report: Report, response: str, code: str, title: str) -> None:
        status = "error" if report.failed else "ok" if report.of("ok") else "info"
        self.tracer.record_verification(
            status, title, {**report.to_dict(), "response": response, "fingerprint": code}
        )

    def _verified_before(self) -> bool:
        last = self.tracer.last_verification()
        return last is not None and bool(last["data"].get("fingerprint"))

    def _last_failure(self) -> Report | None:
        last = self.tracer.last_verification()
        if last is None or last["status"] != "error" or last["data"].get("fingerprint") != self._baseline:
            return None
        return Report([Check(**check) for check in last["data"].get("checks", [])])
