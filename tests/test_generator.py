from types import SimpleNamespace

import pytest

from hrag import generator
from hrag.generator import GeminiGenerator, TemplateGenerator
from hrag.ports import Passage


def _passages() -> list[Passage]:
    return [
        Passage(id="1", title="Kannel Library", text="Kannelpolku 6. Phone 09-123.", source_url="", score=3),
        Passage(id="2", title="Malmi Library", text="Malmi 2. Phone 09-456.", source_url="", score=2),
        Passage(id="3", title="Itis Library", text="Itis 3. Phone 09-789.", source_url="", score=1),
        Passage(id="4", title="Extra Library", text="Extra 4. Phone 09-000.", source_url="", score=0),
    ]


def test_template_generator_no_answer_when_no_passages():
    answer = TemplateGenerator().generate("Where is the library?", [])
    assert answer.no_answer
    assert answer.citations == ()
    assert answer.model == "template"


def test_template_generator_cites_top_three():
    answer = TemplateGenerator().generate("library?", _passages())
    assert not answer.no_answer
    assert answer.citations == ("1", "2", "3")
    assert "Kannel Library" in answer.text
    assert "[1]" in answer.text
    assert "Extra Library" not in answer.text


class FakeResponse:
    def __init__(self, text: str) -> None:
        self.text = text


class FakeClient:
    def __init__(self, text: str) -> None:
        self.text = text
        self.last_prompt: str | None = None

    def generate_content(self, prompt: str) -> FakeResponse:
        self.last_prompt = prompt
        return FakeResponse(self.text)


def test_gemini_generator_no_answer_when_no_passages():
    client = FakeClient("irrelevant")
    answer = GeminiGenerator(client=client).generate("q", [])
    assert answer.no_answer
    assert client.last_prompt is None


def test_gemini_generator_parses_known_citations_and_prompt_shape():
    client = FakeClient("The library is at Kannelpolku 6 [1].")
    passages = _passages()
    answer = GeminiGenerator(client=client).generate("Where is the library?", passages)
    assert answer.citations == ("1",)
    assert not answer.no_answer
    assert client.last_prompt is not None
    assert '<passage id="1">' in client.last_prompt
    assert "Where is the library?" in client.last_prompt


def test_gemini_generator_drops_unknown_citations():
    client = FakeClient("See [1] and [999].")
    answer = GeminiGenerator(client=client).generate("q", _passages())
    assert answer.citations == ("1",)


def test_gemini_generator_default_model_name():
    generator = GeminiGenerator(client=FakeClient("x"))
    assert generator.model_name == "gemini-2.5-flash"


class _FlakyClient:
    """Raises a 429 for the first `failures` calls, then answers."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    def generate_content(self, prompt: str):
        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError(
                "429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'status': 'RESOURCE_EXHAUSTED'}}"
            )
        return SimpleNamespace(text="Kallion kirjasto [1]")


def test_retries_a_429_then_succeeds(monkeypatch):
    monkeypatch.setattr(generator.time, "sleep", lambda _s: None)
    client = _FlakyClient(failures=2)
    gen = generator.GeminiGenerator(client=client)

    answer = gen.generate("Missä on kirjasto?", [Passage(id="1", title="Kallio", text="Kallion kirjasto", source_url="", score=1)])

    assert client.calls == 3
    assert answer.citations == ("1",)


def test_gives_up_as_upstream_busy_not_as_a_crash(monkeypatch):
    monkeypatch.setattr(generator.time, "sleep", lambda _s: None)
    client = _FlakyClient(failures=99)
    gen = generator.GeminiGenerator(client=client)

    with pytest.raises(generator.UpstreamBusy):
        gen.generate("Missä on kirjasto?", [Passage(id="1", title="Kallio", text="Kallion kirjasto", source_url="", score=1)])

    assert client.calls == generator.MAX_GENERATE_ATTEMPTS
