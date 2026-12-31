"""How a task ended, in the same form for every caller."""

from dataclasses import dataclass

from ydev_pilot.interfaces import ModelError
from ydev_pilot.safety.killswitch import StoppedError

#: What kept an action from being done. Only what was observed gets a name of its own.
COVERED = "window_covered"
DIALOG = "dialog_open"
MENU = "menu_open"
FOCUS = "focus_changed"
OUTSIDE_INPUT = "pointer_moved"  # by the person or by another program: nobody can tell which
LAYOUT = "keyboard_layout"
APPROVAL = "pilot_approval"
PERMISSION = "system_permission"
UNCONFIRMED = "effect_unconfirmed"
DRAFT = "draft_present"
RECIPIENT = "target_changed"
HELD = "paused_by_person"
UNKNOWN = "unknown"

#: What a failed action left behind. Only after NOTHING may it simply be done again.
NOTHING, PARTIAL, UNCERTAIN = "not_done", "partial", "uncertain"


class ConfirmationUnavailable(RuntimeError):
    """The user has to decide, and nobody can be asked. fix says how to make it possible."""

    def __init__(self, message: str, fix: str = "") -> None:
        super().__init__(message)
        self.fix = fix


class CommandFailed(RuntimeError):
    """A command could not be done: what happened, a code, why, and what the user can do."""

    def __init__(
        self, error: str, code: str, reason: str = "", fix: str = "", cause: str = ""
    ) -> None:
        super().__init__(error)
        self.code = code
        self.reason = reason
        self.fix = fix
        self.cause = cause


class WindowGone(CommandFailed):
    """The one window that the task may use has closed."""


@dataclass(frozen=True)
class AgentResult:
    """code is done, not_found, unverified, needs_user, declined, model_error, stopped or limit.

    It is error when none of these fits. fix tells the user what to do next.
    """

    ok: bool
    summary: str
    steps: int
    reason: str = ""
    code: str = ""
    fix: str = ""
    cause: str = ""


def cause_of(error: BaseException) -> str:
    """Why it did not work, UNKNOWN when nothing shows it, "" when the code says it already."""
    if named := str(getattr(error, "cause", "") or ""):
        return named
    if isinstance(error, ConfirmationUnavailable):
        return APPROVAL
    if isinstance(error, PermissionError):
        return PERMISSION
    code = getattr(error, "code", "error")
    if code == "unverified":
        return UNCONFIRMED
    return UNKNOWN if code in {"error", "needs_user"} else ""


def declined(steps: int, reason: str = "") -> AgentResult:
    summary = "You said no, so nothing more was done."
    return AgentResult(False, summary, steps, reason, "declined")


def time_limit(steps: int, seconds: float) -> AgentResult:
    """A task that ran out of its max_seconds. steps counts the steps it finished."""
    return AgentResult(
        False,
        f"Reached the {seconds:g}-second limit",
        steps,
        code="limit",
        fix="Split the task into smaller commands, or raise max_seconds.",
    )


def failure(error: Exception, steps: int = 0) -> AgentResult:
    text = str(error) or type(error).__name__
    if isinstance(error, StoppedError):
        return AgentResult(False, "Task stopped", steps, code="stopped")
    if isinstance(error, CommandFailed):
        return AgentResult(
            False, text, steps, error.reason, error.code, error.fix, cause_of(error)
        )
    if isinstance(error, ConfirmationUnavailable):
        summary = "Ydev Pilot needs your answer to go on, and nothing more was done."
        return AgentResult(False, summary, steps, str(error), "needs_user", error.fix, APPROVAL)
    if isinstance(error, ModelError):
        return AgentResult(False, text, steps, code="model_error", fix=error.fix)
    # Without the permission of the system there is no mouse, no keyboard and no picture.
    code = "needs_user" if isinstance(error, PermissionError) else "error"
    fix = str(getattr(error, "fix", "") or "")
    return AgentResult(False, text, steps, code=code, fix=fix, cause=cause_of(error))
