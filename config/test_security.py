import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import OperationalError
from django.http import Http404
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.clients.models import Client
from apps.geo.models import District, Division
from apps.visits.models import Visit, VisitPhoto
from .views import protected_media

User = get_user_model()


class ProtectedMediaTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.settings = override_settings(MEDIA_ROOT=self.temp_dir.name, DEBUG=True)
        self.settings.enable()
        self.addCleanup(self.settings.disable)
        self.division = Division.objects.create(name_en="Dhaka", name_bn="ঢাকা", code="MEDIADIV")
        self.district = District.objects.create(
            division=self.division, name_en="Gazipur", name_bn="গাজীপুর", code="MEDDST")
        self.manager = User.objects.create_user(
            "manager", password="ManagerPass2026!", phone="01710000000",
            role=User.Role.DIV_SALES)
        self.owner = User.objects.create_user(
            "owner", password="OwnerPass2026!", phone="01710000001",
            role=User.Role.UPAZILA_SALES, reports_to=self.manager)
        self.other = User.objects.create_user(
            "other", password="OtherPass2026!", phone="01710000002",
            role=User.Role.DIV_SALES)
        self.client_record = Client.objects.create(
            name="Media Client", division=self.division, district=self.district, owner=self.owner)
        self.visit = Visit.objects.create(
            user=self.owner, client=self.client_record, purpose="Demo", check_in_at=timezone.now(),
            check_in_lat="23.700000", check_in_lng="90.400000",
            met_person_name="Person", met_person_phone="01710000003")
        self.visit_path = "visits/test/photo.jpg"
        self.profile_path = "profiles/owner.jpg"
        for relative in (self.visit_path, self.profile_path):
            path = Path(self.temp_dir.name, *relative.split("/"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"test image")
        VisitPhoto.objects.create(visit=self.visit, image=self.visit_path, taken_at=timezone.now())
        self.owner.photo.name = self.profile_path
        self.owner.save(update_fields=["photo"])

    def test_visit_and_profile_media_are_visible_to_owner_and_manager(self):
        factory = RequestFactory()
        responses = []
        for user, relative in (
            (self.owner, self.visit_path), (self.manager, self.visit_path),
            (self.owner, self.profile_path), (self.manager, self.profile_path),
        ):
            request = factory.get("/")
            request.user = user
            response = protected_media(request, relative)
            self.assertEqual(response.status_code, 200)
            responses.append(response)
        for response in responses:
            response.close()

    def test_unrelated_user_cannot_access_media(self):
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(reverse("protected_media", args=[self.visit_path])).status_code, 404)
        self.assertEqual(
            self.client.get(reverse("protected_media", args=[self.profile_path])).status_code, 404)

    def test_anonymous_and_traversal_requests_are_not_served(self):
        self.assertEqual(
            self.client.get(reverse("protected_media", args=[self.visit_path])).status_code, 404)
        request = RequestFactory().get("/")
        request.user = self.owner
        with self.assertRaises(Http404):
            protected_media(request, "../profiles/owner.jpg")

    def test_production_uses_internal_accel_redirect(self):
        self.client.force_login(self.owner)
        with override_settings(DEBUG=False, MEDIA_ACCEL_REDIRECT=True):
            response = self.client.get(reverse("protected_media", args=[self.visit_path]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["X-Accel-Redirect"], "/protected-media-internal/" + self.visit_path)

    def test_production_can_serve_protected_media_without_nginx(self):
        self.client.force_login(self.owner)
        with override_settings(DEBUG=False, MEDIA_ACCEL_REDIRECT=False):
            response = self.client.get(reverse("protected_media", args=[self.visit_path]))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("X-Accel-Redirect", response)
        self.assertEqual(b"".join(response.streaming_content), b"test image")


class HealthCheckTests(TestCase):
    def test_healthz_queries_database_and_returns_json(self):
        response = self.client.get(reverse("healthz"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_healthz_hides_database_error(self):
        with patch("config.views.connection") as mocked_connection:
            mocked_connection.cursor.side_effect = OperationalError("database down")
            response = self.client.get(reverse("healthz"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable"})
