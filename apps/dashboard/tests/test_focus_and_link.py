import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from PIL import Image

from apps.accounts.models import User
from apps.catalog.models import GalleryImage, Service, ServiceCategory

from .test_dashboard import DashBase, PW


def png(color="red", size=(120, 90)):
    b = io.BytesIO(); Image.new("RGB", size, color).save(b, "PNG"); return SimpleUploadedFile("p.png", b.getvalue(), content_type="image/png")


class PhotoFocusTests(DashBase):
    def service_data(self, **kw):
        d = {"category": ServiceCategory.objects.first().pk, "name": "Focus Test", "price": "100", "duration_minutes": "60", "is_active": "on",
             "focus_x": "20", "focus_y": "80"}
        d.update(kw); return d

    def test_default_is_centred_and_css_is_clamped_integers(self):
        s = Service.objects.first()
        self.assertEqual((s.focus_x, s.focus_y, s.focus_css), (50, 50, "object-position: 50% 50%;"))

    def test_owner_sets_focus_when_adding_a_service_and_public_pages_use_it(self):
        c = self.login(self.owner)
        r = c.post(reverse("dashboard:service_new"), {**self.service_data(is_featured="on"), "image": png()})
        self.assertRedirects(r, reverse("dashboard:services"))
        s = Service.objects.get(name="Focus Test"); self.assertEqual((s.focus_x, s.focus_y), (20, 80))
        for url in (reverse("catalog:list"), reverse("catalog:detail", args=[s.slug]), reverse("home")):
            self.assertContains(Client().get(url), "object-position: 20% 80%;", msg_prefix=url)
        self.assertContains(c.get(reverse("dashboard:services")), "object-position: 20% 80%;")  # thumbnail
        s.image.delete()

    def test_focus_can_be_changed_later_without_replacing_the_photo(self):
        c = self.login(self.owner)
        c.post(reverse("dashboard:service_new"), {**self.service_data(), "image": png()})
        s = Service.objects.get(name="Focus Test"); name = s.image.name
        c.post(reverse("dashboard:service_edit", args=[s.pk]), self.service_data(focus_x="70", focus_y="10"))
        s.refresh_from_db(); self.assertEqual((s.focus_x, s.focus_y, s.image.name), (70, 10, name))
        s.image.delete()

    def test_missing_or_blank_focus_keeps_the_current_value_and_never_errors(self):
        c = self.login(self.owner)
        d = self.service_data(); d.pop("focus_x"); d.pop("focus_y")
        c.post(reverse("dashboard:service_new"), d)
        s = Service.objects.get(name="Focus Test"); self.assertEqual((s.focus_x, s.focus_y), (50, 50))
        c.post(reverse("dashboard:service_edit", args=[s.pk]), self.service_data(focus_x="30", focus_y="70"))
        c.post(reverse("dashboard:service_edit", args=[s.pk]), self.service_data(focus_x="", focus_y=""))
        s.refresh_from_db(); self.assertEqual((s.focus_x, s.focus_y), (30, 70))

    def test_out_of_range_or_junk_focus_is_rejected(self):
        c = self.login(self.owner)
        for bad in ({"focus_x": "150"}, {"focus_y": "-5"}, {"focus_x": "abc"}, {"focus_y": "101"}):
            r = c.post(reverse("dashboard:service_new"), self.service_data(**bad)); self.assertEqual(r.status_code, 200, bad)
        self.assertFalse(Service.objects.filter(name="Focus Test").exists())

    def test_picker_markup_renders_once_and_scripts_are_external(self):
        r = self.login(self.owner).get(reverse("dashboard:service_new")); html = r.content.decode()
        self.assertContains(r, "data-focus-picker"); self.assertEqual(html.count('name="focus_x"'), 1); self.assertEqual(html.count('name="focus_y"'), 1)
        self.assertIn("js/focus.js", html); self.assertIn('type="range"', html)
        self.assertIn("blob:", r["Content-Security-Policy"])  # live preview of a freshly chosen file

    def test_gallery_upload_adjust_and_public_display(self):
        c = self.login(self.owner)
        r = c.post(reverse("dashboard:gallery"), {"image": png(), "caption": "Knotless", "is_featured": "on", "is_published": "on", "focus_x": "35", "focus_y": "15"})
        self.assertRedirects(r, reverse("dashboard:gallery"))
        g = GalleryImage.objects.get(); self.assertEqual((g.focus_x, g.focus_y), (35, 15)); name = g.image.name
        for url in (reverse("catalog:gallery"), reverse("home"), reverse("dashboard:gallery")):
            self.assertContains(c.get(url), "object-position: 35% 15%;")
        self.assertContains(c.get(reverse("dashboard:gallery")), reverse("dashboard:gallery_edit", args=[g.pk]))
        c.post(reverse("dashboard:gallery_edit", args=[g.pk]), {"caption": "Knotless braids", "focus_x": "60", "focus_y": "40", "is_published": "on"})
        g.refresh_from_db(); self.assertEqual((g.focus_x, g.focus_y, g.caption, g.image.name), (60, 40, "Knotless braids", name))
        self.assertContains(c.get(reverse("dashboard:gallery_edit", args=[g.pk])), 'data-focus-picker')
        g.image.delete()

    def test_gallery_edit_is_owner_only_and_rejects_bad_files(self):
        g = GalleryImage.objects.create(image=png().name and "gallery/x.jpg", caption="x")
        url = reverse("dashboard:gallery_edit", args=[g.pk])
        self.assertEqual(self.login(self.staff).get(url).status_code, 403); self.assertEqual(Client().get(url).status_code, 302)
        r = self.login(self.owner).post(url, {"focus_x": "50", "focus_y": "50", "image": SimpleUploadedFile("a.png", b"not an image", content_type="image/png")})
        self.assertEqual(r.status_code, 200)


class DashboardLinkTests(DashBase):
    def test_staff_and_owner_see_a_dashboard_link_on_every_public_page(self):
        for u in (self.staff, self.owner):
            c = self.login(u)
            for url in (reverse("home"), reverse("catalog:list"), reverse("accounts:account"), reverse("bookings:start")):
                self.assertContains(c.get(url), f'class="nav-dash" href="{reverse("dashboard:home")}"')

    def test_customers_and_visitors_never_see_it(self):
        for c in (self.login(self.cust), Client()):
            for url in (reverse("home"), reverse("catalog:list")):
                self.assertNotContains(c.get(url), "nav-dash")
        self.assertNotContains(self.login(self.cust).get(reverse("accounts:account")), "Open the dashboard")

    def test_account_page_has_a_big_dashboard_button_for_staff(self):
        self.assertContains(self.login(self.staff).get(reverse("accounts:account")), "Open the dashboard")

    def test_a_superuser_is_always_staff_and_can_open_the_dashboard(self):
        u = User.objects.create(email="root@test.com", is_superuser=True, is_staff=False, first_name="R"); u.set_password(PW); u.save()
        u.refresh_from_db(); self.assertTrue(u.is_staff)
        c = self.login(u)
        self.assertEqual(c.get(reverse("dashboard:home")).status_code, 200); self.assertEqual(c.get(reverse("dashboard:settings")).status_code, 200)
        self.assertContains(c.get(reverse("home")), "nav-dash")

    def test_dashboard_link_leads_somewhere_useful_and_dashboard_links_back_to_site(self):
        c = self.login(self.staff)
        self.assertEqual(c.get(reverse("dashboard:home")).status_code, 200)
        self.assertContains(c.get(reverse("dashboard:home")), f'href="{reverse("home")}">View site')
