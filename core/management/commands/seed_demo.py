import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import Device, EscalationChain, Fridge, Profile

DEMO_FRIDGES = [
    {
        "name": "Frigo Réactifs A",
        "location": "Laboratoire d’analyses — salle 1",
        "temp_min": 2.0,
        "temp_max": 8.0,
        "hum_min": 30.0,
        "hum_max": 70.0,
        "device_id": "FRIGO-A-01",
    },
    {
        "name": "Frigo Échantillons B",
        "location": "Laboratoire d’analyses — salle 2",
        "temp_min": 2.0,
        "temp_max": 8.0,
        "hum_min": None,
        "hum_max": None,
        "device_id": "FRIGO-B-01",
    },
    {
        "name": "Frigo Contrôles C",
        "location": "Laboratoire d’analyses — salle 3",
        "temp_min": 2.0,
        "temp_max": 8.0,
        "hum_min": None,
        "hum_max": None,
        "device_id": "FRIGO-C-01",
    },
]

DEMO_USERS = [
    {
        "username": "admin",
        "email": "admin@coldchain.local",
        "first_name": "Admin",
        "last_name": "ColdChain",
        "role": Profile.Role.ADMIN,
        "is_staff": True,
        "is_superuser": True,
    },
    {
        "username": "op1",
        "email": "op1@coldchain.local",
        "first_name": "Opérateur",
        "last_name": "N1",
        "role": Profile.Role.OPERATOR,
        "is_staff": False,
        "is_superuser": False,
    },
    {
        "username": "op2",
        "email": "op2@coldchain.local",
        "first_name": "Opérateur",
        "last_name": "N2",
        "role": Profile.Role.OPERATOR,
        "is_staff": False,
        "is_superuser": False,
    },
    {
        "username": "op3",
        "email": "op3@coldchain.local",
        "first_name": "Opérateur",
        "last_name": "N3",
        "role": Profile.Role.OPERATOR,
        "is_staff": False,
        "is_superuser": False,
    },
    {
        "username": "direction",
        "email": "direction@coldchain.local",
        "first_name": "Responsable",
        "last_name": "Laboratoire",
        "role": Profile.Role.OPERATOR,
        "is_staff": False,
        "is_superuser": False,
    },
]


class Command(BaseCommand):
    help = "Create demo users (admin, N1/N2/N3 operators and N4 manager), fridges, devices and escalation chains."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            default=os.environ.get("SEED_DEMO_PASSWORD", "coldchain-demo"),
            help="Password used only when a demo user is created (default: SEED_DEMO_PASSWORD or coldchain-demo).",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        password = options["password"]
        User = get_user_model()
        users = {}

        for data in DEMO_USERS:
            user, created = User.objects.get_or_create(
                username=data["username"],
                defaults={
                    "email": data["email"],
                    "first_name": data["first_name"],
                    "last_name": data["last_name"],
                    "is_staff": data["is_staff"],
                    "is_superuser": data["is_superuser"],
                },
            )
            if created:
                user.set_password(password)
                user.save()
            else:
                changed_fields = []
                for field in ("email", "first_name", "last_name", "is_staff", "is_superuser"):
                    value = data[field]
                    if getattr(user, field) != value:
                        setattr(user, field, value)
                        changed_fields.append(field)
                if changed_fields:
                    user.save(update_fields=changed_fields)

            Profile.objects.update_or_create(
                user=user,
                defaults={"role": data["role"]},
            )
            users[data["username"]] = user

        chain_assignments = (
            (EscalationChain.Level.N1, "op1"),
            (EscalationChain.Level.N2, "op2"),
            (EscalationChain.Level.N3, "op3"),
            (EscalationChain.Level.N4, "direction"),
        )
        fridges = []
        for data in DEMO_FRIDGES:
            fridge, _ = Fridge.objects.update_or_create(
                name=data["name"],
                defaults={
                    "location": data["location"],
                    "temp_min": data["temp_min"],
                    "temp_max": data["temp_max"],
                    "hum_min": data["hum_min"],
                    "hum_max": data["hum_max"],
                    "max_excursion_h": 10.0,
                    "offline_after_min": 45,
                    "confirm_after": 1,
                    "is_active": True,
                },
            )
            fridges.append(fridge)

            Device.objects.update_or_create(
                device_id=data["device_id"],
                defaults={"fridge": fridge},
            )

            for level, username in chain_assignments:
                EscalationChain.objects.update_or_create(
                    fridge=fridge,
                    level=level,
                    user=users[username],
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"Demo prête : {len(DEMO_USERS)} utilisateurs, {len(fridges)} frigos, "
                f"{len(fridges) * len(chain_assignments)} entrées d'escalade."
            )
        )
        self.stdout.write(f"Comptes : {', '.join(data['username'] for data in DEMO_USERS)}")
        self.stdout.write(f"Mot de passe (création uniquement) : {password}")
