import os

from dotenv import load_dotenv
from strands.models.openai import OpenAIModel

from harness.config.agent_config import ENV_PATH, ModelConfig, load_config
from harness.policies.repetition import LoopGuardModel

load_dotenv(ENV_PATH)


def build_model(config: ModelConfig | None = None) -> OpenAIModel:
    """Modelo compatible con OpenAI según la configuración (editable desde el panel web)."""
    config = config or load_config().model
    # Relee .env por si la API key se cambió desde el panel.
    load_dotenv(ENV_PATH, override=True)
    api_key = os.environ.get(config.api_key_env, "")
    if not api_key:
        raise RuntimeError(
            f"Falta la API key: define {config.api_key_env} en .env o desde el panel (Configuración → Modelo)."
        )

    params = {"temperature": config.temperature, "max_tokens": config.max_tokens}
    if config.reasoning_effort:
        params["reasoning_effort"] = config.reasoning_effort
    params.update(config.extra_params)

    return LoopGuardModel(
        client_args={"api_key": api_key, "base_url": config.base_url},
        model_id=config.model_id,
        # Límite conservador: el gestor de contexto compacta antes de llegar aquí.
        context_window_limit=config.context_window,
        params=params,
    )


def __getattr__(name: str):
    # Compatibilidad: `from harness.config.models import model` sigue funcionando.
    if name == "model":
        return build_model()
    raise AttributeError(name)
