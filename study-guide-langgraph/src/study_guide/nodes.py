from langchain_core.language_models import BaseChatModel

from .llm import run_node
from .state import StudyState


def make_nodes(model: BaseChatModel) -> dict:
    """Build the node functions bound to the given model."""

    # Node 1: create the outline
    def planner(state: StudyState) -> dict:
        return {
            "outline": run_node(
                model,
                "planner",
                "Break this topic into 3 short study sections.",
                state["topic"],
            )
        }

    # Node 2: write notes from the outline
    def teacher(state: StudyState) -> dict:
        return {
            "notes": run_node(
                model,
                "teacher",
                "Write short beginner-friendly notes using the outline. Keep it concise.",
                f"Topic: {state['topic']}\n\nOutline:\n{state['outline']}",
            )
        }

    # Node 3: write review questions from the notes
    def quiz_writer(state: StudyState) -> dict:
        return {
            "quiz": run_node(
                model,
                "quiz_writer",
                "Write 3 short review questions based on the notes.",
                f"Topic: {state['topic']}\n\nNotes:\n{state['notes']}",
            )
        }

    return {"planner": planner, "teacher": teacher, "quiz_writer": quiz_writer}
