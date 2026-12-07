class TelegramAPIError(Exception):
    pass


class TelegramBadRequest(TelegramAPIError):
    pass
