import argparse
from typing import Optional, Sequence

from .graph import build_graph
from .llm import get_default_model


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog="study-guide")
    parser.add_argument("topic", nargs="?", help="Study topic (prompted if omitted)")
    args = parser.parse_args(argv)

    model = get_default_model()
    print("Warming up model...")
    model.invoke("Say ready.")
    print("Model ready.\n")

    topic = (args.topic or input("Enter a study topic: ")).strip()
    result = build_graph(model).invoke({"topic": topic})

    print(
        f"\n# Study Guide: {topic}\n\n"
        f"## Outline\n{result['outline']}\n\n"
        f"## Notes\n{result['notes']}\n\n"
        f"## Review Questions\n{result['quiz']}\n"
    )
