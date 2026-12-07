import typing


class CallbackFilter:
    def __init__(self, cls, rule):
        self.cls, self.rule = cls, rule

    def check(self, event):
        data = getattr(event, "data", None)
        if not data:
            return False
        try:
            obj = self.cls.unpack(data)
        except (ValueError, TypeError):
            return False
        if self.rule is not None and not self.rule.resolve(obj):
            return False
        return {"callback_data": obj}


class CallbackData:
    __separator__ = ":"

    def __init_subclass__(cls, prefix, sep=":", **kw):
        cls.__prefix__ = prefix
        cls.__separator__ = sep

    @classmethod
    def _fields(cls):
        return [(k, v) for k, v in cls.__dict__.get("__annotations__", {}).items()]

    def __init__(self, **kwargs):
        for name, _ in self._fields():
            if name in kwargs:
                setattr(self, name, kwargs.pop(name))
            elif name in type(self).__dict__:
                setattr(self, name, type(self).__dict__[name])
            else:
                raise TypeError(f"{type(self).__name__}: missing {name}")
        if kwargs:
            raise TypeError(f"unexpected {kwargs}")

    def pack(self):
        parts = [self.__prefix__]
        for name, _ in self._fields():
            val = getattr(self, name)
            val = "" if val is None else str(int(val)) if isinstance(val, bool) else str(val)
            if self.__separator__ in val:
                raise ValueError(f"separator in {name}={val!r}")
            parts.append(val)
        packed = self.__separator__.join(parts)
        if len(packed.encode()) > 64:
            raise ValueError(f"callback_data too long ({len(packed.encode())}): {packed}")
        return packed

    @classmethod
    def unpack(cls, value):
        parts = value.split(cls.__separator__)
        if parts[0] != cls.__prefix__:
            raise ValueError("bad prefix")
        fields = cls._fields()
        if len(parts) - 1 != len(fields):
            raise TypeError("bad length")
        kw = {}
        for (name, ann), raw in zip(fields, parts[1:]):
            kw[name] = int(raw) if ann in ("int", int) else raw
        return cls(**kw)

    @classmethod
    def filter(cls, rule=None):
        return CallbackFilter(cls, rule)

    def __repr__(self):
        return f"{type(self).__name__}({self.pack()})"
