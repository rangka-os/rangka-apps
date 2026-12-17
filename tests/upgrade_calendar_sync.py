"""Upgrade check for calendar_sync 1.0.1 (its flows read settings.calendar_sync_setting instead of finding the record):

    python3 tests/upgrade.py --site demo-salon --check calendar_sync --from origin/main

Settings saved and a Calendar event drafted under 1.0.0 keep working under 1.0.1: the saved settings are read as they
are (calendar, customer, table, outlet), the old draft still moves with its event, a new event becomes a draft from
the settings, and a booking goes to and is cancelled on the settings' calendar. Needs rangka-os main at abd6f336 or
later (flows read settings at run time).
"""
import datetime

import day_one_calendar_sync as cal

SALON_CAL = "salon.lama@group.calendar.google.com"


def _day(d1, n):
    return (d1.kernel_today() + datetime.timedelta(days=n)).isoformat()


def before(api):
    import day_one as d1
    st, s = api.call("POST", "/api/v1/r/calendar_sync_setting", {"calendar_id": SALON_CAL, "customer": cal.DARMA, "table": cal.MEJA1,
                                                                   "outlet": cal.KAFE})
    assert st in (200, 201), (st, s)
    d = _day(d1, 6)
    st, out = cal.changed(api, event_id="calupgold0001", etag='"o1"', summary="Arisan lama", start_at=f"{d}T18:00:00+07:00",
                          end_at=f"{d}T19:00:00+07:00")
    rows = api.find("appointment", "external_ref == 'google_calendar:calupgold0001'")
    assert st == 200 and len(rows) == 1, (st, out, rows)
    return {"draft": rows[0]["name"], "date": d}


def after(api, s, d1):
    check = d1.check
    st, cfg = api.call("GET", "/api/v1/r/calendar_sync_setting")
    cfg = cal.rec(cfg)
    check("after migrate: the saved settings read as saved", st == 200 and cfg.get("calendar_id") == SALON_CAL and cfg.get("customer") == cal.DARMA
          and cfg.get("table") == cal.MEJA1 and cfg.get("outlet") == cal.KAFE and not cfg.get("_unsaved"), (st, cfg))

    d = s["date"]
    st, out = cal.changed(api, event_id="calupgold0001", etag='"o2"', start_at=f"{d}T20:00:00+07:00", end_at=f"{d}T21:30:00+07:00")
    ap = api.get("appointment", s["draft"])
    check("the draft made before the upgrade moves with its event", st == 200 and ap.get("start_time") == "20:00" and ap.get("table_minutes") == 90,
          (st, out, ap))

    st, out = cal.changed(api, event_id="calupgnew0001", etag='"n1"', summary="Arisan baru", start_at=f"{d}T12:00:00+07:00",
                          end_at=f"{d}T13:00:00+07:00")
    rows = api.find("appointment", "external_ref == 'google_calendar:calupgnew0001'")
    t = rows[0] if len(rows) == 1 else {}
    check("a new Calendar event becomes a draft from the saved settings (customer, table, outlet)",
          st == 200 and t.get("customer") == cal.DARMA and t.get("kind") == "table" and t.get("resource") == cal.MEJA1
          and t.get("outlet") == cal.KAFE and t.get("table_minutes") == 60 and t.get("docstatus") == 0, (st, out, rows))

    st, b = cal.book(api, cal.AYU, "14:00", _day(d1, 5))
    if not check("a booking is submitted -> 200", st == 200 and b.get("name"), (st, b)):
        return
    eid = cal.event_id(b["name"])
    cs = [c for c in cal.calls(api, "create_event") if c.get("event_id") == eid]
    check("its create_event goes to the settings' calendar", len(cs) == 1 and cs[0].get("calendar_id") == SALON_CAL, cs)
    st, r = api.verb("appointment", b["name"], "cancel")
    up = [u for u in cal.calls(api, "update_event") if u.get("event_id") == eid]
    check("cancelling it cancels the event on the settings' calendar", st == 200 and len(up) == 1 and up[0].get("status") == "cancelled"
          and up[0].get("calendar_id") == SALON_CAL, (st, r, up))
