import logging
from types import SimpleNamespace

import pytest

from backend.core.config import Settings
from backend.memory import embedder
from backend.security.secret_redaction import redact_secrets
from backend.tools import llm_client

GROQ_KEY = "gsk_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
OPENAI_KEY = "sk-proj-" + "abcdefghijklmnopqrstuvwxyz012345"
PRIVATE_KEY = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA7\n-----END RSA PRIVATE KEY-----"
DIFF_WITH_SECRETS = (
    f'+GROQ_API_KEY = "{GROQ_KEY}"\n'
    f"+client = OpenAI(api_key='{OPENAI_KEY}')\n"
    "+DATABASE_URL = 'postgres://admin:hunter2-prod-pw@db.internal:5432/app'\n"
    '+password = "CorrectHorseBatteryStaple"\n'
    f"+{PRIVATE_KEY.replace(chr(10), chr(10) + '+')}\n"
)
RAW_SECRETS = (
    GROQ_KEY,
    OPENAI_KEY,
    "hunter2-prod-pw",
    "CorrectHorseBatteryStaple",
    "MIIEowIBAAKCAQEA7",
)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (f'key = "{GROQ_KEY}"', "groq_api_key"),
        (f"key = '{OPENAI_KEY}'", "openai_api_key"),
        ("token ghp_" + "a" * 36, "github_token"),
        ("AKIA" + "ABCDEFGHIJKLMNOP", "aws_access_key_id"),
        ("Authorization: Bearer abcdefghijklmnop1234", "bearer_token"),
        ("redis://user:s3cr3tpw@cache:6379/0", "url_password"),
        ('client_secret: "f00b4rb4zqux"', "secret_assignment"),
        (PRIVATE_KEY, "private_key"),
    ],
)
def test_redacts_each_secret_kind_and_names_it(text: str, kind: str) -> None:
    result = redact_secrets(text)

    assert result.counts == {kind: 1}
    assert f"[REDACTED_SECRET:{kind}]" in result.text


@pytest.mark.parametrize(
    "text",
    [
        "api_key: str | None = None",
        'password = ""',
        "def get_secret(name): return vault.read(name)",
        "https://example.com/path?x=1",
        "sk-short",
    ],
)
def test_leaves_secret_shaped_names_without_values_untouched(text: str) -> None:
    result = redact_secrets(text)

    assert result.text == text
    assert result.total == 0


def test_placeholder_is_not_redacted_twice() -> None:
    result = redact_secrets(f'api_key = "{OPENAI_KEY}"')

    assert result.counts == {"openai_api_key": 1}


class _FakeChatCompletions:
    def __init__(self, sent: list[dict]) -> None:
        self._sent = sent

    async def create(self, **kwargs):
        self._sent.append(kwargs)
        message = SimpleNamespace(content='{"findings": []}')
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


def _fake_openai_sdk(sent: list[dict]):
    class FakeAsyncOpenAI:
        def __init__(self, **kwargs) -> None:
            self.chat = SimpleNamespace(completions=_FakeChatCompletions(sent))

            async def create_embedding(**embed_kwargs):
                sent.append(embed_kwargs)
                return SimpleNamespace(data=[SimpleNamespace(embedding=[0.0])])

            self.embeddings = SimpleNamespace(create=create_embedding)

    return FakeAsyncOpenAI


def _assert_no_raw_secret(payload: object) -> None:
    rendered = repr(payload)
    for secret in RAW_SECRETS:
        assert secret not in rendered, f"raw secret {secret[:6]}... reached the hosted request"
    assert "[REDACTED_SECRET:" in rendered


@pytest.mark.parametrize("client_class", [llm_client.OpenAILLMClient, llm_client.GroqLLMClient])
async def test_openai_compatible_hosted_clients_send_only_redacted_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, client_class
) -> None:
    sent: list[dict] = []
    monkeypatch.setattr("openai.AsyncOpenAI", _fake_openai_sdk(sent))
    caplog.set_level(logging.INFO, logger="backend.security.secret_redaction")

    await client_class("test-key").complete_json(
        system="system prompt", user=DIFF_WITH_SECRETS, model="m"
    )

    _assert_no_raw_secret(sent[0]["messages"])
    assert "redacted 5 secret(s)" in caplog.text
    for secret in RAW_SECRETS:
        assert secret not in caplog.text


async def test_anthropic_client_sends_only_redacted_text(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict] = []

    class FakeMessages:
        async def create(self, **kwargs):
            sent.append(kwargs)
            block = SimpleNamespace(type="text", text='{"findings": []}')
            return SimpleNamespace(content=[block], usage=None)

    class FakeAsyncAnthropic:
        def __init__(self, **kwargs) -> None:
            self.messages = FakeMessages()

    monkeypatch.setattr("anthropic.AsyncAnthropic", FakeAsyncAnthropic)

    await llm_client.AnthropicLLMClient("test-key").complete_json(
        system=f"context: {GROQ_KEY}", user=DIFF_WITH_SECRETS, model="m"
    )

    _assert_no_raw_secret({"system": sent[0]["system"], "messages": sent[0]["messages"]})


async def test_openai_embedding_request_is_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict] = []
    monkeypatch.setattr("openai.AsyncOpenAI", _fake_openai_sdk(sent))
    settings = Settings(embedding_provider="openai", openai_api_key="test-key")

    await embedder.embed_text(DIFF_WITH_SECRETS, settings)

    _assert_no_raw_secret(sent[0]["input"])


async def test_gemini_embedding_request_is_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[object] = []

    class FakeModels:
        async def embed_content(self, **kwargs):
            sent.append(kwargs["contents"])
            return SimpleNamespace(embeddings=[SimpleNamespace(values=[0.0])])

    class FakeClient:
        def __init__(self, **kwargs) -> None:
            self.aio = SimpleNamespace(models=FakeModels())

    monkeypatch.setattr("google.genai.Client", FakeClient)
    settings = Settings(embedding_provider="gemini", gemini_api_key="test-key")

    await embedder.embed_text(DIFF_WITH_SECRETS, settings)

    _assert_no_raw_secret(sent[0])


async def test_local_ollama_requests_are_not_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict] = []
    monkeypatch.setattr("openai.AsyncOpenAI", _fake_openai_sdk(sent))

    await llm_client.OllamaLLMClient().complete_json(
        system="system prompt", user=DIFF_WITH_SECRETS, model="m"
    )

    assert GROQ_KEY in repr(sent[0]["messages"])
