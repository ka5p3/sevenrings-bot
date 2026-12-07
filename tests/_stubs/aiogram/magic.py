class _F:
    def __init__(self, ops=()):
        object.__setattr__(self, "_ops", ops)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _F(self._ops + (("attr", name),))

    def __eq__(self, other):
        return _F(self._ops + (("eq", other),))

    def __ne__(self, other):
        return _F(self._ops + (("ne", other),))

    def __invert__(self):
        return _F(self._ops + (("not",),))

    def __call__(self, *args):
        return _F(self._ops + (("call", args),))

    __hash__ = object.__hash__

    def resolve(self, obj):
        val = obj
        for op in self._ops:
            kind = op[0]
            if kind == "attr":
                val = getattr(val, op[1], None) if val is not None else None
            elif kind == "eq":
                val = val == op[1]
            elif kind == "ne":
                val = val != op[1]
            elif kind == "call":
                val = val(*op[1]) if callable(val) else None
            elif kind == "not":
                val = not val
        return val


F = _F()
