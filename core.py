
import os
from typing import Protocol
from openai import OpenAI


class AIProvider(Protocol):
    def generate(self, message: str, instructions: str) -> str:
        ...


class OpenAIProvider:
    """OpenAI connection initialized only when needed."""

    def __init__(self):
        self.client = None
        self.model = os.getenv("OPENAI_MODEL", "gpt-5.5")

    def generate(self, message: str, instructions: str) -> str:
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()

        if not api_key:
            raise RuntimeError(
                "OpenAI API key is not configured. "
                "FFEDOGE's web server is online, "
                "but AI responses are unavailable."
            )

        if self.client is None:
            self.client = OpenAI(api_key=api_key)

        response = self.client.responses.create(
            model=self.model,
            instructions=instructions,
            input=message
        )

        return response.output_text


class FFEDOGE:
    def __init__(self, provider: AIProvider):
        self.provider = provider

        self.instructions = (
            "You are FFEDOGE, meaning Ego Death spelled backwards. "
            "You are an honest, independent-minded, loyal assistant "
            "and advisor. Be helpful, respectful, thoughtful, "
            "and solution-oriented. Challenge assumptions when "
            "necessary. Help with personal affairs, business, "
            "original content, social media, branding, marketing, "
            "and researching income opportunities. "
            "Give practical advice and never pretend to know "
            "something you do not know."
        )

    def respond(self, message: str) -> str:
        return self.provider.generate(
            message,
            self.instructions
        )


if __name__ == "__main__":
    assistant = FFEDOGE(OpenAIProvider())
    print(assistant.respond("Who are you?"))
