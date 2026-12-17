import json

import pytest

from dalistener.assistant import Chat
from dalistener.library import Snippet


class Backend:
    model = "private-model"

    def __init__(self, response):
        self.response = response

    def complete(self, messages, limit):
        self.messages = messages
        self.limit = limit
        if isinstance(self.response, Exception):
            raise self.response
        yield self.response[:8]
        yield self.response[8:]


def check(sentence, state, id="", quote="", gap=""):
    return dict(sentence=sentence, state=state, id=id, quote=quote, gap=gap)


def score(answer, checks, context="Friday is proposed.", library=()):
    backend = Backend(json.dumps({"checks": checks}))
    return Chat(backend).check_support("When can we ship?", answer, context, library)


def test_stream_requests_a_qualified_reply_even_without_evidence():
    backend = Backend("Ask: When?\nI'd confirm the launch date.")
    reply = "".join(Chat(backend).stream("When?"))
    assert reply == "Ask: When?\nI'd confirm the launch date."
    instructions = backend.messages[0]["content"]
    assert "ABSTAIN" not in instructions
    assert "Ask:" in instructions and "general knowledge" in instructions


def test_stream_instructions_format_concise_coaching():
    backend = Backend("Ask: When?\nFriday.")
    list(Chat(backend).stream("When?"))
    instructions = backend.messages[0]["content"]
    assert "Follow-up:" in instructions and "18 words" in instructions
    assert "'- '" in instructions and "Ask:" in instructions


def test_styles_stay_within_the_coaching_format():
    from dalistener.assistant import STYLES
    assert "bullet" in STYLES["Shorter"].casefold()
    assert "bullet" in STYLES["Explain"].casefold()
    assert "example" in STYLES["Example"].casefold()
    assert "follow-up" in STYLES["Clarify"].casefold()
    backend = Backend("Ask: x?\ny")
    list(Chat(backend).stream("x?", style="Explain"))
    assert STYLES["Explain"] in backend.messages[0]["content"]


def test_check_counts_bullets_but_not_the_question():
    backend = Backend(json.dumps({"checks": [
        check(1, "supported", "M1", "Friday is proposed"),
        check(2, "supported", "M2", "Export tests still open"),
    ]}))
    result = Chat(backend).check_support(
        "When can we ship?", "Friday is proposed.\n- Export tests still open.",
        "Friday is proposed.\nExport tests still open.", ())
    assert result["confidence"] == 1.0
    payload = json.loads(backend.messages[-1]["content"])
    assert payload["sentences"] == {"1": "Friday is proposed.", "2": "Export tests still open."}


def test_checker_has_only_the_writer_evidence_window_and_no_retrieval_metadata():
    backend = Backend(json.dumps({"checks": [
        check(1, "supported", "M2", "Friday is proposed"),
        check(2, "missing", gap="No approval recorded."),
    ]}))
    chat = Chat(backend)
    context = "out of scope" + ("x" * 3980) + "\nFriday is proposed."
    question = "?" * 1200 + "question tail"
    library = tuple(Snippet(0.97, "private-title", 1.0, text)
                    for text in ("a memo", "a draft", "a plan", "a fourth excerpt"))
    list(chat.stream(question, context, "Technical", library))
    writer = backend.messages[-1]["content"]
    result = chat.check_support(question, "Friday is proposed. Approval is pending.", context, library)
    assert result == {"confidence": 0.5, "basis": "Meeting", "gap": "No approval recorded.", "source": ""}
    assert backend.limit >= 512
    checker = " ".join(message["content"] for message in backend.messages)
    for text in ("out of scope", "question tail", "a fourth excerpt"):
        assert text not in writer and text not in checker
    for text in ("Friday is proposed.", "a memo", "a draft", "a plan"):
        assert text in writer and text in checker
    assert all(text not in checker for text in ("0.97", "private-title", "private-model", "tradeoff"))
    payload = json.loads(backend.messages[-1]["content"])
    assert payload["sentences"] == {"1": "Friday is proposed.", "2": "Approval is pending."}
    assert payload["evidence"]["L3"] == "a plan"
    assert payload["evidence"]["M2"] == "Friday is proposed."


def test_partial_credit_deduplicates_and_reports_first_credited_library_title():
    library = (Snippet(0.99, "Other", 0, "Unrelated"), Snippet(0.95, "Roadmap", 0, "Export   ready"))
    result = score("Friday is proposed. FRIDAY  is proposed.\nExport ready for launch!\nAsk QA?", [
        check(1, "supported", "M1", "Friday is proposed"),
        check(2, "partial", "L2", "Export ready", "Launch date missing."),
        check(3, "general", gap="Suggestion only."),
    ], library=library)
    assert result == {"confidence": 0.5, "basis": "Mixed + General suggestion", "source": "Roadmap",
                      "gap": "Launch date missing."}


def test_library_basis_uses_first_credited_title_in_answer_order():
    library = (Snippet(0.99, "Dates", 0, "Friday."), Snippet(0.95, "Readiness", 0, "QA approved."))
    result = score("QA approved. Friday.", [
        check(2, "supported", "L1", "Friday."),
        check(1, "supported", "L2", "QA approved."),
    ], library=library)
    assert result == {"confidence": 1.0, "basis": "Library", "gap": "", "source": "Readiness"}


@pytest.mark.parametrize("key,quote", [("M2", "Friday"), ("M1", "not proposed"), ("", "")])
def test_unverified_contradiction_does_not_cap_other_claims(key, quote):
    result = score("Friday is proposed. QA approved.", [
        check(1, "supported", "M1", "Friday is proposed"),
        check(2, "contradicted", key, quote, "QA rejected it.")])
    assert result["confidence"] == .5
    assert result["gap"] == "Verify against the transcript."


def test_correction_caps_score_and_takes_priority_over_earlier_gaps():
    result = score("Friday is proposed. Approval is pending. We can ship.", [
        check(1, "supported", "M1", "Friday is proposed"),
        check(2, "missing", gap="Check approval."),
        check(3, "contradicted", "M2", "We cannot ship.", "Shipping was ruled out."),
    ], "Friday is proposed.\nWe cannot ship.")
    assert result == {"confidence": 0.25, "basis": "Meeting", "gap": "Shipping was ruled out.", "source": ""}


@pytest.mark.parametrize("checks", [
    [], [None], [check(True, "supported", "L1", "Friday")],
    [check(1, "supported", "L2", "Friday")], [check(1, "supported", "L1", " ")],
    [check(1, "supported", "L1", "Friday is approved")], [check(1, "supported", [], "Friday")],
    [check(1, "supported", "L1", "Friday")] * 2,
])
def test_invalid_or_missing_citations_get_no_credit_even_at_high_retrieval_score(checks):
    result = score("Friday is approved.", checks, "", (Snippet(1.0, "Plan", 0, "Friday is not approved"),))
    assert result == {"confidence": 0.0, "basis": "Unverified", "gap": "Verify against the transcript.", "source": ""}


def test_missing_checks_stay_in_denominator():
    result = score("Friday is proposed. We can ship. QA is ready.", [check(1, "supported", "M1", "Friday is proposed")])
    assert result["confidence"] == 0.33
    assert result["gap"] == "Verify against the transcript."


def test_general_advice_is_labeled_without_inventing_a_source():
    result = score("Ask QA.", [check(1, "general", gap="a" * 110)], "")
    assert result == {"confidence": 0.0, "basis": "General suggestion", "gap": "a" * 100, "source": ""}


@pytest.mark.parametrize("response", [TimeoutError(), "not JSON", '[]', '{"checks":null}'])
def test_failed_check_is_explicitly_unavailable(response):
    result = Chat(Backend(response)).check_support("When?", "Friday.", "Friday.", ())
    assert result == {"confidence": 0.0, "basis": "Unverified", "gap": "Evidence check unavailable.", "source": ""}


def test_overview_keeps_prior_decisions_and_separates_the_current_topic_window():
    overview = {"topic": "Ship date", "summary": "Export approved. No confirmed date."}
    backend = Backend(json.dumps(overview))
    lines = [f"01:{n:02d} final {n}" for n in range(13)]
    assert Chat(backend).overview("Export approved.", "\n".join(lines)) == overview
    payload = json.loads(backend.messages[-1]["content"])
    assert payload["previous_summary"] == "Export approved."
    assert payload["new_finals"] == lines
    assert payload["topic_finals"] == lines[1:]
    assert backend.limit >= 512


def test_overview_uses_prior_topic_context_without_replaying_it_as_new():
    backend = Backend('{"topic":"Release approval","summary":"QA approved."}')
    window = [f"00:{n:02d} prior {n}" for n in range(12)] + ["00:12 QA approved."]
    Chat(backend).overview("Seeking approval.", window[-1], "\n".join(window))
    payload = json.loads(backend.messages[-1]["content"])
    assert payload["new_finals"] == ["00:12 QA approved."]
    assert payload["topic_finals"] == window[1:]


@pytest.mark.parametrize("response", [TimeoutError(), "truncated", '{"topic":"Ship date"}',
                                      '{"topic":"Ship date","summary":" "}',
                                      '{"topic":"Ship date","summary":123}'])
def test_invalid_overview_signals_extractive_fallback(response):
    assert Chat(Backend(response)).overview("", "00:00 Friday is proposed.") == {}


def test_overview_normalizes_out_of_range_llm_output():
    """Regression: strict validation silently discarded valid LLM output
    (topic outside 2-4 words, summary over 600 chars) and fell back to
    keyword heuristics. Normalize instead of rejecting."""
    long_summary = "word " * 200  # ~1000 chars
    backend = Backend(json.dumps({
        "topic": "Q4 release plan migration timeline discussion",
        "summary": long_summary.strip(),
    }))
    result = Chat(backend).overview("", "00:01  line", "00:01  line")
    assert result, "valid LLM output must not be discarded"
    assert len(result["topic"].split()) <= 6
    assert len(result["summary"]) <= 600


def test_overview_rejects_genuinely_invalid_output():
    backend = Backend(json.dumps({"topic": "", "summary": "  "}))
    assert Chat(backend).overview("", "line", "line") == {}
    backend = Backend("not json at all")
    assert Chat(backend).overview("", "line", "line") == {}


def test_stream_leaves_room_for_reasoning_models():
    """Regression: max_tokens=150 was fully consumed by the reasoning model's
    thinking tokens, so the server cut answers mid-word. The answer stream must
    request enough headroom for thinking + a complete reply."""
    backend = Backend("A concise answer.")
    list(Chat(backend).stream("When can we ship?"))
    assert backend.limit >= 512


def test_json_calls_leave_room_for_reasoning_models():
    backend = Backend(json.dumps({"topic": "Ship date", "summary": "Friday."}))
    Chat(backend).overview("", "00:00 Friday is proposed.")
    assert backend.limit >= 512
