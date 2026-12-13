import shutil
import tempfile
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.accounts.models import User
from apps.clients.models import Client
from apps.geo.models import District, Division, Upazila
from .models import Visit

MEDIA = tempfile.mkdtemp()


def png():
    b = BytesIO()
    Image.new("RGB", (10, 10), "red").save(b, "PNG")
    return SimpleUploadedFile("a.png", b.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=MEDIA)
class FieldWorkTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.div = Division.objects.create(name_en="Dhaka", name_bn="ঢাকা", code="1")
        self.dist = District.objects.create(division=self.div, name_en="Gazipur", name_bn="গাজীপুর", code="1")
        self.upa = Upazila.objects.create(district=self.dist, name_en="Kaliganj", name_bn="কালীগঞ্জ", code="1")
        mk = lambda name, phone, role, parent, **kw: User.objects.create_user(
            name, password="pass12345", phone=phone, role=role, reports_to=parent, first_name=name, **kw)
        self.admin = User.objects.create_superuser("admin", password="pass12345", phone="01700000000")
        mgr = mk("mgr", "01711111111", "DIV_MANAGER", self.admin, division=self.div)
        self.ds = mk("ds", "01722222222", "DIV_SALES", mgr, division=self.div)
        self.up = mk("up", "01733333333", "UPAZILA_SALES", self.ds, upazila=self.upa, district=self.dist, division=self.div)
        self.other = mk("other", "01744444444", "DISTRICT_SALES", self.ds, district=self.dist, division=self.div)

    def login(self, name):
        self.client.logout()
        self.assertTrue(self.client.login(username=name, password="pass12345"))

    def add_client(self):
        self.client.post(reverse("client_create"), {
            "name": "Rahim Traders", "client_type": "SHOP", "phone": "01755555555", "status": "NEW",
            "division": self.div.pk, "district": self.dist.pk, "upazila": self.upa.pk})
        return Client.objects.get(name="Rahim Traders")

    def start(self, c, lat="23.999000", lng="90.420000"):
        return self.client.post(reverse("visit_start"), {
            "client": c.pk, "purpose": "Demo", "met_person_name": "Karim", "met_person_phone": "01766666666",
            "check_in_lat": lat, "check_in_lng": lng, "check_in_accuracy": "20"})

    def test_client_scope(self):
        self.login("up")
        c = self.add_client()
        self.login("ds")
        self.assertContains(self.client.get(reverse("client_list")), "Rahim Traders")
        self.assertEqual(self.client.get(reverse("client_detail", args=[c.pk])).status_code, 200)
        self.login("other")
        self.assertEqual(self.client.get(reverse("client_detail", args=[c.pk])).status_code, 404)
        self.login("up")
        self.client.post(reverse("contact_add", args=[c.pk]), {"name": "Karim", "phone": "01766666666"})
        self.assertEqual(c.contacts.count(), 1)

    def test_location_is_required_and_must_be_in_bangladesh(self):
        self.login("up")
        c = self.add_client()
        self.start(c, lat="", lng="")
        self.start(c, lat="51.500000", lng="-0.120000")
        self.assertEqual(Visit.objects.count(), 0)

    def test_full_visit_flow(self):
        self.login("up")
        c = self.add_client()
        self.start(c)
        v = Visit.objects.get()
        c.refresh_from_db()
        self.assertEqual(str(c.lat), "23.999000")                       # saved from first check-in
        self.assertTrue(v.is_open)
        self.start(c)                                                  # second open visit is refused
        self.assertEqual(Visit.objects.count(), 1)
        self.client.post(reverse("visit_photos", args=[v.pk]), {"photos": png()})
        self.assertEqual(v.photos.count(), 1)
        bad = self.client.post(reverse("visit_checkout", args=[v.pk]), {"notes": "ok", "outcome": "Good"})
        v.refresh_from_db(); self.assertTrue(v.is_open)               # no location -> not closed
        self.client.post(reverse("visit_checkout", args=[v.pk]), {
            "notes": "Discussed pricing", "outcome": "Interested", "next_action": "Send quote",
            "check_out_lat": "23.999100", "check_out_lng": "90.420100", "photos": png()})
        v.refresh_from_db()
        self.assertFalse(v.is_open)
        self.assertEqual(v.photos.count(), 2)
        self.start(c, lat="24.010000", lng="90.420000")               # ~1.2 km from saved location
        v2 = Visit.objects.exclude(pk=v.pk).get()
        self.assertTrue(v2.is_far)

    def test_visibility_and_ownership(self):
        self.login("up")
        c = self.add_client()
        self.start(c)
        v = Visit.objects.get()
        self.login("ds")
        self.assertEqual(self.client.get(reverse("visit_detail", args=[v.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse("visit_checkout", args=[v.pk]), {}).status_code, 403)
        self.login("other")
        self.assertEqual(self.client.get(reverse("visit_detail", args=[v.pk])).status_code, 404)
