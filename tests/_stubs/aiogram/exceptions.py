class TelegramAPIError(Exception):
    pass


class TelegramBadRequest(TelegramAPIError):
    pass


class TelegramMigrateToChat(TelegramAPIError):
    def __init__(self, message="", migrate_to_chat_id=None):
        super().__init__(message)
        self.migrate_to_chat_id = migrate_to_chat_id


class TelegramForbiddenError(TelegramAPIError):
    pass


class TelegramRetryAfter(TelegramAPIError):
    def __init__(self, message="", retry_after=1):
        super().__init__(message)
        self.retry_after = retry_after
