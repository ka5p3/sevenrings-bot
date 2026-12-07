from ..magic import _F
from ..fsm.state import State
from .callback_data import CallbackFilter


class Command:
    def __init__(self, *names):
        self.names = set(names)


class CommandStart(Command):
    def __init__(self):
        super().__init__("start")


class StateFilter:
    def __init__(self, *states):
        self.states = {s.state if isinstance(s, State) else s for s in states}


def match(f, event, current_state):
    if isinstance(f, _F):
        return bool(f.resolve(event))
    if isinstance(f, Command):
        text = getattr(event, "text", None) or ""
        if not text.startswith("/"):
            return False
        return text.split()[0][1:].split("@")[0] in f.names
    if isinstance(f, StateFilter):
        return current_state in f.states
    if isinstance(f, State):
        return current_state == f.state
    if isinstance(f, CallbackFilter):
        return f.check(event)
    raise TypeError(f"unknown filter {f!r}")
