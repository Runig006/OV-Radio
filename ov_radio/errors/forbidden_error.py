class ForbiddenError(Exception):
    # What the caller asked for exists and it may see it, but not change it: a 403 with this text
    pass
