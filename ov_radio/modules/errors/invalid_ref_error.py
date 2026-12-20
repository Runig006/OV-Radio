class InvalidRefError(ValueError):
    # A source whose ref no module can read: the user has to change it, so trying it again is pointless
    pass
