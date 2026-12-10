"""Day-one scenarios of project tasks with dependencies on demo-jasa (rangka-apps#172, docs/project-tasks.md; module projects 1.5).

Loaded by tests/day_one.py (bind() hands over its helpers and adds the permission rows): `python3 tests/day_one.py --site
demo-jasa --only project_tasks`. A project's plan is a tree of tasks with planned dates, the tasks each waits for
(rangka-os contract 0115 multilink) and progress, shown as a Gantt (contract 0118). Dependencies are finish to start and
enforced by the guard flows; timesheets book work on a started task and carry its cost center; the task-ready and
task-late notices (contract 0116) reach the worker's member and the project's manager; any task can be handed to a member
through the kernel's assignments (contract 0113).
"""
import datetime
import urllib.parse

H = {}

_R = {"read"}
TASK_MATRIX = {
    "project_task": {"project_admin": {"read", "create", "write", "delete", "export", "print"}, "finance_manager": {"read", "export"},
                     "field_worker": _R},
    "task_guard": {"project_admin": {"create"}},   # never stored (a flow's refusal)
}


def bind(m):
    for k in ("ok", "fail", "check", "eq", "CTX", "Api", "messages", "kernel_today"):
        H[k] = getattr(m, k)
    globals().update(H)
    m.MATRIX.update(TASK_MATRIX)


def refused(st, resp, text):
    return st in (409, 422) and any(text in x for x in messages(resp))


def inbox(cl, kind, link):
    st, resp = cl.call("GET", "/api/v1/notices?limit=200")
    rows = (resp or {}).get("data", []) if st == 200 else []
    return [n for n in rows if n.get("kind") == kind and n.get("link") == link]


def task_link(name):
    return f"/app/#/r/project_task/{name}"


def scenario_project_tasks(api):
    pa, fm = CTX.get("pa"), CTX.get("fm")
    if not (pa and fm):
        fail("project tasks: members", CTX.get("login_error", "no project_admin or finance_manager"))
        return
    today = kernel_today()
    d = lambda n: str(today + datetime.timedelta(days=n))   # noqa: E731

    # -- the model as the web app reads it: a Gantt by default, a tree, dependencies as a multilink
    st, meta = api.call("GET", "/api/v1/meta")
    mt = ((meta or {}).get("models") or {}).get("project_task") or {}
    views = mt.get("views") or {}
    eq("project_task opens as a Gantt with lanes per project, progress and dependencies",
       (views.get("default"), (views.get("gantt") or {}).get("depends_on"), (views.get("gantt") or {}).get("group_by"), (views.get("gantt") or {}).get("progress")),
       ("gantt", "depends_on", "project", "done_pct"))
    fields = {f.get("name"): f for f in mt.get("fields") or []}
    eq("depends_on is a multilink to project_task; the model is a tree on parent_task",
       ((fields.get("depends_on") or {}).get("type"), (fields.get("depends_on") or {}).get("to"), (mt.get("tree") or {}).get("parent")),
       ("multilink", "project_task", "parent_task"))

    # -- people: Agus (project admin, USR-004) does the work as a worker, Hendra (finance, USR-002) manages the project
    mine = api.find("worker", "employee == 'USR-004'")
    if mine:
        worker = mine[0]["name"]
    else:
        st, w = api.create("worker", {"worker_name": "Agus Contoh (lapangan)", "role_title": "Teknisi", "day_rate": 900_000, "cost_day_rate": 400_000, "employee": "USR-004"})
        if not check("owner adds Agus as a worker linked to his employee record", st == 201, (st, w)):
            return
        worker = w["name"]
    cc = {}
    for key, nm in (("prj", "Proyek instalasi"), ("lap", "Tim lapangan")):
        st, c = api.create("cost_center", {"cost_center_name": f"{nm} (tugas)"})
        if not check(f"owner adds cost center {nm}", st == 201, (st, c)):
            return
        cc[key] = c["name"]
    st, prj = pa.create("project", {"project_name": "Instalasi panel surya Serang", "customer": "CUST-0001", "manager": "USR-002", "state": "running",
                                    "cost_center": cc["prj"], "start_date": d(-10), "end_date": d(30)})
    if not check("project admin opens a project managed by Hendra, on its cost center", st == 201, (st, prj)):
        return
    P = prj["name"]
    st, other = pa.create("project", {"project_name": "Proyek lain", "customer": "CUST-0001"})
    check("a second project", st == 201, (st, other))

    # -- the plan: a group task with two steps, and a hand-over waiting for both
    def new(body, label):
        st, t = pa.create("project_task", dict({"project": P}, **body))
        check(label, st == 201, (st, t))
        return t if st == 201 else {}

    grp = new({"task_name": "Pekerjaan lapangan", "start_date": d(-5), "end_date": d(10)}, "project admin adds the group task")
    a = new({"task_name": "Survei atap", "parent_task": grp.get("name"), "worker": worker, "start_date": d(-5), "end_date": d(-1)},
            "adds Survei atap under it, done by Agus")
    if not (grp and a):
        return
    eq("a new task: Belum mulai, 0%, the project's cost center", (a.get("state"), a.get("done_pct"), a.get("cost_center"), a.get("employee")),
       ("todo", 0, cc["prj"], "USR-004"))
    b = new({"task_name": "Pasang panel", "parent_task": grp["name"], "worker": worker, "depends_on": [a["name"]], "cost_center": cc["lap"],
             "start_date": d(0), "end_date": d(10)}, "adds Pasang panel waiting for Survei atap, on the field team's cost center")
    c = new({"task_name": "Serah terima", "depends_on": f"{a['name']}, {b['name']}", "start_date": d(11), "end_date": d(12)},
            "adds Serah terima waiting for both (names as text)")
    if not (b and c):
        return
    eq("depends_on reads back as the list of names, in order", (b.get("depends_on"), c.get("depends_on")), ([a["name"]], [a["name"], b["name"]]))

    st, resp = pa.create("project_task", {"project": P, "task_name": "x", "depends_on": [a["name"]], "state": "in_progress"})
    check("a task created as Dikerjakan while the task it waits for is open -> 422 (guard)", refused(st, resp, "belum selesai"), (st, resp))
    st, resp = pa.patch("project_task", b["name"], {"state": "in_progress"})
    check("starting Pasang panel before Survei atap is done -> 422 'Tugas yang ditunggu belum selesai'", refused(st, resp, "belum selesai"), (st, resp))
    st, resp = pa.patch("project_task", b["name"], {"state": "done"})
    check("finishing it before Survei atap is done -> 422", refused(st, resp, "belum selesai"), (st, resp))
    st, resp = pa.patch("project_task", a["name"], {"depends_on": [a["name"]]})
    check("a task waiting for itself -> 422", st == 422, (st, resp))
    st, resp = pa.patch("project_task", a["name"], {"depends_on": [b["name"]]})
    check("Survei atap waiting for Pasang panel (which waits for it) -> 422 'saling menunggu'", refused(st, resp, "saling menunggu"), (st, resp))
    st, o = pa.create("project_task", {"project": other["name"], "task_name": "Tugas proyek lain"})
    st, resp = pa.patch("project_task", c["name"], {"depends_on": [a["name"], b["name"], o.get("name", "")]})
    check("waiting for a task of another project -> 422 'proyek yang sama'", refused(st, resp, "proyek yang sama"), (st, resp))
    st, resp = pa.patch("project_task", o.get("name", ""), {"parent_task": grp["name"]})
    check("a sub-task of another project's task -> 422 'Tugas induk'", refused(st, resp, "Tugas induk"), (st, resp))
    st, resp = pa.patch("project_task", grp["name"], {"parent_task": a["name"]})
    check("a group under its own sub-task -> 422 tree_cycle", st == 422 and "tree_cycle" in str(resp), (st, resp))
    st, resp = pa.patch("project_task", a["name"], {"project": other["name"], "parent_task": ""})
    check("moving Survei atap to another project while tasks wait for it -> 422 'proyek lain'", refused(st, resp, "proyek lain"), (st, resp))
    st, resp = pa.patch("project_task", a["name"], {"progress": 120})
    check("progress over 100% -> 422", refused(st, resp, "antara 0 dan 100"), (st, resp))
    st, resp = pa.patch("project_task", a["name"], {"start_date": d(0), "end_date": d(-1)})
    check("planned end before start -> 422", refused(st, resp, "Rencana selesai"), (st, resp))

    st, sub = pa.call("GET", f"/api/v1/r/project_task?descendants_of={urllib.parse.quote(grp['name'])}&limit=50")
    eq("the group's sub-tasks (descendants_of, contract 0112)", sorted(r["name"] for r in (sub or {}).get("data", [])), sorted([a["name"], b["name"]]))
    st, gantt = pa.call("GET", "/api/v1/r/project_task?limit=500&filter=" + urllib.parse.quote(f"project == '{P}'"))
    rows = {r["name"]: r for r in (gantt or {}).get("data", [])}
    eq("the Gantt's read of the project: four tasks, each with its dependencies", (len(rows), (rows.get(c["name"]) or {}).get("depends_on")),
       (4, [a["name"], b["name"]]))
    st, resp = pa.call("GET", "/api/v1/r/project_task?limit=50&filter=" + urllib.parse.quote(f"depends_on.has('{a['name']}')"))
    eq("the tasks waiting for Survei atap (depends_on.has)", sorted(r["name"] for r in (resp or {}).get("data", [])), sorted([b["name"], c["name"]]))

    # -- work: a timesheet books on a started task only, carries the task's cost center and adds its days
    st, resp = pa.create("timesheet", {"project": P, "worker": worker, "task": b["name"], "work_date": d(-1), "days": 1, "description": "Pasang"})
    check("a timesheet on a task not started yet -> 422 'belum dimulai'", refused(st, resp, "belum dimulai"), (st, resp))
    st, resp = pa.create("timesheet", {"project": other["name"], "worker": worker, "task": a["name"], "work_date": d(-1), "days": 1, "description": "x"})
    check("a timesheet on another project's task -> 422", refused(st, resp, "proyek yang sama"), (st, resp))
    st, resp = pa.patch("project_task", a["name"], {"state": "in_progress", "progress": 40})
    check("Survei atap starts (no dependencies), 40%", st == 200 and resp.get("done_pct") == 40, (st, resp))
    st, ts = pa.create("timesheet", {"project": P, "worker": worker, "task": a["name"], "work_date": d(-2), "days": 1, "description": "Survei atap"})
    if check("a timesheet on Survei atap", st == 201, (st, ts)):
        eq("the timesheet carries the project's cost center (the task has none of its own)", ts.get("cost_center"), cc["prj"])
        st, resp = pa.verb("timesheet", ts["name"], "submit")
        check("submit it", st == 200, (st, resp))
        ts_name = (resp.get("record") or resp).get("name", ts["name"]) if st == 200 else ts["name"]
        eq("Survei atap: 1 day logged", api.get("project_task", a["name"]).get("days_logged"), 1)

    # -- done: Pasang panel is ready (its only dependency), Serah terima still waits for Pasang panel
    st, resp = pa.patch("project_task", a["name"], {"state": "done"})
    check("Survei atap done: 100%", st == 200 and resp.get("done_pct") == 100, (st, resp))
    ready_b_agus = inbox(pa, "app.projects.task_ready", task_link(b["name"]))
    ready_b_hendra = inbox(fm, "app.projects.task_ready", task_link(b["name"]))
    check("Agus (the worker's member) is told Pasang panel can start", len(ready_b_agus) == 1, ready_b_agus)
    check("Hendra (the project's manager) is told too", len(ready_b_hendra) == 1, ready_b_hendra)
    if ready_b_agus:
        check("the notice's title is the message's subject", "Pasang panel" in str(ready_b_agus[0].get("title", "")), ready_b_agus[0])
    sm = CTX.get("sm")
    if sm:
        check("the sales manager is not told (only the members the steps name)", not inbox(sm, "app.projects.task_ready", task_link(b["name"])), "")
    check("nobody is told about Serah terima: it still waits for Pasang panel", not inbox(fm, "app.projects.task_ready", task_link(c["name"])), "")
    st, resp = pa.patch("project_task", b["name"], {"state": "in_progress", "progress": 10})
    check("Pasang panel starts now", st == 200, (st, resp))
    st, resp = pa.patch("project_task", a["name"], {"state": "in_progress"})
    check("reopening Survei atap while Pasang panel runs -> 422 'sudah dimulai'", refused(st, resp, "sudah dimulai"), (st, resp))
    st, tb = pa.create("timesheet", {"project": P, "worker": worker, "task": b["name"], "work_date": d(0), "rate_basis": "hour", "hours": 3, "hour_rate": 150_000,
                                     "description": "Pasang rangka"})
    if check("an hourly timesheet on Pasang panel", st == 201, (st, tb)):
        eq("it carries the task's own cost center", tb.get("cost_center"), cc["lap"])
        st, resp = pa.verb("timesheet", tb["name"], "submit")
        check("submit it", st == 200, (st, resp))
        t = api.get("project_task", b["name"])
        eq("Pasang panel: 3 hours logged, no days", (t.get("hours_logged"), t.get("days_logged")), (3, 0))
        tb_name = (resp.get("record") or resp).get("name", tb["name"]) if st == 200 else tb["name"]
        st, resp = pa.verb("timesheet", tb_name, "cancel")
        check("cancel it", st == 200, (st, resp))
        eq("its hours come off the task again", api.get("project_task", b["name"]).get("hours_logged"), 0)

    # -- the Gantt's drag is an ordinary update; the kernel's assignment hands the task to a member (Tugas saya)
    st, resp = pa.patch("project_task", c["name"], {"start_date": d(13), "end_date": d(14)})
    check("moving Serah terima on the Gantt (PATCH of its dates)", st == 200 and resp.get("start_date") == d(13), (st, resp))
    st, people = api.call("GET", f"/api/v1/r/project_task/{c['name']}/assignments/assignable?q=Agus")
    agus = next((p["id"] for p in (people or {}).get("data", []) if "Agus" in p.get("name", "")), None)
    if check("Agus may be assigned Serah terima (he reads tasks)", agus is not None, people):
        st, resp = api.call("POST", f"/api/v1/r/project_task/{c['name']}/assignments", {"assignees": [agus], "due_on": d(14), "note": "Siapkan berita acara"})
        check("owner assigns Serah terima to Agus", st == 201, (st, resp))
        st, mine = pa.call("GET", "/api/v1/assignments?state=open")
        check("it is in Agus's Tugas saya", any(x.get("model") == "project_task" and x.get("record") == c["name"] for x in (mine or {}).get("data", [])), mine)
        st, resp = pa.call("GET", "/api/v1/r/project_task?assigned_to=me&limit=50")
        eq("'Ditugaskan ke saya' on the task list", [r["name"] for r in (resp or {}).get("data", [])], [c["name"]])

    # -- late: a task still open the day after its planned end tells its worker and the manager (date flow, contract 0116)
    late = new({"task_name": "Urus izin PLN", "worker": worker, "start_date": d(-4), "end_date": d(-1)}, "a task planned to end yesterday, still open")
    if late:
        st, resp = api.call("POST", "/api/v1/flows/project_task_late/run", {})
        check("the owner runs the day's late sweep", st in (200, 202), (st, resp))
        check("Agus is told Urus izin PLN is late", len(inbox(pa, "app.projects.task_late", task_link(late["name"]))) == 1, inbox(pa, "app.projects.task_late", task_link(late["name"])))
        check("Hendra too", len(inbox(fm, "app.projects.task_late", task_link(late["name"]))) == 1, "")
        check("a done task planned to end yesterday is not late (Survei atap)", not inbox(fm, "app.projects.task_late", task_link(a["name"])), "")
        st, resp = api.call("POST", "/api/v1/flows/project_task_late/run", {})
        check("a second sweep the same day tells nobody again", len(inbox(pa, "app.projects.task_late", task_link(late["name"]))) == 1, "")
        # deleting a task takes it out of the lists that wait for it (on_delete set_null)
        f = new({"task_name": "Uji sambung", "depends_on": [late["name"]]}, "a task waiting for Urus izin PLN")
        st, resp = pa.call("DELETE", f"/api/v1/r/project_task/{late['name']}")
        check("deleting Urus izin PLN", st in (200, 204), (st, resp))
        if f:
            eq("the task that waited for it waits for nothing now", api.get("project_task", f["name"]).get("depends_on"), [])

    # -- who: finance reads the plan, never edits it
    st, resp = fm.call("GET", f"/api/v1/r/project_task/{a['name']}")
    check("finance reads a task", st == 200, (st, resp))
    st, resp = fm.patch("project_task", a["name"], {"progress": 50})
    check("finance may not change a task -> 403", st == 403, (st, resp))
