import asyncio
import json

import pytest

from magnum.llm import LLMError
from magnum.models import DISQUALIFIED, NEW, QUALIFIED, Lead
from magnum.phases import qualify


class FakeLLM:
    """Answers each lead from a table keyed by business name, and records how it was called."""

    name = "Fake"

    def __init__(self, answers: dict[str, object]):
        self.answers = answers
        self.calls: list[dict] = []
        self.running = 0
        self.most_running = 0

    def model_label(self, tier):
        return "Haiku 5.5"

    async def complete(self, prompt, *, system="", tier="fast", web_search=False, max_tokens=4096, on_progress=None):
        self.calls.append({"prompt": prompt, "system": system, "tier": tier, "web_search": web_search})
        self.running += 1
        self.most_running = max(self.most_running, self.running)
        await asyncio.sleep(0.01)
        self.running -= 1
        name = json.loads(prompt[prompt.index("{"):])["name"]
        answer = self.answers[name]
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def check(self):
        return None


def add_lead(store, name, rating=4.8, review_count=120, phone="(555) 555-0101"):
    return store.add_lead(Lead("plumber", name, "Austin, TX", phone, rating=rating, review_count=review_count))


async def test_scores_are_saved_and_split_at_the_pass_score(store, config):
    good = add_lead(store, "Good Pipes")
    edge = add_lead(store, "Edge Plumbing")
    weak = add_lead(store, "Weak Drains", rating=3.1, review_count=4)
    llm = FakeLLM({
        "Good Pipes": '{"score": 91, "reason": "strong reviews, no site"}',
        "Edge Plumbing": '{"score": 75, "reason": "solid, modest review count"}',
        "Weak Drains": '{"score": 30, "reason": "too few reviews to trust"}',
    })

    assert await qualify.run(store, config, llm) == (2, 1)

    saved = store.get_lead(good.id)
    assert (saved.status, saved.score, saved.reason) == (QUALIFIED, 91, "strong reviews, no site")
    assert store.get_lead(edge.id).status == QUALIFIED
    assert store.get_lead(weak.id).status == DISQUALIFIED
    assert all(call["tier"] == "fast" and not call["web_search"] for call in llm.calls)
    assert "well reviewed local business" in llm.calls[0]["system"]


async def test_one_failed_lead_does_not_stop_the_run(store, config, capsys):
    broken = add_lead(store, "Broken Call")
    garbled = add_lead(store, "Garbled Answer")
    fine = add_lead(store, "Fine Plumbing")
    llm = FakeLLM({
        "Broken Call": LLMError("usage limit reached"),
        "Garbled Answer": "I think this one is great!",
        "Fine Plumbing": '{"score": 80, "reason": "well reviewed"}',
    })

    assert await qualify.run(store, config, llm) == (1, 0)

    assert store.get_lead(broken.id).status == NEW
    assert store.get_lead(garbled.id).status == NEW
    assert store.get_lead(fine.id).status == QUALIFIED
    output = capsys.readouterr().out
    assert "FAILED" in output
    assert "2 leads could not be scored" in output


async def test_only_new_leads_are_scored(store, config):
    done = add_lead(store, "Already Done")
    store.update_lead(done.id, status=DISQUALIFIED, score=10)
    add_lead(store, "Fresh Lead")
    llm = FakeLLM({"Fresh Lead": '{"score": 88, "reason": "ok"}'})

    assert await qualify.run(store, config, llm) == (1, 0)
    assert len(llm.calls) == 1


async def test_concurrency_limit_is_respected(store, config):
    names = [f"Plumber {n}" for n in range(12)]
    for name in names:
        add_lead(store, name)
    llm = FakeLLM({name: '{"score": 80, "reason": "ok"}' for name in names})

    await qualify.run(store, config, llm, concurrency=3)

    assert len(llm.calls) == 12
    assert llm.most_running == 3


async def test_no_leads_is_a_quiet_no_op(store, config):
    assert await qualify.run(store, config, None) == (0, 0)


async def test_without_an_llm_rules_decide_and_the_header_says_so(store, config, capsys):
    strong = add_lead(store, "Strong Plumbing", rating=4.8, review_count=112)
    thin = add_lead(store, "Thin Plumbing", rating=5.0, review_count=2)

    assert await qualify.run(store, config, None) == (1, 1)

    assert store.get_lead(strong.id).reason == "4.8 stars from 112 reviews, no site"
    assert store.get_lead(thin.id).reason == "too few reviews to trust"
    assert "built-in rules (no AI connected)" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("rating", "review_count", "phone", "passes"),
    [
        (4.8, 112, "555-0100", True),
        (4.5, 30, "555-0100", True),
        (4.2, 12, "555-0100", False),
        (3.6, 200, "555-0100", False),
        (5.0, 3, "555-0100", False),
        (4.9, 300, "", False),
    ],
)
def test_rule_score(rating, review_count, phone, passes):
    lead = Lead("plumber", "X", "Austin, TX", phone, rating=rating, review_count=review_count)
    score, reason = qualify.rule_score(lead)
    assert 0 <= score <= 100
    assert (score >= qualify.PASS_SCORE) is passes
    assert reason


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ('{"score": 82, "reason": "strong reviews"}', (82, "strong reviews")),
        ('```json\n{"score": "67", "reason": "few reviews"}\n```', (67, "few reviews")),
        ('Here you go: {"score": 140, "reason": "great"} hope that helps', (100, "great")),
        ('{"score": 79.6}', (80, "no reason given")),
    ],
)
def test_parse_answer_is_forgiving(answer, expected):
    assert qualify.parse_answer(answer) == expected


@pytest.mark.parametrize("answer", ["", "no json here", '{"reason": "missing score"}', '{"score": "high"}', "[1, 2]{"])
def test_parse_answer_rejects_what_it_cannot_read(answer):
    with pytest.raises(ValueError):
        qualify.parse_answer(answer)


def test_long_reasons_are_trimmed_to_one_line():
    _, reason = qualify.parse_answer(json.dumps({"score": 80, "reason": "very long\nreason " * 20}))
    assert len(reason) <= qualify.REASON_LENGTH
    assert "\n" not in reason
    assert reason.endswith("...")


def test_dashboard_matches_the_spec_and_never_wraps():
    board = qualify.Board(title="Qualifying Leads with HAIKU Agents", total=120, active=10)
    lead = Lead("plumber", "Santa Ana Plumbing & Drain " * 6, "Newport Beach, CA", "555")
    for n in range(20):
        board.record(lead, QUALIFIED if n % 5 else DISQUALIFIED, 80, "strong reviews, no site")

    with qualify.console.capture() as capture:
        qualify.console.print(board.render())
    lines = capture.get().splitlines()

    assert lines[1] == "Qualifying Leads with HAIKU Agents"
    assert lines[2] == "Active Agentic Processes: 10 | Queue Depth: 90 | Processed: 20/120"
    assert lines[3] == "Qualified: 16 | Disqualified: 4 | Success Rate:  80.0%"
    assert lines[5] == "Recent Decisions"
    assert len(lines) <= 9 + qualify.RECENT_DECISIONS
    assert all(len(line) < qualify.console.width for line in lines)
    assert "QUALIFIED    score=80 | Santa Ana Plumbing" in lines[7]
