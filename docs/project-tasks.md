# Project tasks with dependencies (module projects)

rangka-apps#172 (part of #163). Projects had assignments and timesheets but no breakdown of the work. Module
`projects` 1.5.0 adds the plan: tasks under tasks, each with planned dates, the tasks it waits for, progress and the
worker who does it, shown as a Gantt chart. Built on rangka-os contracts 0112 (tree models), 0113 (assignments and
Tugas saya), 0115 (multilink), 0116 (notification rules and message files) and 0118 (calendar and Gantt views).

## Records

| Model | What | Who |
| --- | --- | --- |
| `project_task` | Tugas proyek, `TSK-#####`: task, project, Bagian dari (`parent_task`), Menunggu tugas (`depends_on`), Dikerjakan oleh (`worker`), Rencana mulai and Rencana selesai, Status tugas (Belum mulai, Dikerjakan, Selesai, Dibatalkan), Perkiraan kemajuan (`progress`, 0 to 100%) and Kemajuan (`done_pct`: 100% when done, 0% when cancelled, else the estimate), Pusat biaya, Hari tercatat and Jam tercatat (`days_logged`, `hours_logged`), notes | the project admin keeps it; finance reads and exports it; a field worker reads the tasks given to them (row scope `employee`) |
| `timesheet.task` | the task a timesheet's work was for (optional) | as the timesheet |
| `task_guard` | never stored: a guard flow creates one to refuse a save with its reason's message (the pattern of `project_guard`) | the project admin's saves |

The menu entry is *Proyek › Tugas proyek* in Jasa proyek. A project's tasks also show in the project's Terkait panel.

## Views

- **Gantt** (the default, `views.gantt`): a lane per project, a bar per task from Rencana mulai to Rencana selesai,
  filled to Kemajuan, an arrow from each task it waits for, today's line, and a mark on a task that starts before a task
  it waits for ends. Dragging a bar or *Ubah jadwal* is an ordinary update of the two dates, so every rule applies.
  Tasks without both dates are listed under *Belum dijadwalkan*. The quick filters (project, status) narrow it to one
  project.
- **Pohon**: the task tree (contract 0112): Tambah anak, drag or Pindahkan to move a task under another.
- **Papan** by status, **Daftar**, and **Kalender** (the planned start; kernel default for a model with a date).

## The tree

`tree: {parent: parent_task}` without a `leaf_field`: every task may have sub-tasks and take timesheets, so a small job
is one task and a large one is broken down only as far as it needs. The kernel refuses a loop (`tree_cycle`) and a tree
deeper than 64; rule `parent_same_project` keeps a sub-task in its parent's project. `descendants_of=<task>` lists a
task's whole branch.

## Dependencies

`depends_on` is a multilink to `project_task`: finish to start, any number of tasks (at most 100, the kernel's limit).
The guard flows `project_task_guard_created` and `project_task_guard_updated` run inside every save of a task by a
person, an import or the API, and refuse it when:

| Reason | When | Message |
| --- | --- | --- |
| `waits_open` | the task is Dikerjakan or Selesai while a task it waits for is neither Selesai nor Dibatalkan | Tugas yang ditunggu belum selesai: selesaikan atau batalkan dulu tugas di kolom Menunggu tugas |
| `dependant_started` | the task leaves Selesai or Dibatalkan while a task waiting for it is Dikerjakan or Selesai | Tugas yang menunggu tugas ini sudah dimulai; kembalikan dulu status tugas itu ke Belum mulai |
| `other_project` | a task it waits for belongs to another project | Tugas hanya bisa menunggu tugas dari proyek yang sama |
| `waits_each_other` | a task it waits for waits for it | Dua tugas tidak bisa saling menunggu: salah satunya harus selesai lebih dulu |
| `project_has_links` | the task moves to another project while its sub-tasks or the tasks waiting for it stay in the old one | Tugas ini punya sub-tugas atau ditunggu tugas lain di proyeknya; lepaskan dulu sebelum memindahkan tugas ke proyek lain |

Rule `not_own_dependency` refuses a task waiting for itself. A cancelled task counts as finished: dropping a step
releases the tasks after it. Deleting a task takes it out of every list that waits for it (`on_delete: set_null`).

Planned dates are not tied to dependencies: a task may be planned to start before a task it waits for ends (the Gantt
marks it), because the plan is the person's call; only the status follows the order.

## Timesheets against tasks

- A timesheet may name a task of its own project (`task_same_project`), and only one that is Dikerjakan or Selesai
  (`task_started`): work cannot be booked on a task still waiting for others, or on a dropped one.
- Its submit adds its work to the task (`timesheet_task_on_submit`): an hourly timesheet its hours to Jam tercatat, a
  daily one or a recap its days to Hari tercatat. Its cancel takes them off again (`timesheet_task_on_cancel`).
- Pay, rates, the project ledger and the journals are unchanged: a timesheet still books labour cost to its project.

## Cost centers

A project carries a default cost center (`project.cost_center`, [docs/cost-centers.md](cost-centers.md)). A task's own
`cost_center` defaults from its project when the task is created and may be changed (a task done by another
department). A timesheet's cost center (hidden, computed) is now the task's when the timesheet names a task that has
one, else the project's, as before; the labour journal lines carry it. The field shows only where module accounting is
installed.

## Who does the work, and Tugas saya

- **`worker`** (Dikerjakan oleh) is the labour plan: the person from workforce whose timesheets and pay the project
  books, who may have no account at all. When the worker is linked to a member (`worker.employee`), the task's hidden
  `employee` copies it on save: it is the field worker's row scope and the member the notices name.
- **Handing a task to a member** is the kernel's assignment (contract 0113): every task has *Tugas* in its side panel,
  with a due date and a note, shows in that member's *Tugas saya*, and the task list's *Ditugaskan ke saya* filter
  finds it. No field in the model: several people may hold one task, each closing their own.

## Notices

| Notice | Flow | When | To |
| --- | --- | --- | --- |
| `task_ready` (Tugas proyek siap dimulai), message `project_task_ready` | `project_task_ready`, `on: project_task.changed` (fields `state`) | a task becomes Selesai or Dibatalkan: each Belum mulai task waiting for it whose other dependencies are all finished too | the member of that task's worker (read from the worker record, so a worker linked later is told) and the project's manager (`project.manager`), once per task |
| `task_late` (Tugas proyek lewat rencana), message `project_task_late` | `project_task_late`, `on: project_task.date` (`end_date`, one day after) | each morning (07:00), for a task planned to end yesterday that is still Belum mulai or Dikerjakan | the member of its worker and the project's manager, once per task and planned end |

Both are in the bell (`in_app`); each recipient may switch mail on in *Pengaturan › Notifikasi*. A notice reaches a
member only if they may read the task. The texts are message files, so an owner may reword them in Ubah mode
(`custom/message.project_task_ready.rk`).

## Decisions

- **A multilink for dependencies, not a child table.** A dependency carries no data of its own (finish to start only),
  and the Gantt reads a link or multilink (contract 0118 §2). A child row per dependency would need its own picker and
  could not be drawn.
- **Enforced by guard flows, not rules.** A rule cannot read the records a multilink names (no CEL lookup through a
  list), so the check is a `find` in a flow that creates a `task_guard`, the pattern every cross-record refusal in this
  repo uses.
- **Only direct loops are refused.** `waits_each_other` catches two tasks waiting for each other. A longer loop
  (A waits for B, B for C, C for A) is not walked (a flow has no recursion); every task in it is then unable to start,
  which `waits_open` says on the first attempt, so the plan cannot move forward silently with it.
- **Cancelled releases.** A dropped step should not block the work after it; reopening it while later work runs is
  refused instead.
- **Status, not dates, follows the order.** Planned dates may overlap a dependency (the Gantt marks it): replanning is a
  person's call, and moving dependants automatically is out of scope of contract 0118.
- **Tree without groups.** `leaf_field` would forbid timesheets on a task with sub-tasks and force marking a task as a
  group before adding one; small firms break work down unevenly.
- **Progress is an estimate, done is 100%.** `progress` stays editable while the task runs; `done_pct`, which the Gantt
  and the list show, is 100 when done and 0 when cancelled. Progress is not rolled up from sub-tasks (no aggregate in
  a compute).
- **Timesheets need a started task.** Booking work on a task that waits for others would contradict its dependencies.
- **Assignees through the kernel's assignments.** The member side (Tugas saya, due date, overdue notice) is contract
  0113; the task keeps only `worker`, which ties the plan to timesheets and pay.
- **The task's cost center wins over the project's** on its timesheets, so a project's work can be split by
  department; empty keeps the project's.
- **Notices name people, not roles.** The module's `notices:` entries declare no `to` or `can`, which would add every
  member of those roles (rangka-os contract 0066 §1.2).

## Limits

- Finish to start only; no lag, no start-to-start, no critical path, no automatic rescheduling (contract 0118, "What
  stays out").
- Progress is not rolled up from sub-tasks; Hari tercatat and Jam tercatat count the task's own timesheets, not its
  sub-tasks'.
- A task's hidden `employee` follows its worker at the task's next save; a field worker linked to a worker later sees
  older tasks after they are saved again (the notices read the worker record itself).
- The Gantt loads at most 500 tasks at once (contract 0118 §5); filter by project.

## Tests

`tests/day_one_project_tasks.py` `scenario_project_tasks` on demo-jasa: the meta (Gantt by default, multilink, tree), a
plan of a group with two sub-tasks and a hand-over waiting for both, every guard and rule refusal, the subtree and
`depends_on.has` filters, timesheets refused on a waiting task and on another project's task, booked days and hours
(and their cancel) with the task's or the project's cost center, the ready notice to the worker's member and the
manager (and nobody else), the reopen refusal, a Gantt move, a kernel assignment in Tugas saya and *Ditugaskan ke saya*,
the late sweep (once per day), `set_null` on delete, and finance's read-only access. The permission matrix of
`tests/day_one.py` covers both new models on every site with module projects.
