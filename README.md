# GenAI Foundations

Small, local-first AI projects built with [LangChain](https://python.langchain.com/), [LangGraph](https://langchain-ai.github.io/langgraph/) and [Ollama](https://ollama.com). Everything runs locally, with no API keys.

| Project | What it does | Stack |
|---|---|---|
| [agentic-rag](./agentic-rag) | Chat with your own documents (RAG agent with sources) | LangChain agent + middleware, Chroma, Ollama |
| [study-guide-langgraph](./study-guide-langgraph) | Turns a topic into outline, notes and quiz | LangGraph `StateGraph`, Ollama |

## Prerequisites
- Python 3.10+
- [Ollama](https://ollama.com) running, with the models pulled:

```powershell
ollama pull qwen3.5:4b
ollama pull nomic-embed-text
```

## agentic-rag

A retrieval-augmented question-answering agent over local Markdown docs (sample Kubernetes docs are included in `src/docs`).

- `documents.py` loads and chunks the docs (1000 chars, 200 overlap).
- `vectorstore.py` embeds the chunks with `nomic-embed-text` and persists them in Chroma (`src/db`, generated on first run).
- `agent.py` builds a LangChain agent whose middleware retrieves the top 5 chunks before each model call and injects them as context.
- `cli.py` provides an interactive loop that prints the answer and the source files used.
- Settings (models, chunk sizes, `k`, prompt) live in `config.py`.

Run from the `src` folder (paths are relative):

```powershell
cd agentic-rag\src
pip install langchain langchain-ollama langchain-chroma langchain-community langchain-text-splitters
python -m rag_agent
```

Type `exit` to quit. Put your own `.md` files in `src/docs` to query them; delete `src/db` to re-index.

## study-guide-langgraph

Give it a topic and it runs a LangGraph pipeline, **planner → teacher → quiz_writer**, to produce an outline, notes and review questions with a local model.

```powershell
cd study-guide-langgraph
pip install -e .
study-guide "Photosynthesis"
```

See its [README](./study-guide-langgraph/README.md) for the graph design, call flow and planned upgrades.
