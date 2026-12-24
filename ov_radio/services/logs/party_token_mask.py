import logging
import re
from typing import Any

# The token of a party is the secret of its link and is in the path of its routes, so no log may write it
PARTY_PATH = re.compile(r"(/party/)[^/\s?#\"']+")
MASK = "***"


def mask_party_token(text: str) -> str:
    return PARTY_PATH.sub(r"\1" + MASK, text)


class PartyTokenMask(logging.Filter):
    # Put on a logger or a handler, it hides the token of the party paths in what is written: in the message and in its
    # arguments, as the access log of uvicorn carries the path

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = mask_party_token(record.msg)
        if isinstance(record.args, tuple):
            args: list[Any] = []
            for argument in record.args:
                if isinstance(argument, str):
                    argument = mask_party_token(argument)
                args.append(argument)
            record.args = tuple(args)
        return True
