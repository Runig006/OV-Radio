class NotFoundError(LookupError):
    # What the caller asked for does not exist: a 404 with this text. Only this one is a 404; any other LookupError, a
    # KeyError say, is a bug and a 500
    pass
