# Open Portal Pages (rangka-apps) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the first `catalogue` page (online order for pickup or delivery, one address per outlet) and the first `intake` page (contact form that ends as a lead), each with an on-create flow that notifies staff, tested on a live kernel and at phone width.

**Architecture:** A new module `online_order` (layout of `self_order`) owns `web_order` and the page `portal/katalog.rk`, anchored on `outlet`. `pipeline` gets a `web_inquiry` model and the page `portal/kontak.rk`. A flow turns each inquiry into a lead and an activity (or adds an activity to the lead or customer that already has that phone). Both modules only declare slots. The kernel renders the pages, checks visitors and applies the limits. The modules price the order, pick its fee, lock what the visitor sent and notify staff.

**Tech Stack:** `.rk` metadata (schema 0.5: model, flow, portal, module, app), CEL, both validators (`scripts/validate.sh`), `tests/day_one.py` against a live kernel and throwaway Postgres, Python Playwright for the phone-width check.

**Spec:** `rangka-os/docs/contracts/0109-open-portal-pages.md` (approved), building on `rangka-os/docs/contracts/0073-portal-pages.md` (§2 exposure, §9 order pages). This plan is Order of work item 5.

## Global Constraints

- Pages declare slots only, with no HTML or JS. Every named field passes 0073 §2: no `hidden_for`, no `hidden: true`, no refused type.
- `catalogue` and `intake` are reached only through open links. Address: `/p/<org>/<page>`, or `/p/<org>/<page>/@<slug>` when the page has an anchor. An anchored page has no bare address.
- `visitor` keys come from the closed set `name`, `phone`, `email`. Each must be a data, text or phone field (this kernel has no `email` type, so email is `data`). A catalogue must declare `visitor.phone` with `required: true` (`portal_visitor_contact`).
- `fulfilment.field` is a select. `fulfilment.values` must be options of that select. `fulfilment.address.field` and `menu.description` are `text`.
- Intake fields: data, text, select, date, int, float, currency, check or phone only. No link, table, attachment, image, signature, geo, dynamic link or JSON field. Every `prefill` entry must be in `fields`.
- The kernel never takes a price or fee from the request: "Delivery fees are the order model's compute… The kernel never reads a price or a fee from the request."
- Notify flows fire only for records made by open links: `on: <model>.created`, `if: "event.created_by.startsWith('portal:open:')"`.
- Never put a visitor's phone or email in an audit entry or a notice id.
- UI copy is Bahasa Indonesia. Labels are `{id: …}` and use the existing house words: "Pesanan online", "Ambil sendiri", "Diantar".
- Bump the minor version of every module whose models change. Every new top-level model gets a row in `docs/permissions.md` and in the `MATRIX` of `tests/day_one.py`.
- `scripts/validate.sh` must print `0 errors` after every task.

## Review Focus

1. A tourist types a foreign number (`+44 20 7946 0958`). The kernel keeps it in E.164, and the `phone` field type of `web_order.customer_phone` must not refuse it. Expect 201 and `+442079460958` stored. The test goes in Task 2.
2. A visitor whose number is already a lead (from WhatsApp) or a customer sends the contact form. `lead.phone` is `unique`. Expect one lead and a new activity on it: no second lead, and no unique-violation error that would tell an anonymous visitor the number is already known. The test goes in Task 6.
3. The owner changes an item's rate or the outlet's delivery fee after an order came in, then staff move its status. The order must keep the prices the visitor saw. So line `rate` and `delivery_fee` are defaults set at create, not computes. The test goes in Task 4.
4. While a visitor's page is open, an item is unticked "Dijual online" or the outlet is switched off. Expect `409 order_item_unavailable` or `404`, with nothing written. The test goes in Task 2.
5. The new-order notice must reach only staff of the order's outlet. A cashier of another outlet gets nothing and cannot read the order. The test goes in Task 3.

## Kernel dependency

- This plan needs rangka-os with 0109 Order of work items 1 to 3 merged: schema `portal.json` (`index`, `visitor`, `fulfilment`, `receipt`, `description`, `intro`, `fields`, `prefill`, `thanks`, `daily_max`), both validators with the 0109 codes, the open-link and receipt routes, and `web/portal/catalogue.js` and `intake.js`. The latest tag today is `v0.5.0-alpha.36`, which refuses both types (`portal_type_unbuilt`). Use the first tag after it that contains the 0109 kernel merge, expected to be `v0.5.0-alpha.37`. Write the tag or merge commit into the PR body. Keep `rangka: '>=0.5'` in `module.rk` and `app.rk`, as every module here does: an older kernel fails at validate with `portal_type_unbuilt`, never at run time.
- Until that tag exists, test against a local build of the kernel branch:

```bash
export RANGKA_OS=/path/to/rangka-os-worktree-with-0109-kernel   # lib.sh otherwise picks ../rangka-os (main)
make -C "$RANGKA_OS/kernel" build                                # lib.sh only builds when bin/rangka is missing
scripts/validate.sh examples/sites/demo-kasir examples/sites/kopi-senja
python3 tests/day_one.py --site demo-kasir --only online_order
```

- Names 0109 left open, as fixed by the rangka-os plan (`rangka-os-0109/docs/superpowers/plans/2026-12-02-open-portal-pages.md`); keep them in one place, `tests/open_portal.py`: `FORM_KEY = "form"` (the signed token from `GET {base}/data`, valid 10 min, refused sooner than 2 s: `400 portal_form_stale`), `HONEYPOT_KEY = "website"` (non-empty: `201`, nothing created), `INTAKE_SUBMIT = "{base}/submit"` (answers `201 {thanks}`), `RECEIPT_CANCEL = "{receipt_url}/cancel"`, intake refusal `409 intake_refused`, missing required intake field `400 portal_required` (with `key`), bad intake value `400 portal_field_value`; `POST /api/v1/portal/{page}/open` answers `201` new or `200` reopened. If the kernel PR renames any, change it here only.
### Task 1: the `online_order` module, `web_order` model and the `pesan_online` app

**Files:**
- Create: `modules/online_order/module.rk`, `models/web_order.rk`, `models/web_order_item.rk`, `apps/pesan_online/app.rk`
- Modify: `modules/catalogue/models/item.rk` (after `qr_menu`), `modules/catalogue/module.rk`, `modules/outlets/models/outlet.rk` (after `wa_orders`), `modules/outlets/module.rk`, `examples/sites/demo-kasir/config.rk`, `examples/fixtures/demo-kasir/demo.rk`
- Test: `tests/open_portal.py`, `tests/day_one_online_order.py`, `tests/day_one.py`

**Interfaces:**
- Produces: model `web_order` with fields `status`, `outlet`, `customer_name`, `customer_phone`, `fulfilment`, `delivery_address`, `note`, `items`, `subtotal`, `delivery_fee`, `total`, `fee_note`, `item_count`, `ordered_at`, `reject_reason`, `handled_by`, `handled_at`. Child `web_order_item` with `item`, `qty`, `note`, `description`, `rate`, `amount`. `item.sell_online`, `item.web_description`, `outlet.online_delivery_fee`. Python module `tests/open_portal.py`.

Field decisions:

- `module.rk`: `name: online_order`, `version: 1.0.0`, `title: {id: Pesanan online, en: Online orders}`, `category: sales`, `icon: shopping-bag-line`, `requires: {rangka: '>=0.5', users: ^1.2, catalogue: ^1.8, outlets: ^1.10}`, and `notices: [{name: online_order_new, label: {id: Pesanan online baru}, severity: info, to: [owner, head_office, cashier]}]`.
- `web_order`: `naming: WEB-{YY}{MM}-{#####}`, `title_field: heading`. Permissions: `head_office {read, write, export}`, `cashier {read, write}`, `outlet_staff {read, write}`. No role has create; only the portal route creates.

| field | type | decision |
| --- | --- | --- |
| `status` | select, required, default `'new'`, chip | `new` Baru, `accepted` Diproses, `ready` Siap diambil/diantar, `done` Selesai, `rejected` Ditolak, `cancelled` Dibatalkan pembeli |
| `outlet` | link outlet, required | the anchor field |
| `customer_name` | data, required | visitor `name` |
| `customer_phone` | phone, required | visitor `phone` |
| `fulfilment` | select, required, default `'pickup'` | `pickup` Ambil sendiri, `delivery` Diantar |
| `delivery_address` | text | rule `address_for_delivery` |
| `note` | data | the order note |
| `items` | table of `web_order_item` | |
| `item_count` | int compute | `int(items.map(l, l.qty).sum())` |
| `subtotal` | currency compute | `items.map(l, l.amount).sum()` |
| `delivery_fee` | currency, **default** (not compute), read_only | `fulfilment == 'delivery' ? outlet.online_delivery_fee : 0`, frozen at create (Review Focus 3) |
| `total` | currency compute | `subtotal + delivery_fee` |
| `fee_note` | data compute | `fulfilment == 'delivery' && delivery_fee == 0 ? 'Ongkir dikabari penjual lewat WhatsApp' : ''` |
| `heading` | data compute | `customer_name + ' · ' + (fulfilment == 'delivery' ? 'Diantar' : 'Ambil sendiri')` |
| `ordered_at` | datetime, default `now()`, read_only | |
| `reject_reason`, `handled_by`, `handled_at` | data, data read_only, datetime read_only | |

- Rules: `order_has_lines` (`items.size() > 0`, "Pilih minimal satu barang"), `qty_in_range` (`items.all(l, l.qty >= 1 && l.qty <= 50)`), `address_for_delivery` (`fulfilment != 'delivery' || delivery_address.trim() != ''`, "Isi alamat pengiriman").
- `web_order_item` (`is_child: true`): `item` link item, required. `qty` int, default `'1'`. `note` data. `description` data compute `item.item_name`. `rate` currency, **default** `item.rate`, read_only. `amount` currency compute `round(qty * rate)`.
- Delivery fee: one flat fee per outlet, `0` meaning "the seller tells the fee on WhatsApp" (`fee_note`). This is the simplest fit. `outlet` already carries per-outlet charges for pos (`service_pct`), and zones are rangka-apps#116 work.
- `item`: add `{name: sell_online, type: check, label: {id: Dijual di pesanan online}, in_filter: true, depends_on: app_installed('online_order')}` and `{name: web_description, type: text, label: {id: Keterangan di katalog online}, help: {id: 'Paling banyak 280 huruf yang tampil'}, depends_on: app_installed('online_order')}`.
- `outlet`: add `{name: online_delivery_fee, type: currency, label: {id: Ongkir pesanan online}, help: {id: 'Satu tarif untuk semua alamat. Isi 0 kalau ongkir dikabari lewat WhatsApp'}, default: '0', depends_on: "app_installed('online_order') && (location_type == '' || location_type == 'store')"}`.
- `apps/pesan_online/app.rk`: modeled on `apps/pesan_meja/app.rk`. `modules: {users: ^1.2, catalogue: ^1.8, outlets: ^1.10, online_order: ^1.0}`, `roles: [cashier, head_office]`, `home: {model: web_order}`, menu group `{id: Pesanan online}` with items `[web_order]`.
- demo-kasir: add `pesan_online` to `apps`. In the fixtures, give `OUT-03` `online_delivery_fee: 10000` and `OUT-02` `0`. Tick `sell_online: true` on BRG-0015 (Roti bakar cokelat, with `web_description: "Roti tebal, selai cokelat lumer."`) and BRG-0022 (Kopi hitam). BRG-0021 (Kopi susu aren) stays unticked.

- [ ] **Step 1: Write the failing test**

`tests/open_portal.py`:
- the kernel-plan names (see Kernel dependency);
- `class Visitor(base: str, ip: str)`, with `.call(method, path, body=None, key=None) -> (status, json, headers)` and `.html(path) -> (status, text, headers)`. It sends `X-Forwarded-For: <ip>`, and `Idempotency-Key` when `key` is given;
- `trust_local_proxy(m, site)`, which wraps `m.SITE_ENV[site]` so the kernel starts with `RANGKA_TRUSTED_PROXIES=127.0.0.1` and each test visitor gets its own address buckets (0109 §5);
- `field_names(model_meta) -> set[str]`, the field names of one model from `GET /api/v1/meta`.

`tests/day_one_online_order.py`: `bind(m)` adds `MATRIX` rows (`web_order`: head_office `{read, write, export}`, cashier and outlet_staff `{read, write}`; `web_order_guard`: head_office, cashier, outlet_staff `{create}`) and calls `trust_local_proxy(m, "demo-kasir")`. Wire it into `tests/day_one.py`: import, bind after `day_one_self_order`, and add `SCENARIOS["demo-kasir"]` before `scenario_permissions`.

```python
def scenario_online_order_model(api):
    m = api.call("GET", "/api/v1/meta")[1]["models"]
    check("web_order and its lines are installed on demo-kasir", "web_order" in m and "web_order_item" in m, list(m)[:5])
    eq("item has sell_online and web_description", {"sell_online", "web_description"} <= set(field_names(m["item"])), True)
    eq("outlet has online_delivery_fee", "online_delivery_fee" in field_names(m["outlet"]), True)
    st, r = CTX["sari"].create("web_order", {"outlet": RIU, "customer_name": "Budi", "customer_phone": "081234567801", "items": [{"item": KHT, "qty": 1}]})
    check("no role creates a web order directly -> 403", st == 403, (st, r))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 tests/day_one.py --site demo-kasir --only online_order_model`
Expected: FAIL "web_order and its lines are installed on demo-kasir"

- [ ] **Step 3: Implement the module, models, fields, app and fixtures as decided above**

- [ ] **Step 4: Validate, then run the test and the permission matrix**

Run: `scripts/validate.sh examples/sites/demo-kasir && python3 tests/day_one.py --site demo-kasir --only online_order_model && python3 tests/day_one.py --site demo-kasir --only permissions`
Expected: `0 errors`, then 0 failed in both runs.

- [ ] **Step 5: Commit**

```bash
git add modules/online_order modules/catalogue modules/outlets apps/pesan_online examples/sites/demo-kasir examples/fixtures/demo-kasir tests/open_portal.py tests/day_one_online_order.py tests/day_one.py
git commit -m "online_order: web_order model, item and outlet fields, pesan_online app"
```

---

### Task 2: the `katalog` catalogue page

**Files:**
- Create: `modules/online_order/portal/katalog.rk`
- Test: `tests/day_one_online_order.py`

**Interfaces:**
- Consumes: `web_order` (Task 1), `Visitor` (Task 1).
- Produces: page `katalog`. Its open link for OUT-03 has slug `kedai-contoh-riau`, and `CTX["oo_base"]` holds `/p/warung_contoh/katalog/@kedai-contoh-riau`. Receipt URLs from created orders go in `CTX["oo_receipts"]`. Test helper `fresh_form(v, base) -> str` fetches `/data`, returns `form`, then sleeps 2.1 s, because 0109 §5 refuses a create sooner than 2 s after the token.

```yaml
# yaml-language-server: $schema=https://rangka-os.github.io/rangka-os/schema/0.5/portal.json
type: catalogue
index: true
model: web_order
label: {id: Pesan online, en: Order online}
anchor: {model: outlet, field: outlet, title: outlet_name}
menu:
  model: item
  filter: "sell_online && kind != 'material' && active != false"
  title: item_name
  price: rate
  group_by: category
  description: web_description
lines: {field: items, item: item, qty: qty, note: note}
visitor:
  name:  {field: customer_name, required: true}
  phone: {field: customer_phone, required: true}
fulfilment:
  field: fulfilment
  values: [pickup, delivery]
  address: {field: delivery_address, when: delivery}
note: note
status: {field: status, open: [new], cancel: cancelled}
estimate: [subtotal, delivery_fee, total]
receipt: [fulfilment, delivery_address, subtotal, delivery_fee, total, fee_note]
share: [head_office]
```

No `options` in v1: an item with option groups is sold without choices, and the visitor writes them in the line note. The README says so.

- [ ] **Step 1: Write the failing tests**

```python
def scenario_online_order_links(api):
    st, pages = api.call("GET", "/api/v1/portal")
    check("katalog is listed with type catalogue", any(p["name"] == "katalog" and p.get("type") == "catalogue" for p in pages["data"]), pages)
    v = Visitor(base, "10.9.0.1")
    eq("before switching on, the outlet address -> 404", v.call("GET", "/p/warung_contoh/katalog/@kedai-contoh-riau/data")[0], 404)
    st, r = CTX["sari"].call("POST", "/api/v1/portal/katalog/open", {"record": RIU})
    eq("a cashier cannot switch the page on (share: head_office) -> 403", st, 403)
    st, link = api.call("POST", "/api/v1/portal/katalog/open", {"record": RIU})
    check("head office switches Kedai Riau on -> slug from the outlet name", st in (200, 201) and link["slug"] == "kedai-contoh-riau", (st, link))
    eq("an anchored page has no bare address -> 404", v.call("GET", "/p/warung_contoh/katalog/data")[0], 404)
    st, html, h = v.html(CTX["oo_base"])
    check("shell loads catalogue.js, indexable, og:title written", st == 200 and "/portal/catalogue.js" in html and "noindex" not in h.get("X-Robots-Tag", "") and 'property="og:title"' in html, (st, h))

def scenario_online_order_visitor(api):
    d = v.call("GET", base + "/data")[1]
    eq("page type and anchor title", (d["page"]["type"], d["anchor"]["title"]), ("catalogue", "Kedai Contoh Riau"))
    eq("menu = items ticked sell_online only", sorted(r["name"] for r in d["menu"]), sorted([ROTI, KHT]))
    eq("the roti carries its web description", menu[ROTI]["description"], "Roti tebal, selai cokelat lumer.")
    eq("fulfilment offers pickup and delivery, delivery needs an address", [(f["value"], f.get("address", False)) for f in d["fulfilment"]["values"]], [("pickup", False), ("delivery", True)])
    eq("visitor asks name and phone, both required", {k: x["required"] for k, x in d["visitor"].items()}, {"name": True, "phone": True})
    # estimate: the fee is the outlet's flat fee, only for delivery
    est = v.call("POST", base + "/estimate", {"lines": [{"item": KHT, "qty": 2}], "fulfilment": "delivery"})[1]
    eq("delivery estimate = 2 x 15000 + 10000", (est["delivery_fee"], est["total"]), (10000, 40000))
    eq("pickup estimate has no fee", v.call("POST", base + "/estimate", {"lines": [{"item": KHT, "qty": 2}], "fulfilment": "pickup"})[1]["delivery_fee"], 0)
    # a pickup order; the request's price, fee and status are ignored
    st, r = create(v, base, lines=[{"item": KHT, "qty": 2, "rate": 1}], visitor={"name": "Budi", "phone": "0812-3456-7801"}, fulfilment="pickup", delivery_fee=1, status="done")
    check("order -> 201 {name, url}", st == 201 and r["url"].startswith(f"{k.base}/p/warung_contoh/katalog/"), (st, r))
    o = api.get("web_order", r["name"])
    eq("stored: outlet, normalised phone, open-link actor, prices from the item, status new",
       (o["outlet"], o["customer_phone"], o["created_by"].startswith("portal:open:"), o["subtotal"], o["delivery_fee"], o["status"]),
       (RIU, "+6281234567801", True, 30000, 0, "new"))
    st, r = create(v2, base, lines=[{"item": KHT, "qty": 1}], visitor=BUDI, fulfilment="delivery")
    eq("delivery without address -> 400 fulfilment_address", (st, err(r)), (400, "fulfilment_address"))
    st, r = create(v2, base, lines=[{"item": KHT, "qty": 1}], visitor=BUDI, fulfilment="delivery", address="Jl. Contoh 1, Bandung")
    eq("delivery with address -> fee 10000, total 25000", (api.get("web_order", r["name"])["delivery_fee"], api.get("web_order", r["name"])["total"]), (10000, 25000))
    # Review Focus 1
    st, r = create(v3, base, lines=[{"item": ROTI, "qty": 1}], visitor={"name": "Tom", "phone": "+44 20 7946 0958"}, fulfilment="pickup")
    eq("a foreign number is kept as typed in E.164", (st, api.get("web_order", r["name"])["customer_phone"]), (201, "+442079460958"))
    # refusals, each with nothing written
    eq("missing phone -> visitor_required", err(create(v4, base, lines=L1, visitor={"name": "Budi"})[1]), "visitor_required")
    eq("phone '12' -> visitor_phone", err(create(v4, base, lines=L1, visitor={"name": "Budi", "phone": "12"})[1]), "visitor_phone")
    eq("name 'A' -> visitor_name", err(create(v4, base, lines=L1, visitor={"name": "A", "phone": "081200000001"})[1]), "visitor_name")
    eq("unticked item -> 409 order_item_unavailable", err(create(v4, base, lines=[{"item": KSA, "qty": 1}], visitor=BUDI)[1]), "order_item_unavailable")
    eq("honeypot filled -> 201, nothing created", (create(v4, base, lines=L1, visitor=BUDI, honeypot=True)[0], count_orders()), (201, n0))
    eq("create sooner than 2 s after the form token -> 400 portal_form_stale", err(create(v4, base, lines=L1, visitor=BUDI, wait=False)[1]), "portal_form_stale")
    eq("no refused request wrote an order", count_orders(), n0)

def scenario_online_order_limits(api):
    # 3 open orders per visitor phone on the link (from 3 addresses), the 4th refused
    eq("4th open order of one phone -> 409 order_too_many_open", err(create(Visitor(base, "10.9.1.4"), base, lines=L1, visitor=SITI)[1]), "order_too_many_open")
    eq("a resend with the same Idempotency-Key answers the first order", (r1["name"], count_orders()), (r2["name"], n + 1))
    # one fresh address: 5 creates pass, the 6th -> 429 with Retry-After
    check("6th create from one address -> 429 rate_limited, Retry-After", st == 429 and err(r) == "rate_limited" and h.get("Retry-After"), (st, r, h))
    # Review Focus 4
    api.update("item", KHT, {"sell_online": False})
    eq("an item unticked while the basket holds it -> 409, nothing written", (err(create(v, base, lines=[{"item": KHT, "qty": 1}], visitor=BUDI)[1]), count_orders()), ("order_item_unavailable", n))
    api.update("item", KHT, {"sell_online": True}); api.update("outlet", RIU, {"active": False})
    eq("a switched-off outlet -> 404 on data and order", (v.call("GET", base + "/data")[0], create(v, base, lines=L1, visitor=BUDI)[0]), (404, 404))
    api.update("outlet", RIU, {"active": True})

def scenario_online_order_receipt(api):
    d = v.call("GET", receipt + "/data")[1]
    eq("the receipt shows status, lines and the declared fields only", (d["doc"]["status"], [l["title"] for l in d["lines"]["rows"]], sorted(f["name"] for f in d["fields"])),
       ("Baru", ["Kopi hitam"], sorted(["fulfilment", "delivery_address", "subtotal", "delivery_fee", "total", "fee_note"])))
    eq("cancel through the receipt within 2 minutes -> cancelled, by the receipt's actor", (st, o["status"], o["modified_by"].startswith("portal:") and not o["modified_by"].startswith("portal:open:")), (200, "cancelled", True))
    api.call("POST", "/api/v1/portal/katalog/open/close", {"id": link_id})
    st, r = v.call("GET", base + "/data")
    check("a closed link -> 410 portal_link_expired naming the org", st == 410 and r["org"]["name"] == "CV Contoh Warung Rasa", (st, r))
    eq("a receipt still opens after the shop's link is closed", v.call("GET", receipt + "/data")[0], 200)
    st, again = api.call("POST", "/api/v1/portal/katalog/open", {"record": RIU})
    eq("switching on again reopens the same link (id, slug)", (again["id"], again["slug"]), (link_id, "kedai-contoh-riau"))
    audit = api.call("GET", "/api/v1/system/audit?kind=portal.open.create&limit=50")[1]["data"]
    check("audit portal.open.create carries no phone", audit and not any("6281234567801" in json.dumps(e) for e in audit), audit[:1])
```

`create(v, base, lines, visitor=…, fulfilment=None, address=None, honeypot=False, wait=True, key=None, **extra)` lives in `tests/open_portal.py`. It fetches a fresh form token through `fresh_form` (skipping the 2 s sleep when `wait=False`), sets `FORM_KEY`, sets `HONEYPOT_KEY` when `honeypot`, and posts to `{base}/order`. `err(r)` returns `r["error"]["code"]`.

- [ ] **Step 2: Run to verify they fail**

Run: `python3 tests/day_one.py --site demo-kasir --only online_order`
Expected: FAIL "katalog is listed with type catalogue"

- [ ] **Step 3: Write `modules/online_order/portal/katalog.rk` as above**

- [ ] **Step 4: Validate and run**

Run: `scripts/validate.sh examples/sites/demo-kasir && python3 tests/day_one.py --site demo-kasir --only online_order`
Expected: `0 errors`; 0 failed

- [ ] **Step 5: Commit**

```bash
git add modules/online_order/portal tests/open_portal.py tests/day_one_online_order.py
git commit -m "online_order: katalog catalogue page per outlet (pickup and delivery)"
```

---

### Task 3: notify staff of a new online order

**Files:**
- Create: `modules/online_order/flows/web_order_on_create.rk`
- Test: `tests/day_one_online_order.py`

**Interfaces:**
- Consumes: `web_order` and notice `online_order_new` (Task 1), `create` (Task 2), `inbox(cl, kind=None, link=None)` from `tests/day_one_automation.py`.

```yaml
name: web_order_on_create
label: {id: 'Pesanan online baru dikabarkan ke kasir outlet'}
on: web_order.created
if: "event.created_by.startsWith('portal:open:')"
steps:
  - {find: web_order, where: name == event.name, as: me}
  - {find: outlet, where: name == event.outlet, as: ou}
  - notify: cashier        # second step identical with notify: head_office, id 'web-ho:' + event.name
    notice: online_order_new
    channel: in_app
    record: me
    outlet: event.outlet
    id: "'web:' + event.name"
    title: 'Pesanan online {event.name} di {ou.outlet_name}'
    template: '{event.customer_name} pesan {event.item_count} porsi, {event.fulfilment == ''delivery'' ? ''diantar'' : ''ambil sendiri''}, total Rp {event.total}. Hubungi {event.customer_phone} untuk konfirmasi.'
```

The phone goes in the notice body, which is shown only to readers of the record (`record: me`). Following Global Constraints, it never goes in the notice `id`.

- [ ] **Step 1: Write the failing test**

```python
def scenario_online_order_notice(api):
    room_for_notices(api, need=4)
    st, r = create(Visitor(base, "10.9.2.1"), base, lines=L1, visitor=BUDI, fulfilment="pickup")
    link = rec_link("web_order", r["name"])
    eq("Sari (cashier at Kedai Riau) gets one online_order_new notice for it", len(inbox(CTX["sari"], "online_order_new", link)), 1)
    eq("head office gets it too", len(inbox(CTX["hq"], "online_order_new", link)), 1)
    eq("Dika (cashier at Toko Dago) gets none", len(inbox(CTX["dika"], "online_order_new", link)), 0)   # Review Focus 5
    eq("Dika cannot read the order", CTX["dika"].call("GET", f"/api/v1/r/web_order/{r['name']}")[0] in (403, 404), True)
```

- [ ] **Step 2: Run to verify it fails**

Run: `python3 tests/day_one.py --site demo-kasir --only online_order_notice`
Expected: FAIL "Sari (cashier at Kedai Riau) gets one online_order_new notice for it"

- [ ] **Step 3: Write the flow as above**

- [ ] **Step 4: Validate and run**

Run: `scripts/validate.sh examples/sites/demo-kasir && python3 tests/day_one.py --site demo-kasir --only online_order`
Expected: `0 errors`; 0 failed

- [ ] **Step 5: Commit**

```bash
git add modules/online_order/flows/web_order_on_create.rk tests/day_one_online_order.py
git commit -m "online_order: notify the outlet's cashiers and head office of a new online order"
```

---

### Task 4: staff handle the order; what the visitor sent is locked

**Files:**
- Create: `modules/online_order/models/web_order_guard.rk`, `modules/online_order/flows/web_order_on_update.rk`
- Test: `tests/day_one_online_order.py`

**Interfaces:**
- Consumes: `web_order` (Task 1).
- Produces: `web_order_guard` (`naming: WOG-{######}`, `reason` select `locked` | `bad_step`, `document` data). Create permission for head_office, cashier and outlet_staff. One rule per reason, each failing with its message, as `self_order_guard` does.

Rules of `web_order_on_update` (`on: web_order.updated`, `if: event.before != null`). Each rule creates a guard:
- `locked` when any of `outlet`, `customer_name`, `customer_phone`, `fulfilment`, `delivery_address`, `note`, `delivery_fee` differs from `event.before`, or when `items.map(l, l.item + '|' + string(l.qty) + '|' + l.note + '|' + string(l.rate))` differs. Message: "Isi pesanan online tidak bisa diubah. Tolak pesanannya dan minta pembeli pesan ulang".
- `bad_step` when the status changed and `before>after` is not one of `new>accepted`, `new>rejected`, `new>cancelled`, `accepted>ready`, `ready>done`. Message: "Status pesanan online maju satu langkah: Baru, Diproses, Siap, Selesai (atau Ditolak dari Baru)".
- `bad_step` when the new status is `cancelled` and `!user.email.startsWith('portal:')`: only the visitor's receipt cancels.
- `bad_step` when the new status is `accepted`, `ready`, `done` or `rejected` and the actor has none of the roles `cashier`, `outlet_staff`, `head_office`, `owner`.
- When the status changes away from `new`, also update `handled_by: user.name` and `handled_at: now()`. This write is made by the flow, so it starts no flow.

- [ ] **Step 1: Write the failing test**

```python
def scenario_online_order_staff(api):
    o = make_order()            # create() through a fresh Visitor; pickup, 2 x Kopi hitam = 30000
    st, r = CTX["sari"].update("web_order", o, {"items": [{"item": KHT, "qty": 5}]})
    check("editing the visitor's lines is refused (locked)", st >= 400 and "tidak bisa diubah" in json.dumps(r), (st, r))
    st, r = CTX["sari"].update("web_order", o, {"status": "done"})
    check("new -> done in one jump is refused (bad_step)", st >= 400, (st, r))
    st, r = CTX["sari"].update("web_order", o, {"status": "cancelled"})
    check("staff cannot set Dibatalkan pembeli", st >= 400, (st, r))
    # Review Focus 3: prices change after the order; the order keeps what the visitor saw
    api.update("item", KHT, {"rate": 18000}); api.update("outlet", RIU, {"online_delivery_fee": 15000})
    for s in ("accepted", "ready", "done"):
        eq(f"Sari moves it to {s}", CTX["sari"].update("web_order", o, {"status": s})[0], 200)
    w = api.get("web_order", o)
    eq("subtotal, fee and handler kept", (w["subtotal"], w["delivery_fee"], w["handled_by"] != ""), (30000, 0, True))
    api.update("item", KHT, {"rate": 15000}); api.update("outlet", RIU, {"online_delivery_fee": 10000})
    st, r = cancel_receipt(v, receipt_of_accepted_order)
    eq("a receipt cannot cancel an accepted order -> 409 order_not_cancellable", (st, err(r)), (409, "order_not_cancellable"))
```

- [ ] **Step 2: Run to verify it fails**

Run: `python3 tests/day_one.py --site demo-kasir --only online_order_staff`
Expected: FAIL "editing the visitor's lines is refused (locked)"

- [ ] **Step 3: Write `web_order_guard.rk` and `web_order_on_update.rk` as above** (its `MATRIX` row is already in `bind` from Task 1)

- [ ] **Step 4: Validate and run every online_order scenario**

Run: `scripts/validate.sh examples/sites/demo-kasir && python3 tests/day_one.py --site demo-kasir --only online_order`
Expected: `0 errors`; 0 failed. If the delivery-fee estimate from Task 2 fails because the kernel's `estimate` leaves defaults unevaluated, stop and raise it with rangka-os (0109 §3 promises that estimate runs defaults). Do not switch `rate` or `delivery_fee` back to computes.

- [ ] **Step 5: Commit**

```bash
git add modules/online_order tests/day_one_online_order.py
git commit -m "online_order: lock what the visitor sent, one-step status moves for staff"
```

---

### Task 5: `web_inquiry` and the `kontak` intake page

**Files:**
- Create: `modules/pipeline/models/web_inquiry.rk`, `modules/pipeline/portal/kontak.rk`
- Modify: `modules/pipeline/module.rk` (1.1.0, notices), `apps/crm/app.rk` (menu `CRM`: `[deal, lead, activity, web_inquiry]`, version 1.2.0)
- Test: `tests/day_one_web_inquiry.py`, `tests/day_one.py`

**Interfaces:**
- Consumes: `Visitor`, `fresh_form`, `INTAKE_SUBMIT` (`tests/open_portal.py`).
- Produces: model `web_inquiry` and page `kontak`. Notice `web_inquiry_new` (`severity: info`, `to: [owner, sales_manager]`). Test helper `send(v, base, **body) -> (status, json)` in `tests/day_one_web_inquiry.py`.

`web_inquiry`: `label: {id: Pesan dari web, en: Web inquiry}`, `naming: INQ-{YY}{MM}-{#####}`, `title_field: visitor_name`. Permissions: `sales_manager {read, write, export}`, `sales_rep {read}`, `head_office {read}`. No role has create.

| field | type | decision |
| --- | --- | --- |
| `visitor_name` | data, required | visitor `name` |
| `phone` | phone | visitor `phone` |
| `email` | data | visitor `email` |
| `subject` | data, required | form, prefill |
| `message` | text, required | form |
| `company_name`, `city` | data | form; copied to the lead |
| `status` | select, default `'new'`, chip | `new` Baru, `handled` Sudah ditindaklanjuti, `spam` Spam |
| `lead`, `customer`, `activity` | link, read_only | set by the flow (Task 6) |
| `received_at` | datetime, default `now()`, read_only | |

Rule `reach`: `phone != '' || email != ''`, message "Isi nomor WhatsApp atau email supaya kami bisa menghubungi Anda". This is the only rule the visitor sees.

```yaml
# yaml-language-server: $schema=https://rangka-os.github.io/rangka-os/schema/0.5/portal.json
type: intake
model: web_inquiry
label: {id: Hubungi kami, en: Contact us}
intro: {id: "Ceritakan kebutuhan Anda, kami hubungi dalam 1×24 jam."}
visitor:
  name:  {field: visitor_name, required: true}
  phone: {field: phone}
  email: {field: email}
fields:
  - {field: subject, required: true}
  - {field: message, required: true}
  - {field: company_name}
  - {field: city}
prefill: [subject]
thanks: {id: "Terima kasih, pesan Anda sudah kami terima. Kami segera menghubungi Anda."}
daily_max: 200
share: [sales_manager]
```

- [ ] **Step 1: Write the failing tests**

`bind(m)`: add `MATRIX["web_inquiry"]` (`sales_manager {read, write, export}`, `sales_rep {read}`, `head_office {read}`), call `trust_local_proxy(m, "kopi-senja")`, and add to `SCENARIOS["kopi-senja"]` before `scenario_permissions`.

```python
def scenario_web_inquiry_page(api):
    eq("a sales rep cannot switch the form on -> 403", CTX["sr"].call("POST", "/api/v1/portal/kontak/open", {})[0], 403)
    st, link = CTX["sm"].call("POST", "/api/v1/portal/kontak/open", {})
    check("the sales manager switches it on -> one address, no slug", st in (200, 201) and link["url"].endswith("/p/kopi-senja/kontak"), (st, link))
    st, html, h = v.html(base)
    check("shell loads intake.js and stays noindex", st == 200 and "/portal/intake.js" in html and "noindex" in h.get("X-Robots-Tag", ""), (st, h))
    d = v.call("GET", base + "/data")[1]
    eq("fields in order", [f["name"] for f in d["fields"]], ["subject", "message", "company_name", "city"])
    st, r = send(v, base, visitor={"name": "Rudi", "phone": "0813 0000 9001"}, subject="Katering kantor", message="Untuk 40 orang", status="spam", lead="LEAD-00031")
    eq("submit -> 201 with the thanks only (no name, no link)", (st, sorted(r)), (201, ["thanks"]))
    q = latest_inquiry()
    eq("stored: open-link actor, normalised phone, status new, extra fields ignored", (q["created_by"].startswith("portal:open:"), q["phone"], q["status"]), (True, "+6281300009001", "new"))
    st, r = send(v2, base, visitor={"name": "Rudi"}, subject="Tanya", message="Halo")
    check("no phone and no email -> 409 with the rule's message, nothing stored", st == 409 and "Isi nomor WhatsApp atau email" in json.dumps(r) and count() == n, (st, r))
    eq("email 'rudi@' -> 400 visitor_email", err(send(v2, base, visitor={"name": "Rudi", "email": "rudi@"}, subject="a", message="b")[1]), "visitor_email")
    eq("message over 1000 characters -> 400 portal_text", err(send(v2, base, visitor=RUDI, subject="a", message="x" * 1001)[1]), "portal_text")
    eq("body over 8 KB -> 413", send(v2, base, visitor=RUDI, subject="a", message="b", company_name="x" * 9000)[0], 413)
    eq("missing required message -> 400, nothing stored", (send(v2, base, visitor=RUDI, subject="a")[0], count()), (400, n))
    eq("honeypot -> 201, nothing stored", (send(v3, base, visitor=RUDI, subject="a", message="b", honeypot=True)[0], count()), (201, n))
```

- [ ] **Step 2: Run to verify they fail**

Run: `python3 tests/day_one.py --site kopi-senja --only web_inquiry`
Expected: FAIL "a sales rep cannot switch the form on -> 403" (the page does not exist yet, so the route answers 404)

- [ ] **Step 3: Write the model, the page, the module bump and the crm menu as above**

- [ ] **Step 4: Validate and run**

Run: `scripts/validate.sh examples/sites/kopi-senja && python3 tests/day_one.py --site kopi-senja --only web_inquiry && python3 tests/day_one.py --site kopi-senja --only permissions`
Expected: `0 errors`; 0 failed in both runs

- [ ] **Step 5: Commit**

```bash
git add modules/pipeline apps/crm tests/day_one_web_inquiry.py tests/day_one.py
git commit -m "pipeline: kontak intake page writing a web_inquiry"
```

---

### Task 6: inquiry → lead, activity and notice

**Files:**
- Create: `modules/pipeline/flows/web_inquiry_on_create.rk`
- Modify: `modules/pipeline/models/activity.rk` (`activity_type` option `{value: web_form, label: {id: Formulir web}}`)
- Test: `tests/day_one_web_inquiry.py`

**Interfaces:**
- Consumes: `web_inquiry` and notice `web_inquiry_new` (Task 5), `send` (Task 5), `inbox` (`day_one_automation`).

Flow (`on: web_inquiry.created`, `if: "event.created_by.startsWith('portal:open:')"`). It follows `whatsapp_to_lead`. A phone is matched with and without its `+`, because WhatsApp leads may hold `62…`:

1. `find: lead` where `(event.phone != '' && (phone == event.phone || phone == event.phone.replace('+', ''))) || (event.phone == '' && event.email != '' && email == event.email)`, as `lead`.
2. `find: customer` where `event.phone != '' && (phone == event.phone || phone == event.phone.replace('+', ''))`, as `customer`.
3. `if: lead == null && customer == null`: `create: lead` with `lead_name: event.visitor_name`, `company_name`, `phone`, `email`, `city`, `source: 'website'`, `status: 'new'` and `notes: event.subject + ': ' + event.message`, as `lead`.
4. `create: activity` with `activity_type: 'web_form'`, `subject: truncate(event.subject, 80)`, `lead: lead != null ? lead.name : ''`, `due_date: today()`, `done: false` and `notes: event.message`, as `act`.
5. `find: web_inquiry` (as `me`), then `update: me` with `lead`, `customer: customer != null ? customer.name : ''` and `activity: act.name`.
6. `notify: sales_manager` with `notice: web_inquiry_new`, `channel: in_app`, `record: me`, `id: "'inq:' + event.name"`, `title: 'Pesan baru dari {event.visitor_name}: {event.subject}'` and `template: '{event.message}'`.

- [ ] **Step 1: Write the failing test**

```python
def scenario_web_inquiry_lead(api):
    room_for_notices(api, need=4)
    send(Visitor(base, "10.8.1.1"), base, visitor={"name": "Rudi", "phone": "0813 0000 9001"}, subject="Katering kantor", message="Untuk 40 orang")
    q = latest_inquiry(); lead = api.get("lead", q["lead"])
    eq("a new number makes a lead from the website", (lead["phone"], lead["source"], lead["lead_name"]), ("+6281300009001", "website", "Rudi"))
    eq("an open web_form activity on that lead", (api.get("activity", q["activity"])["lead"], api.get("activity", q["activity"])["done"]), (lead["name"], False))
    eq("the sales manager gets one web_inquiry_new notice", len(inbox(CTX["sm"], "web_inquiry_new", rec_link("web_inquiry", q["name"]))), 1)
    send(Visitor(base, "10.8.1.2"), base, visitor={"name": "Rudi", "phone": "+62 813-0000-9001"}, subject="Susulan", message="Jadi 50 orang")
    eq("the same number again: no second lead, a second activity on the same lead", (count_leads_with("+6281300009001"), latest_inquiry()["lead"]), (1, lead["name"]))
    # Review Focus 2: a WhatsApp lead stored without '+'
    api.create("lead", {"lead_name": "Wati", "phone": "6281300009002", "source": "whatsapp"})
    st, r = send(Visitor(base, "10.8.1.3"), base, visitor={"name": "Wati", "phone": "081300009002"}, subject="Harga", message="Minta daftar harga")
    eq("a WhatsApp lead's number -> 201, attached to that lead, no new lead", (st, api.get("lead", latest_inquiry()["lead"])["lead_name"], count_leads_named("Wati")), (201, "Wati", 1))
    cust = api.list("customer")[0]   # give it a phone first if the fixture has none
    send(Visitor(base, "10.8.1.4"), base, visitor={"name": "Pelanggan", "phone": cust["phone"]}, subject="Pesan ulang", message="Seperti bulan lalu")
    q = latest_inquiry()
    eq("a customer's number -> customer set, no lead", (q["customer"], q["lead"]), (cust["name"], ""))
    st, own = api.create("web_inquiry", {"visitor_name": "Uji", "phone": "+6281300009009", "subject": "a", "message": "b"})
    eq("an inquiry not made through the page starts nothing (no lead, no notice)", (api.get("web_inquiry", own["name"])["lead"], len(inbox(CTX["sm"], "web_inquiry_new", rec_link("web_inquiry", own["name"])))), ("", 0))
```

If the owner cannot create `web_inquiry` (no role has create), replace the last check with a run of the flow on a hand-made event (`POST /api/v1/flows/web_inquiry_on_create/run` with `created_by: "owner@contoh.test"`) and expect no lead.

- [ ] **Step 2: Run to verify it fails**

Run: `python3 tests/day_one.py --site kopi-senja --only web_inquiry_lead`
Expected: FAIL "a new number makes a lead from the website"

- [ ] **Step 3: Write the flow and the activity option as above**

- [ ] **Step 4: Validate and run the whole kopi-senja suite**

Run: `scripts/validate.sh examples/sites/kopi-senja && python3 tests/day_one.py --site kopi-senja`
Expected: `0 errors`; 0 failed. `scenario_crm_roles` must still pass with the new menu entry.

- [ ] **Step 5: Commit**

```bash
git add modules/pipeline tests/day_one_web_inquiry.py
git commit -m "pipeline: a web inquiry becomes a lead and an activity, sales manager told"
```

---

### Task 7: phone-width check of both pages

**Files:**
- Create: `tests/e2e_open_portal.py`

**Interfaces:**
- Consumes: `day_one.Kernel`, `day_one.Api` (boot and owner client), `tests/open_portal.py`.
- Produces: `python3 tests/e2e_open_portal.py --site demo-kasir|kopi-senja [--shots DIR]`. It prints `SKIP` and exits 0 when Playwright or Chromium is missing, the same convention as `rangka-os/web/app/test_screens.py`. Any failure exits 1. rangka-apps has no browser tests yet. This is the first, and it is kept to the two acceptance paths of rangka-os#388 and #387.

The viewport is `{"width": 375, "height": 812}` with touch enabled. Elements are found by role and visible text (field labels, "Kirim", "Salin tautan"). The page markup belongs to `web/portal` in rangka-os, so this test must not depend on its CSS class names.

- [ ] **Step 1: Write the test**

```python
def test_catalogue_phone(page, base):            # demo-kasir, link of OUT-03 switched on by the owner
    page.goto(base)                               # /p/warung_contoh/katalog/@kedai-contoh-riau
    expect(page.get_by_text("Kopi hitam")).to_be_visible()
    # add Kopi hitam, open the basket, fill "Nama" and "Nomor WhatsApp", pick "Diantar"
    expect(address_field).to_be_visible()         # the address appears only for Diantar
    # send without an address -> the page shows the fulfilment_address message; fill it; send
    expect(page.get_by_text("Baru")).to_be_visible()             # the receipt view
    expect(page.get_by_role("button", name="Salin tautan")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.goto(base); assert name_field.input_value() == "Budi"   # remembered in browser storage (0109 §2)

def test_intake_phone(page, base):               # kopi-senja
    page.goto(base + "?subject=Katering%20kantor")
    assert subject_field.input_value() == "Katering kantor"     # prefill
    # fill name, phone, message; wait past the 2 s form-token floor; tap Kirim
    expect(page.get_by_text("Terima kasih, pesan Anda sudah kami terima.")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not console_errors
```

- [ ] **Step 2: Run against the local kernel build**

Run: `python3 tests/e2e_open_portal.py --site demo-kasir && python3 tests/e2e_open_portal.py --site kopi-senja`
Expected: both print `ok` per test and exit 0, or `SKIP` when Playwright is absent. If the run fails because the renderer names a control differently, change the selector, not the assertion.

- [ ] **Step 3: Commit**

```bash
git add tests/e2e_open_portal.py
git commit -m "tests: phone-width check of the katalog and kontak pages"
```

---

### Task 8: docs and the full runs

**Files:**
- Create: `modules/online_order/README.md`
- Modify: `README.md` (module table rows `online_order` and `pipeline`; app table row `pesan_online`; the count of modules and apps in the status line), `docs/permissions.md` (rows `web_order`, `web_order_guard`, `web_inquiry`)

The README covers the outlet address and how head office switches it on (Pengaturan › Halaman publik, or `POST /api/v1/portal/katalog/open {record}`), the flat fee and the 0 case, the statuses, and the receipt link. It also lists what this version leaves out: options, payment (rangka-os#264 `pay`), stock reservation, zones and couriers (rangka-apps#116), and turning an order into a `pos_sale`.

- [ ] **Step 1: Write the docs**

- [ ] **Step 2: Run everything**

Run: `scripts/validate.sh && python3 tests/day_one.py --site demo-kasir && python3 tests/day_one.py --site kopi-senja`
Expected: `0 errors`; both suites 0 failed (gaps allowed only where they were already gaps on `origin/main`)

- [ ] **Step 3: Commit**

```bash
git add README.md docs/permissions.md modules/online_order/README.md
git commit -m "docs: online_order, web_inquiry, pesan_online"
```
