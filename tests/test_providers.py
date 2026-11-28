"""The live providers' response parsing and on-disk replay cache, with the SDK client replaced by a stub."""
import asyncio
from types import SimpleNamespace as NS

from answershare.providers import GeminiProvider


class FakeModels:
    def __init__(self):
        self.calls = 0

    async def generate_content(self, model, contents, config):
        self.calls += 1
        chunk = NS(web=NS(uri="https://www.g2.example/compare"))
        return NS(text="**Asana** is popular.", candidates=[NS(grounding_metadata=NS(grounding_chunks=[chunk]))],
                  usage_metadata=NS(prompt_token_count=120, candidates_token_count=300, thoughts_token_count=50))


def test_gemini_parsing_cost_and_replay(tmp_path):
    p = GeminiProvider.__new__(GeminiProvider)
    p.name, p.model, p.grounding, p.cache = "gemini", "gemini-2.5-flash", True, tmp_path
    models = FakeModels()
    p.client = NS(aio=NS(models=models))
    out = asyncio.run(p.ask("best pm tool?", 0))
    assert out["text"].startswith("**Asana**") and out["grounding_urls"] == ["https://www.g2.example/compare"]
    assert out["input_tokens"] == 120 and out["output_tokens"] == 350          # thinking tokens are billed as output
    assert abs(p.cost(120, 350) - (120 * 0.30 + 350 * 2.50) / 1e6) < 1e-12
    again = asyncio.run(p.ask("best pm tool?", 0))
    assert again == out and models.calls == 1                                   # replayed from the cache
    asyncio.run(p.ask("best pm tool?", 1))
    assert models.calls == 2                                                    # a new run is a new sample
