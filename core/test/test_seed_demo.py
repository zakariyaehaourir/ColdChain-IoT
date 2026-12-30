from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from core.models import Device, EscalationChain, Fridge, Profile

User = get_user_model()


class SeedDemoCommandTests(TestCase):
    def test_seed_creates_demo_data(self):
        call_command("seed_demo", verbosity=0)

        self.assertEqual(User.objects.count(), 5)
        admin = User.objects.get(username="admin")
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)
        self.assertEqual(admin.profile.role, Profile.Role.ADMIN)

        for username in ("op1", "op2", "op3", "direction"):
            user = User.objects.get(username=username)
            self.assertFalse(user.is_staff)
            self.assertEqual(user.profile.role, Profile.Role.OPERATOR)
            self.assertTrue(user.check_password("coldchain-demo"))

        self.assertEqual(Fridge.objects.count(), 3)
        self.assertEqual(Device.objects.count(), 3)
        self.assertEqual(EscalationChain.objects.count(), 12)
        fridge = Fridge.objects.get(name="Frigo Réactifs A")
        self.assertEqual(
            list(
                fridge.escalation_chain.values_list("level", "user__username")
            ),
            [(1, "op1"), (2, "op2"), (3, "op3"), (4, "direction")],
        )

    def test_seed_is_idempotent_and_does_not_reset_existing_passwords(self):
        call_command("seed_demo", verbosity=0)
        op1 = User.objects.get(username="op1")
        op1.set_password("new-password")
        op1.save()

        call_command("seed_demo", verbosity=0)

        self.assertEqual(User.objects.count(), 5)
        self.assertEqual(Fridge.objects.count(), 3)
        self.assertEqual(Device.objects.count(), 3)
        self.assertEqual(EscalationChain.objects.count(), 12)
        self.assertTrue(User.objects.get(username="op1").check_password("new-password"))
