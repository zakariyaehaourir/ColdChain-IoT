from datetime import UTC, datetime, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.channels import ChannelRegistry, NotificationChannel
from core.dto import DeliveryResult, NotificationRequest
from core.Exceptions import AckNotAllowedError
from core.models import (
    Device,
    EscalationChain,
    EventLog,
    Fridge,
    Incident,
    IncidentEvent,
    Measurement,
    Notification,
)
from core.services.alert_engine import AlertEngine
from core.services.dispatcher import NotificationDispatcher
from core.services.escalation import (
    EscalationPlan,
    EscalationPolicy,
    EscalationService,
    IncidentAcknowledgementService,
    ThreeLevelEscalationPolicy,
    acknowledge_incident,
)
from core.services.incidents import IncidentService

User = get_user_model()
T0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


class RecordingChannel(NotificationChannel):
    name = "record"
    requests: list[NotificationRequest] = []

    def send(self, request: NotificationRequest) -> DeliveryResult:
        type(self).requests.append(request)
        return DeliveryResult.ok("recorded")


class EscalationPolicyTests(TestCase):
    def setUp(self):
        self.fridge = Fridge.objects.create(name="Frigo A")
        self.policy = ThreeLevelEscalationPolicy()

    def make_incident(self, incident_type=Incident.Type.TEMP, **overrides):
        values = {
            "fridge": self.fridge,
            "type": incident_type,
            "started_at": T0,
            "current_level": 1,
            "next_alert_at": T0,
        }
        values.update(overrides)
        return Incident(**values)

    def test_policy_is_abstract(self):
        with self.assertRaises(TypeError):
            EscalationPolicy()

    def test_target_level_follows_twenty_minute_schedule(self):
        incident = self.make_incident()

        self.assertEqual(self.policy.target_level(incident, T0), 1)
        self.assertEqual(
            self.policy.target_level(incident, T0 + timedelta(minutes=19, seconds=59)),
            1,
        )
        self.assertEqual(
            self.policy.target_level(incident, T0 + timedelta(minutes=20)),
            2,
        )
        self.assertEqual(
            self.policy.target_level(incident, T0 + timedelta(minutes=39, seconds=59)),
            2,
        )
        self.assertEqual(
            self.policy.target_level(incident, T0 + timedelta(minutes=40)),
            3,
        )
        self.assertEqual(
            self.policy.target_level(incident, T0 + timedelta(hours=4)),
            3,
        )

    def test_next_alert_at_stays_on_twenty_minute_grid(self):
        incident = self.make_incident()

        self.assertEqual(
            self.policy.next_alert_at(incident, T0),
            T0 + timedelta(minutes=20),
        )
        self.assertEqual(
            self.policy.next_alert_at(incident, T0 + timedelta(minutes=1)),
            T0 + timedelta(minutes=20),
        )
        self.assertEqual(
            self.policy.next_alert_at(incident, T0 + timedelta(minutes=20)),
            T0 + timedelta(minutes=40),
        )
        self.assertEqual(
            self.policy.next_alert_at(incident, T0 + timedelta(minutes=45)),
            T0 + timedelta(minutes=60),
        )

    def test_reminder_due_only_when_deadline_reached(self):
        incident = self.make_incident(next_alert_at=T0 + timedelta(minutes=20))

        self.assertFalse(self.policy.reminder_due(incident, T0))
        self.assertTrue(
            self.policy.reminder_due(incident, T0 + timedelta(minutes=20))
        )
        self.assertFalse(
            self.policy.reminder_due(
                self.make_incident(next_alert_at=None),
                T0 + timedelta(hours=2),
            )
        )

    def test_plan_is_not_due_before_deadline(self):
        incident = self.make_incident(next_alert_at=T0 + timedelta(minutes=20))

        plan = self.policy.plan(incident, T0 + timedelta(minutes=10))

        self.assertIsInstance(plan, EscalationPlan)
        self.assertFalse(plan.reminder_due)
        self.assertEqual(plan.target_level, 1)
        self.assertEqual(plan.next_alert_at, T0 + timedelta(minutes=20))
        self.assertEqual(plan.thresholds, ())

    def test_excursion_thresholds_apply_once_in_order_to_temp_only(self):
        incident = self.make_incident()

        self.assertEqual(
            self.policy.due_thresholds(incident, T0 + timedelta(hours=4, minutes=59)),
            (),
        )
        five_hours = self.policy.due_thresholds(
            incident, T0 + timedelta(hours=5)
        )
        self.assertEqual([item.hours for item in five_hours], [5])
        self.assertEqual(five_hours[0].kind, IncidentEvent.Kind.THRESHOLD_5H)
        self.assertFalse(five_hours[0].compromised)

        incident.alerted_5h_at = T0 + timedelta(hours=5)
        eight_hours = self.policy.due_thresholds(
            incident, T0 + timedelta(hours=8)
        )
        self.assertEqual([item.hours for item in eight_hours], [8])
        self.assertEqual(eight_hours[0].kind, IncidentEvent.Kind.THRESHOLD_8H)

        incident.alerted_8h_at = T0 + timedelta(hours=8)
        ten_hours = self.policy.due_thresholds(
            incident, T0 + timedelta(hours=10)
        )
        self.assertEqual([item.hours for item in ten_hours], [10])
        self.assertEqual(ten_hours[0].kind, IncidentEvent.Kind.THRESHOLD_10H)
        self.assertTrue(ten_hours[0].compromised)

        incident.alerted_10h_at = T0 + timedelta(hours=10)
        self.assertEqual(
            self.policy.due_thresholds(incident, T0 + timedelta(hours=12)),
            (),
        )

    def test_non_temp_incidents_have_no_excursion_thresholds(self):
        for incident_type in (Incident.Type.OFFLINE, Incident.Type.SENSOR):
            with self.subTest(type=incident_type):
                incident = self.make_incident(incident_type=incident_type)
                self.assertEqual(
                    self.policy.due_thresholds(
                        incident,
                        T0 + timedelta(hours=10),
                    ),
                    (),
                )


class EscalationTestCase(TestCase):
    def setUp(self):
        RecordingChannel.requests = []
        self.registry = ChannelRegistry(
            {"record": "core.test.test_escalation.RecordingChannel"}
        )
        self.dispatcher = NotificationDispatcher(
            registry=self.registry,
            clock=lambda: T0,
        )
        self.incident_service = IncidentService(clock=lambda: T0)
        self.service = EscalationService(
            dispatcher=self.dispatcher,
            clock=lambda: T0,
        )
        self.fridge = Fridge.objects.create(
            name="Frigo A",
            location="Labo",
            temp_min=2.0,
            temp_max=8.0,
        )
        self.device = Device.objects.create(device_id="DEV-A", fridge=self.fridge)
        self.n1 = User.objects.create_user(
            username="alice",
            email="alice@example.com",
        )
        self.n2 = User.objects.create_user(
            username="bob",
            email="bob@example.com",
        )
        self.n3 = User.objects.create_user(
            username="carol",
            email="carol@example.com",
        )
        EscalationChain.objects.create(
            fridge=self.fridge,
            level=EscalationChain.Level.N1,
            user=self.n1,
        )
        EscalationChain.objects.create(
            fridge=self.fridge,
            level=EscalationChain.Level.N2,
            user=self.n2,
        )
        EscalationChain.objects.create(
            fridge=self.fridge,
            level=EscalationChain.Level.N3,
            user=self.n3,
        )

    def open_temp_incident(self, now=T0, temperature=9.0):
        measurement = Measurement.objects.create(
            fridge=self.fridge,
            device=self.device,
            temperature=temperature,
            humidity=50.0,
            sensor_ok=True,
            received_at=now,
        )
        return self.incident_service.evaluate_measurement(measurement, now=now)


class EscalationTimelineTests(EscalationTestCase):
    def test_direction_notified_after_three_rounds_until_recovery(self):
        manager = User.objects.create_user(username="manager", email="manager@example.com")
        EscalationChain.objects.create(fridge=self.fridge, level=4, user=manager)
        incident = self.open_temp_incident()

        for minutes in (0, 20, 40):
            self.service.process_due(now=T0 + timedelta(minutes=minutes))
        self.assertFalse(incident.notifications.filter(user=manager).exists())

        deadline = T0 + timedelta(minutes=60)
        self.service.process_due(now=deadline)
        self.service.process_due(now=deadline)
        incident.refresh_from_db()
        self.assertEqual(incident.current_level, 4)
        direction_alerts = incident.notifications.filter(user=manager, level=4)
        self.assertEqual(direction_alerts.values("created_at").distinct().count(), 1)
        self.dispatcher.dispatch_pending(now=deadline)
        self.assertTrue(direction_alerts.filter(status=Notification.Status.SENT).exists())

        at = T0 + timedelta(minutes=65)
        recovery = Measurement.objects.create(
            fridge=self.fridge, device=self.device, temperature=5.0,
            humidity=50.0, received_at=at,
        )
        self.incident_service.evaluate_measurement(recovery, now=at)
        self.service.process_due(now=T0 + timedelta(minutes=80))
        incident.refresh_from_db()
        self.assertEqual(incident.ended_at, at)
        self.assertEqual(incident.closed_at, at)
        self.assertIsNone(incident.closed_by)
        self.assertIsNone(incident.next_alert_at)
        self.assertEqual(direction_alerts.values("created_at").distinct().count(), 1)

    def test_t0_notifies_n1_only(self):
        incident = self.open_temp_incident()

        summary = self.service.process_due(now=T0)

        self.assertEqual(summary.incidents_processed, 1)
        self.assertEqual(summary.reminders, 1)
        self.assertEqual(summary.thresholds, 0)
        self.assertEqual(summary.notifications_enqueued, 1)

        notification = Notification.objects.get()
        self.assertEqual(notification.incident, incident)
        self.assertEqual(notification.user, self.n1)
        self.assertEqual(notification.level, 1)
        self.assertEqual(notification.channel, "record")
        self.assertEqual(notification.status, Notification.Status.PENDING)
        self.assertEqual(notification.created_at, T0)

        incident.refresh_from_db()
        self.assertEqual(incident.current_level, 1)
        self.assertEqual(incident.next_alert_at, T0 + timedelta(minutes=20))
        self.assertFalse(
            incident.events.filter(kind=IncidentEvent.Kind.ESCALATED).exists()
        )

    def test_escalates_cumulatively_at_20_and_40_minutes(self):
        incident = self.open_temp_incident()

        self.service.process_due(now=T0)
        self.service.process_due(now=T0 + timedelta(minutes=20))
        self.service.process_due(now=T0 + timedelta(minutes=40))

        incident.refresh_from_db()
        self.assertEqual(incident.current_level, 3)
        self.assertEqual(incident.next_alert_at, T0 + timedelta(minutes=60))

        self.assertEqual(
            Notification.objects.filter(
                user=self.n1, level=1
            ).count(),
            3,
        )
        self.assertEqual(
            Notification.objects.filter(
                user=self.n2, level=2
            ).count(),
            2,
        )
        self.assertEqual(
            Notification.objects.filter(
                user=self.n3, level=3
            ).count(),
            1,
        )

        escalations = list(
            incident.events.filter(kind=IncidentEvent.Kind.ESCALATED).order_by(
                "created_at"
            )
        )
        self.assertEqual(len(escalations), 2)
        self.assertEqual(escalations[0].created_at, T0 + timedelta(minutes=20))
        self.assertIn("N1 + N2", escalations[0].body)
        self.assertEqual(escalations[0].metadata["level"], 2)
        self.assertEqual(escalations[1].created_at, T0 + timedelta(minutes=40))
        self.assertIn("N1 + N2 + N3", escalations[1].body)
        self.assertEqual(escalations[1].metadata["level"], 3)
        self.assertEqual(
            EventLog.objects.filter(type="incident_escalated").count(),
            2,
        )

        counts = {
            (item["username"], item["level"]): item["count"]
            for item in self.service.counts_by_operator(incident)
        }
        self.assertEqual(
            counts,
            {
                ("alice", 1): 3,
                ("bob", 2): 2,
                ("carol", 3): 1,
            },
        )

    def test_level_3_reminders_repeat_every_20_minutes(self):
        incident = self.open_temp_incident()
        self.service.process_due(now=T0)
        self.service.process_due(now=T0 + timedelta(minutes=20))
        self.service.process_due(now=T0 + timedelta(minutes=40))
        before = Notification.objects.count()

        summary = self.service.process_due(now=T0 + timedelta(minutes=60))

        self.assertEqual(summary.notifications_enqueued, 3)
        self.assertEqual(Notification.objects.count() - before, 3)
        incident.refresh_from_db()
        self.assertEqual(incident.current_level, 3)
        self.assertEqual(incident.next_alert_at, T0 + timedelta(minutes=80))
        self.assertEqual(
            incident.events.filter(kind=IncidentEvent.Kind.ESCALATED).count(),
            2,
        )
        counts = {
            (item["username"], item["level"]): item["count"]
            for item in self.service.counts_by_operator(incident)
        }
        self.assertEqual(
            counts,
            {
                ("alice", 1): 4,
                ("bob", 2): 3,
                ("carol", 3): 2,
            },
        )

    def test_process_due_is_idempotent_for_same_timestamp(self):
        incident = self.open_temp_incident()
        first = self.service.process_due(now=T0)
        second = self.service.process_due(now=T0)

        self.assertEqual(first.notifications_enqueued, 1)
        self.assertEqual(second.incidents_processed, 0)
        self.assertEqual(second.notifications_enqueued, 0)
        self.assertEqual(Notification.objects.count(), 1)
        incident.refresh_from_db()
        self.assertEqual(incident.next_alert_at, T0 + timedelta(minutes=20))

    def test_late_tick_jumps_to_current_level_without_burst(self):
        incident = self.open_temp_incident()

        summary = self.service.process_due(now=T0 + timedelta(minutes=45))

        self.assertEqual(summary.reminders, 1)
        self.assertEqual(summary.notifications_enqueued, 3)
        self.assertEqual(
            set(
                Notification.objects.values_list("user_id", "level")
            ),
            {
                (self.n1.pk, 1),
                (self.n2.pk, 2),
                (self.n3.pk, 3),
            },
        )
        incident.refresh_from_db()
        self.assertEqual(incident.current_level, 3)
        self.assertEqual(incident.next_alert_at, T0 + timedelta(minutes=60))
        self.assertEqual(
            incident.events.filter(kind=IncidentEvent.Kind.ESCALATED).count(),
            1,
        )

    def test_fridge_without_chain_advances_schedule_without_notifications(self):
        EscalationChain.objects.all().delete()
        incident = self.open_temp_incident()

        summary = self.service.process_due(now=T0)

        self.assertEqual(summary.reminders, 1)
        self.assertEqual(summary.notifications_enqueued, 0)
        self.assertEqual(Notification.objects.count(), 0)
        incident.refresh_from_db()
        self.assertEqual(incident.next_alert_at, T0 + timedelta(minutes=20))


class EscalationAcknowledgementTests(EscalationTestCase):
    def setUp(self):
        super().setUp()
        self.ack_service = IncidentAcknowledgementService(clock=lambda: T0)
        self.incident = self.open_temp_incident()

    def test_chain_member_acknowledges_and_trace_is_recorded(self):
        acked_at = T0 + timedelta(minutes=5)

        result = self.ack_service.acknowledge(
            self.incident,
            self.n1,
            now=acked_at,
        )

        self.assertEqual(result.pk, self.incident.pk)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.acked_by, self.n1)
        self.assertEqual(self.incident.acked_at, acked_at)

        event = self.incident.events.get(kind=IncidentEvent.Kind.ACK)
        self.assertEqual(event.author, self.n1)
        self.assertEqual(event.created_at, acked_at)
        self.assertIn("alice", event.body)
        self.assertEqual(event.metadata["username"], "alice")

        log = EventLog.objects.get(type="incident_acked")
        self.assertEqual(log.actor, self.n1)
        self.assertEqual(log.object_id, str(self.incident.pk))

    def test_admin_can_acknowledge(self):
        admin = User.objects.create_superuser(
            username="root",
            email="root@example.com",
        )

        self.ack_service.acknowledge(self.incident, admin, now=T0)

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.acked_by, admin)

    def test_outsider_and_anonymous_cannot_acknowledge(self):
        outsider = User.objects.create_user(username="dave")

        for user in (outsider, None):
            with self.subTest(user=user):
                with self.assertRaises(AckNotAllowedError):
                    self.ack_service.acknowledge(self.incident, user, now=T0)

        self.incident.refresh_from_db()
        self.assertIsNone(self.incident.acked_at)
        self.assertFalse(
            self.incident.events.filter(kind=IncidentEvent.Kind.ACK).exists()
        )

    def test_acknowledgement_is_idempotent_and_first_wins(self):
        first = T0 + timedelta(minutes=5)
        self.ack_service.acknowledge(self.incident, self.n1, now=first)

        self.ack_service.acknowledge(
            self.incident,
            self.n2,
            now=T0 + timedelta(minutes=10),
        )

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.acked_by, self.n1)
        self.assertEqual(self.incident.acked_at, first)
        self.assertEqual(
            self.incident.events.filter(kind=IncidentEvent.Kind.ACK).count(),
            1,
        )
        self.assertEqual(
            EventLog.objects.filter(type="incident_acked").count(),
            1,
        )

    def test_acknowledgement_does_not_stop_escalation(self):
        self.ack_service.acknowledge(
            self.incident,
            self.n1,
            now=T0 + timedelta(minutes=5),
        )
        self.incident.refresh_from_db()
        next_alert_before = self.incident.next_alert_at

        summary = self.service.process_due(now=T0 + timedelta(minutes=20))

        self.assertEqual(summary.reminders, 1)
        self.assertEqual(summary.notifications_enqueued, 2)
        self.assertEqual(
            set(Notification.objects.values_list("user_id", "level")),
            {(self.n1.pk, 1), (self.n2.pk, 2)},
        )
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.current_level, 2)
        self.assertGreater(self.incident.next_alert_at, next_alert_before)
        self.assertEqual(self.incident.acked_by, self.n1)

    def test_convenience_function_delegates_to_service(self):
        result = acknowledge_incident(
            self.incident,
            self.n1,
            now=T0 + timedelta(minutes=1),
        )

        self.assertEqual(result.acked_at, T0 + timedelta(minutes=1))


class ReturnToRangeTests(EscalationTestCase):
    def test_return_to_range_stops_reminders_and_thresholds(self):
        incident = self.open_temp_incident()
        self.service.process_due(now=T0)
        self.acknowledge(incident, T0 + timedelta(minutes=5))
        recovery_at = T0 + timedelta(minutes=10)
        recovery = Measurement.objects.create(
            fridge=self.fridge,
            device=self.device,
            temperature=4.0,
            humidity=50.0,
            sensor_ok=True,
            received_at=recovery_at,
        )
        self.incident_service.evaluate_measurement(recovery, now=recovery_at)

        incident.refresh_from_db()
        self.assertEqual(incident.ended_at, recovery_at)
        self.assertIsNone(incident.next_alert_at)
        notifications_before = Notification.objects.count()

        after_return = self.service.process_due(now=T0 + timedelta(minutes=20))
        at_5h = self.service.process_due(now=T0 + timedelta(hours=5))
        at_10h = self.service.process_due(now=T0 + timedelta(hours=10))

        self.assertEqual(after_return.notifications_enqueued, 0)
        self.assertEqual(at_5h.thresholds, 0)
        self.assertEqual(at_10h.thresholds, 0)
        self.assertEqual(Notification.objects.count(), notifications_before)
        incident.refresh_from_db()
        self.assertIsNone(incident.alerted_5h_at)
        self.assertIsNone(incident.alerted_8h_at)
        self.assertIsNone(incident.alerted_10h_at)
        self.assertIsNone(incident.compromised_at)
        self.assertFalse(
            incident.events.filter(
                kind__in=[
                    IncidentEvent.Kind.THRESHOLD_5H,
                    IncidentEvent.Kind.THRESHOLD_8H,
                    IncidentEvent.Kind.THRESHOLD_10H,
                ]
            ).exists()
        )

    def acknowledge(self, incident, at):
        IncidentAcknowledgementService(clock=lambda: at).acknowledge(
            incident,
            self.n1,
            now=at,
        )


class ExcursionThresholdTests(EscalationTestCase):
    def setUp(self):
        super().setUp()
        self.incident = self.open_temp_incident()
        # Keep regular reminders out of the way to isolate threshold alerts.
        self.incident.next_alert_at = T0 + timedelta(hours=11)
        self.incident.save(update_fields=["next_alert_at"])

    def test_5h_threshold_alerts_all_levels_without_compromising(self):
        summary = self.service.process_due(now=T0 + timedelta(hours=5))

        self.assertEqual(summary.thresholds, 1)
        self.assertEqual(summary.reminders, 0)
        self.assertEqual(summary.notifications_enqueued, 3)
        self.assertEqual(
            set(Notification.objects.values_list("user_id", "level")),
            {
                (self.n1.pk, 1),
                (self.n2.pk, 2),
                (self.n3.pk, 3),
            },
        )
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.alerted_5h_at, T0 + timedelta(hours=5))
        self.assertIsNone(self.incident.alerted_8h_at)
        self.assertIsNone(self.incident.alerted_10h_at)
        self.assertIsNone(self.incident.compromised_at)
        self.assertFalse(self.incident.is_compromised)
        self.assertEqual(self.incident.current_level, 3)

        event = self.incident.events.get(kind=IncidentEvent.Kind.THRESHOLD_5H)
        self.assertEqual(event.created_at, T0 + timedelta(hours=5))
        self.assertIn("5 h", event.body)
        self.assertEqual(event.metadata["threshold_hours"], 5)
        self.assertFalse(event.metadata["compromised"])
        self.assertEqual(
            EventLog.objects.filter(type="incident_threshold_reached").count(),
            1,
        )

    def test_5h_threshold_is_sent_only_once(self):
        self.service.process_due(now=T0 + timedelta(hours=5))
        notifications = Notification.objects.count()

        summary = self.service.process_due(now=T0 + timedelta(hours=5, minutes=1))

        self.assertEqual(summary.thresholds, 0)
        self.assertEqual(summary.notifications_enqueued, 0)
        self.assertEqual(Notification.objects.count(), notifications)
        self.assertEqual(
            self.incident.events.filter(
                kind=IncidentEvent.Kind.THRESHOLD_5H
            ).count(),
            1,
        )

    def test_threshold_coinciding_with_reminder_sends_one_notification_round(self):
        self.incident.next_alert_at = T0 + timedelta(hours=5)
        self.incident.save(update_fields=["next_alert_at"])

        summary = self.service.process_due(now=T0 + timedelta(hours=5))

        self.assertEqual(summary.reminders, 1)
        self.assertEqual(summary.thresholds, 1)
        self.assertEqual(summary.notifications_enqueued, 3)
        self.assertEqual(Notification.objects.count(), 3)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.next_alert_at, T0 + timedelta(hours=5, minutes=20))
        self.assertEqual(
            self.incident.events.filter(
                kind=IncidentEvent.Kind.THRESHOLD_5H
            ).count(),
            1,
        )

    def test_8h_threshold_alerts_all_levels_once(self):
        self.service.process_due(now=T0 + timedelta(hours=5))

        summary = self.service.process_due(now=T0 + timedelta(hours=8))

        self.assertEqual(summary.thresholds, 1)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.alerted_8h_at, T0 + timedelta(hours=8))
        self.assertIsNone(self.incident.compromised_at)
        self.assertTrue(
            self.incident.events.filter(
                kind=IncidentEvent.Kind.THRESHOLD_8H
            ).exists()
        )

    def test_10h_threshold_marks_reactives_compromised(self):
        self.service.process_due(now=T0 + timedelta(hours=5))
        self.service.process_due(now=T0 + timedelta(hours=8))

        summary = self.service.process_due(now=T0 + timedelta(hours=10))

        self.assertEqual(summary.thresholds, 1)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.alerted_10h_at, T0 + timedelta(hours=10))
        self.assertEqual(self.incident.compromised_at, T0 + timedelta(hours=10))
        self.assertTrue(self.incident.is_compromised)
        event = self.incident.events.get(kind=IncidentEvent.Kind.THRESHOLD_10H)
        self.assertIn("compromis", event.body.lower())
        self.assertTrue(event.metadata["compromised"])

    def test_non_temp_incident_does_not_reach_thresholds(self):
        self.incident.ended_at = T0
        self.incident.save(update_fields=["ended_at"])
        offline = Incident.objects.create(
            fridge=self.fridge,
            type=Incident.Type.OFFLINE,
            started_at=T0,
            current_level=1,
            next_alert_at=T0 + timedelta(hours=11),
        )
        notifications_before = Notification.objects.count()

        summary = self.service.process_due(now=T0 + timedelta(hours=10))

        self.assertEqual(summary.thresholds, 0)
        self.assertEqual(Notification.objects.count(), notifications_before)
        offline.refresh_from_db()
        self.assertIsNone(offline.alerted_5h_at)
        self.assertIsNone(offline.alerted_8h_at)
        self.assertIsNone(offline.alerted_10h_at)
        self.assertIsNone(offline.compromised_at)


class AlertEngineEscalationIntegrationTests(EscalationTestCase):
    def test_tick_enqueues_and_dispatches_opening_notification(self):
        incident = self.open_temp_incident()
        engine = AlertEngine(
            incident_service=self.incident_service,
            dispatcher=self.dispatcher,
            clock=lambda: T0,
        )

        result = engine.tick(now=T0)

        self.assertEqual(result.escalation_cycles, 1)
        self.assertEqual(result.notifications_enqueued, 1)
        self.assertEqual(result.notifications_processed, 1)
        self.assertEqual(result.notifications_sent, 1)
        self.assertEqual(result.notifications_failed, 0)
        notification = Notification.objects.get()
        self.assertEqual(notification.status, Notification.Status.SENT)
        self.assertEqual(notification.sent_at, T0)
        self.assertEqual(notification.attempts, 1)
        self.assertEqual(len(RecordingChannel.requests), 1)
        request = RecordingChannel.requests[0]
        self.assertEqual(request.notification_id, notification.pk)
        self.assertEqual(request.recipient_id, self.n1.pk)
        self.assertEqual(request.level, 1)
        self.assertIn("Frigo A", request.fridge_name)

        second = engine.tick(now=T0 + timedelta(minutes=1))

        self.assertEqual(second.escalation_cycles, 0)
        self.assertEqual(second.notifications_enqueued, 0)
        self.assertEqual(second.notifications_processed, 0)
        self.assertEqual(Notification.objects.count(), 1)
        self.assertEqual(len(RecordingChannel.requests), 1)
        incident.refresh_from_db()
        self.assertEqual(incident.next_alert_at, T0 + timedelta(minutes=20))
