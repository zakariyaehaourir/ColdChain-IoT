"""Forms for self-service pages (presentation layer)."""

from django import forms

from core.models import Profile


class MessageForm(forms.Form):
    """Operator message posted to an incident timeline (CC-13)."""

    message = forms.CharField(
        label="Message",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )


class CloseIncidentForm(forms.Form):
    """Administrative closure comment (CC-14)."""

    comment = forms.CharField(
        label="Commentaire de clôture",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )


class ProfileForm(forms.ModelForm):
    """Editable contact / notification-channel fields of a profile (CC-19).

    ``role`` is intentionally excluded: it is managed in the Django admin.
    """

    class Meta:
        model = Profile
        fields = ("phone", "ntfy_topic", "receives_email")
        labels = {
            "phone": "Téléphone",
            "ntfy_topic": "Topic ntfy",
            "receives_email": "Recevoir les alertes par e-mail",
        }
        help_texts = {
            "ntfy_topic": (
                "Nom du topic ntfy.sh (ou serveur ntfy configuré) utilisé "
                "pour les notifications push. Laisser vide pour désactiver."
            ),
        }
