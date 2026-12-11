from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain_core.documents import Document
from langchain_core.messages import SystemMessage
from langchain_ollama import ChatOllama

from .config import CHAT_MODEL, RETRIEVAL_K, SYSTEM_PROMPT


# Agent has the standard messages field, plus an extra context field where we'll store retrieved documents
# State = { "messages": [], "context": [] }
class State(AgentState):
    context: list[Document]


class RetrieveDocumentsMiddleware(AgentMiddleware[State]):
    state_schema = State

    def __init__(self, vector_store):
        self.vector_store = vector_store

    def before_model(self, state: State) -> dict[str, Any] | None:
        # Latest user message is the query
        query = str(state["messages"][-1].content)

        # Retrieve top matching chunks
        docs = self.vector_store.similarity_search(query, k=RETRIEVAL_K)
        print(f"Found {len(docs)} chunks. Adding to context and sending it to the model...")

        context = "\n\n".join(
            f"Source: {doc.metadata.get('source', 'unknown')}\n{doc.page_content}"
            for doc in docs
        )

        # Add a system message with the context; the user's message stays intact in the history.
        return {
            "messages": [SystemMessage(content=f"{SYSTEM_PROMPT}\n\nContext:\n{context}")],
            "context": docs,
        }


def build_agent(vector_store):
    return create_agent(
        model=ChatOllama(model=CHAT_MODEL, temperature=0),
        tools=[],  # No tools yet as retrieval happens in middleware
        middleware=[RetrieveDocumentsMiddleware(vector_store)],
        state_schema=State,
    )
