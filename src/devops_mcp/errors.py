from enum import StrEnum


class ErrorCode(StrEnum):
    INVALID_CONFIGURATION = "INVALID_CONFIGURATION"
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    PATH_OUTSIDE_ROOT = "PATH_OUTSIDE_ROOT"
    PATH_NOT_FOUND = "PATH_NOT_FOUND"
    PATH_BLOCKED = "PATH_BLOCKED"
    NOT_A_FILE = "NOT_A_FILE"
    NOT_A_DIRECTORY = "NOT_A_DIRECTORY"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
    NOT_A_GIT_REPOSITORY = "NOT_A_GIT_REPOSITORY"
    GIT_UNAVAILABLE = "GIT_UNAVAILABLE"
    GIT_COMMAND_FAILED = "GIT_COMMAND_FAILED"
    EXECUTABLE_NOT_FOUND = "EXECUTABLE_NOT_FOUND"
    PYTEST_NOT_AVAILABLE = "PYTEST_NOT_AVAILABLE"
    PROCESS_TIMEOUT = "PROCESS_TIMEOUT"
    MALFORMED_DEPENDENCY_FILE = "MALFORMED_DEPENDENCY_FILE"


class DevOpsMCPError(Exception):
    """An anticipated failure with a stable code and a message that is safe to show a client."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"
