class State:
    def __init__(self):
        self.state = None

    def __repr__(self):
        return f"State({self.state})"


class StatesGroup:
    def __init_subclass__(cls, **kw):
        for name, val in cls.__dict__.items():
            if isinstance(val, State):
                val.state = f"{cls.__name__}:{name}"
