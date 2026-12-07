class TelegramAPIError(Exception):
    pass


class TelegramBadRequest(TelegramAPIError):
    pass


class TelegramMigrateToChat(TelegramAPIError):
    def __init__(self, message="", migrate_to_chat_id=None):
        super().__init__(message)
        self.migrate_to_chat_id = migrate_to_chat_id
