from app.domain.enums import ErrorClassification


class WorkflowError(Exception):
    classification = ErrorClassification.NON_RECOVERABLE

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class RecoverableToolError(WorkflowError):
    classification = ErrorClassification.RECOVERABLE


class NonRecoverableToolError(WorkflowError):
    classification = ErrorClassification.NON_RECOVERABLE


class ApprovalRejectedError(WorkflowError):
    classification = ErrorClassification.APPROVAL


class VerificationError(WorkflowError):
    classification = ErrorClassification.NON_RECOVERABLE
