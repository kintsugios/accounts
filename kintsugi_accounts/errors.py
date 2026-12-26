class AccountError(Exception):
    """code is one of: InvalidInput, WrongPassword, Unreachable, NotSignedIn, AlreadySignedIn,
    NoMailbox, MailAppMissing, MailAppNotStarted, MailAppRunning, MailAlreadyThere, UnsentMail, WrongCode, LoginExpired, FilesUnavailable, FolderInUse,
    UnsentFiles, Failed"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
