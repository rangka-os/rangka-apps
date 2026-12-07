#!/usr/bin/env python3
"""Phone-width check (375x812, touch) of the open portal pages of rangka-os contract 0109 in a real browser: the catalogue
`katalog` of demo-kasir and the intake `kontak` of kopi-senja, against a live kernel booted by the day_one harness.

    python3 tests/e2e_open_portal.py --site demo-kasir|kopi-senja [--shots DIR]

Controls are found by role and visible text, never by the CSS classes of rangka-os web/portal. Prints SKIP and exits 0
when Playwright or Chromium is missing; any failure exits 1.
"""
import argparse
import atexit
import os
import re
import secrets
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    print("SKIP: playwright is not installed")
    sys.exit(0)

import day_one
from day_one import Api, Kernel
from open_portal import trust_local_proxy

PHONE375 = {"width": 375, "height": 812}
RIU = "OUT-03"
CATALOGUE = "/p/warung_contoh/katalog"
CONTACT = "/p/kopi-senja/kontak"
SHOTS = ""
FAILED = []


def shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=True)


def phone_context(browser, base, ip):
    """A touch phone of its own address (the kernel trusts X-Forwarded-For from 127.0.0.1), console errors and failed
    page scripts collected in the returned list."""
    ctx = browser.new_context(viewport=PHONE375, has_touch=True, is_mobile=True, device_scale_factor=2,
                              extra_http_headers={"X-Forwarded-For": ip})
    page = ctx.new_page()
    errors = []
    page.on("console", lambda m: m.type == "error" and errors.append("console: " + m.text))
    page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
    return ctx, page, errors


def fits(page):
    return page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def put_in_basket(page):
    """Tap Kopi hitam, answer its line-note sheet when it opens (the page declares `lines.note`; no option group), confirm and open the basket."""
    page.get_by_role("button", name=re.compile("Tambah Kopi hitam|di keranjang")).first.tap()
    sheet = page.get_by_role("dialog", name="Kopi hitam")
    expect(sheet).to_be_visible()
    confirm = sheet.get_by_role("button", name=re.compile(r"^(Tambah ·|Pilih yang wajib dulu)"))
    if "Pilih yang wajib" in confirm.inner_text():
        sheet.get_by_role("radio").first.tap()
        confirm = sheet.get_by_role("button", name=re.compile(r"^Tambah ·"))
    confirm.tap()
    page.get_by_role("button", name=re.compile("Lihat keranjang")).tap()
    expect(page.get_by_role("heading", name="Keranjang kamu")).to_be_visible()


def test_catalogue_phone(browser, k, api):
    st, link = api.call("POST", "/api/v1/portal/katalog/open", {"record": RIU})
    assert st in (200, 201) and link.get("slug"), (st, link)
    base = k.base + f"{CATALOGUE}/@{link['slug']}"
    ctx, page, errors = phone_context(browser, k.base, "10.20.0.1")
    try:
        page.goto(base)
        expect(page.get_by_text("Kopi hitam", exact=True)).to_be_visible()
        expect(page.get_by_text("Roti tebal, selai cokelat lumer.")).to_be_visible()   # menu.description (0109 §3)
        assert fits(page), "menu overflows 375px"
        shot(page, "katalog-menu")
        put_in_basket(page)
        shot(page, "katalog-basket")
        page.get_by_role("textbox", name="Nama", exact=True).fill("Budi")
        page.get_by_role("textbox", name=re.compile("^Nomor telepon")).fill("0812-3456-7801")
        address = page.get_by_label("Alamat")
        expect(address).to_be_hidden()
        page.get_by_role("radio", name="Diantar").check()
        expect(address).to_be_visible()
        # no address: the page shows the refusal beside the address and sends nothing
        page.get_by_role("button", name=re.compile("Kirim pesanan")).tap()
        expect(page.get_by_text("Isi alamat pengiriman dulu ya.")).to_be_visible()
        address.fill("Jl. Contoh No. 5, Pekanbaru")
        page.wait_for_timeout(2300)   # the 2 s floor of the form token
        page.get_by_role("button", name=re.compile("Kirim pesanan")).tap()
        expect(page.get_by_text("Baru", exact=True)).to_be_visible(timeout=15000)
        expect(page.get_by_role("button", name="Salin tautan")).to_be_visible()
        assert fits(page), "receipt overflows 375px"
        shot(page, "katalog-receipt")
        page.goto(base)
        expect(page.get_by_text("Kopi hitam", exact=True)).to_be_visible()
        put_in_basket(page)
        assert page.get_by_role("textbox", name="Nama", exact=True).input_value() == "Budi", "name not remembered"
        assert page.get_by_role("textbox", name=re.compile("^Nomor telepon")).input_value() == "0812-3456-7801", "phone not remembered"
        assert fits(page)
    except Exception:
        shot(page, "katalog-failure")
        raise
    finally:
        ctx.close()
    assert not errors, errors


def test_intake_phone(browser, k, api):
    ctx, page, errors = phone_context(browser, k.base, "10.20.0.2")
    try:
        page.goto(k.base + CONTACT + "?subject=Katering%20kantor")
        subject = page.get_by_label(re.compile(r"^Subjek|^Perihal|^Judul|^Subject", re.I))
        assert subject.input_value() == "Katering kantor", "subject not prefilled"
        assert fits(page), "form overflows 375px"
        shot(page, "kontak-form")
        page.get_by_role("textbox", name="Nama", exact=True).fill("Rudi")
        page.get_by_role("textbox", name=re.compile("^Nomor telepon")).fill("0813 0000 9001")
        page.get_by_label(re.compile(r"^Pesan")).fill("Untuk 40 orang, tiap Jumat.")
        page.wait_for_timeout(2300)   # the 2 s floor of the form token
        page.get_by_role("button", name="Kirim", exact=True).tap()
        expect(page.get_by_text("Terima kasih, pesan Anda sudah kami terima.")).to_be_visible(timeout=15000)
        assert fits(page), "thanks overflows 375px"
        shot(page, "kontak-thanks")
    except Exception:
        shot(page, "kontak-failure")
        raise
    finally:
        ctx.close()
    assert not errors, errors


def main():
    global SHOTS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", required=True, choices=["demo-kasir", "kopi-senja"])
    ap.add_argument("--shots", default="", help="save a screenshot per step into this folder")
    a = ap.parse_args()
    SHOTS = a.shots
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as e:
            print("SKIP: chromium does not launch:", str(e).splitlines()[0])
            return 0
        state = tempfile.mkdtemp(prefix="e2e-open-portal-")
        trust_local_proxy(day_one, a.site)
        os.environ.update(day_one.SITE_ENV[a.site]())
        k = Kernel(a.site, state)
        atexit.register(k.stop)
        k.start()
        api = Api(k.base)   # --dev-open: the owner
        if a.site == "kopi-senja":
            email, pw_ = "manajer@kopisenja.test", secrets.token_urlsafe(18)
            code, out = k.user_add(email, "sales_manager", "kopi-senja", "Sari Contoh", record="USR-003", password=pw_)
            assert code == 0, out
            api = Api.login(k.base, email, pw_)
            st, link = api.call("POST", "/api/v1/portal/kontak/open", {})
            assert st in (200, 201), (st, link)
        tests = {"demo-kasir": test_catalogue_phone, "kopi-senja": test_intake_phone}
        t = tests[a.site]
        try:
            t(browser, k, api)
            print(f"ok   {t.__name__}")
        except Exception:
            FAILED.append(t.__name__)
            print(f"FAIL {t.__name__}")
            traceback.print_exc()
        browser.close()
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
