from abc import ABC, abstractmethod
from typing import List

from django.conf import settings


class OperatorEmailProvider(ABC):
    """Interface for retrieving operator email addresses."""

    @abstractmethod
    def get_operator_emails(self) -> List[str]:
        pass


class MockOperatorEmailProvider(OperatorEmailProvider):
    """Temporary implementation until the operator system is ready.

    Recipients are configured through the ALERT_RECIPIENT_EMAILS environment
    variable instead of being hard-coded in the source code.
    """

    def get_operator_emails(self) -> List[str]:
        return list(settings.ALERT_RECIPIENT_EMAILS)
