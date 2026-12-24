from ov_radio.errors.invalid_input_error import InvalidInputError


class AccountRejectedError(InvalidInputError):
    # The values of an account were checked with its service and it did not take them: the user has to change them. It
    # answers 422 like any invalid input, and its text never holds a secret
    pass
