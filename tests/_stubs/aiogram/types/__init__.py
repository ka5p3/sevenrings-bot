class _Obj:
    def __init__(self, *args, **kw):
        names = getattr(self, "_args", ())
        for n, v in zip(names, args):
            kw.setdefault(n, v)
        self.__dict__.update(kw)

    def __repr__(self):
        return f"{type(self).__name__}({self.__dict__})"


class InlineKeyboardButton(_Obj):
    _args = ("text",)


class InlineKeyboardMarkup(_Obj):
    pass


class KeyboardButton(_Obj):
    _args = ("text",)


class ReplyKeyboardMarkup(_Obj):
    pass


class InputMediaPhoto(_Obj):
    pass


class BotCommand(_Obj):
    pass


class ErrorEvent(_Obj):
    pass


class Message:
    """Базовый класс; поведение задаёт тестовый Telegram-эмулятор."""


class CallbackQuery:
    pass


class ChatMemberUpdated:
    pass


class ReplyKeyboardRemove(_Obj):
    pass


class WebAppInfo(_Obj):
    pass


class MenuButtonWebApp(_Obj):
    pass


class ForceReply(_Obj):
    pass
