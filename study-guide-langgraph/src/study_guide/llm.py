import time

from langchain_core.language_models import BaseChatModel

DEFAULT_MODEL_NAME = "qwen3.5:4b"


def get_default_model() -> BaseChatModel:
    # Imported lazily so the package can be used (and tested) without Ollama.
    from langchain_ollama import ChatOllama

    return ChatOllama(model=DEFAULT_MODEL_NAME, temperature=0)


def ask(model: BaseChatModel, system: str, user: str) -> str:
    response = model.invoke([
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ])
    return response.content


def run_node(model: BaseChatModel, name: str, system: str, user: str) -> str:
    print(f"Calling node {name}...")
    start = time.time()
    result = ask(model, system, user)
    print(f"Finished {name} in {time.time() - start:.1f}s")
    return result
