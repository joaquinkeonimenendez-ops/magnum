import pytest

from magnum import paths
from magnum.llm import LLMError, extract_html
from magnum.models import Template
from magnum.phases import generate, research

GOOD_HTML = """<!DOCTYPE html>
<!-- name: Copperline | style: navy and copper, serif headlines, split hero -->
<html><body><section id="hero">{{ business_name }} {{ city }} {{ phone }}</section></body></html>"""


class FakeLLM:
    name = "Fake"

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[dict] = []

    def model_label(self, tier):
        return "Sonnet 5.5"

    async def complete(self, prompt, *, system="", tier="fast", web_search=False, max_tokens=4096, on_progress=None):
        self.calls.append({"prompt": prompt, "tier": tier, "web_search": web_search, "max_tokens": max_tokens})
        if on_progress:
            on_progress("searching: plumber websites")
            on_progress("reading: example.com")
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def check(self):
        return None


@pytest.fixture
def validator(monkeypatch):
    """Stands in for magnum.sites.render.validate_template: a template is valid unless it says BROKEN."""
    import magnum.sites.render as render

    monkeypatch.setattr(render, "validate_template", lambda html: ["missing id=contact"] if "BROKEN" in html else [])


@pytest.fixture
def seeds(tmp_path, monkeypatch):
    folder = tmp_path / "seed_templates"
    monkeypatch.setattr(paths, "SEED_TEMPLATES", folder)
    for name in ("harbor", "ember"):
        (folder / "plumber" / name).mkdir(parents=True)
        (folder / "plumber" / name / "index.html").write_text(
            "<style>:root { --primary-color: #d35400; --accent-color: #27ae60; }</style>"
            '<link href="https://fonts.googleapis.com/css2?family=Bebas+Neue&family=Work+Sans:wght@400">',
            encoding="utf-8",
        )
    (folder / "plumber" / "not-a-template").mkdir()
    return folder


def test_seed_templates_register_once(store, seeds):
    first = generate.seed_templates(store, "plumber")
    second = generate.seed_templates(store, "plumber")

    assert [t.name for t in first] == ["ember", "harbor"]
    assert [t.id for t in first] == [t.id for t in second]
    assert all(t.origin == "seed" for t in first)
    assert len(store.templates("plumber")) == 2


def test_seed_templates_for_a_type_with_no_folder(store, seeds):
    assert generate.seed_templates(store, "roofer") == []


async def test_generate_without_an_llm_explains_and_returns_nothing(store, config, capsys):
    assert await generate.run(store, config, None) == []
    assert "needs Claude" in capsys.readouterr().out


async def test_generate_saves_validates_and_registers(store, config, seeds, validator):
    generate.seed_templates(store, "plumber")
    (paths.RESEARCH / "plumber.md").write_text("# Brief\nUse copper tones.", encoding="utf-8")
    llm = FakeLLM("```html\n" + GOOD_HTML + "\n```")

    created = await generate.run(store, config, llm)

    assert [t.name for t in created] == ["copperline"]
    assert created[0].origin == "ai"
    saved = paths.TEMPLATES / "plumber" / "copperline" / "index.html"
    assert saved.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    assert created[0].path == str(saved.parent)
    call = llm.calls[0]
    assert call["tier"] == "smart" and call["max_tokens"] >= 32000
    assert "Use copper tones." in call["prompt"]
    assert "Required section ids" in call["prompt"]
    assert "- harbor: primary #d35400, accent #27ae60, fonts Bebas Neue, Work Sans" in call["prompt"]


async def test_generate_sends_problems_back_once(store, config, validator):
    llm = FakeLLM(GOOD_HTML.replace("hero", "hero BROKEN"), GOOD_HTML)

    created = await generate.run(store, config, llm)

    assert [t.name for t in created] == ["copperline"]
    assert "missing id=contact" in llm.calls[1]["prompt"]
    assert "BROKEN" not in (paths.TEMPLATES / "plumber" / "copperline" / "index.html").read_text(encoding="utf-8")


async def test_generate_does_not_register_a_template_that_stays_broken(store, config, validator, capsys):
    broken = GOOD_HTML.replace("hero", "hero BROKEN")
    llm = FakeLLM(broken, broken)

    assert await generate.run(store, config, llm) == []
    assert len(llm.calls) == 2
    assert store.templates("plumber") == []
    assert "was not registered" in capsys.readouterr().out


async def test_generate_names_are_unique_and_one_failure_keeps_the_rest(store, config, validator):
    store.add_template(Template("plumber", "copperline", "somewhere", origin="ai"))
    llm = FakeLLM(GOOD_HTML, LLMError("usage limit reached"), "<html><body>no label</body></html>")

    created = await generate.run(store, config, llm, count=3)

    assert [t.name for t in created] == ["copperline-2", "design"]
    assert "- copperline-2: navy and copper, serif headlines, split hero" in llm.calls[2]["prompt"]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("Here it is:\n<!DOCTYPE html><html></html>\nEnjoy!", "<!DOCTYPE html><html></html>\n"),
        ("<!-- name: x | style: y -->\n<!DOCTYPE html><html></html>", "<!-- name: x | style: y -->\n<!DOCTYPE html><html></html>\n"),
        ("```\n<html lang='en'></html>\n```", "<html lang='en'></html>\n"),
    ],
)
def test_extract_html(answer, expected):
    assert extract_html(answer) == expected


@pytest.mark.parametrize("answer", ["", "Sorry, I cannot do that.", "<!DOCTYPE html><html><body>cut off mid"])
def test_extract_html_rejects_incomplete_documents(answer):
    with pytest.raises(LLMError):
        extract_html(answer)


async def test_research_writes_the_brief(config, home):
    llm = FakeLLM("```markdown\n# Plumber website design brief\n\n## Sites reviewed\n```")

    target = await research.run(config, llm)

    assert target == paths.RESEARCH / "plumber.md"
    assert target.read_text(encoding="utf-8").startswith("# Plumber website design brief")
    assert llm.calls[0]["tier"] == "smart" and llm.calls[0]["web_search"] is True


async def test_research_without_an_llm_copies_the_bundled_brief(config, home, capsys):
    target = await research.run(config, None)

    assert target.read_text(encoding="utf-8") == research.bundled_brief("plumber").read_text(encoding="utf-8")
    assert "bundled" in capsys.readouterr().out


async def test_research_rejects_an_empty_brief(config, home):
    with pytest.raises(LLMError, match="empty brief"):
        await research.run(config, FakeLLM("   "))
