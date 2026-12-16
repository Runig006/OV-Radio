class YtdlpSignInError(Exception):
    # YouTube asks every video for a sign-in: trying the next one is pointless
    pass
