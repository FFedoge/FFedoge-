
import os
from typing import Protocol
from openai import OpenAI


class AIProvider(Protocol):
    """Standard connection for any AI provider."""

    def generate(self, message: str, instructions: str) -> str:
        ...


class OpenAIProvider:
    """Real AI connection for FFEDOGE."""

    def __init__(self):
        self.client = OpenAI(
            api_key=os.environ.get("OPENAI_API_KEY")
        )
        self.model = os.getenv("OPENAI_MODEL", "gpt-5.5")

    def generate(self, message: str, instructions: str) -> str:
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
