# Study Guide (LangGraph + Ollama)

Give it a topic and it generates a study guide: **outline → notes → review questions**.
It uses a local Ollama model (`qwen3.5:4b`) orchestrated as a [LangGraph](https://langchain-ai.github.io/langgraph/) pipeline.

## Prerequisites
- Python 3.9+
- [Ollama](https://ollama.com) running, with the model pulled: `ollama pull qwen3.5:4b`

## Install and run

From the project root:

```powershell
pip install -e .
study-guide "Photosynthesis"      # or: python -m study_guide "Photosynthesis"
```

Without installing, from the `src` folder:

```powershell
python -m study_guide "Photosynthesis"
```

If no topic is passed, you are prompted for one.

## Project layout

```
src/study_guide/
  __main__.py   # entry for `python -m study_guide`
  cli.py        # main(): args, model warm-up, run graph, print result
  graph.py      # build_graph(): nodes + edges -> compiled graph
  nodes.py      # make_nodes(model): planner, teacher, quiz_writer
  llm.py        # get_default_model(), ask(), run_node()
  state.py      # StudyState (shared state schema)
```

Dependencies flow one way: `cli → graph → nodes → llm / state`.

## Graph flow

```
START → planner → teacher → quiz_writer → END
          │          │           │
       outline     notes       quiz      (state keys written by each node)
```

Shared state (`StudyState`): `topic`, `outline`, `notes`, `quiz`.

| Node | Reads | Writes | Prompt goal |
|---|---|---|---|
| `planner` | `topic` | `outline` | Break the topic into 3 short sections |
| `teacher` | `topic`, `outline` | `notes` | Concise beginner-friendly notes |
| `quiz_writer` | `topic`, `notes` | `quiz` | 3 short review questions |

## Call flow (from `main` to the model)

```
python -m study_guide "Topic"
 └─ __main__.py                      calls main()
     └─ cli.main()
         ├─ argparse                 reads topic (or input() prompt later)
         ├─ llm.get_default_model()  creates ChatOllama(model, temperature=0)
         ├─ model.invoke("Say ready.")   warm-up, so load time isn't billed to a node
         ├─ graph.build_graph(model)
         │    ├─ nodes.make_nodes(model)       node functions bound to the model
         │    ├─ StateGraph(StudyState)
         │    ├─ add_node x3
         │    ├─ add_edge: START→planner→teacher→quiz_writer→END
         │    └─ compile()                     returns the runnable app
         └─ app.invoke({"topic": topic})       LangGraph executes the graph:
              │
              ├─ edge START → planner
              │    planner(state)
              │     └─ llm.run_node(model, "planner", system, topic)
              │          └─ llm.ask() → model.invoke([system, user]) → Ollama
              │     returns {"outline": ...}  → merged into state
              │
              ├─ edge planner → teacher
              │    teacher(state)             uses state["outline"]
              │     └─ run_node → ask → model.invoke → Ollama
              │     returns {"notes": ...}    → merged into state
              │
              ├─ edge teacher → quiz_writer
              │    quiz_writer(state)         uses state["notes"]
              │     └─ run_node → ask → model.invoke → Ollama
              │     returns {"quiz": ...}     → merged into state
              │
              └─ edge quiz_writer → END       final state returned
         └─ prints the study guide
```

Each node makes exactly one model call. `run_node` prints start/finish and elapsed time for it.

## LangGraph features used
- **`StateGraph` with a typed state** (`TypedDict`): one shared state passed through the graph.
- **Nodes as plain functions**: each takes the state and returns a *partial update*; LangGraph merges it into the state (default: overwrite per key).
- **Static edges** (`add_edge`) with the `START` / `END` sentinels to fix execution order.
- **`compile()` → runnable** with `.invoke()`.
- **Dependency injection of the model**: nodes are built by a factory (`make_nodes(model)`), so tests can pass a fake chat model.

## Planned upgrades
- **Conditional edges**: route based on state, e.g. regenerate notes if they're too short.
- **Loops / reflection**: a reviewer node that critiques the quiz and retries (with a recursion limit).
- **Parallel branches**: generate notes and flashcards at the same time, then join.
- **Reducers** (`Annotated[list, operator.add]`): accumulate values such as message history.
- **`Send` API (map-reduce)**: one notes/quiz run per outline section.
- **Streaming** (`app.stream`): show per-node updates or tokens live instead of waiting for the end.
- **Checkpointing** (`MemorySaver` / SQLite): persist state per `thread_id`, resume and replay.
- **Human-in-the-loop** (`interrupt`): approve or edit the outline before notes are written.
- **Tools / RAG**: web search or document retrieval node for grounded notes.
- **Structured output**: Pydantic schemas for outline and quiz instead of free text.
- **Subgraphs / multi-agent**: split into reusable sub-workflows with a supervisor.
- **Retry policies and caching** on nodes; **LangGraph Studio** for visualization.
- **Tests**: pytest with a fake chat model.
