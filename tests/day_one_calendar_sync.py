"""Day-one scenarios of module calendar_sync (two-way sync of appointments with Google Calendar, rangka-connectors#25)
and module drive_export on demo-salon.

Loaded by tests/day_one.py after day_one_appointments (which registers the site and signs in its members):
`python3 tests/day_one.py --site demo-salon`. No Google keys are set, so nothing leaves the machine: what Rangka sends
to Calendar is read from the kernel's queued call jobs (GET /system/jobs?kind=call, as day_one_whatsapp reads its
sends), and what Calendar sends back reaches flow calendar_event_in the way the connector's poll trigger event_changed
emits it, through POST /api/v1/flows/<name>/run. The connector's requests and the poll's events themselves are
checked against a Calendar mock in rangka-connectors (tests/check_google_calendar_mock.py).

Covered, Rangka -> Calendar: a submitted booking queues one create_event with the event id 'rk' + sha256(name), the
Jakarta start and end, the customer and service in the title and rangka_ref; its link row; the poll's echo of that
event changes nothing and tells nobody; a move in Calendar tells head office and leaves the booking as it is, and the
same event again is skipped; cancelling the booking queues update_event status cancelled, and Calendar's echo of the
deletion tells nobody. Calendar -> Rangka: without a customer to use, an event becomes no appointment and head office
is told; with the settings filled, an event whose guest is a customer becomes that customer's draft service
appointment at the Jakarta time of a UTC start, once however often the poll repeats it; a move moves the draft; its
submit sends no second event; a later move only tells head office; cancelling it in Rangka cancels the Calendar event;
an event without a known guest goes on the settings' customer, as a table reservation when no staff member is set, for
the event's length on the settings' table; deleting it in Calendar deletes the draft; an all-day event is skipped. drive_export: the models
and the permission rows (the upload itself needs a file and the drive's keys: its flow is covered by the app test
modules/drive_export/tests and by validation).
"""
import datetime
import hashlib
import json

H = {}
SITE = "demo-salon"
POTONG = "LYN-001"
KURSI1, KURSI2, MEJA1 = "TMP-001", "TMP-002", "TMP-004"
AYU, BIMA, DARMA = "CUST-0001", "CUST-0002", "CUST-0004"
OKI, PUTRI = "USR-003", "USR-004"
SALON, KAFE = "OUT-01", "OUT-02"
SALON_CAL = "salon.contoh@group.calendar.google.com"

_R = {"read"}
MATRIX = {
    "calendar_sync_setting": {"head_office": {"read", "create", "write"}, "sales_manager": _R, "cashier": _R, "service_staff": _R},
    "calendar_event_link": {"head_office": {"read", "create", "write", "export"}, "sales_manager": {"read", "create", "write"},
                            "cashier": {"read", "create", "write"}, "service_staff": _R},
    "drive_upload": {"head_office": {"read", "create", "delete", "export"}, "finance_manager": {"read", "create", "export"},
                     "sales_manager": {"read", "create"}},
}


def bind(m):
    for k in ("ok", "fail", "check", "eq", "CTX", "kernel_today"):
        H[k] = getattr(m, k)
    globals().update(H)
    m.MATRIX.update(MATRIX)


def rec(x):
    return (x or {}).get("record", x) or {}


def day(n):
    return (kernel_today() + datetime.timedelta(days=n)).isoformat()


def event_id(name):
    return "rk" + hashlib.sha256(name.encode()).hexdigest()


def as_obj(v):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def calls(api, action):
    """The kernel's queued calls to google_calendar.<action>: what would have gone to Calendar."""
    st, resp = api.call("GET", "/api/v1/system/jobs?kind=call&limit=500")
    out = []
    for j in (resp or {}).get("data", []) if st == 200 else []:
        args = as_obj(j.get("args") or j.get("payload") or {})
        if args.get("connector") == "google_calendar" and args.get("action") == action:
            out.append({k: as_obj(v) for k, v in (args.get("input") or {}).items()})
    return out


def changed(api, **ev):
    """One event of trigger event_changed, every emit key present (null when Calendar did not send it)."""
    base = {k: None for k in ("event_id", "etag", "status", "cancelled", "summary", "description", "location", "start_at", "start_date",
                              "end_at", "end_date", "time_zone", "attendees", "meet_link", "html_link", "updated", "ical_uid", "rangka_ref")}
    base.update(status="confirmed", cancelled=False)
    base.update(ev)
    if base["cancelled"]:
        base["status"] = "cancelled"
    st, out = api.call("POST", "/api/v1/flows/calendar_event_in/run", {"event": base})
    return st, out or {}


def reviews(cl):
    st, resp = cl.call("GET", "/api/v1/notices?limit=200")
    return [n for n in (resp or {}).get("data", []) if st == 200 and "calendar_change_review" in str(n.get("kind", ""))]


def link(api, eid):
    rows = api.find("calendar_event_link", f"event_id == '{eid}'")
    return rows[0] if len(rows) == 1 else ({"_count": len(rows)} if rows else None)


def book(cl, customer, start, d, staff=OKI, resource=KURSI2):
    st, a = cl.create("appointment", {"customer": customer, "date": d, "start_time": start, "staff": staff, "resource": resource,
                                      "outlet": SALON, "lines": [{"service": POTONG}]})
    if st != 201:
        return st, a
    st, r = cl.verb("appointment", rec(a)["name"], "submit")
    return st, rec(r) if st == 200 else r


def scenario_calendar_out(api):
    """A booking made in Rangka appears in Google Calendar; Calendar's changes to it never move the booking."""
    rudi, maya = CTX.get("rudi"), CTX.get("maya")
    if not (rudi and maya):
        fail("calendar out: members signed in", CTX.get("login_error"))
        return
    d = day(5)
    st, a = book(rudi, AYU, "14:00", d)
    if not check("Rudi books Ayu in 5 days at 14:00 and submits -> 200", st == 200 and a.get("name"), (st, a)):
        return
    eid = event_id(a["name"])
    cs = [c for c in calls(api, "create_event") if c.get("event_id") == eid]
    c = cs[0] if cs else {}
    check("one create_event, with the event id from the booking's name", len(cs) == 1, cs)
    check("Jakarta start and end, the calendar from the settings",
          (c.get("start") or {}).get("dateTime") == f"{d}T14:00:00+07:00" and (c.get("end") or {}).get("dateTime") == f"{d}T14:45:00+07:00"
          and (c.get("start") or {}).get("timeZone") == "Asia/Jakarta" and c.get("calendar_id") == "primary", c)
    check("the title names the customer and the service, rangka_ref names the booking",
          c.get("summary") == "Ayu Contoh: Potong rambut" and (c.get("extended_properties") or {}).get("private", {}).get("rangka_ref") == a["name"]
          and a["name"] in (c.get("description") or ""), c)
    lk = link(api, eid)
    check("a link row: origin rangka, active", lk and lk.get("origin") == "rangka" and lk.get("state") == "active" and lk.get("appointment") == a["name"], lk)

    before = len(reviews(maya))
    start = f"{d}T14:00:00+07:00"
    st, out = changed(api, event_id=eid, etag='"e1"', summary="Ayu Contoh: Potong rambut", start_at=start, end_at=f"{d}T14:45:00+07:00",
                      time_zone="Asia/Jakarta", rangka_ref=a["name"])
    check("the poll's echo of Rangka's own event -> 200, tells nobody", st == 200 and len(reviews(maya)) == before, (st, out))
    check("the echo keeps the link active and records the etag", (link(api, eid) or {}).get("etag") == '"e1"' and link(api, eid).get("state") == "active", link(api, eid))
    # Calendar sends 07:00Z = 14:00 WIB in UTC: the same time, still nothing to tell
    st, out = changed(api, event_id=eid, etag='"e1z"', start_at=f"{d}T07:00:00Z", end_at=f"{d}T07:45:00Z", rangka_ref=a["name"])
    check("the same time written in UTC is not a move", st == 200 and len(reviews(maya)) == before and link(api, eid).get("state") == "active", (out, link(api, eid)))
    st, out = changed(api, event_id=eid, etag='"e2"', start_at=f"{d}T15:00:00+07:00", end_at=f"{d}T15:45:00+07:00", rangka_ref=a["name"])
    got = reviews(maya)
    check("moved to 15:00 in Calendar: head office is told once, the link is review", st == 200 and len(got) == before + 1
          and "dipindah" in got[0].get("title", "") and link(api, eid).get("state") == "review", (st, out, got[:1], link(api, eid)))
    check("the booking itself stays at 14:00", api.get("appointment", a["name"]).get("start_time") == "14:00")
    st, out = changed(api, event_id=eid, etag='"e2"', start_at=f"{d}T15:00:00+07:00", end_at=f"{d}T15:45:00+07:00", rangka_ref=a["name"])
    check("the same event again (same etag) is skipped", st == 200 and out.get("skipped") is True and len(reviews(maya)) == before + 1, out)

    st, r = rudi.verb("appointment", a["name"], "cancel")
    check("Rudi cancels the booking -> 200", st == 200, (st, r))
    up = [u for u in calls(api, "update_event") if u.get("event_id") == eid]
    check("one update_event status cancelled for its event", len(up) == 1 and up[0].get("status") == "cancelled" and up[0].get("calendar_id") == "primary", up)
    check("the link is cancelled", link(api, eid).get("state") == "cancelled", link(api, eid))
    # Calendar's deletion carries only the id (rangka_ref null): the link row says whose it is
    st, out = changed(api, event_id=eid, etag='"e3"', cancelled=True)
    check("Calendar's echo of the deletion tells nobody", st == 200 and len(reviews(maya)) == before + 1 and link(api, eid).get("state") == "cancelled",
          (out, link(api, eid)))

    st, b = book(rudi, AYU, "16:00", d)
    if not check("Rudi books Ayu again at 16:00 -> 200", st == 200 and b.get("name"), (st, b)):
        return
    eb = event_id(b["name"])
    st, out = changed(api, event_id=eb, etag='"f1"', cancelled=True)
    got = reviews(maya)
    check("a booked appointment deleted in Calendar: head office is told, the booking stays, the link is review",
          st == 200 and len(got) == before + 2 and "dihapus" in got[0].get("title", "") and api.get("appointment", b["name"]).get("docstatus") == 1
          and link(api, eb).get("state") == "review" and link(api, eb).get("calendar_deleted") is True, (st, out, got[:1], link(api, eb)))
    st, r = rudi.verb("appointment", b["name"], "cancel")
    check("cancelling it in Rangka then sends nothing to Calendar (the event is gone there)",
          st == 200 and not [u for u in calls(api, "update_event") if u.get("event_id") == eb], (st, r))


def scenario_calendar_in(api):
    """An event made in Google Calendar comes into Rangka as a draft appointment, moves with it, and is deleted with it."""
    rudi, maya = CTX.get("rudi"), CTX.get("maya")
    if not (rudi and maya):
        return
    before = len(reviews(maya))
    d = day(6)
    st, out = changed(api, event_id="calfirst00001", etag='"c1"', summary="Pelanggan baru", start_at=f"{d}T03:00:00Z", end_at=f"{d}T04:00:00Z")
    got = reviews(maya)
    check("no settings yet and no known guest: no appointment, head office is told", st == 200 and (out.get("returned") or {}).get("skipped") == "no_settings"
          and not api.find("appointment", "external_ref == 'google_calendar:calfirst00001'") and len(got) == before + 1, (st, out))
    check("its link row is review", (link(api, "calfirst00001") or {}).get("state") == "review", link(api, "calfirst00001"))

    st, s = maya.call("POST", "/api/v1/r/calendar_sync_setting", {"customer": DARMA, "service": POTONG, "staff": PUTRI, "resource": KURSI1, "outlet": SALON,
                                                                "calendar_id": SALON_CAL})
    check("Maya fills the Google Calendar settings -> 201", st in (200, 201), (st, s))
    st, s = rudi.call("POST", "/api/v1/r/calendar_sync_setting", {"customer": AYU})
    check("Rudi (sales manager) may not change them", st == 403 or st == 409, (st, s))
    api.patch("customer", BIMA, {"email": "bima@contoh.test"})

    # 06:00Z = 13:00 WIB
    ev = dict(event_id="calbima000001", etag='"b1"', summary="Potong rambut Bima", description="Lewat telepon", start_at=f"{d}T06:00:00Z",
              end_at=f"{d}T06:45:00Z", time_zone="UTC", attendees=[{"email": "bima@contoh.test", "responseStatus": "accepted"}])
    st, out = changed(api, **ev)
    rows = api.find("appointment", "external_ref == 'google_calendar:calbima000001'")
    ap = rows[0] if len(rows) == 1 else {}
    check("an event with Bima as guest becomes Bima's draft service appointment at 13:00 WIB",
          st == 200 and ap.get("customer") == BIMA and ap.get("docstatus") == 0 and ap.get("kind") == "service" and ap.get("date") == d
          and ap.get("start_time") == "13:00" and ap.get("staff") == PUTRI and ap.get("resource") == KURSI1, (st, out, rows))
    check("the draft names its source", "Potong rambut Bima" in (ap.get("notes") or ""), ap.get("notes"))
    lk = link(api, "calbima000001")
    check("its link row: origin calendar, active", lk and lk.get("origin") == "calendar" and lk.get("appointment") == ap.get("name"), lk)
    for _ in range(2):
        st, out = changed(api, **ev)
    check("the poll repeating the same event creates nothing more", out.get("skipped") is True
          and len(api.find("appointment", "external_ref == 'google_calendar:calbima000001'")) == 1, out)
    st, out = changed(api, **dict(ev, etag='"b2"', start_at=f"{d}T07:30:00Z", end_at=f"{d}T08:15:00Z"))
    check("moved in Calendar to 14:30 WIB: the draft moves", api.get("appointment", ap.get("name", "-")).get("start_time") == "14:30", (out, api.get("appointment", ap.get("name", "-"))))

    n_create = len(calls(api, "create_event"))
    st, r = rudi.verb("appointment", ap.get("name", "-"), "submit")
    check("Rudi submits the draft -> 200", st == 200, (st, r))
    ap = dict(ap, name=rec(r).get("name", ap.get("name")))   # submitting numbers the draft
    check("its submit sends no second event to Calendar", len(calls(api, "create_event")) == n_create, calls(api, "create_event")[-1:])
    n = len(reviews(maya))
    st, out = changed(api, **dict(ev, etag='"b3"', start_at=f"{d}T08:00:00Z", end_at=f"{d}T08:45:00Z"))
    check("moved again after the submit: the appointment stays, head office is told", api.get("appointment", ap["name"]).get("start_time") == "14:30"
          and len(reviews(maya)) == n + 1 and link(api, "calbima000001").get("state") == "review", (out, link(api, "calbima000001")))
    st, r = rudi.verb("appointment", ap["name"], "cancel")
    up = [u for u in calls(api, "update_event") if u.get("event_id") == "calbima000001"]
    check("cancelling it in Rangka cancels the Calendar event (its own id, on the settings' calendar)",
          st == 200 and len(up) == 1 and up[0].get("status") == "cancelled" and up[0].get("calendar_id") == SALON_CAL, (st, r, up))

    # no known guest: the settings' customer; no staff member set: a table reservation for the event's length
    st, s = maya.call("PATCH", "/api/v1/r/calendar_sync_setting/calendar_sync_setting", {"staff": "", "table": KURSI1})
    check("a place that is not a table cannot be the settings' table -> 422", st == 422 and "table_is_table" in str(s), (st, s))
    st, s = maya.call("PATCH", "/api/v1/r/calendar_sync_setting/calendar_sync_setting", {"staff": "", "resource": "", "table": MEJA1, "outlet": KAFE})
    check("Maya clears the staff member and names table 1 of Kafe Dago in the settings", st == 200, (st, s))
    ev2 = dict(event_id="calmeja000001", etag='"m1"', summary="Arisan", start_at=f"{d}T18:00:00+07:00", end_at=f"{d}T20:00:00+07:00")
    st, out = changed(api, **ev2)
    rows = api.find("appointment", "external_ref == 'google_calendar:calmeja000001'")
    t = rows[0] if len(rows) == 1 else {}
    check("an event without a known guest goes on the settings' customer, as a 120-minute reservation of table 1",
          t.get("customer") == DARMA and t.get("kind") == "table" and t.get("resource") == MEJA1 and t.get("table_minutes") == 120 and t.get("start_time") == "18:00"
          and t.get("outlet") == KAFE and t.get("docstatus") == 0, (st, out, rows))
    st, out = changed(api, event_id="calmeja000001", etag='"m2"', cancelled=True)
    check("deleted in Calendar: the draft is deleted, the link cancelled",
          st == 200 and not api.find("appointment", "external_ref == 'google_calendar:calmeja000001'")
          and (link(api, "calmeja000001") or {}).get("state") == "cancelled", (st, out, link(api, "calmeja000001")))
    st, out = changed(api, event_id="calallday0001", etag='"a1"', summary="Libur", start_date=d, end_date=day(7))
    check("an all-day event is skipped", st == 200 and (out.get("returned") or {}).get("skipped") == "all_day" and not link(api, "calallday0001"), out)

    # import off: a new Calendar event stays in Calendar
    st, s = maya.call("PATCH", "/api/v1/r/calendar_sync_setting/calendar_sync_setting", {"import_events": False})
    check("Maya turns the import of new Calendar events off", st == 200, (st, s))
    st, out = changed(api, event_id="calnoimport01", etag='"n1"', summary="Rapat", start_at=f"{d}T02:00:00Z", end_at=f"{d}T03:00:00Z")
    check("with the import off, a new Calendar event becomes no draft and no link", st == 200 and (out.get("returned") or {}).get("synced") == "calendar"
          and not api.find("appointment", "external_ref == 'google_calendar:calnoimport01'") and not link(api, "calnoimport01"), (st, out))
    st, s = maya.call("PATCH", "/api/v1/r/calendar_sync_setting/calendar_sync_setting", {"import_events": True})
    check("Maya turns the import back on", st == 200, (st, s))


def scenario_drive_export(api):
    """Module drive_export is installed with its model; a file name with a slash is refused."""
    maya = CTX.get("maya")
    if not maya:
        return
    st, m = maya.call("GET", "/api/v1/meta")
    model = ((m or {}).get("models") or {}).get("drive_upload") or {}
    check("Maya can send files to a drive", model.get("can", {}).get("create") is True, model.get("can"))
    st, r = maya.create("drive_upload", {"file": "att_tidakada", "file_name": "a/b.pdf", "target": "onedrive"})
    check("a file name with a slash -> 422 file_name_plain", st == 422 and "file_name_plain" in [e.get("rule") for e in (r or {}).get("errors", [])], (st, r))


SCENARIOS = [scenario_calendar_out, scenario_calendar_in, scenario_drive_export]
