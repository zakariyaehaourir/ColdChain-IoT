import time

from django.core.management.base import BaseCommand, CommandError

from core.services.simulation import ColdChainScenarioSimulator


class Command(BaseCommand):
    help = (
        "Simuler un scénario complet sur un nœud : mesure normale, "
        "hors plage (incident TEMP), escalade N1 -> N1+N2 -> N1+N2+N3, "
        "puis retour en plage. Horloge simulée (aucune attente réelle "
        "sauf avec --interval)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--device-id",
            default=None,
            help="Nœud à simuler (défaut : premier nœud en base).",
        )
        parser.add_argument(
            "--interval",
            type=float,
            default=0.0,
            help="Pause en secondes entre les étapes (défaut : 0).",
        )

    def handle(self, *args, **options):
        interval = options["interval"]

        def pause():
            if interval > 0:
                time.sleep(interval)

        simulator = ColdChainScenarioSimulator(
            device_id=options["device_id"], pause=pause
        )
        try:
            summary = simulator.run()
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Scénario terminé pour {summary.device_id} ({summary.fridge_name}) : "
                f"incident #{summary.incident_id}, "
                f"{summary.measurements_created} mesures simulées, "
                f"{summary.ticks_run} ticks du moteur, "
                f"{summary.notifications_enqueued} notifications enfilées."
            )
        )
