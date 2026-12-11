from typing import TypedDict


# Shared state passed between nodes.
class StudyState(TypedDict, total=False):
    topic: str
    outline: str
    notes: str
    quiz: str
