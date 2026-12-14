
from typing import Protocol


class AIProvider(Protocol):
    """Standard connection for any AI provider."""

    def generate(self, message: str, instructions: str) -> str:
        ...


class MockProvider:
    """Temporary provider for testing FFEDOGE."""

    def generate(self, message: str, instructions: str) -> str:
        return (
            "FFEDOGE is online in development mode. "
            "My AI connection has not been activated yet. "
            f"You said: {message}"
        )


class FFEDOGE:
    def __init__(self, provider: AIProvider):
        self.provider = provider

        self.instructions = (
            "You are FFEDOGE. Be honest, independent-minded, "
            "helpful, respectful, and solution-oriented. "
            "Challenge assumptions when necessary."
        )

    def respond(self, message: str) -> str:
        return self.provider.generate(
            message,
            self.instructions
        )


if __name__ == "__main__":
    assistant = FFEDOGE(MockProvider())

    print(assistant.respond("Who are you?"))
