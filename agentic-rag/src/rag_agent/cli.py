from .agent import build_agent
from .vectorstore import get_vectorstore


def print_sources(context) -> None:
    print("Sources:")
    seen = set()
    for doc in context:
        source = doc.metadata.get("source", "unknown")
        if source not in seen:
            print("-", source)
            seen.add(source)
    print()


def main() -> None:
    agent = build_agent(get_vectorstore())

    print("\nReady! Ask questions about your documents.\n")

    while True:
        question = input("You: ").strip()
        if not question or question.lower() == "exit":
            break

        # State = { "messages": [user msg], "context": [] }
        result = agent.invoke({
            "messages": [{"role": "user", "content": question}],
            "context": [],
        })

        print(f"\nAnswer: {result['messages'][-1].content}\n")
        print_sources(result.get("context", []))
