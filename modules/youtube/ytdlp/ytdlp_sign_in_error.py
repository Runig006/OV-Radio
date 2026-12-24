from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError


class YtdlpSignInError(ModuleBlockedError):
    # YouTube asks every video for a sign-in: trying the next one is pointless
    pass
