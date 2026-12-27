"""Стабильные коды публичного API без путей, токенов и необработанных ошибок TDLib."""


class ApiError(ValueError):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status

    def payload(self):
        return dict(
            error=self.code, message=self.message, status="todo" if self.status == 501 else "error"
        )


# TODO: реализовать только после проверки контракта TDLib и поддержки в Mini App.
UNFINISHED = {
    "send_album": "Пакетная отправка альбома ещё не реализована.",
    "split_by_bytes": "Доступны части по расчётному размеру и числу сообщений. Строгий предел ZIP по байтам пока не поддержан.",
    "sponsored_channel": "Отображение спонсорских сообщений пока не реализовано. Канал недоступен.",
    "forum_topics": "Отдельная навигация по темам форума пока не реализована.",
    "real_payment": "Реальные платежи отключены до платёжного этапа.",
    "auto_renew": "Автопродление отключено до платёжного этапа.",
}


def unsupported(action):
    if action in UNFINISHED:
        raise ApiError(action, UNFINISHED[action], 501)
    if action in ("view_once", "unlocker", "antilock", "save_ephemeral"):
        raise ApiError(
            "ephemeral_restricted",
            "Одноразовые и исчезающие материалы доступны только по правилам Telegram.",
            403,
        )
    raise ApiError("unknown_action", "Неизвестная операция Mini App.", 400)
