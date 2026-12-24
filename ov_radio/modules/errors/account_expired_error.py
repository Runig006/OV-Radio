class AccountExpiredError(Exception):
    # The session of an account is dead and renewing it cannot bring it back: the user has to connect it again
    pass
