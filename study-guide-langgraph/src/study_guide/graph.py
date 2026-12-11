from typing import Optional

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph

from .llm import get_default_model
from .nodes import make_nodes
from .state import StudyState


def build_graph(model: Optional[BaseChatModel] = None):
    model = model or get_default_model()
    graph = StateGraph(StudyState)

    for name, fn in make_nodes(model).items():
        graph.add_node(name, fn)

    # Define the order of execution
    graph.add_edge(START, "planner")
    graph.add_edge("planner", "teacher")
    graph.add_edge("teacher", "quiz_writer")
    graph.add_edge("quiz_writer", END)

    return graph.compile()
