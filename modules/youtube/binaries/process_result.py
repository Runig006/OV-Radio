class ProcessResult:
    # What a finished process left: its exit code and its output as text
    def __init__(self, returncode: int, stdout: str, stderr: str) -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
