from ov_radio.errors.invalid_input_error import InvalidInputError


class InvalidRefError(InvalidInputError):
    # A source whose ref no module can read: the user has to change it, so trying it again is pointless
    pass
