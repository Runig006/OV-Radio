class InvalidInputError(ValueError):
    # What the caller sent cannot be done as it is: a 422 with this text. Only this one is a 422; any other ValueError,
    # one of a library say, is a bug and a 500
    pass
