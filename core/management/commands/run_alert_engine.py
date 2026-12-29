import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.services.alert_engine import AlertEngine


class Command(BaseCommand):
    help = (
        "Run the alert engine worker: offline detection, outbox retries and "
        "escalation steps."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--once",
            action="store_true",
            help="Run a single tick and exit (for tests or cron).",
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=None,
            help=(
                "Delay in seconds between ticks "
                "(default: ALERT_ENGINE_INTERVAL_SECONDS setting)."
            ),
        )

    def handle(self, *args, **options):
        once = options["once"]
        interval = options["interval"]
        if interval is None:
            interval = settings.ALERT_ENGINE_INTERVAL_SECONDS
        if interval <= 0:
            raise CommandError("--interval must be a positive number of seconds.")

        engine = AlertEngine()

        if once:
            self._run_tick(engine)
            return

        try:
            while True:
                self._run_tick(engine)
                time.sleep(interval)
        except KeyboardInterrupt:
            self.stdout.write("Arrêt du moteur d'alertes.")

    def _run_tick(self, engine: AlertEngine) -> None:
        result = engine.tick()
        self.stdout.write(
            f"[{result.at:%d/%m/%Y %H:%M:%S}] tick: "
            f"{result.opened_count} incident(s) hors ligne ouvert(s), "
            f"{result.escalation_cycles} cycle(s) d'escalade, "
            f"{result.thresholds_triggered} seuil(s) atteint(s), "
            f"{result.notifications_enqueued} notification(s) enfilée(s), "
            f"{result.notifications_sent} envoyée(s), "
            f"{result.notifications_failed} échouée(s)."
        )
