"""Profile self-service updates (CC-19).

Single responsibility: apply the fields a user may edit on their own
profile (contact details and notification channels). Protected fields
such as ``role`` are never writable through this service — role changes
stay in the Django admin (CC-17).
"""

from core.models import Profile


class ProfileService:
    EDITABLE_FIELDS = ("phone", "ntfy_topic", "receives_email")

    def get_or_create_profile(self, user) -> Profile:
        profile, _created = Profile.objects.get_or_create(user=user)
        return profile

    def update_profile(self, user, changes: dict) -> Profile:
        """Apply whitelisted ``changes`` to ``user``'s profile and save."""
        profile = self.get_or_create_profile(user)
        updated_fields = []
        for field in self.EDITABLE_FIELDS:
            if field in changes:
                setattr(profile, field, changes[field])
                updated_fields.append(field)
        if updated_fields:
            profile.save(update_fields=updated_fields)
        return profile
