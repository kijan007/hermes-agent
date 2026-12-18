"""Turn-end guard for kanban workers, which must end with a terminal board tool that hands
the card to whoever owns it next (``kanban_complete``, ``kanban_block``,
``kanban_request_review``, ``kanban_request_changes``). Some models narrate the next step
and stop with no tool calls; Hermes treats that as a clean exit → ``rc=0`` → dispatcher
``protocol_violation``. Policy-only: return a bounded synthetic nudge so the loop continues
instead of exiting.
"""

from __future__ import annotations

import os
from typing import Any, Iterable, Optional

from agent.delegation_context import owned_kanban_task


# Guardrail halt codes the stop-guard may redirect into a terminal ``kanban_block``
# call (Weg a of the M2 turn-exit contract): the loop hit a no-progress wall, so the
# worker's next move is hand the card back blocked — not more tool calls. Caller-block
# decisions (loop caps, repeated-exact-failure) keep ending the turn.
_GUARDRAIL_HALT_REDIRECT_CODES = frozenset({
    # Upstream v1.0.6 renamed the identical-call family from ``*_halt`` to ``*_steer``
    # (#96247: a repeated identical call steers the turn, it never ends it), so the only
    # loop-detector code that can still end a turn is the same-tool-failure halt.
    "same_tool_failure_halt",
})

# One redirect attempt per turn: if the worker ignores the kanban_block instruction, the
# ordinary kanban stop-guard (bounded nudges) and the dispatcher's violation budget own it.
_GUARDRAIL_HALT_REDIRECT_MAX_ATTEMPTS = 1


# Every tool that ends this worker's responsibility for the card, not just the two that
# close it out: ``kanban_request_review`` moves it to ``review`` (hermes_cli/goals/kanban_loop.py's continuation /
# finalize prompts tell builders to call it) and ``kanban_request_changes`` returns it to
# ``ready`` (the sdlc-review skill tells reviewers to). Nudging after either asks a worker
# that did the right thing to ``kanban_complete`` a card it must not close.
_TERMINAL_KANBAN_TOOLS = frozenset({
    "kanban_complete",
    "kanban_block",
    "kanban_schedule",
    "kanban_request_review",
    "kanban_request_changes",
})

_DEFAULT_MAX_ATTEMPTS = 2


def kanban_stop_nudge_enabled() -> bool:
    """On when ``HERMES_KANBAN_TASK`` is set for the dispatcher-owned worker, unless
    ``HERMES_KANBAN_STOP_NUDGE`` disables it. In-process delegate_task children and cron runs
    inherit the env var but own no board task and carry no kanban toolset."""
    if (os.environ.get("HERMES_KANBAN_STOP_NUDGE") or "").strip().lower() in {"0", "false", "no", "off"}:
        return False
    return bool(owned_kanban_task())


def _tool_call_name(tc: Any) -> str:
    """Tool name from a dict or object tool call (``function.name`` first, then ``name``)."""
    if isinstance(tc, dict):
        fn = tc.get("function")
        return str((fn.get("name") if isinstance(fn, dict) else tc.get("name")) or "")
    fn = getattr(tc, "function", None)
    return str((getattr(fn, "name", "") if fn is not None else getattr(tc, "name", "")) or "")


def session_called_kanban_terminal(messages: Iterable[dict] | None) -> bool:
    """True if this conversation already invoked a terminal kanban tool."""
    for msg in filter(lambda m: isinstance(m, dict), messages or ()):
        role = msg.get("role")
        if role == "assistant" and any(
            _tool_call_name(tc) in _TERMINAL_KANBAN_TOOLS for tc in msg.get("tool_calls") or []
        ):
            return True
        if role == "tool" and str(msg.get("name") or "") in _TERMINAL_KANBAN_TOOLS:
            return True
    return False


def build_kanban_stop_nudge(
    *,
    messages: Iterable[dict] | None = None,
    attempts: int = 0,
    max_attempts: int = _DEFAULT_MAX_ATTEMPTS,
    task_id: Optional[str] = None,
) -> Optional[str]:
    """Synthetic follow-up when a kanban worker exits without a terminal tool; ``None`` when
    the guard should not fire (not a kanban worker, already completed/blocked, budget exhausted)."""
    if (
        not kanban_stop_nudge_enabled()
        or attempts >= max_attempts
        or session_called_kanban_terminal(messages)
    ):
        return None

    tid = (task_id or os.environ.get("HERMES_KANBAN_TASK") or "").strip() or "this task"
    # The transcript is the status source: this text is only reached when the session made no
    # handoff call, so it never tells a worker to close a card it already sent to review.
    return (
        "[System: You are a Hermes kanban worker. A plain-text reply is NOT a "
        "terminal state for the board.\n\n"
        f"Task `{tid}` has not been handed off: this session made no terminal board "
        "call (`kanban_complete` / `kanban_request_review` / `kanban_block`). Ending now "
        "causes a protocol violation (clean exit with the card still `running`).\n\n"
        "Do this immediately in your next response — do not narrate intent:\n"
        "1. Finish any remaining deliverable (write the required file(s) now).\n"
        "2. Call `kanban_complete(summary=..., artifacts=[...])` if the work is done "
        "and needs no review, `kanban_request_review(summary=...)` if it is a code "
        "change that needs same-card review, OR `kanban_block(reason=...)` if you are "
        "blocked. Reviewers approve with `kanban_complete` or send the card back with "
        "`kanban_request_changes(reason=...)`.\n\n"
        "Never end a turn with only a promise of future action. Repeated "
        "protocol violations will block this task and require manual intervention.]"
    )


def guardrail_halt_redirect_enabled(
    messages: Iterable[dict] | None, attempts: int, *, max_attempts: int = _GUARDRAIL_HALT_REDIRECT_MAX_ATTEMPTS,
) -> bool:
    """True when a guardrail halt may be redirected into a ``kanban_block`` call: a
    dispatcher-owned kanban worker with no terminal board call yet and redirect budget left."""
    if (
        not kanban_stop_nudge_enabled()
        or attempts >= max_attempts
        or session_called_kanban_terminal(messages)
    ):
        return False
    return True


def build_guardrail_halt_block_nudge(decision: Any, *, task_id: Optional[str] = None) -> str:
    """Worker instruction appended after a guardrail halt: end the turn with a terminal
    ``kanban_block`` call instead of letting the process exit without one (which the
    dispatcher books as ``protocol_violation``). ``decision`` is the halt decision
    (``code`` / ``tool_name`` / ``count`` attributes)."""
    tid = (task_id or os.environ.get("HERMES_KANBAN_TASK") or "").strip() or "this task"
    code = getattr(decision, "code", "") or "guardrail_halt"
    tool = getattr(decision, "tool_name", "") or "the same tool"
    count = getattr(decision, "count", 0)
    return (
        "[System: You are a Hermes kanban worker. A tool-loop guardrail just halted your turn "
        f"(`{code}`: `{tool}` ran {count} times without progress), but the board still shows the "
        "task as `running`. A plain-text reply is NOT a terminal state — ending now books a "
        "protocol violation.\n\n"
        "Do this immediately in your next response — do not narrate intent:\n"
        "Call `kanban_block(reason=\"Guardrail-Halt: " + code + "\", kind=\"transient\")` so the "
        f"task `{tid}` ends as blocked. Do not retry the halted tool call and do not start new "
        "work first.]"
    )


__all__ = [
    "build_guardrail_halt_block_nudge",
    "build_kanban_stop_nudge",
    "guardrail_halt_redirect_enabled",
    "kanban_stop_nudge_enabled",
    "session_called_kanban_terminal",
]
