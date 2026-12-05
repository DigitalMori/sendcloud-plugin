from app.core.exceptions import BusinessRuleViolationError, DomainValidationError, EntityNotFoundError


class SendcloudNotConfiguredError(BusinessRuleViolationError):
    pass


class SendcloudParcelError(DomainValidationError):
    pass


class SendcloudParcelNotFoundError(EntityNotFoundError):
    pass
